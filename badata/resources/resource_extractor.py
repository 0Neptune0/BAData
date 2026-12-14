"""Extract Unity resources and decode the game's DataBaseCompiled tables.

The game bundle stores custom MonoBehaviours without an embedded TypeTree. If
the selected path is a complete game installation and its Managed DLLs are
available, UnityPy's TypeTreeGenerator is used to decode named fields. With a
bundle alone the extractor still preserves the raw object and a bounded,
offset-based scalar preview; those values are deliberately not given invented
field names. DataBaseCompiled is decoded separately using its verified binary
layout and AES format; no TypeTree generator is needed for gameplay tables.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from badata.core.storage_paths import write_json_atomic

from UnityPy.files import SerializedFile
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
from UnityPy.streams import EndianBinaryReader
from PySide6.QtCore import QThread, Signal

from badata.i18n.i18n import tr
from badata.resources.unity_bundle import Bundle, NodeStream


OUTPUT_NAME = "resource_configs.json"
MANIFEST_NAME = "resource_manifest.json"
TARGET_CLASSES = {
    "PlanesConfig", "InfantryConfig", "GameConfig", "SupplyConfig",
    "ParachuteConfig", "BaLodConfig", "UnitVFXConfig", "DataBaseCompiled",
    "UnitPropulsions", "Sensors", "TurretUnits", "TurretWeapons",
    "SquadMembers", "SquadWeapons", "PublicArmorData", "PublicCountryData",
    "ConfigProfileDefinition",
    "BattleSystemSettings",
}
TARGET_SUFFIXES = ("Config",)
MAX_PREVIEW_FIELDS = 512
MAX_TYPED_FIELD_BYTES = 4 * 1024 * 1024


def _jsonable(value, depth=0):
    """Convert UnityPy/attrs values to JSON without losing simple data."""
    if depth > 12:
        return "<max-depth>"
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bytes):
        return {"encoding": "hex", "size": len(value), "value": value[:256].hex()}
    if hasattr(value, "m_FileID") and hasattr(value, "m_PathID"):
        return {"file_id": value.m_FileID, "path_id": value.m_PathID}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item, depth + 1) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item, depth + 1) for key, item in value.items()}
    if hasattr(value, "__attrs_attrs__"):
        return {attr.name: _jsonable(getattr(value, attr.name), depth + 1)
                for attr in value.__attrs_attrs__}
    if hasattr(value, "__dict__"):
        return {str(key): _jsonable(item, depth + 1)
                for key, item in vars(value).items() if not key.startswith("_")}
    return str(value)


def _payload_offset(raw):
    """Find the bytes after MonoBehaviour's common Unity header."""
    if len(raw) < 32:
        return min(28, len(raw))
    name_size = struct.unpack_from("<I", raw, 28)[0]
    end = 32 + name_size
    if end > len(raw) or name_size > 1024 * 1024:
        return 28
    return (end + 3) & ~3


def _scalar_preview(payload):
    """Return bounded offset/value pairs for a no-TypeTree fallback."""
    fields = {}
    complete = len(payload) // 4
    for index in range(min(complete, MAX_PREVIEW_FIELDS)):
        offset = index * 4
        chunk = payload[offset:offset + 4]
        int_value = struct.unpack("<i", chunk)[0]
        uint_value = struct.unpack("<I", chunk)[0]
        float_value = struct.unpack("<f", chunk)[0]
        fields[f"offset_{offset:04d}"] = {
            "int32": int_value,
            "uint32": uint_value,
            "float32": round(float_value, 7) if math.isfinite(float_value) else None,
        }
    return fields, complete


def _is_target(class_name):
    return class_name in TARGET_CLASSES or class_name.endswith(TARGET_SUFFIXES)


def _candidate_bundles(resource_path):
    path = Path(resource_path).expanduser()
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise FileNotFoundError(tr("找不到资源路径。请检查路径后重试：{path}").format(path=path))
    candidates = []
    for pattern in ("*.unity3d", "*.bundle", "*.assetbundle"):
        candidates.extend(path.rglob(pattern))
    # A Unity player data directory may expose serialized files directly.
    for name in ("globalgamemanagers", "globalgamemanagers.assets"):
        candidate = path / name
        if candidate.is_file():
            candidates.append(candidate)
    unique = {item.resolve(): item for item in candidates}
    if not unique:
        raise FileNotFoundError(tr("所选目录中未找到支持的 Unity 资源。请改选游戏安装目录或资源包文件。"))
    return sorted(unique.values(), key=lambda item: item.stat().st_size, reverse=True)


