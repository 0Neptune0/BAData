"""Decode Broken Arrow's DataBaseCompiled (24 Unity strings + Level).

Format verified against DataBaseCompiled.DeserializeCrypt and
EncryptedFileManager in the IL2CPP build using Unity 2022.3.62f3.
No game code is executed and no Managed DLLs are required at runtime.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7


# Serialized field order, NOT alphabetical order (Units has no Json suffix).
TABLE_NAMES = (
    "Units", "Abilities", "UnitAbilities", "Ammunitions", "Armors",
    "Mobility", "FlyPresets", "UnitPropulsions", "Countries", "Turrets",
    "TurretUnits", "Weapons", "TurretWeapons", "WeaponAmmunitions",
    "SensorUnits", "Sensors", "SquadMembers", "SquadWeapons",
    "Modifications", "Options", "UnitArmors", "SpecializationAvailabilities",
    "Specializations", "TransportAvailabilities",
)
MARKER = b"fhk3s0g3"
# UTF8 literal from EncryptedFileManager's static constructor; AES-256 key.
DATABASE_KEY = b"09234237536700238099172758697347"
MANIFEST_NAME = "database_manifest.json"


def decode_table(encoded, table_name):
    """Base64 -> marker / 16-byte IV / AES-CBC-PKCS7 -> JSON records."""
    try:
        # Unity 的 SerializedFile 字符串在不同资源版本中可能包含换行、
        # UTF-8 BOM 或结尾 NUL；这些不是 Base64 内容，应在校验前移除。
        if isinstance(encoded, str):
            encoded = encoded.encode("ascii", "strict")
        encoded = bytes(encoded).lstrip(b"\xef\xbb\xbf").replace(b"\x00", b"")
        encoded = b"".join(encoded.split())
        # 部分版本省略了 Base64 padding。缺少 1 个字符无法安全修复，
        # 这种情况保留明确的长度诊断，而不是抛出难以定位的原始异常。
        remainder = len(encoded) % 4
        if remainder in (2, 3):
            encoded += b"=" * (4 - remainder)
        elif remainder == 1:
            raise ValueError(f"invalid Base64 length {len(encoded)} (mod 4 = 1)")
        data = base64.b64decode(encoded, validate=True)
        if data.startswith(MARKER):
            offset = len(MARKER)
            if len(data) < offset + 32 or (len(data) - offset - 16) % 16:
                raise ValueError("invalid AES payload length")
            decryptor = Cipher(algorithms.AES(DATABASE_KEY),
                               modes.CBC(data[offset:offset + 16])).decryptor()
            padded = decryptor.update(data[offset + 16:]) + decryptor.finalize()
            unpadder = PKCS7(128).unpadder()
            data = unpadder.update(padded) + unpadder.finalize()
        # The game's DecryptAllBytes also accepts unencrypted UTF8 data.
        records = json.loads(data.decode("utf-8-sig"))
        if not isinstance(records, list):
            raise ValueError("expected a JSON array")
        ids = set()
        for record in records:
            if not isinstance(record, dict) or type(record.get("Id")) is not int:
                raise ValueError("each record must have an integer Id")
            if record["Id"] in ids:
                raise ValueError(f"duplicate Id {record['Id']}")
            ids.add(record["Id"])
        return records
    except (ValueError, UnicodeError) as error:
        raise ValueError(f"{table_name}: database decode failed: {error}") from error


def decode_database(raw):
    """Validate the MonoBehaviour header and decode an entire database."""
    if len(raw) < 32:
        raise ValueError("truncated MonoBehaviour header")
    name_size = struct.unpack_from("<I", raw, 28)[0]
    if raw[32:32 + name_size] != b"DataBaseCompiled":
        raise ValueError("not a supported DataBaseCompiled object")
    position = (32 + name_size + 3) & ~3
    # Newer game builds prepend a serialized database-format/version flag
    # before the first table string. Legacy builds start directly with the
    # Units string length (the value is normally hundreds of bytes or more).
    # A value of 1 here cannot be a valid Units Base64 length, so it is an
    # unambiguous marker for the newer layout.
    if position + 8 <= len(raw):
        first = struct.unpack_from("<I", raw, position)[0]
        next_size = struct.unpack_from("<I", raw, position + 4)[0]
        if first == 1 and next_size >= 4:
            position += 4
    tables = {}
    for name in TABLE_NAMES:
        if position + 4 > len(raw):
            raise ValueError(f"{name}: missing Unity string length")
        size = struct.unpack_from("<I", raw, position)[0]
        position += 4
        end = position + size
        if size == 0 or end > len(raw):
            raise ValueError(f"{name}: invalid Unity string length {size}")
        tables[name] = decode_table(raw[position:end], name)
        position = (end + 3) & ~3
    if position + 4 != len(raw):
        raise ValueError("unsupported database layout: expected final Level int32")
    level = struct.unpack_from("<i", raw, position)[0]
    if any(not tables[name] for name in ("Units", "Weapons", "Ammunitions")):
        raise ValueError("database has empty core tables")
    return tables, level


def select_database(records, path_id=None):
    candidates = [r for r in records if r.get("class") == "DataBaseCompiled"]
    if path_id is not None:
        selected = [r for r in candidates if r.get("path_id") == path_id]
    else:
        # Older extraction caches lack ResourceManager paths. Resolve those
        # from the small globalgamemanagers node, without re-extracting assets.
        if len(candidates) > 1 and not any(r.get("resource_paths") for r in candidates):
            from badata.resources.resource_extractor import read_resource_paths
            for bundle_path in dict.fromkeys(r.get("bundle") for r in candidates):
                if not bundle_path or not Path(bundle_path).is_file():
                    continue
                paths = read_resource_paths(bundle_path)
                for record in candidates:
                    if record.get("bundle") == bundle_path:
                        key = (record["asset"], record["path_id"])
                        record["resource_paths"] = paths.get(key, [])
        selected = [r for r in candidates if any(
            path.lower() == "databasecompiled" for path in r.get("resource_paths", []))]
        if not selected and len(candidates) == 1:
            selected = candidates
    if len(selected) != 1:
        ids = [r.get("path_id") for r in candidates]
        raise ValueError(f"Cannot uniquely select databasecompiled; candidates={ids}. "
                         "Supply the original bundle or explicitly select --path-id.")
    return selected[0], candidates


def decode_resource_database(resource_dir, path_id=None, progress=None):
    """Publish a complete snapshot, then atomically switch its manifest pointer.

    Failed decoding never replaces the previously usable database. Versions
    are kept separately rather than mixing records from different objects.
    """
    root = Path(resource_dir).resolve()
    configs = json.loads((root / "resource_configs.json").read_text(encoding="utf-8"))
    record, candidates = select_database(configs.get("configs", []), path_id)
    raw_path = (root / record["raw_file"]).resolve()
    if root not in raw_path.parents:
        raise ValueError("database raw_file is outside the extraction directory")
    raw = raw_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if record.get("raw_sha256") and digest != record["raw_sha256"]:
        raise ValueError("database raw SHA256 does not match the extraction manifest")
    if progress:
        progress(f"解码数据库: {record['asset']} / {record['path_id']}")
    tables, level = decode_database(raw)
    snapshots = root / "tables"
    snapshots.mkdir(exist_ok=True)
    destination = snapshots / ("v1-" + digest)
    metadata = {}
    with tempfile.TemporaryDirectory(prefix=".decode-", dir=root) as temp:
        staging = Path(temp) / "tables"
        staging.mkdir()
        for name, rows in tables.items():
            content = json.dumps(rows, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            (staging / f"{name}.json").write_bytes(content)
            metadata[name] = {"count": len(rows), "sha256": hashlib.sha256(content).hexdigest()}
        if destination.exists():
            for name, info in metadata.items():
                existing = destination / f"{name}.json"
                if not existing.is_file() or hashlib.sha256(existing.read_bytes()).hexdigest() != info["sha256"]:
                    raise ValueError(f"existing database snapshot is damaged: {existing}")
        else:
            staging.rename(destination)
        manifest = {
            "schema_version": 1,
            "format": "DataBaseCompiled/AES-256-CBC/PKCS7/JSON",
            "tables_directory": destination.relative_to(root).as_posix(),
            "source": {k: record.get(k) for k in
                       ("bundle", "asset", "path_id", "raw_file", "resource_paths")},
            "raw_sha256": digest, "level": level, "tables": metadata,
            "candidates": [{"path_id": r["path_id"], "bundle": r.get("bundle"),
                            "asset": r.get("asset"), "resource_paths": r.get("resource_paths", [])}
                           for r in candidates],
        }
        pending = Path(temp) / MANIFEST_NAME
        pending.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(pending, root / MANIFEST_NAME)
    if progress:
        progress("数据库解码完成: " + ", ".join(
            f"{name}: {len(tables[name])}" for name in ("Units", "Weapons", "Ammunitions")))
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource_dir", nargs="?", default="unity_resource_data")
    parser.add_argument("--path-id", type=int, help="Explicit database selection for an offline ambiguous cache")
    args = parser.parse_args()
    decode_resource_database(args.resource_dir, args.path_id, progress=print)
