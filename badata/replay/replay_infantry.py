"""Inspect stock Green Berets and Pogranichniki configurations and prefab-local LOD0 skins.

These are database rows and asset bindings, not replay soldier identities,
transforms, poses, or survivor counts.
"""
from argparse import ArgumentParser
from dataclasses import asdict, dataclass
from json import dumps
from math import isclose, isfinite
from pathlib import Path

from badata.replay.replay_unit_identity import creation_option_ids, creation_unit_id
from badata.replay.replay_unit_mesh import _BASE, _DLC


# Base unit ID: stock modification, exact option-to-unit mappings, bundle, prefab directory.
_CONFIGURATIONS = {
    177: (406, {1486: 177, 2053: 470}, _BASE, 'Infantry/GreenBerets'),
    135: (720, {3054: 135, 3055: 626}, _DLC, 'DLC3/Infantry/Pogranichniki'),
}


@dataclass(frozen=True, slots=True)
class InfantryMember:
    row_id: int
    model_name: str
    death_priority: int


@dataclass(frozen=True, slots=True)
class InfantryConfiguration:
    unit_id: int
    option_ids: tuple[int, ...] | None
    configured_unit_id: int
    members: tuple[InfantryMember, ...]


@dataclass(frozen=True, slots=True)
class InfantrySkinBinding:
    prefab_path: str
    renderer_path_id: int
    mesh_path_id: int
    root_bone_path_id: int
    bone_path_ids: tuple[int, ...]  # In mesh bind-pose/index order, not hierarchy order.
    bind_pose_count: int
    vertex_count: int


def _one(rows, key, value):
    matches = [row for row in rows if row[key] == value]
    if len(matches) != 1:
        raise ValueError(f'Expected one stock row with {key}={value}')
    return matches[0]


def read_infantry_configuration(tables, unit_id, option_ids=None):
    """Resolve the verified configuration from manifest-backed stock tables.

    None requests the base database roster for comparison. An empty recorded
    option tuple is not evidence that the original replay used that roster.
    """
    if unit_id not in _CONFIGURATIONS:
        raise ValueError(f'Unverified infantry unit: {unit_id}')
    modification_id, options, _, _ = _CONFIGURATIONS[unit_id]
    configured_id = unit_id
    if option_ids is not None:
        option_ids = tuple(option_ids)
        if len(option_ids) != 1 or option_ids[0] not in options:
            raise ValueError(f'Unverified infantry options for unit {unit_id}: {option_ids}')
        option, = option_ids
        row = _one(tables['Options'], 'Id', option)
        modification = _one(tables['Modifications'], 'Id', modification_id)
        configured_id = options[option]
        if (modification['UnitId'] != unit_id
                or (row['ModificationId'], row['ReplaceUnitId'], row['ArmorId']) != (modification_id, configured_id, 0)):
            raise ValueError(f'Unverified stock mapping for infantry option {option}')
    members = tuple(InfantryMember(row['Id'], row['ModelFileName'], row['DeathPriority'])
                    for row in tables['SquadMembers'] if row['UnitId'] == configured_id)
    if not members:
        raise ValueError(f'No stock infantry member rows for configured unit {configured_id}')
    return InfantryConfiguration(unit_id, option_ids, configured_id, members)


def read_infantry_creation_configuration(tables, custom_data):
    """Resolve a Unit creation record from UnitId and its exact recorded options."""
    return read_infantry_configuration(tables, creation_unit_id(custom_data), creation_option_ids(custom_data))


