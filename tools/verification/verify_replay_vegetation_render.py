"""Verify Suwalki authored vegetation in the desktop viewport or offline.

The desktop check uses diagnostic material, not an original-game frame.
The offline check counts geometry before clipping/culling, not runtime performance.
"""
import argparse
from collections import Counter
from math import atan2, degrees, hypot
from pathlib import Path

from badata.replay.replay_terrain import read_stock_terrain
from badata.replay.replay_vegetation import PREVIEW_ROWS as EXPECTED_ROWS, PREVIEW_X as X_RANGE, PREVIEW_Z as Z_RANGE
from badata.replay.replay_vegetation import read_stock_tree_terrain
from tools.verification.verify_replay_building_inventory import ground_elevations


CENTER = 4500
EXPECTED_COUNTS = (1, 1, 4, 2, 1, 4, 1, 2)
EXPECTED_COVERAGE_COUNTS = (316_515, 118_336)
EXPECTED_COVERED_TRIANGLES = (3_908_369_110, 1_029_482_706)
EXPECTED_SAMPLE_TRIANGLES = (199_028, 62_826)


def selected_rows(terrain):
    """Select every authored root in the half-open Unity world X/Z rectangle."""
    return terrain.rows_in_region(X_RANGE, Z_RANGE)


def covered_rows(terrain, tiles):
    """Yield roots with a ground triangle at their authored Unity X/Z."""
    for index in range(len(terrain)):
        (x, _, z), _ = terrain.authored_pose(index)
        if next(ground_elevations(tiles, x, z), None) is not None:
            yield index


def check_coverage():
    """Check identical root sets against the stock LOD0 and LOD1 meshes."""
    scene = 'Suwalki'
    lod0 = read_stock_tree_terrain(scene, lod_index=0)
    lod1 = read_stock_tree_terrain(scene, lod_index=1)
    if lod0 is None or lod1 is None:
        raise RuntimeError('The stock Suwalki scene bundle is required')
    tiles = read_stock_terrain(scene)
    if len(tiles) != 9:
        raise RuntimeError(f'Expected nine stock ground heightfields, found {len(tiles)}')

    # The stock reader verifies the same authored terrain bytes and transform
    # for both LODs. Only the prototype meshes change; feed each the same row IDs.
    covered = tuple(covered_rows(lod0, tiles))
    sample = tuple(selected_rows(lod0))
    counts = len(covered), len(lod0) - len(covered)
    if counts != EXPECTED_COVERAGE_COUNTS:
        raise RuntimeError(f'Expected covered/outside root counts {EXPECTED_COVERAGE_COUNTS}, found {counts}')
    if sample != EXPECTED_ROWS:
        raise RuntimeError(f'Unexpected authored sample rows: {sample}')
    covered_triangles = tuple(lod.instance_triangle_count(covered) for lod in (lod0, lod1))
    sample_triangles = tuple(lod.instance_triangle_count(sample) for lod in (lod0, lod1))
    if covered_triangles != EXPECTED_COVERED_TRIANGLES:
        raise RuntimeError(f'Expected covered LOD0/LOD1 triangles {EXPECTED_COVERED_TRIANGLES}, found {covered_triangles}')
    if sample_triangles != EXPECTED_SAMPLE_TRIANGLES:
        raise RuntimeError(f'Expected sample LOD0/LOD1 triangles {EXPECTED_SAMPLE_TRIANGLES}, found {sample_triangles}')

    print(f'{scene}: {counts[0]:,} authored roots covered by nine default ground heightfields; '
          f'{counts[1]:,} outside ({len(lod0):,} total)')
    print(f'Covered roots: LOD0 {covered_triangles[0]:,} / LOD1 {covered_triangles[1]:,} instance triangles')
    print(f'{len(sample)}-root sample (Unity X [{X_RANGE[0]}, {X_RANGE[1]}), Z [{Z_RANGE[0]}, {Z_RANGE[1]})): '
          f'LOD0 {sample_triangles[0]:,} / LOD1 {sample_triangles[1]:,} instance triangles')
    print('LOD0 and LOD1 use identical authored roots. Counts are before clipping/culling; '
          'not FPS, runtime visibility, or original-game workload.')


