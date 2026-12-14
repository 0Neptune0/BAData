from badata.core.app_settings import AppSettings
from badata.i18n.i18n import set_language
from badata_ui.app.main_window import MainWindow
from pathlib import Path


def _smoke_test(app, data_dir, report_path):
    """Check the packaged application and payload without reading or migrating user state."""
    from tempfile import TemporaryDirectory
    from badata_ui.replay_3d import Replay3DView
    from badata_ui.replay_geometry import terrain_mesh
    from badata.data.data_snapshot import active_resource_directory, read_common_snapshot, read_database_snapshot
    from badata.data.data_manager import FILE_NAMES
    from badata.replay.replay_scene import SceneUnit
    from badata.replay.replay_terrain import TerrainTile
    from badata.replay.replay_unit_mesh import UnitMesh
    from badata.core.storage_paths import write_json_atomic

    resource = active_resource_directory(Path(data_dir) / 'unity_resource_data')
    _, tables, manifest = read_database_snapshot(resource, FILE_NAMES)
    read_common_snapshot(resource, manifest)
    with TemporaryDirectory(prefix='badata-smoke-') as directory:
        settings = AppSettings(directory)
        settings.data.update(help_seen=True, tour_seen=True, motion='off')
        set_language(settings.get('language'))
        window = MainWindow(data_dir, settings, directory, state_dir=directory)
        window.show()
        app.processEvents()
        counts = {name: len(tables[name]) for name in ('Units', 'Weapons', 'Ammunitions')}
        if not window.isVisible() or not all(counts.values()) or window.dm.unit_common_config_error:
            raise ValueError('Application did not start with complete data')
        if any(len(window.dm.raw_data[name]) != count for name, count in counts.items()):
            raise ValueError('Window did not load the validated payload')
        try:
            view = Replay3DView(window)
            if view.rootObject().property('cameraReadout') != 'CAM  000°  /  ZOOM 1.00×':
                raise ValueError('Replay 3D viewport did not initialize')
            ground = terrain_mesh(TerrainTile((4500, 0, 4500), (10, 10), 2, (0, 0, 0, 0)),
                                  center_x=4500, center_z=4500)
            unit = SceneUnit(1, (4505, 1, 4505), (0, 0, 0, 1), b'\x08\x01')
            view.set_assets((ground,), {1: UnitMesh(*ground)})
            if (len(view.rootObject().property('terrain')) != 1
                    or view.set_units((unit,)) != 1 or view.units.rowCount() != 1):
                raise ValueError('Replay 3D geometry did not reach the viewport')
            mesh = UnitMesh(*ground)
            from PySide6.QtGui import QQuaternion, QVector3D

            rotation, scale = QQuaternion(), QVector3D(1, 1, 1)
            view.set_static_instances(((mesh, QVector3D(), rotation, scale),
                                       (mesh, QVector3D(10, 0, 0), rotation, scale)))
            static = view.static_models
            first, second = static.index(0, 0), static.index(1, 0)
            original = static.data(first, static.Mesh)
            if static.rowCount() != 2 or original is None or static.data(second, static.Mesh) is not original:
                raise ValueError('Replay 3D static instances did not share geometry')
            alternate = UnitMesh(*terrain_mesh(TerrainTile((4500, 0, 4500), (10, 10), 2, (1, 1, 1, 1)),
                                              center_x=4500, center_z=4500))
            view.set_static_variant(0, alternate, enabled=True)
            variant = static.data(first, static.Mesh)
            if variant is None or variant is original or static.data(second, static.Mesh) is not original:
                raise ValueError('Replay 3D static variant did not switch independently')
            view.set_static_variant(0, alternate, enabled=False)
            if static.data(first, static.Mesh) is not original:
                raise ValueError('Replay 3D static variant did not restore original geometry')
            from PySide6.QtCore import QCoreApplication, QEvent
            from shiboken6 import isValid

            ground_geometry, = view.rootObject().property('terrain')
            unit_geometry = view.units.data(view.units.index(0, 0), view.units.Mesh)
            geometry = (ground_geometry, unit_geometry, original, variant)
            if any(not isValid(item) or item.parentItem() is not view._static_owner for item in geometry):
                raise ValueError('Replay 3D geometry is not owned by the viewport scene')
            view.set_assets((), {})
            view.set_static_instances(())
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            if any(isValid(item) for item in geometry):
                raise ValueError('Replay 3D geometry was not released on scene replacement')
            view.close()
        finally:
            window.close()
            app.processEvents()
    write_json_atomic(report_path, {'database_sha256': manifest['raw_sha256'], 'counts': counts,
                                    'replay_3d_qml_loaded': True, 'replay_3d_geometry_loaded': True,
                                    'replay_3d_static_variants_verified': True, 'replay_3d_geometry_released': True})
    return 0
