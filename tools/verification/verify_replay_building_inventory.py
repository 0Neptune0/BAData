"""Read raw authored building banks without deriving runtime IDs or placement visibility."""
from collections import Counter
from math import isfinite
from pathlib import PurePosixPath

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_building_map import _bank_transforms
from badata.resources.unity_bundle import Bundle, NodeStream


def inventory(scenes, *, placements=None):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader

    root = _addressables(None)
    if root is None:
        raise RuntimeError('Stock installation unavailable')
    bundle = Bundle(root.parents[1] / 'data.unity3d')
    with bundle.file:
        env = Environment()
        files = {n['name']: SerializedFile(EndianBinaryReader(NodeStream(bundle, n)), env, n['name'])
                 for n in bundle.nodes if n['name'] in ('globalgamemanagers', 'resources.assets')}
        manager, assets = files['globalgamemanagers'], files['resources.assets']
        counts = {scene: Counter() for scene in scenes}
        for name, ptr in manager.objects[13].parse_as_dict()['m_Container']:
            pieces = name.split('/')
            if len(pieces) != 4 or pieces[0] != 'scenecompressor' or pieces[2] != 'buildings' or pieces[1] not in counts:
                continue
            external = ptr['m_FileID']
            if not 0 < external <= len(manager.externals) or manager.externals[external - 1].path != 'resources.assets':
                raise ValueError(f'Unexpected scene bank reference: {name}')
            c = counts[pieces[1]]
            c['banks'] += 1
            rows = None
            if placements is not None:
                key = pieces[3].removeprefix('building_')
                banks = placements.setdefault(pieces[1], {})
                if key in banks:
                    raise ValueError(f'Ambiguous building bank: {name}')
                rows = banks[key] = []
            for values in _bank_transforms(assets.objects[ptr['m_PathID']].get_raw_data()):
                if not all(map(isfinite, values)):
                    raise ValueError(f'Nonfinite transform: {name}')
                if rows is not None:
                    rows.append(values)
                c['placements'] += 1
                c['non_yaw'] += bool(values[3] or values[5])
                c['non_unit_scale'] += values[7:] != (1.0, 1.0, 1.0)
        if any(not c['placements'] for c in counts.values()):
            raise ValueError('Expected nonempty scene banks')
        return counts