def viewport_instance(terrain, index):
    from PySide6.QtGui import QQuaternion, QVector3D

    slot = terrain.placement(index).prototype_index
    (x, y, z), (right, up, forward) = terrain.authored_pose(index)
    # The mesh already has local Z reflected. Conjugating the Unity pose by
    # the same reflection negates yaw; translation is reflected and recentered.
    yaw = degrees(atan2(-forward[0], right[0]))
    return (terrain.prototypes[slot].mesh, QVector3D(x - CENTER, y, CENTER - z),
            QQuaternion.fromAxisAndAngle(0, 1, 0, yaw),
            QVector3D(hypot(*right), up[1], hypot(*forward)))


def changed_pixels(before, after):
    from PIL import ImageChops

    return sum(pixel != (0, 0, 0) for pixel in ImageChops.difference(before, after).get_flattened_data())


def check_render(app, output, *, compare_lod=False):
    from PIL import Image
    from PySide6.QtGui import QImage, QVector3D
    from badata_ui.replay_3d import Replay3DView
    from badata_ui.replay_geometry import terrain_mesh

    trees = read_stock_tree_terrain('Suwalki')
    if trees is None:
        raise RuntimeError('The stock Suwalki scene bundle is required')
    rows = tuple(selected_rows(trees))
    slots = tuple(trees.placement(i).prototype_index for i in rows)
    counts = Counter(slots)
    if rows != EXPECTED_ROWS or tuple(counts[i] for i in range(8)) != EXPECTED_COUNTS:
        raise RuntimeError(f'Unexpected authored sample: rows={rows}, slot counts={dict(counts)}')
    instances = tuple(viewport_instance(trees, i) for i in rows)
    ground = tuple(terrain_mesh(tile, center_x=CENTER, center_z=CENTER)
                   for tile in read_stock_terrain('Suwalki'))
    if len(ground) != 9:
        raise RuntimeError(f'Expected nine stock ground heightfields, found {len(ground)}')

    view = Replay3DView()
    try:
        view.resize(960, 540)
        view.set_assets(ground, {})
        root = view.rootObject()
        root.setProperty('showCameraOverlay', False)
        view.show()
        # Apply the close framing after QQuickWidget initializes its scene.
        app.processEvents()
        root.setProperty('target', QVector3D(sum(X_RANGE) / 2 - CENTER, 118, CENTER - sum(Z_RANGE) / 2))
        root.setProperty('distance', 158.0)
        root.setProperty('pitch', -63.0)
        root.setProperty('bearing', 0.0)

        def capture(active):
            view.set_static_instances(active)
            app.processEvents()
            frame = view.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
            if frame.isNull():
                raise RuntimeError('No Suwalki desktop framebuffer')
            return Image.frombytes('RGBA', (frame.width(), frame.height()), bytes(frame.constBits())).convert('RGB')

        ground_only = capture(())
        full = capture(instances)
        changed = changed_pixels(ground_only, full)
        if not changed or changed_pixels(ground_only, capture(())):
            raise RuntimeError('Removing the authored layer did not change the frame and restore the ground-only image')
        if compare_lod:
            lod1 = read_stock_tree_terrain('Suwalki', lod_index=1)
            if (tuple(selected_rows(lod1)) != rows or
                    any(lod1.authored_pose(i) != trees.authored_pose(i) for i in rows)):
                raise RuntimeError('LOD comparison changed the authored roots')
            alternate = capture(tuple(viewport_instance(lod1, i) for i in rows))
            delta = changed_pixels(full, alternate)
            if not delta or not changed_pixels(ground_only, alternate) or changed_pixels(full, capture(instances)):
                raise RuntimeError('LOD1 must render differently and restore LOD0 exactly')
            output.mkdir(parents=True, exist_ok=True)
            path = output / 'replay_3d_suwalki_vegetation_lod_compare.png'
            sheet = Image.new('RGB', (full.width * 2, full.height))
            sheet.paste(full, (0, 0))
            sheet.paste(alternate, (full.width, 0))
            sheet.save(path)
            print(f'{delta:,} changed pixels; exact LOD0 restoration; '
                  f'{trees.instance_triangle_count(rows):,} / {lod1.instance_triangle_count(rows):,} triangles')
            print(f'{path} (left: LOD0; right: LOD1)')
            return
        slot_changes = []
        for slot, prototype in enumerate(trees.prototypes):
            others = tuple(instance for instance, index in zip(instances, slots, strict=True) if index != slot)
            pixels = changed_pixels(full, capture(others))
            if not pixels:
                raise RuntimeError(f'{prototype.name}: removing this slot did not change the desktop frame')
            slot_changes.append(pixels)
        if changed_pixels(full, capture(instances)):
            raise RuntimeError('Restoring all authored instances did not reproduce the full frame')

        output.mkdir(parents=True, exist_ok=True)
        path = output / 'replay_3d_suwalki_authored_vegetation_diff.png'
        sheet = Image.new('RGB', (full.width * 2, full.height))
        sheet.paste(full, (0, 0))
        sheet.paste(ground_only, (full.width, 0))
        sheet.save(path)
        print(f'Suwalki authored roots: Unity X [{X_RANGE[0]}, {X_RANGE[1]}) m, '
              f'Z [{Z_RANGE[0]}, {Z_RANGE[1]}) m; all {len(rows)} of {len(trees):,} source rows in region')
        print('Source row IDs: ' + ', '.join(map(str, rows)))
        print('Authored root Y/yaw/scale preserved; no snapping or runtime visibility filter; '
              'serialized LOD0, BAData diagnostic material')
        print(f'{full.width}x{full.height} desktop framebuffer: {changed} changed pixels; '
              'ground-only and full restoration pixel-exact')
        for slot, prototype in enumerate(trees.prototypes):
            print(f'  {slot} {prototype.name}: {counts[slot]} rows; removal changes {slot_changes[slot]} pixels')
        print(f'{path} (left: ground + authored sample; right: ground only)')
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


