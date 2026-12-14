"""Resolve recorded stock infantry configurations and bake one representative member."""
from collections import defaultdict
from math import isfinite
from pathlib import PurePosixPath


SHARED_INFANTRY_KEY = 'stock-shared-infantry'


def _groups(rows, field):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[field]].append(row)
    return grouped


def _unique(rows):
    if len(rows) != 1:
        raise ValueError('Missing or ambiguous stock record')
    return rows[0]


def _member_resolver(tables):
    units = _groups(tables['Units'], 'Id')
    modifications = _groups(tables['Modifications'], 'UnitId')
    options = _groups(tables['Options'], 'Id')
    by_slot = _groups(tables['Options'], 'ModificationId')
    members = _groups(tables['SquadMembers'], 'UnitId')

    def resolve(key):
        unit, selected = key
        if _unique(units[unit])['Type'] != 2:
            return ()
        slots = [row['Id'] for row in modifications[unit]]
        if len(set(slots)) != len(slots):
            raise ValueError('Duplicate infantry modification slot')
        choices = {}
        for option in selected:
            row = _unique(options[option])
            slot = row['ModificationId']
            if slot not in slots or slot in choices:
                raise ValueError('Option does not uniquely belong to the recorded infantry unit')
            choices[slot] = row
        for slot in slots:
            if slot not in choices:
                # An unrecorded choice is provable only when the slot has one option.
                choices[slot] = _unique(by_slot[slot])
        replacements = {row['ReplaceUnitId'] for row in choices.values() if row.get('ReplaceUnitId')}
        if len(replacements) > 1:
            raise ValueError('Conflicting infantry replacements')
        configured = next(iter(replacements), unit)
        if _unique(units[configured])['Type'] != 2 or (configured != unit and modifications[configured]):
            raise ValueError('Unverified infantry replacement')
        roster = sorted(members[configured], key=lambda row: row['Id'])
        if not roster or len({row['Id'] for row in roster}) != len(roster):
            raise ValueError('Missing or ambiguous infantry member roster')
        return tuple(dict.fromkeys(row['ModelFileName'].casefold() for row in roster if row.get('ModelFileName')))

    return resolve