def check_prefabs(names, *, missing=None, root_lod=1, source_triangles=None):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.replay.replay_building_mesh import _component, _decode_mesh, _lod0_refs, _placed_mesh, _relative_transforms
    from badata.replay.replay_unit_mesh import merge_unit_meshes

    meshes = {}
    renderer_signatures = Counter()

    root = _addressables(None)
    paths = list((root / 'PC').glob('mapresources_assets_all_*.bundle')) if root else []
    if len(paths) != 1:
        raise RuntimeError('Expected one map resources bundle')
    bundle = Bundle(paths[0])
    with bundle.file:
        nodes = {node['name']: node for node in bundle.nodes}
        node = bundle.nodes[0]
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        candidates = {name: [] for name in names}
        for path in assets.container:
            key = PurePosixPath(path).stem.casefold()
            if key in candidates and path.endswith('.prefab'):
                candidates[key].append(assets.container[path])
        # These two prefabs already have verified Suwalki bindings; their bank
        # prefix is Cyrillic and their asset filenames differ from the bank key.
        known = {'\u0421cityb_panel_1': (-3731783368955502925, '\u0421CityB_Panel_1',
                                         (8248954245949447859, -6045541080886059341)),
                 '\u0421cityb_panel_2': (2711783519647713375, '\u0421CityB_Panel_2',
                                        (4211991273109080159, 35033358600915039))}
        # StadiumOil has no LODGroup: each prefab has one authored child renderer.
        ungrouped = {
            'stadiumoil_0': ('StadiumOil_0', 6931428180413234731, 'part0', -2276427542989783509),
            'stadiumoil_1': ('StadiumOil_1', 1204269999487007785, 'part1', -2963439157881848791),
            'stadiumoil_2': ('StadiumOil_2', 1145207819261246552, 'part2', 6631811397147425880),
        }
        if root_lod == 0:
            known['\u0421astle_narva'] = (-166351506626345994, '\u0421astle_Narva', (-8052324731198405642,))
        for name, pointers in sorted(candidates.items()):
            spec = known.get(name)
            if spec and not pointers:
                prefab_id, expected_name, expected_refs = spec
                obj = assets.objects[prefab_id]
                if obj.type.name != 'GameObject':
                    raise ValueError(f'Unexpected explicit prefab type: {name}')
                prefab = obj.parse_as_object()
                refs = _lod0_refs(prefab, root_lod=root_lod)
                if prefab.m_Name != expected_name or ((root_lod == 1 or name == '\u0421astle_narva')
                                                      and sorted(refs) != sorted(expected_refs)):
                    raise ValueError(f'Explicit prefab binding changed: {name}')
            elif len(pointers) != 1 or pointers[0].file_id or pointers[0].type.name != 'GameObject':
                if missing is None:
                    raise ValueError(f'No unique local prefab: {name}')
                missing[name] = f'{len(pointers)} filename matches; no verified unique local prefab'
                continue
            else:
                ptr = pointers[0]
                prefab_id = ptr.path_id
                prefab = ptr.read()
                refs = _lod0_refs(prefab, root_lod=root_lod)
            if root_lod == 0 and name in ungrouped:
                expected_name, expected_id, child_name, renderer_id = ungrouped[name]
                root_transform = _component(prefab, 'Transform')
                children = [ptr.read().m_GameObject.read() for ptr in root_transform.read().m_Children
                            if not ptr.file_id and ptr.path_id]
                renderers = [(go, item.component) for go in children for item in go.m_Component
                             if not item.component.file_id and item.component.type.name == 'MeshRenderer']
                if (prefab_id != expected_id or prefab.m_Name != expected_name or not prefab.m_IsActive
                        or refs or len(renderers) != 1):
                    raise ValueError(f'Unverified ungrouped stadium prefab: {name}')
                go, ptr = renderers[0]
                renderer = ptr.read()
                if (go.m_Name != child_name or not go.m_IsActive or ptr.path_id != renderer_id
                        or not renderer.m_Enabled or renderer.m_GameObject.path_id != go.object_reader.path_id):
                    raise ValueError(f'Unverified ungrouped stadium renderer: {name}')
                refs = (renderer_id,)
            if not refs or len(set(refs)) != len(refs):
                issue = f'LOD{root_lod} renderer list is empty or contains duplicates: {refs}'
                if missing is None:
                    raise ValueError(f'{name}: {issue}')
                missing[name] = issue
                continue
            root_id = _component(prefab, 'Transform').path_id
            parts = []
            missing_normals = []
            for renderer_id in refs:
                renderer = assets.objects[renderer_id].parse_as_object()
                go = renderer.m_GameObject.read()
                if root_lod == 2:
                    materials = tuple(p.read().m_Name if p.path_id else '<null>' for p in renderer.m_Materials)
                    renderer_signatures[(renderer.m_CastShadows, materials)] += 1
                mesh_ptr = _component(go, 'MeshFilter').read().m_Mesh
                if mesh_ptr.file_id:
                    raise ValueError(f'Unexpected external mesh: {name}')
                decoded = _decode_mesh(bundle, nodes, assets.objects[mesh_ptr.path_id])
                if source_triangles is not None:
                    source_triangles[name] = source_triangles.get(name, 0) + sum(
                        len(tris) for tris in decoded.get_triangles())
                if not decoded.m_Normals:
                    missing_normals.append(mesh_ptr.path_id)
                    continue
                local = _placed_mesh(decoded, _relative_transforms(go, root_id), center=0)
                if not local.indices:
                    raise ValueError(f'Empty local mesh: {name}')
                parts.append(local)
            if missing_normals:
                issue = f'LOD{root_lod} meshes lack decoded normals: {missing_normals}'
                if missing is None:
                    raise ValueError(f'{name}: {issue}')
                missing[name] = issue
                continue
            mesh = meshes[name] = merge_unit_meshes(parts)
            print(f'{ascii(name)}: prefab {prefab_id}, renderers {refs}, {len(mesh.indices) // 12} triangles')
    for (cast_shadows, materials), count in sorted(renderer_signatures.items()):
        print(f'LOD{root_lod}: CastShadows={cast_shadows}, materials={materials!r}: {count} renderers')
    return meshes


