"""Read installed Freedom Arrow-style constants as a read-only database overlay."""
import json
import os
import re
import sys
from pathlib import Path

from badata.i18n.i18n import get_language, tr


_STEAM_APP_ID = "1604270"


def _steam_roots():
    home = Path.home()
    if sys.platform == "win32":
        import winreg

        for hive, key, name in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        ):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    value, _ = winreg.QueryValueEx(handle, name)
                if value:
                    yield Path(value)
            except OSError:
                pass
        for name in ("ProgramFiles(x86)", "ProgramFiles"):
            if os.environ.get(name):
                yield Path(os.environ[name]) / "Steam"
    elif sys.platform == "darwin":
        yield home / "Library" / "Application Support" / "Steam"
    else:
        yield home / ".steam" / "steam"
        yield Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "Steam"
        yield home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"


def _vdf_values(path, field):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return []
    pattern = r'^\s*"' + re.escape(field) + r'"[ \t]+"((?:\\.|[^"\\\r\n])*)"'
    return [re.sub(r'\\([\\"])', r'\1', value)
            for value in re.findall(pattern, text, re.MULTILINE | re.IGNORECASE)]


def steam_user_data_dirs():
    """Find Broken Arrow in Steam's default and secondary libraries."""
    libraries = {}
    for steam in _steam_roots():
        libraries[steam] = None
        for library in _vdf_values(steam / "steamapps" / "libraryfolders.vdf", "path"):
            if Path(library).is_absolute():
                libraries[Path(library)] = None
    for library in libraries:
        steamapps = library / "steamapps"
        names = _vdf_values(steamapps / f"appmanifest_{_STEAM_APP_ID}.acf", "installdir")
        # The default folder also works for a copied library without the manifest.
        for name in dict.fromkeys([*names, "broken_arrow"]):
            if not name or name in (".", "..") or any(c in name for c in "/\\:"):
                continue
            path = steamapps / "common" / name / "UserData"
            try:
                if path.is_dir():
                    yield path
            except OSError:
                continue

# Keys used by the relationship and loadout indexes.
_INDEX_FIELDS = {
    "WeaponAmmunitions": ("WeaponId", "AmmunitionId"),
    "TurretWeapons": ("TurretId", "WeaponId"),
    "TurretUnits": ("TurretId", "UnitId"),
    "SquadWeapons": ("UnitId", "WeaponId"),
    "SquadMembers": ("UnitId", "PrimaryWeaponId", "SpecialWeaponId"),
    "Options": ("ModificationId",),
    "Modifications": ("UnitId",),
}


def discover_mods(user_data):
    """Read a single mod directory or scan the immediate children of a collection."""
    root = Path(user_data)
    if (root / "constants" / "units.json").is_file():
        return [root]
    try:
        return sorted((path for path in root.iterdir()
                       if (path / "constants" / "units.json").is_file()),
                      key=lambda path: path.name.casefold())
    except FileNotFoundError:
        return []


def apply_mod_tables(base_tables, mod_dir):
    """Patch rows by table-local Id. A null row removes it; null fields are values."""
    if not all(base_tables.get(table) for table in ("Units", "Weapons", "Ammunitions")):
        raise ValueError(tr("原版单位、武器或弹药表未加载，无法应用模组。"))
    result = base_tables.copy()
    constants = mod_dir / "constants"
    for table, base_rows in base_tables.items():
        filename = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", table).lower() + ".json"
        path = constants / filename
        try:
            with path.open(encoding="utf-8-sig") as stream:
                changes = json.load(stream)
        except FileNotFoundError:
            if table == "Units":
                raise
            continue
        except ValueError as error:
            raise ValueError(f"{path}: {error}") from error
        if not isinstance(changes, dict):
            raise ValueError(f"{path}: expected an object keyed by row ID")
        rows = {row["Id"]: row for row in base_rows}
        if not rows:
            if changes:
                raise ValueError(f"{path}: missing base table {table}")
            continue
        required = set.intersection(*(set(row) for row in base_rows)) - {"Id"}
        for key, patch in changes.items():
            if not re.fullmatch(r"[1-9][0-9]*", key):
                raise ValueError(f"{path}: invalid row ID {key!r}")
            row_id = int(key)
            if patch is None:
                rows.pop(row_id, None)
            elif not isinstance(patch, dict) or "Id" in patch:
                raise ValueError(f"{path}: invalid patch for ID {row_id}")
            elif row_id not in rows and not required <= patch.keys():
                hint = ("Re-extract the base game data in Settings and check that the mod matches the game version."
                        if get_language() == "en" else "请在设置中重新提取原版数据，并确认模组与游戏版本匹配。")
                raise ValueError(f"{path}: partial patch for missing base ID {row_id}. {hint}")
            else:
                for field in _INDEX_FIELDS.get(table, ()):
                    value = patch.get(field)
                    if value is not None and type(value) is not int:
                        raise ValueError(f"{path}: row {row_id} field {field} must be an integer or null")
                rows[row_id] = {**rows.get(row_id, {}), **patch, "Id": row_id}
        result[table] = list(rows.values())
    return result