def _bake(handler, bind_poses, bones, transforms, root):
    import numpy as np
    from badata.replay.replay_unit_mesh import _convert

    if root is None:
        raise ValueError('Missing prefab root transform')
    matrices = {root: np.eye(4)}
    pending = set()

    def world(bone):
        if bone in matrices:
            return matrices[bone]
        if bone in pending:
            raise ValueError('Cyclic prefab skeleton')
        pending.add(bone)
        transform = transforms[bone]
        parent = transform.m_Father
        if parent.file_id or parent.path_id not in transforms:
            raise ValueError('External skeleton parent')
        pos, quat, scale = transform.m_LocalPosition, transform.m_LocalRotation, transform.m_LocalScale
        x, y, z, w = quat.x, quat.y, quat.z, quat.w
        length = (x*x+y*y+z*z+w*w)**.5
        values = (pos.x, pos.y, pos.z, scale.x, scale.y, scale.z, length)
        if not all(map(isfinite, values)) or abs(length-1.) > .001 or min(scale.x, scale.y, scale.z) <= 0:
            raise ValueError('Invalid prefab skeleton transform')
        x, y, z, w = (v/length for v in (x,y,z,w))
        local = np.eye(4)
        local[:3, :3] = np.array([
            [1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
            [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
            [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)],
        ]) * [scale.x, scale.y, scale.z]
        local[:3, 3] = [pos.x, pos.y, pos.z]
        matrices[bone] = world(parent.path_id) @ local
        pending.remove(bone)
        return matrices[bone]

    skin = []
    for bone, bind in zip(bones, bind_poses, strict=True):
        bind = np.array([[getattr(bind, f'e{i}{j}') for j in range(4)] for i in range(4)])
        if not np.allclose(bind[3], [0, 0, 0, 1], atol=1e-5, rtol=0):
            raise ValueError('Non-affine infantry bind pose')
        skin.append(world(bone) @ bind)
    skin = np.array(skin)
    indices = np.array(handler.m_BoneIndices)
    weights = np.array(handler.m_BoneWeights)
    indices = np.where(weights > 0, indices, 0)
    weighted = np.einsum('ni,nijk->njk', weights, skin[indices])
    if handler.m_Normals is None or len(handler.m_Normals) != len(handler.m_Vertices):
        raise ValueError('Missing infantry vertex normals')
    linear = weighted[:, :3, :3]
    if np.any(np.linalg.det(linear) <= 1e-8):
        raise ValueError('Folded or singular infantry rest transform')
    vertices = np.einsum('nij,nj->ni', linear, handler.m_Vertices) + weighted[:, :3, 3]
    normals = np.linalg.solve(np.swapaxes(linear, 1, 2), np.array(handler.m_Normals)[..., None])[..., 0]
    lengths = np.linalg.norm(normals, axis=1)
    if not np.isfinite(vertices).all() or not np.isfinite(lengths).all() or np.any(lengths <= 1e-8):
        raise ValueError('Invalid infantry rest geometry')
    handler.m_Vertices = vertices.tolist()
    handler.m_Normals = (normals / lengths[:, None]).tolist()
    return _convert(handler)


def read_stock_shared_infantry_mesh(*, cancelled=None):
    """Read the fixed stock LOD2 representative; let asset errors reach the caller."""
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.catalog.ba_icons import _addressables
    from badata.replay.replay_infantry import _skin_binding
    from badata.replay.replay_unit_mesh import _BASE
    from badata.resources.unity_bundle import Bundle, NodeStream

    if cancelled is not None and cancelled():
        return None
    root = _addressables(None)
    if root is None:
        return None
    prefab_path = 'Assets/Resources_moved/ModelPrefabs/Infantry/Snaipery/RU_Snaipery_rifle.prefab'
    bundle = Bundle(root / 'PC' / _BASE)
    with bundle.file:
        node, = (node for node in bundle.nodes if node['name'] == 'CAB-1e53370fe5e57c593d6b445e251b8d1c')
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        if cancelled is not None and cancelled():
            return None
        prefab = assets.container[prefab_path]
        if prefab.file_id or prefab.path_id != -7164293061815493514:
            raise ValueError('Unexpected shared infantry prefab reference')
        mesh = _skin_binding(prefab_path, prefab, bake=_bake, lod=2,
                             expected_binding=(-8933923809640178570, -3886874275244991370, 5125497791020211692))
        if len(mesh.vertices) != 780 * 24 or len(mesh.indices) != 775 * 12:
            raise ValueError('Unexpected shared infantry mesh size')
    return None if cancelled is not None and cancelled() else mesh


def read_stock_infantry_meshes(tables, configuration_keys, *, on_error=None, cancelled=None):
    """Return static squad representatives keyed by exact recorded infantry options."""
    from contextlib import ExitStack
    from struct import error as StructError
    import numpy as np
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.catalog.ba_icons import _addressables
    from badata.replay.replay_infantry import _skin_binding
    from badata.replay.replay_unit_mesh import _BASE, _DLC
    from badata.resources.unity_bundle import Bundle, NodeStream

    root = _addressables(None)
    if root is None:
        return {}
    resolve = _member_resolver(tables)
    requests = {}
    for key in sorted(set(configuration_keys)):
        try:
            members = resolve(key)
            if members:
                requests[key] = members
        except (ValueError, KeyError, TypeError) as exc:
            if on_error is not None:
                on_error(f'Infantry {key}: {exc}')
    names = {name for members in requests.values() for name in members}
    result = {}
    if not names:
        return result
    errors = (OSError, ValueError, RuntimeError, LookupError, AttributeError, TypeError, EOFError,
              StructError, OverflowError, np.linalg.LinAlgError)
    with ExitStack() as stack:
        candidates = defaultdict(list)
        for filename in (_BASE, _DLC):
            if cancelled is not None and cancelled():
                return result
            try:
                bundle = Bundle(root / 'PC' / filename)
                stack.enter_context(bundle.file)
                node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
                assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
                for entry, prefab in assets.container.items():
                    path = PurePosixPath(entry)
                    folders = tuple(p.casefold() for p in path.parts[:-1])
                    if ('infantry' in folders and 'old' not in folders and path.suffix.casefold() == '.prefab'
                            and path.stem.casefold() in names):
                        candidates[path.stem.casefold()].append((entry, prefab))
            except errors as exc:
                if on_error is not None:
                    on_error(f'Infantry bundle {filename}: {exc}')
                return result  # An incomplete inventory cannot establish uniqueness.
        cache = {}
        for key, members in requests.items():
            for name in members:
                if cancelled is not None and cancelled():
                    return result
                if name not in cache:
                    cache[name] = None
                    try:
                        entry, prefab = _unique(candidates[name])
                        cache[name] = _skin_binding(entry, prefab, bake=_bake)
                    except errors as exc:
                        if on_error is not None:
                            on_error(f'Infantry member {name}: {exc}')
                if cache[name] is not None:
                    result[key] = cache[name]
                    break
            if key not in result and on_error is not None:
                on_error(f'Infantry {key}: no verified representative member mesh')
    return result
