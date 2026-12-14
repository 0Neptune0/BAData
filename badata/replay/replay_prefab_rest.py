"""Bake pinned Unity prefab renderers into their authored root-space rest pose."""
from types import SimpleNamespace

import numpy as np


def _local(ref):
    if ref.file_id != 0 or not ref.path_id:
        raise ValueError('Expected a local prefab reference')
    return ref.deref()


def _component(go, kind):
    component, = (component for entry in go.m_Component if (component := _local(entry.component)).type.name == kind)
    return component


def _trs(node, *, mirrored=False):
    p, q, s = node.m_LocalPosition, node.m_LocalRotation, node.m_LocalScale
    x, y, z, w = q.x, q.y, q.z, q.w
    norm = x*x + y*y + z*z + w*w
    if not np.isfinite(norm) or norm <= 0:
        raise ValueError('Invalid prefab rotation')
    f = 2 / norm
    result = np.eye(4)
    result[:3, :3] = np.array(((1-f*(y*y+z*z), f*(x*y-z*w), f*(x*z+y*w)),
                                (f*(x*y+z*w), 1-f*(x*x+z*z), f*(y*z-x*w)),
                                (f*(x*z-y*w), f*(y*z+x*w), 1-f*(x*x+y*y)))) * (s.x, s.y, s.z)
    result[:3, 3] = p.x, p.y, p.z
    if not np.isfinite(result).all() or min(s.x if not mirrored else abs(s.x), s.y, s.z) <= 0:
        raise ValueError('Invalid prefab transform')
    return result


def _matrix(pose):
    return np.array([[getattr(pose, f'e{row}{col}') for col in range(4)] for row in range(4)])


def _bake_mesh(handler, transform, joints=None, weights=None):
    points = np.asarray(handler.m_Vertices, dtype=float)
    normals = np.asarray(handler.m_Normals, dtype=float)
    if (points.ndim != 2 or points.shape[1] != 3 or normals.ndim != 2
            or normals.shape[0] != len(points) or normals.shape[1] not in (3, 4)):
        raise ValueError('Invalid rest mesh vertices or normals')
    normals = normals[:, :3]
    if joints is None:
        points = points @ transform[:3, :3].T + transform[:3, 3]
        normals = normals @ np.linalg.inv(transform[:3, :3])
    else:
        indices = np.asarray(joints, dtype=np.intp)
        if indices.ndim != 2 or len(indices) != len(points) or indices.min() < 0 or indices.max() >= len(transform):
            raise ValueError('Invalid skin indices')
        if weights is None:
            if indices.shape[1] != 1:
                raise ValueError('Missing blended skin weights')
            weight = np.ones(indices.shape)
        else:
            weight = np.asarray(weights, dtype=float)
        if (weight.shape != indices.shape or np.any(weight < 0)
                or not np.allclose(weight.sum(axis=1), 1, atol=1e-5)):
            raise ValueError('Invalid skin weights')
        matrices = transform[indices]
        p = np.einsum('nkij,nj->nki', matrices[:, :, :3, :3], points) + matrices[:, :, :3, 3]
        inverse = np.linalg.inv(transform[:, :3, :3])
        n = np.einsum('nj,nkji->nki', normals, inverse[indices])
        points = np.einsum('nk,nki->ni', weight, p)
        normals = np.einsum('nk,nki->ni', weight, n)
    return SimpleNamespace(m_Vertices=points.tolist(), m_Normals=normals.tolist(),
                           get_triangles=handler.get_triangles)


def _lod0_renderer_refs(prefab_id, lod_id, lod):
    refs = tuple(row.renderer for row in lod.m_LODs[0].renderers)
    # Exact Baltic PzM120 Empty LOD0: one renderer followed by two true nulls.
    if (prefab_id == -6606184780291155881 and lod_id == 5932833140996003927
            and tuple((ref.file_id, ref.path_id) for ref in refs)
            == ((0, -7594865584919521193), (0, 0), (0, 0))):
        return refs[:1]
    return refs