def _managed_directory(resource_path):
    path = Path(resource_path).expanduser()
    roots = [path if path.is_dir() else path.parent]
    result = []
    for root in roots:
        result.extend(root.glob("*_Data/Managed"))
        if root.name.lower() == "managed":
            result.append(root)
        result.extend(root.glob("Managed"))
    return next((item for item in result if item.is_dir() and any(item.glob("*.dll"))), None)


def _make_generator(resource_path, unity_version):
    managed = _managed_directory(resource_path)
    if managed is None:
        return None, "未找到 Managed DLL；保留原始资源和偏移预览"
    try:
        generator = TypeTreeGenerator(unity_version)
        generator.load_local_dll_folder(str(managed))
        return generator, f"已加载 Managed DLL: {managed}"
    except Exception as error:
        return None, f"Managed DLL 加载失败: {error}"


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _safe_name(value):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)[:100]


def _read_asset(bundle, node, generator):
    """Create a SerializedFile with an optional TypeTree generator."""
    from UnityPy.environment import Environment

    environment = Environment()
    environment.typetree_generator = generator
    asset = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)),
                           parent=environment, name=node["name"])
    environment.files[node["name"]] = asset
    return asset


def _collect_resource_paths(asset, node_name):
    paths = {}
    for obj in asset.objects.values():
        if obj.type.name != "ResourceManager":
            continue
        for name, pointer in obj.read().m_Container:
            target = node_name
            if pointer.m_FileID:
                external = asset.externals[pointer.m_FileID - 1].path
                target = external.replace("\\", "/").rsplit("/", 1)[-1]
            paths.setdefault((target, pointer.m_PathID), []).append(name)
    return paths


def read_resource_paths(bundle_path):
    """Resolve Resources.Load names in an existing cache's source bundle."""
    bundle = Bundle(bundle_path)
    try:
        paths = {}
        for node in bundle.nodes:
            if node["name"] == "globalgamemanagers":
                paths.update(_collect_resource_paths(_read_asset(bundle, node, None), node["name"]))
        return paths
    finally:
        bundle.file.close()


def extract_resource_data(resource_path, output_dir, progress=None):
    """Extract unit/common config objects from a bundle or game directory.

    Returns the paths of the generated JSON and manifest files.
    """
    from badata.data.data_manager import FILE_NAMES
    from badata.data.data_snapshot import read_common_snapshot, read_database_snapshot

    root = Path(output_dir).expanduser().resolve()
    generations = root / 'generations'
    generations.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.extract-', dir=generations) as temp:
        stage = Path(temp) / 'snapshot'
        stage.mkdir()
        result = _extract_snapshot(resource_path, stage, progress)
        _, _, manifest = read_database_snapshot(stage, FILE_NAMES)
        read_common_snapshot(stage, manifest)
        generation = uuid4().hex
        destination = generations / generation
        stage.rename(destination)
        write_json_atomic(root / 'active_snapshot.json', {'generation': generation})
    result.update(data=str(destination / OUTPUT_NAME), manifest=str(destination / MANIFEST_NAME))
    return result


