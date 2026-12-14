"""Read and verify a manifest-backed database before exposing any tables."""
import hashlib
import json
import re
from pathlib import Path


def active_resource_directory(resource_dir):
    root = Path(resource_dir).resolve()
    pointer = root / 'active_snapshot.json'
    if not pointer.exists():
        return root
    selected = json.loads(pointer.read_text(encoding='utf-8'))
    name = selected.get('generation') if isinstance(selected, dict) else None
    if not isinstance(name, str) or re.fullmatch(r'[0-9a-f]{32}', name) is None:
        raise ValueError('Invalid active resource snapshot')
    generation = (root / 'generations' / name).resolve()
    if generation.parent != root / 'generations' or not generation.is_dir():
        raise ValueError('Active resource snapshot is unavailable')
    return generation


def read_database_snapshot(resource_dir, filenames):
    root = Path(resource_dir).resolve()
    manifest = json.loads((root / 'database_manifest.json').read_text(encoding='utf-8'))
    if not isinstance(manifest, dict) or manifest.get('schema_version') != 1:
        raise ValueError('Unsupported database manifest')
    relative = manifest.get('tables_directory')
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise ValueError('Invalid database tables path')
    directory = (root / relative).resolve()
    if root not in directory.parents:
        raise ValueError('Database tables path is outside the snapshot')
    expected = {Path(filename).stem for filename in filenames}
    metadata = manifest.get('tables')
    if not isinstance(metadata, dict) or set(metadata) != expected:
        raise ValueError('Database manifest table set does not match the application')
    tables = {}
    for key, info in metadata.items():
        path = (directory / f'{key}.json').resolve()
        if path.parent != directory:
            raise ValueError(f'Database table path is outside the snapshot: {key}')
        data = path.read_bytes()
        if not isinstance(info, dict) or hashlib.sha256(data).hexdigest() != info.get('sha256'):
            raise ValueError(f'Database table checksum mismatch: {key}')
        rows = json.loads(data)
        if (not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
                or type(info.get('count')) is not int or len(rows) != info['count']):
            raise ValueError(f'Invalid database table rows: {key}')
        tables[key] = rows
    return directory, tables, manifest


def read_common_snapshot(resource_dir, database):
    path = Path(resource_dir) / 'unit_common_configs.json'
    cache = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(cache, dict) or cache.get('schema_version') != 1
            or not isinstance(database.get('raw_sha256'), str)
            or re.fullmatch(r'[0-9a-f]{64}', database['raw_sha256']) is None
            or cache.get('database_sha256') != database['raw_sha256']
            or not isinstance(cache.get('configs'), dict)
            or not {'GameConfig', 'PlanesConfig', 'InfantryConfig', 'SupplyConfig', 'BattleSystemSettings'}
                   <= cache['configs'].keys()):
        raise ValueError('Common configuration is missing or does not match the database snapshot')
    return cache['configs']


def main():
    import sys
    from badata.data.data_manager import FILE_NAMES

    try:
        root = active_resource_directory(sys.argv[1])
        _, _, manifest = read_database_snapshot(root, FILE_NAMES)
        read_common_snapshot(root, manifest)
        print(root.as_posix())
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