def _skin_binding(prefab_path, prefab, *, bake=None, lod=0, expected_binding=None):
    from UnityPy.helpers.MeshHelper import MeshHandler

    # Traverse only the prefab's own Transform hierarchy and read the selected LOD.
    transforms, renderers = {}, []
    root_transform = None
    pending = [prefab]
    while pending:
        game_object = pending.pop()
        if game_object.file_id or not game_object.path_id:
            raise ValueError(f'Non-local prefab GameObject in {prefab_path}')
        for entry in game_object.read().m_Component:
            ptr = entry.component
            if ptr.type.name == 'Transform':
                if ptr.file_id or not ptr.path_id or ptr.path_id in transforms:
                    raise ValueError(f'Invalid prefab Transform in {prefab_path}')
                transform = ptr.read()
                transforms[ptr.path_id] = transform
                if game_object.path_id == prefab.path_id:
                    root_transform = ptr.path_id
                for child in transform.m_Children:
                    if child.file_id or not child.path_id:
                        raise ValueError(f'Non-local prefab child in {prefab_path}')
                    pending.append(child.read().m_GameObject)
            elif ptr.type.name == 'LODGroup':
                lods = ptr.read().m_LODs
                if lods and lod < len(lods):
                    renderers.extend((ptr.path_id, item.renderer) for item in lods[lod].renderers
                                     if item.renderer.type.name == 'SkinnedMeshRenderer')
    if len(renderers) != 1 or renderers[0][1].file_id:
        raise ValueError(f'Expected one local LOD{lod} skin in {prefab_path}')
    (group_id, renderer), = renderers
    skin = renderer.read()
    bones = tuple(bone.path_id for bone in skin.m_Bones)
    if not bones or len(set(bones)) != len(bones) or (bake is None and len(bones) != 40) or any(
            bone.file_id or bone.path_id not in transforms for bone in (*skin.m_Bones, skin.m_RootBone)):
        raise ValueError(f'Invalid prefab-local skeleton in {prefab_path}')
    mesh_ptr = skin.m_Mesh
    if mesh_ptr.file_id or not mesh_ptr.path_id:
        raise ValueError(f'Expected a local mesh reference in {prefab_path}')
    if expected_binding is not None and (group_id, renderer.path_id, mesh_ptr.path_id) != expected_binding:
        raise ValueError(f'Unexpected LOD{lod} skin binding in {prefab_path}')
    mesh = mesh_ptr.read()
    if mesh.m_BindPose is None or len(mesh.m_BindPose) != len(bones) or not all(
            isfinite(getattr(matrix, f'e{row}{col}'))
            for matrix in mesh.m_BindPose for row in range(4) for col in range(4)):
        raise ValueError(f'Invalid mesh bind poses in {prefab_path}')
    handler = MeshHandler(mesh)
    handler.process()
    vertices, indices, weights = handler.m_Vertices, handler.m_BoneIndices, handler.m_BoneWeights
    if not vertices or indices is None or weights is None or not len(indices) == len(weights) == len(vertices):
        raise ValueError(f'Missing vertex skin data in {prefab_path}')
    for vertex_indices, vertex_weights in zip(indices, weights, strict=True):
        if (len(vertex_indices) != 4 or len(vertex_weights) != 4
                or any(not isfinite(weight) or weight < 0 for weight in vertex_weights)
                or not isclose(sum(vertex_weights), 1.0, rel_tol=0.0, abs_tol=5e-6)
                or any(not 0 <= index < len(bones) for index, weight in zip(vertex_indices, vertex_weights, strict=True)
                       if weight > 0)):
            raise ValueError(f'Invalid vertex skin weights or indices in {prefab_path}')
    if bake is not None:
        return bake(handler, mesh.m_BindPose, bones, transforms, root_transform)
    return InfantrySkinBinding(prefab_path, renderer.path_id, mesh_ptr.path_id, skin.m_RootBone.path_id,
                               bones, len(mesh.m_BindPose), len(vertices))


def read_stock_infantry_bindings(bundle_path, configuration):
    """Read each configured member's exact stock prefab; never select by basename."""
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    directory = _CONFIGURATIONS[configuration.unit_id][3]
    bundle = Bundle(bundle_path)
    with bundle.file:
        node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        by_path = {}
        bindings = []
        for member in configuration.members:
            prefab_path = f'Assets/Resources_moved/ModelPrefabs/{directory}/{member.model_name}.prefab'
            if prefab_path not in by_path:
                if prefab_path not in assets.container:
                    raise ValueError(f'Stock infantry prefab not found: {prefab_path}')
                by_path[prefab_path] = _skin_binding(prefab_path, assets.container[prefab_path])
            bindings.append(by_path[prefab_path])
        return tuple(bindings)


def main(argv=None):
    from badata.catalog.ba_icons import _addressables
    from badata.data.data_manager import FILE_NAMES
    from badata.data.data_snapshot import active_resource_directory, read_database_snapshot

    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--unit-id', type=int, default=177)
    parser.add_argument('--option-id', type=int, action='append',
                        help='exact recorded option, repeatable; omit for the base database roster only')
    parser.add_argument('--resource-dir', type=Path, default=Path(__file__).resolve().parents[2] / 'unity_resource_data')
    parser.add_argument('--bundle', type=Path, help='stock model bundle; defaults to the selected unit’s Steam bundle')
    args = parser.parse_args(argv)
    try:
        _, tables, _ = read_database_snapshot(active_resource_directory(args.resource_dir), FILE_NAMES)
        configuration = read_infantry_configuration(tables, args.unit_id, args.option_id)
        bundle = args.bundle
        if bundle is None:
            root = _addressables(None)
            if root is None:
                raise ValueError('Stock game installation not found; supply --bundle')
            bundle = root / 'PC' / _CONFIGURATIONS[configuration.unit_id][2]
        bindings = read_stock_infantry_bindings(bundle, configuration)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    print(dumps({'scope': 'stock configuration and prefab-local LOD0 bindings',
                 'configuration': asdict(configuration), 'bindings': [asdict(binding) for binding in bindings]},
                indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