def ground_elevations(tiles, x, z):
    """Yield heights on every covering tile, using the viewport's triangle split."""
    for tile in tiles:
        x0, _, z0 = tile.origin
        dx, dz = tile.spacing
        n = tile.side
        u, v = (x - x0) / dx, (z - z0) / dz
        if not (0 <= u <= n - 1 and 0 <= v <= n - 1):
            continue
        col, row = min(int(u), n - 2), min(int(v), n - 2)
        a, b = u - col, v - row
        i = row * n + col
        h = tile.elevations
        if a + b <= 1:
            yield (1 - a - b) * h[i] + a * h[i + 1] + b * h[i + n]
        else:
            yield (1 - b) * h[i + 1] + (1 - a) * h[i + n] + (a + b - 1) * h[i + n + 1]


def audit_anchors(rows, tiles, *, scene='Frontiers'):
    samples = [(name, (x, y, z), tuple(ground_elevations(tiles, x, z)))
               for name, poses in rows.items() for x, y, z, *_ in poses]
    covered = [(name, xyz, xyz[1] - max(heights)) for name, xyz, heights in samples if heights]
    outside = len(samples) - len(covered)
    overlaps = sum(len(heights) > 1 for _, _, heights in samples)
    print(f'{scene} anchors: {len(covered)} covered, {outside} outside, {overlaps} over multiple tiles')
    for threshold in (0.25, 1, 2, 5):
        above = sum(delta > threshold for _, _, delta in covered)
        below = sum(delta < -threshold for _, _, delta in covered)
        print(f'  More than {threshold:g} m from upper ground surface: {above} above, {below} below')
    for label, fn in (('lowest', min), ('highest', max)):
        name, xyz, delta = fn(covered, key=lambda item: item[-1])
        print(f'  {label}: {delta:+.3f} m at {xyz}, {name}')
    return len(covered)


# Independently measured authored placements and anchors over the default heightfields.
_CAPTURE_PLACEMENTS = {
    'Airbase': (3253, 2516), 'Airport': (3976, 2600), 'Baltiisk': (1122, 1073),
    'Chernyakhovsk': (1598, 1410), 'Coast': (1970, 1410), 'Dam': (4213, 2920),
    'Frontiers': (721, 644), 'Ignalina Powerplant': (919, 906), 'Jelgava': (2612, 2517),
    'Kaliningrad': (4668, 3375), 'Klaipeda': (4078, 3782), 'Narva': (2147, 1992),
    'Oil refinery': (2669, 2486), 'Parnu': (2431, 2323), 'River': (1691, 1582),
    'Ruda': (861, 861), 'Tallinn Harbour': (2742, 2436), 'Kadaga Military Base': (1712, 1466),
    'Coal Mountain': (1775, 1479), 'Daugavpils': (3500, 3208),
}