def read_rest_meshes(objects, prefab_id, name, bindings, mesh_handler, *, mounted_on=None,
                     native_slot=None, lod_level=0):
    """Verify published LOD bindings before decoding. Returns Unity-space meshes.

    Each binding is (LODGroup ID, Renderer ID, Mesh ID). A mounted prefab
    must match the carrier's authored body transform in root space.
    """
    root = objects[prefab_id].parse_as_object()
    if root.m_Name != name or not root.m_IsActive:
        raise ValueError('Unexpected rest prefab')
    root_ref = _component(root, 'Transform')
    root_transform = root_ref.parse_as_object()
    if root_transform.m_Father.path_id or root_transform.m_Father.file_id:
        raise ValueError('Unexpected prefab root pose')
    authored_root = _trs(root_transform)
    if native_slot is None and not np.allclose(authored_root, np.eye(4)):
        # The stock Baltic G-Wagen serializes a tiny residual X rotation.
        p, q, s = root_transform.m_LocalPosition, root_transform.m_LocalRotation, root_transform.m_LocalScale
        if not (name == 'DLC2_GWagen' and prefab_id == -4642949628764252096
                and root_ref.path_id == 3391528119082719296
                and (p.x, p.y, p.z) == (0.0, 0.0, 0.0)
                and (q.x, q.y, q.z, q.w) == (-3.774895063202166e-08, 0.0, 0.0, 1.0)
                and (s.x, s.y, s.z) == (1.0, 1.0, 1.0)):
            raise ValueError('Unexpected prefab root pose')
    transforms = {root_ref.path_id: np.eye(4)}
    reflected = False
    if native_slot is not None:
        if mounted_on is not None:
            raise ValueError('Conflicting native mount frames')
        carrier_id, carrier_name, body_id, slot, script_id, anchor_id, local_y, reflected = native_slot
        expected_root = np.eye(4)
        expected_root[1, 3] = local_y
        if not np.array_equal(authored_root, expected_root):
            raise ValueError('Unexpected native attachment root pose')
        carrier = objects[carrier_id].parse_as_object()
        script = objects[script_id].parse_as_dict()
        owner = script['m_GameObject']
        if (carrier.m_Name != carrier_name or not carrier.m_IsActive or script['m_Enabled'] != 1
                or script['m_Script'] != {'m_FileID': 1, 'm_PathID': 6426374804064612000}
                or script['TurretIndex'] != slot or owner['m_FileID'] != 0
                or len(script['Weapons']) != 1
                or script['Weapons'][0]['WeaponTransform'] != {'m_FileID': 0, 'm_PathID': anchor_id}):
            raise ValueError('Unexpected native turret slot metadata')
        go = objects[owner['m_PathID']].parse_as_object()
        turret = _component(go, 'Transform').parse_as_object()
        anchor = objects[anchor_id].parse_as_object()
        body = objects[body_id].parse_as_object()
        group = _local(body.m_Father).parse_as_object()
        carrier_root = _component(carrier, 'Transform').parse_as_object()
        if (turret.m_Father.file_id or turret.m_Father.path_id != body_id
                or anchor.m_Father.file_id or anchor.m_Father.path_id != _component(go, 'Transform').path_id
                or group.m_Father.file_id or group.m_Father.path_id != _component(carrier, 'Transform').path_id
                or carrier_root.m_Father.path_id or carrier_root.m_Father.file_id
                or not all(n.m_IsActive for n in (go, _local(anchor.m_GameObject).parse_as_object(),
                           _local(body.m_GameObject).parse_as_object(), _local(group.m_GameObject).parse_as_object()))
                or not np.array_equal(_trs(carrier_root), np.eye(4))):
            raise ValueError('Unexpected native attachment hierarchy')
        pose = _trs(group) @ _trs(body) @ _trs(turret, mirrored=reflected) @ _trs(anchor) @ authored_root
        if bool(np.linalg.det(pose[:3, :3]) < 0) != reflected:
            raise ValueError('Unexpected native attachment handedness')
        transforms[root_ref.path_id] = pose

    def world(ref, seen=()):
        if ref.path_id in transforms:
            return transforms[ref.path_id]
        if ref.path_id in seen or len(seen) >= 64:
            raise ValueError('Invalid rest transform hierarchy')
        node = ref.parse_as_object()
        parent = world(_local(node.m_Father), (*seen, ref.path_id))
        matrix = transforms[ref.path_id] = parent @ _trs(node)
        return matrix

    if mounted_on is not None:
        carrier_root_id, carrier_name, carrier_body_id, mount_body_id = mounted_on
        carrier_root = objects[carrier_root_id].parse_as_object()
        carrier = _component(carrier_root, 'Transform')
        if carrier_root.m_Name != carrier_name or not np.allclose(_trs(carrier.parse_as_object()), np.eye(4)):
            raise ValueError('Unexpected carrier prefab')
        transforms[carrier.path_id] = np.eye(4)
        if not np.allclose(world(objects[carrier_body_id]), world(objects[mount_body_id]), atol=1e-7, rtol=0):
            raise ValueError('Mounted body pose does not match carrier')
        del transforms[carrier.path_id]

    meshes = []
    for lod_id, renderer_id, mesh_id in bindings:
        lod = objects[lod_id].parse_as_object()
        refs = (_lod0_renderer_refs(prefab_id, lod_id, lod) if lod_level == 0
                else (slot.renderer for slot in lod.m_LODs[lod_level].renderers))
        if renderer_id not in {_local(ref).path_id for ref in refs}:
            raise ValueError('Unexpected rest LOD renderer')
        world(_component(_local(lod.m_GameObject).parse_as_object(), 'Transform'))
        renderer_ref = objects[renderer_id]
        renderer = renderer_ref.parse_as_object()
        go = _local(renderer.m_GameObject).parse_as_object()
        if not renderer.m_Enabled or not go.m_IsActive:
            raise ValueError('Inactive or disabled rest renderer')
        transform = world(_component(go, 'Transform'))
        skinned = renderer_ref.type.name == 'SkinnedMeshRenderer'
        mesh_ref = _local(renderer.m_Mesh if skinned else _component(go, 'MeshFilter').parse_as_object().m_Mesh)
        if mesh_ref.path_id != mesh_id or mesh_ref.type.name != 'Mesh':
            raise ValueError('Unexpected rest mesh reference')
        source = mesh_ref.parse_as_object()
        handler = mesh_handler(source)
        handler.process()
        if native_slot is not None and skinned:
            raise ValueError('Unexpected skinned native slot attachment')
        if skinned:
            indices = np.asarray(handler.m_BoneIndices)
            weights = handler.m_BoneWeights
            if indices.ndim != 2:
                raise ValueError('Missing skin indices')
            used = set(indices.ravel() if weights is None else indices[np.asarray(weights) > 0])
            if not used or min(used) < 0 or max(used) >= len(renderer.m_Bones):
                raise ValueError('Invalid used skin index')
            transform = np.array([world(_local(bone)) @ _matrix(bind) if index in used else np.eye(4)
                                  for index, (bone, bind) in enumerate(
                                      zip(renderer.m_Bones, source.m_BindPose, strict=True))])
            meshes.append(_bake_mesh(handler, transform, handler.m_BoneIndices, handler.m_BoneWeights))
        else:
            mesh = _bake_mesh(handler, transform)
            if reflected:
                # Correct the authored reflection before the usual Unity-to-Qt
                # handedness conversion, which reverses every triangle once.
                triangles = mesh.get_triangles
                mesh.get_triangles = lambda triangles=triangles: [
                    [(a, c, b) for a, b, c in submesh] for submesh in triangles()]
            meshes.append(mesh)
    return meshes
