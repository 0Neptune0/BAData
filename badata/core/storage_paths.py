"""Runtime location policy: a bundled payload is never a user-state directory."""
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile, TemporaryDirectory


STATE_FILES = ('settings.json', 'saved_comparisons.json', 'ammo_blacklist.json')


def packaged_state_directory():
    local = os.environ.get('LOCALAPPDATA')
    return (Path(local) if local else Path.home() / 'AppData' / 'Local') / 'BADataUser'


def prepare_packaged_state(directory):
    """Copy existing state from the former cache once, without modifying it."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / '.state-initialized'
    if marker.exists():
        return
    legacy = directory.parent / 'BAData'
    for name in STATE_FILES:
        source = legacy / name
        destination = directory / name
        if source.is_file() and not destination.exists():
            with TemporaryDirectory(dir=directory) as stage:
                pending = Path(stage) / name
                shutil.copyfile(source, pending)
                try:
                    os.link(pending, destination)
                except FileExistsError:
                    pass
    source = legacy / 'unity_resource_data'
    destination = directory / source.name
    # A legacy cache also contains bundled tables. Only a raw extraction index
    # identifies an actual user extraction rather than the old bundled payload.
    if (source / 'resource_configs.json').is_file() and not destination.exists():
        with TemporaryDirectory(dir=directory) as stage:
            pending = Path(stage) / source.name
            shutil.copytree(source, pending)
            if not destination.exists():
                pending.rename(destination)
    marker.touch()


def write_json_atomic(path, value):
    """Replace a JSON file only after the new document has been fully written."""
    path = Path(path)
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=path.parent,
                                suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