def capture_buildings(rows, meshes, output, *, scene, timed_samples=0, tilted_hangar=False, alternate_keys=()):
    from PIL import Image, ImageChops
    from PySide6.QtGui import QImage, QQuaternion, QVector3D
    from PySide6.QtWidgets import QApplication
    from badata_ui.replay_3d import Replay3DView
    from badata_ui.replay_geometry import terrain_mesh
    from badata.replay.replay_building_manifests import ADDITIONAL_BUILDING_MAPS
    from badata.replay.replay_building_mesh import (_instance_pose, read_additional_building_instances,
                                      read_airbase_building_instances, read_dam_building_instances,
                                      read_frontiers_building_instances, read_ignalina_powerplant_building_instances,
                                      read_kaliningrad_building_instances, read_narva_building_instances,
                                      read_oil_refinery_building_instances, read_ruda_building_instances)
    from badata.replay.replay_terrain import read_stock_terrain
    from badata.replay.replay_scenery import read_stock_scenery

    tiles = read_stock_terrain(scene)
    ground = [terrain_mesh(t, center_x=4500, center_z=4500) for t in tiles]
    instances = [(meshes[name], *_instance_pose(pose)) for name, poses in rows.items() for pose in poses]
    from tools.verification.verify_replay_map_render import EXPECTED, EXPECTED_BRIDGES

    heightfields, scene_meshes = EXPECTED[scene]
    authored, covered = _CAPTURE_PLACEMENTS[scene]
    if (len(ground), len(instances)) != (heightfields, authored):
        raise ValueError(f'Unexpected {scene} geometry counts')
    if len({(name, pose) for name, poses in rows.items() for pose in poses}) != len(instances):
        raise ValueError('Duplicate authored placement')
    expected_covered = audit_anchors(rows, tiles, scene=scene)
    # Limit this capture to anchors over verified terrain; do not relocate any.
    reference = [item for item in instances
                 if tuple(ground_elevations(tiles, item[1][0] + 4500, 4500 - item[1][2]))]
    if len(reference) != expected_covered or expected_covered != covered:
        raise ValueError(f'{scene}: unexpected terrain coverage')
    print(f'{scene}: {len(reference)} anchors over loaded terrain, '
          f'{len(instances) - len(reference)} outside (excluded from capture)')
    loader = {'Frontiers': read_frontiers_building_instances, 'Dam': read_dam_building_instances,
              'Airbase': read_airbase_building_instances, 'Ruda': read_ruda_building_instances,
              'Ignalina Powerplant': read_ignalina_powerplant_building_instances,
              'Kaliningrad': read_kaliningrad_building_instances, 'Narva': read_narva_building_instances,
              'Oil refinery': read_oil_refinery_building_instances}.get(scene)
    if loader is not None or scene.casefold() in ADDITIONAL_BUILDING_MAPS:
        production, skipped = (loader(ground) if loader is not None
                               else read_additional_building_instances(scene, ground))
        if (set(production) != set(reference) or len(production) != len(reference)
                or skipped != len(instances) - len(reference)):
            raise ValueError('Production loader differs from independent inventory')
        reference = production
    unique = {id(mesh): mesh for mesh, *_ in reference}
    # Production and inventory decode separately; match values once per mesh,
    # then use identities within the submitted instance list.
    alternate_ids = {key: {mid for mid, mesh in unique.items() if mesh == meshes[key]}
                     for key in alternate_keys}
    if alternate_ids:
        ids = set().union(*alternate_ids.values())
        alternate_count = sum(id(mesh) in ids for mesh, *_ in reference)
        print(f'{scene}: {alternate_count} submitted instances from LOD0 or verified non-LOD')
    supported = [(mesh, QVector3D(*position), QQuaternion(*rotation), QVector3D(*scale))
                 for mesh, position, rotation, scale in reference]
    triangles = sum(len(mesh.indices) // 12 for mesh, *_ in reference)
    print(f'{scene}: {len(unique)} unique meshes, {triangles:,} instance triangles before culling')
    errors = []
    scenery = [(mesh.vertices, mesh.indices, mesh.bounds, tag)
               for mesh, tag in read_stock_scenery(scene, on_error=errors.append)]
    expected_scenery = scene_meshes, EXPECTED_BRIDGES[scene]
    counts = len(scenery), sum(layer[-1] == 'bridge' for layer in scenery)
    if errors or counts != expected_scenery:
        raise ValueError(f'{scene}: unexpected scenery counts {counts}: {errors}')
    app = QApplication.instance() or QApplication([])
    view = Replay3DView()
    try:
        view.resize(960, 540)
        view.rootObject().setProperty('showCameraOverlay', False)
        view.show()
        view.set_assets(ground + scenery, {})
        view.reset_camera()

        def grab(items):
            view.set_static_instances(items)
            app.processEvents()
            frame = view.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
            if frame.isNull():
                raise RuntimeError('No desktop framebuffer')
            return Image.frombytes('RGBA', (frame.width(), frame.height()), bytes(frame.constBits())).convert('RGB')

        reduced = ()
        if tilted_hangar:
            from badata.replay.replay_building_mesh import _place, _trs

            [pose] = [pose for pose in rows['air_m_hangar_1'] if pose[3] or pose[5]]
            mesh, position, rotation, scale = meshes['air_m_hangar_1'], *_instance_pose(pose)
            target, orientation = QVector3D(*position), QQuaternion(*rotation)
            for axis in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)):
                x, y, z = _place(axis, (_trs(pose),))
                mapped = target + orientation.rotatedVector(QVector3D(axis[0], axis[1], -axis[2]))
                if (mapped - QVector3D(x, y, -z)).length() > 0.002:
                    raise ValueError('Tilted hangar pose fails basis comparison')
            [index] = [i for i, item in enumerate(reference) if item == (mesh, position, rotation, scale)]
            reduced = supported[:index] + supported[index + 1:]
            root = view.rootObject()
            for name, value in dict(target=target, distance=180.0, pitch=-40.0, bearing=30.0).items():
                root.setProperty(name, value)
        full, bare, restored = grab(supported), grab(reduced), grab(supported)
        changed = sum(pixel != (0, 0, 0) for pixel in ImageChops.difference(full, bare).get_flattened_data())
        if not changed or ImageChops.difference(full, restored).getbbox() is not None:
            raise RuntimeError(f'{scene} building layer did not draw or restore exactly')
        sheet = Image.new('RGB', (full.width * 2, full.height))
        sheet.paste(full, (0, 0))
        sheet.paste(bare, (full.width, 0))
        sheet.save(output)
        print(f'{scene}: {len(supported)} submitted instances, {changed} changed pixels; exact restoration')
        if alternate_keys:
            # Isolate the recovered models themselves; the full-layer difference
            # alone cannot show whether any of these particular meshes drew.
            from pathlib import Path

            proof = Image.new('RGB', (full.width * 2, full.height * len(alternate_keys)))
            root = view.rootObject()
            for row, key in enumerate(sorted(alternate_keys)):
                mesh = meshes[key]
                matches = [item for item, source in zip(supported, reference, strict=True) if id(source[0]) in alternate_ids[key]]
                if not matches:
                    raise RuntimeError(f'{scene}: no terrain-covered placement for {key}')
                lo, hi = mesh.bounds
                diameter = sum((b - a) ** 2 for a, b in zip(lo, hi, strict=True)) ** 0.5
                _, position, rotation, _ = matches[0]
                local_center = QVector3D(*((a + b) / 2 for a, b in zip(lo, hi, strict=True)))
                target = position + rotation.rotatedVector(local_center)
                for name, value in dict(target=target, distance=max(30.0, 2.5 * diameter),
                                        pitch=-40.0, bearing=30.0).items():
                    root.setProperty(name, value)
                # Keep terrain and scenery, but not other building instances.
                only, empty, again = grab(matches[:1]), grab(()), grab(matches[:1])
                pixels = sum(pixel != (0, 0, 0) for pixel in ImageChops.difference(only, empty).get_flattened_data())
                if not pixels or ImageChops.difference(only, again).getbbox() is not None:
                    raise RuntimeError(f'{scene}: {key} did not draw or restore exactly')
                proof.paste(only, (0, row * full.height))
                proof.paste(empty, (full.width, row * full.height))
                print(f'{ascii(key)}: {pixels} isolated changed pixels; exact restoration')
            path = Path(output)
            proof.save(path.with_name(f'{path.stem}_isolated{path.suffix}'))
            view.reset_camera()
        if timed_samples:
            from statistics import median
            from time import perf_counter

            for label, items in (('without buildings', ()), ('with buildings', supported)):
                grab(items)  # Warm the scene after changing the layer.
                samples = []
                for _ in range(timed_samples):
                    start = perf_counter()
                    frame = view.grabFramebuffer()
                    samples.append((perf_counter() - start) * 1000)
                    if frame.isNull():
                        raise RuntimeError('No desktop framebuffer during timing')
                print(f'{label}: synchronous grab median {median(samples):.1f} ms '
                      f'(range {min(samples):.1f}-{max(samples):.1f} ms, n={len(samples)})')
    finally:
        view.close()
        app.processEvents()


