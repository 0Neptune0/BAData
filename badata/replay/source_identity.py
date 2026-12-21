"""Shared file identity checks, independent of both UI hosts."""
from pathlib import Path

# User confirmation applies only to these exact archive and stock table bytes.
CONFIRMED_AMMO_REPLAY = (10_490_667, '7bee189cd9b3bab41916faf646ab8e7d50858828d6ca78f361c6dd1f2fc4c14c')
CONFIRMED_AMMO_DATABASE = '455386b91465960857adb3cf9529b62239fb7103091288b76eb084e4bead207f'
CONFIRMED_AMMO_TABLES = {
    'Units': '78871283cffdce804558ec1d164931a26966dcd1f3c5b450a5b7e89a64ac4215',
    'Ammunitions': '9b2882e0f46c5d1e1a2bbd01c24fc6b36baf9483f82c3670dd3192177658cdbe',
    'Turrets': '7cc4a73203676a0f7d2df91c7eb46da674bb918846ba176a3ead5efa2e4822f7',
    'TurretUnits': 'b0bae1ad32ba40896c37453ac57ad55400543cbd71bb2c961ed7d85f14ddf0ed',
    'Weapons': 'fccb9bb40bb01978731e46a23f2d777f2ddd383f1ea7948272b824d09bd56384',
    'TurretWeapons': '6c5d7901a74795b906ed940ab278d3ec1d871b5cadad7f4e7cb44bd5d2f46121',
    'WeaponAmmunitions': 'fbdd8652de29ed9068e18ef466193d55456a72acb95de1eafb2d147bb22a7a2d',
    'SquadMembers': '1c5fe8137953edbc29a54372dc59e55b704757024f375c038ead83e78a7c929a',
    'SquadWeapons': 'd97a76315726f402dc8d09a9f430154835f6db9141cf1af579abbd8e00b4dafc',
    'Modifications': '7e34c41c2add59e97df8f9286834ce05393dd9e3fc8ce60dde0d196951c4ce37',
    'Options': 'c46377e9ee56173fe39bc0c18a8db196507e9d00404c499def0638556f19ef4a',
}


def confirmed_stock_resource_dir(resource_dir):
    """Locate the retained root snapshot for the pinned archive. Callers still verify all required hashes."""
    import json
    import re
    from badata.core.freedom_arrow import FA_0914_DATABASE_SHA256

    path = Path(resource_dir)
    if path.parent.name == 'generations' and re.fullmatch('[0-9a-f]{32}', path.name):
        try:
            manifest = json.loads((path / 'database_manifest.json').read_bytes())
            if isinstance(manifest, dict) and manifest.get('raw_sha256') == FA_0914_DATABASE_SHA256:
                return path.parent.parent
        except (OSError, ValueError):
            pass
    return path


def stamp(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
