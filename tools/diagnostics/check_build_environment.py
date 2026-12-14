"""Fail build preflight without installing or modifying dependencies."""
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import struct
import sys


def main():
    lock = Path(__file__).resolve().parents[2] / 'requirements-windows.txt'
    wrong = []
    if sys.version_info[:3] != (3, 14, 6) or sys.platform != 'win32' or struct.calcsize('P') != 8:
        wrong.append('Expected 64-bit Windows CPython 3.14.6')
    for line in lock.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name, expected = line.split('==')
        try:
            current = version(name)
        except PackageNotFoundError:
            current = 'missing'
        if current != expected:
            wrong.append(f'{name}: found {current}, expected {expected}')
    if not wrong:
        from PySide6.QtCore import QLibraryInfo

        qml_root = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.QmlImportsPath))
        for module in ('QtQuick', 'QtQuick3D'):
            if not (qml_root / module / 'qmldir').is_file():
                wrong.append(f'Missing Qt QML module: {module} ({qml_root})')
    if wrong:
        print('\n'.join(wrong), file=sys.stderr)
        print(f'Install the pinned packages from {lock.name} before building.', file=sys.stderr)
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())