def _extract_snapshot(resource_path, output, progress):
    source = Path(resource_path).expanduser().resolve()
    raw_dir = output / "raw"
    raw_dir.mkdir(exist_ok=True)
    bundles = _candidate_bundles(source)
    configs = []
    bundle_manifest = []
    seen_objects = set()
    generator_status = ""
    script_registry = {}

    def report(text):
        if progress:
            progress(text)

    for bundle_path in bundles:
        report(tr("正在读取资源包：{name}").format(name=bundle_path.name))
        bundle = None
        try:
            bundle = Bundle(bundle_path)
            resource_paths = {}
            generator, generator_status = _make_generator(source, bundle.engine)
            bundle_record = {"file": str(bundle_path), "unity_version": bundle.engine,
                             "nodes": len(bundle.nodes), "objects": 0, "matched": 0}
            for node in bundle.nodes:
                if not node["flags"] & 4:
                    continue
                # Config objects live in serialized files; skip raw .resS data.
                if node["name"].lower().endswith((".ress", ".resource")):
                    continue
                try:
                    asset = _read_asset(bundle, node, generator)
                except Exception as error:
                    bundle_record.setdefault("errors", []).append({"node": node["name"], "error": str(error)})
                    continue
                bundle_record["objects"] += len(asset.objects)
                resource_paths.update(_collect_resource_paths(asset, node["name"]))
                scripts = {}
                for obj in asset.objects.values():
                    if obj.type.name != "MonoScript":
                        continue
                    try:
                        script = obj.read()
                        scripts[obj.path_id] = (script.m_ClassName or "",
                                                script.m_Namespace or "",
                                                script.m_AssemblyName or "")
                    except Exception:
                        continue
                script_registry[node["name"].replace("\\", "/").rsplit("/", 1)[-1].casefold()] = scripts
                for obj in asset.objects.values():
                    if obj.type.name != "MonoBehaviour" or obj.byte_size < 28:
                        continue
                    try:
                        raw = obj.get_raw_data()
                        endian = "<" if asset.reader.endian == "<" else ">"
                        script_file_id, script_id = struct.unpack_from(endian + "iq", raw, 16)
                    except Exception:
                        continue
                    script = scripts.get(script_id) if script_file_id == 0 else None
                    if script is None and script_file_id > 0:
                        external_index = script_file_id - 1
                        if external_index < len(asset.externals):
                            external_name = asset.externals[external_index].path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
                            script = script_registry.get(external_name, {}).get(script_id)
                    if not script or not _is_target(script[0]):
                        continue
                    identity = (str(bundle_path), node["name"], obj.path_id)
                    if identity in seen_objects:
                        continue
                    seen_objects.add(identity)
                    class_name, namespace, assembly = script
                    payload_offset = _payload_offset(raw)
                    payload = raw[payload_offset:]
                    raw_name = f"{_safe_name(bundle_path.stem)}_{_safe_name(node['name'])}_{obj.path_id}_{_sha256(raw)[:8]}.bin"
                    raw_path = raw_dir / raw_name
                    raw_path.write_bytes(raw)
                    record = {
                        "class": class_name, "namespace": namespace, "assembly": assembly,
                        "bundle": str(bundle_path), "asset": node["name"], "path_id": obj.path_id,
                        "size_bytes": len(raw), "payload_offset": payload_offset,
                        "payload_size": len(payload), "raw_file": str(raw_path.relative_to(output)),
                        "raw_sha256": _sha256(raw), "typed": False,
                        "externals": [external.path.replace("\\", "/").rsplit("/", 1)[-1]
                                      for external in asset.externals],
                    }
                    if generator is not None and len(raw) <= MAX_TYPED_FIELD_BYTES:
                        try:
                            fullname = f"{namespace}.{class_name}" if namespace else class_name
                            type_nodes = generator.get_nodes_up(assembly, fullname)
                            record["fields"] = _jsonable(obj.read_typetree(nodes=type_nodes))
                            record["typed"] = True
                        except Exception as error:
                            record["decode_error"] = str(error)
                    if not record.get("typed"):
                        fields, count = _scalar_preview(payload)
                        record["fields"] = fields
                        record["scalar_field_count"] = count
                        record["decode_note"] = "无内置 TypeTree；fields 使用偏移和多种基础类型解释"
                    configs.append(record)
                    bundle_record["matched"] += 1
            for record in configs:
                if record["bundle"] == str(bundle_path):
                    record["resource_paths"] = resource_paths.get((record["asset"], record["path_id"]), [])
            bundle_manifest.append(bundle_record)
        except Exception as error:
            bundle_manifest.append({"file": str(bundle_path), "error": str(error)})
        finally:
            if bundle is not None:
                bundle.file.close()

    configs.sort(key=lambda item: (item["class"], item["bundle"], item["asset"], item["path_id"]))
    classes = Counter(item["class"] for item in configs)
    result = {
        "schema_version": 1,
        "source": str(source),
        "configs": configs,
    }
    manifest = {
        "source": str(source),
        "config_count": len(configs),
        "classes": dict(classes),
        "bundles": bundle_manifest,
        "typed_tree": generator_status or "未尝试",
        "raw_access": True,
        "notes": [
            "原始 MonoBehaviour 数据已保存到 raw/，可通过 raw_file 访问。",
            "没有 Managed DLL 时，fields 只表示偏移基础类型，不推断字段名称。",
        ],
    }
    data_path = output / OUTPUT_NAME
    manifest_path = output / MANIFEST_NAME
    data_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    from badata.data.database_decoder import decode_resource_database

    database = decode_resource_database(output, progress=report)
    from badata.data.unit_common_configs import load_common_configs
    load_common_configs(output)
    return {"data": str(data_path), "manifest": str(manifest_path), "count": len(configs),
            "database": database}


class ExtractUnityResourcesWorker(QThread):
    """Qt worker to keep bundle scanning off the application's UI thread."""

    progress = Signal(str)
    succeeded = Signal(dict)
    failed = Signal(str)

    def __init__(self, resource_path, output_dir, parent=None):
        super().__init__(parent)
        self.resource_path = str(resource_path)
        self.output_dir = str(output_dir)

    def run(self):
        try:
            result = extract_resource_data(
                self.resource_path, self.output_dir, progress=self.progress.emit
            )
            self.succeeded.emit(result)
        except Exception as error:
            self.failed.emit(str(error))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource_path")
    parser.add_argument("--output", default="unity_resource_data")
    args = parser.parse_args()
    print(extract_resource_data(args.resource_path, args.output))