def check_replay(app, replay, output):
    """Compare the real dialog toggle without replacing any production geometry."""
    from PIL import Image
    from PySide6.QtCore import QThreadPool
    from PySide6.QtGui import QVector3D
    from badata_ui.replay_dialog import ReplayDialog

    dialog = ReplayDialog()
    try:
        dialog.resize(1280, 800)
        dialog.show()
        dialog.open_replay(replay)
        if not QThreadPool.globalInstance().waitForDone(180000):
            raise RuntimeError('Replay loader timed out')
        app.processEvents()
        dialog.seek(119998)
        dialog.view3d_button.click()
        app.processEvents()
        view = dialog._view3d
        button = dialog.vegetation_preview_button
        if view is None or button.isHidden() or button.isChecked():
            raise RuntimeError('Expected Suwalki 3D replay with the vegetation control off')
        if sum(g.objectName() == 'vegetationPreview' for g in view._terrain) != 1:
            raise RuntimeError('Expected one bounded vegetation layer')
        root = view.rootObject()
        root.setProperty('target', QVector3D(sum(X_RANGE) / 2 - CENTER, 118, CENTER - sum(Z_RANGE) / 2))
        root.setProperty('distance', 158.0)
        root.setProperty('pitch', -63.0)
        root.setProperty('bearing', 0.0)

        def grab():
            app.processEvents()
            if (dialog._position, view.units.rowCount(), view.static_models.rowCount()) != (119998, 46, 1878):
                raise RuntimeError('Expected the same checkpoint, unit and building counts')
            frame = view.grabFramebuffer()
            if frame.isNull():
                raise RuntimeError('No replay desktop framebuffer')
            return Image.fromqimage(frame).convert('RGB')

        off = grab()
        button.click()
        on = grab()
        button.click()
        restored = grab()
        changed = changed_pixels(off, on)
        if not changed or changed_pixels(off, restored):
            raise RuntimeError('Vegetation did not change and restore the paused replay frame')
    finally:
        dialog.close()
        app.processEvents()

    output.mkdir(parents=True, exist_ok=True)
    path = output / 'replay_3d_suwalki_vegetation_toggle.png'
    sheet = Image.new('RGB', (off.width * 2, off.height))
    sheet.paste(off)
    sheet.paste(on, (off.width, 0))
    sheet.save(path)
    print(f'{off.width}x{off.height}: {changed} changed pixels; exact restoration; '
          f'119998 ms, 46 units, 1878 building instances\n{path} (left: off; right: on)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('artifacts/screenshots/generated'))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--replay', type=Path, help='Use the known Suwalki recording and the real dialog toggle')
    modes.add_argument('--compare-lod', action='store_true', help='Compare stock LOD0 and LOD1 at identical authored roots')
    modes.add_argument('--check-coverage', action='store_true',
                       help='Verify ground coverage and LOD0/LOD1 triangle counts without opening a window')
    args = parser.parse_args()
    if args.check_coverage:
        check_coverage()
        return

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    if args.replay is None:
        check_render(app, args.output, compare_lod=args.compare_lod)
    else:
        check_replay(app, args.replay, args.output)


if __name__ == '__main__':
    main()