def verify_additional_loaders():
    """Compare the 12 additional stock loaders without starting a viewport."""
    from badata_ui.replay_geometry import terrain_mesh
    from badata.replay.replay_building_manifests import ADDITIONAL_BUILDING_MAPS
    from badata.replay.replay_building_mesh import _instance_pose, read_additional_building_instances
    from badata.replay.replay_terrain import read_stock_terrain
    from tools.verification.verify_replay_map_render import EXPECTED

    tile_counts = {name.casefold(): counts[0] for name, counts in EXPECTED.items()}
    scenes = tuple(ADDITIONAL_BUILDING_MAPS)
    placements = {}
    inventory(scenes, placements=placements)
    meshes = check_prefabs(set().union(*(rows.keys() for rows in placements.values())))
    print('scene\tsubmitted\toutside')
    submitted = outside = 0
    for scene in scenes:
        tiles = read_stock_terrain(scene)
        if len(tiles) != tile_counts[scene]:
            raise ValueError(f'{scene}: expected {tile_counts[scene]} stock heightfields, found {len(tiles)}')
        rows = placements[scene]
        expected = Counter((meshes[key], *_instance_pose(pose))
                           for key, poses in rows.items() for pose in poses
                           if tuple(ground_elevations(tiles, pose[0], pose[2])))
        ground = [terrain_mesh(t, center_x=4500, center_z=4500) for t in tiles]
        actual, skipped = read_additional_building_instances(scene, ground)
        actual_counts = Counter(actual)
        expected_skipped = sum(map(len, rows.values())) - expected.total()
        if actual_counts != expected or skipped != expected_skipped:
            missing = (expected - actual_counts).total()
            extra = (actual_counts - expected).total()
            raise ValueError(f'{scene}: {missing} missing, {extra} extra, {skipped}/{expected_skipped} skipped')
        print(f'{scene}\t{len(actual)}\t{skipped}', flush=True)
        submitted += len(actual)
        outside += skipped
    print(f'Total: {submitted} submitted, {outside} outside')


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    capture = parser.add_mutually_exclusive_group()
    capture.add_argument('--capture-frontiers', help='Write a Frontiers desktop building layer comparison')
    capture.add_argument('--capture', help='Write a desktop building layer comparison for --prefabs')
    from tools.verification.verify_replay_map_render import EXPECTED

    scene_names = {scene.casefold(): scene for scene in EXPECTED}
    parser.add_argument('--prefabs', choices=tuple(scene_names), default='frontiers', help='Scene to audit')
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--all-banks', action='store_true', help='Count authored banks for all verified terrain maps')
    scope.add_argument('--all-prefabs', action='store_true', help='Decode shared building keys once and report scene coverage')
    scope.add_argument('--all-anchors', action='store_true', help='Compare all authored origins against verified heightfields')
    scope.add_argument('--verify-additional-loaders', action='store_true',
                       help='Compare the 12 additional map loaders to the stock inventory without capture')
    parser.add_argument('--probe-lod0', action='store_true',
                        help='With --all-prefabs, also audit root LOD0 and pinned non-LOD renderers for missing keys')
    parser.add_argument('--anchors', action='store_true', help='Compare authored origins to loaded terrain')
    parser.add_argument('--lod', type=int, choices=(1, 2), default=1, help='Root LOD to decode')
    parser.add_argument('--timed-samples', type=int, default=0, help='Time synchronous desktop grabs per layer configuration')
    parser.add_argument('--tilted-hangar', action='store_true', help='Isolate the one non-yaw Airbase hangar')
    args = parser.parse_args()
    if args.probe_lod0 and not args.all_prefabs:
        parser.error('--probe-lod0 requires --all-prefabs')
    if args.tilted_hangar and (args.prefabs != 'airbase' or not args.capture or args.timed_samples):
        parser.error('--tilted-hangar requires Airbase capture without timing')
    if not 0 <= args.timed_samples <= 100 or (args.timed_samples and not (args.capture or args.capture_frontiers)):
        parser.error('--timed-samples requires a capture and must be between 0 and 100')
    if args.capture_frontiers and args.prefabs != 'frontiers':
        parser.error('--capture-frontiers requires --prefabs frontiers')
    if args.all_banks or args.all_prefabs or args.all_anchors or args.verify_additional_loaders:
        if args.anchors or args.capture or args.capture_frontiers or args.lod != 1:
            parser.error('All-map audits do not support anchor reports, capture or LOD2')
    if args.verify_additional_loaders:
        verify_additional_loaders()
        raise SystemExit(0)
    if args.all_anchors:
        from badata.replay.replay_terrain import read_stock_terrain

        placements = {}
        counts = inventory(tuple(scene_names), placements=placements)
        total = covered_total = 0
        print('scene\tcovered\toutside\toverlaps\tmin_y_delta_m\tmax_y_delta_m')
        for key, scene in scene_names.items():
            tiles = read_stock_terrain(scene)
            if len(tiles) != EXPECTED[scene][0]:
                raise ValueError(f'{scene}: unexpected heightfield count {len(tiles)}')
            deltas, overlaps = [], 0
            for poses in placements[key].values():
                for x, y, z, *_ in poses:
                    heights = tuple(ground_elevations(tiles, x, z))
                    if heights:
                        deltas.append(y - max(heights))
                        overlaps += len(heights) > 1
            authored = counts[key]['placements']
            covered = len(deltas)
            delta_range = f'{min(deltas):+.3f}\t{max(deltas):+.3f}' if deltas else 'n/a\tn/a'
            print(f'{scene}\t{covered}\t{authored - covered}\t{overlaps}\t{delta_range}', flush=True)
            total += authored
            covered_total += covered
        print(f'Total: {covered_total}/{total} covered, {total - covered_total} outside')
        raise SystemExit(0)
    if args.all_prefabs:
        placements = {}
        inventory(tuple(scene_names), placements=placements)
        keys = set().union(*(rows.keys() for rows in placements.values()))
        missing = {}
        meshes = check_prefabs(keys, missing=missing)
        print(f'Unique building keys: {len(meshes)}/{len(keys)} decoded')
        for key, reason in sorted(missing.items()):
            affected = ', '.join(f'{scene_names[scene]} ({len(rows[key])})'
                                 for scene, rows in placements.items() if key in rows)
            print(f'Missing {ascii(key)}: {reason}; {affected}')
        if args.probe_lod0 and missing:
            lod0_missing = {}
            alternates = check_prefabs(missing, missing=lod0_missing, root_lod=0)
            recovered = sum(len(rows[key]) for rows in placements.values() for key in alternates if key in rows)
            print(f'LOD0 or verified non-LOD: {len(alternates)}/{len(missing)} missing keys, {recovered} candidate placements')
            print(f'Combined: {len(meshes) + len(alternates)}/{len(keys)} keys, '
                  f'{sum(len(rows[key]) for rows in placements.values() for key in rows if key in meshes) + recovered}'
                  f'/{sum(len(poses) for rows in placements.values() for poses in rows.values())} candidate placements')
            for key, reason in sorted(lod0_missing.items()):
                print(f'LOD0 still missing {ascii(key)}: {reason}')
        print('scene\tdecoded_keys\tcandidate_placements')
        for scene, rows in sorted(placements.items()):
            decoded = rows.keys() & meshes.keys()
            print(f'{scene_names[scene]}\t{len(decoded)}/{len(rows)}\t'
                  f'{sum(len(rows[k]) for k in decoded)}/{sum(map(len, rows.values()))}')
        raise SystemExit(0)
    if args.all_banks:
        counts = inventory(tuple(scene_names))
        print('scene\tbanks\tplacements\tnon_yaw\tnon_unit_scale')
        for scene, c in counts.items():
            print(f'{scene}\t{c["banks"]}\t{c["placements"]}\t{c["non_yaw"]}\t{c["non_unit_scale"]}')
        raise SystemExit(0)
    output = args.capture or args.capture_frontiers
    mixed_scenes = {'kaliningrad', 'oil refinery', 'narva'}
    if output and scene_names[args.prefabs] not in _CAPTURE_PLACEMENTS:
        parser.error('Desktop capture is not registered for the selected scene')
    placements = {}
    for scene, c in inventory((args.prefabs,), placements=placements).items():
        print(scene, dict(c))
    rows = placements[args.prefabs]
    missing = {} if args.prefabs != 'frontiers' else None
    if args.lod != 1 and (args.prefabs != 'dam' or args.capture or args.capture_frontiers):
        parser.error('LOD2 is currently supported for Dam inventory only')
    source_triangles = {}
    meshes = check_prefabs(rows, missing=missing, root_lod=args.lod, source_triangles=source_triangles)
    alternate_keys = ()
    if output and args.prefabs in mixed_scenes and missing:
        unresolved = {}
        alternates = check_prefabs(missing, missing=unresolved, root_lod=0)
        meshes.update(alternates)
        alternate_keys = tuple(alternates)
        missing = unresolved
    if missing:
        for name, issue in sorted(missing.items()):
            print(f'{name}: {issue} ({len(rows[name])} placements)')
    print(f'{args.prefabs}: {len(meshes)}/{len(rows)} prefab keys, '
          f'{sum(len(rows[name]) for name in meshes)}/{sum(map(len, rows.values()))} candidate placements')
    scene = scene_names[args.prefabs]
    if args.anchors and not output:
        from badata.replay.replay_terrain import read_stock_terrain

        tiles = read_stock_terrain(scene)
        if not tiles:
            raise RuntimeError('No verified terrain')
        weighted = sum(source_triangles.get(name, 0) for name, poses in rows.items()
                       for x, _, z, *_ in poses if tuple(ground_elevations(tiles, x, z)))
        print(f'LOD{args.lod}: {len(source_triangles)} source keys with triangle data; '
              f'{weighted:,} source instance triangles over loaded terrain (before culling)')
        audit_anchors(rows, tiles, scene=scene)
        for name, poses in sorted(rows.items()):
            for x, y, z, qx, qy, qz, qw, *_ in poses:
                heights = tuple(ground_elevations(tiles, x, z))
                if qx or qz or (heights and abs(y - max(heights)) > 0.25):
                    delta = f'{y - max(heights):+.3f} m' if heights else 'outside terrain'
                    print(f'  {ascii(name)} at {(x, y, z)}: {delta}; quaternion {(qx, qy, qz, qw)}')
    if output:
        if missing:
            raise RuntimeError('Capture requires a complete set of scene meshes')
        capture_buildings(rows, meshes, output, scene=scene, timed_samples=args.timed_samples,
                          tilted_hangar=args.tilted_hangar, alternate_keys=alternate_keys)
