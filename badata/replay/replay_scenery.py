"""Verified authored scenery geometry from supported base scenes."""
from array import array
from hashlib import sha256
from math import isfinite, sqrt
from struct import error as StructError

from badata.replay.replay_unit_mesh import UnitMesh, _convert


_SCENERY_ERRORS = (OSError, ValueError, RuntimeError, LookupError, AttributeError, TypeError, EOFError, StructError)


def _lift_sheet(mesh, rise):
    vertices = array('f')
    vertices.frombytes(mesh.vertices)
    for i in range(1, len(vertices), 6):
        vertices[i] += rise
    heights = vertices[1::6]
    bounds = tuple((x, limit(heights), z) for (x, _, z), limit in zip(mesh.bounds, (min, max)))
    return UnitMesh(vertices.tobytes(), mesh.indices, bounds)


def _raised_surface(mesh, rise):
    """Make a shallow slab from a consistently wound, nearly horizontal sheet.

    Weld only exact position duplicates for boundary detection. Keep the
    authored top triangles, including their slopes, seams and cutouts.
    """
    vertices = array('f')
    vertices.frombytes(mesh.vertices)
    indices = array('I')
    indices.frombytes(mesh.indices)
    points = tuple(zip(vertices[0::6], vertices[1::6], vertices[2::6], strict=True))
    edges = {}
    winding = None
    for i, j, k in zip(indices[0::3], indices[1::3], indices[2::3], strict=True):
        a, b, c = points[i], points[j], points[k]
        dx, dy, dz = (b[n] - a[n] for n in range(3))
        ex, ey, ez = (c[n] - a[n] for n in range(3))
        ny = dz * ex - dx * ez
        if ny == 0 or abs(ny) < 2 * sqrt((dy * ez - dz * ey)**2 + (dx * ey - dy * ex)**2):
            return mesh  # Vertical, degenerate or sharply banked layer.
        sign = 1 if ny > 0 else -1
        if winding is not None and winding != sign:
            return mesh
        winding = sign
        for p, q in ((a, b), (b, c), (c, a)):
            key = (p, q) if p < q else (q, p)
            if key not in edges:
                edges[key] = p, q
            elif edges[key] == (q, p):
                edges[key] = None
            else:
                return mesh  # Nonmanifold or inconsistently wound boundary.
    boundary = [edge for edge in edges.values() if edge is not None]
    if not boundary or len({p for p, _ in boundary}) != len(boundary) or {p for p, _ in boundary} != {q for _, q in boundary}:
        return mesh
    bottom = array('f', vertices)
    for i in range(0, len(vertices), 6):
        vertices[i + 1] += rise
        for j in range(3, 6):
            bottom[i + j] *= -1
    n = len(points)
    vertices.extend(bottom)
    for i, j, k in zip(indices[0::3], indices[1::3], indices[2::3], strict=True):
        indices.extend((n + i, n + k, n + j))
    for p, q in boundary:
        x, y, z = p
        u, v, w = q
        length = sqrt((w - z)**2 + (u - x)**2)
        normal = (winding * (z - w) / length, 0, winding * (u - x) / length)
        start = len(vertices) // 6
        for position in ((x, y, z), (u, v, w), (u, v + rise, w), (x, y + rise, z)):
            vertices.extend((*position, *normal))
        indices.extend((start, start + 1, start + 2, start, start + 2, start + 3))
    bounds = tuple(tuple(limit(vertices[axis::6]) for axis in range(3)) for limit in (min, max))
    return UnitMesh(vertices.tobytes(), indices.tobytes(), bounds)


def _read_streamed_mesh(bundle, nodes, obj, mesh_hash, stream_hash):
    from UnityPy.helpers.MeshHelper import MeshHandler
    from badata.resources.unity_bundle import NodeStream

    if obj.type.name != 'Mesh' or sha256(obj.get_raw_data()).hexdigest() != mesh_hash:
        raise ValueError('Unverified scenery mesh')
    model = obj.parse_as_object()
    stream = model.m_StreamData
    reader = NodeStream(bundle, nodes[stream.path])
    reader.seek(stream.offset)
    raw = reader.read(stream.size)
    if sha256(raw).hexdigest() != stream_hash:
        raise ValueError('Unverified scenery vertex stream')
    model.m_VertexData.m_DataSize, model.m_StreamData = raw, None
    mesh = MeshHandler(model)
    mesh.process()
    return mesh


def _baked_surface(bundle, nodes, layout, load, *, name, renderer_id, filter_id, mesh_id, chain, hashes,
                   asset, external_id):
    objects = layout.objects
    go_id = chain[0][1]
    go = objects[go_id].parse_as_object()
    renderer = objects[renderer_id].parse_as_object()
    mesh_filter = objects[filter_id].parse_as_object()
    if (not go.m_IsActive or go.m_Name != name
            or not renderer.m_Enabled or layout.externals[external_id - 1].path != asset
            or (mesh_filter.m_Mesh.m_FileID, mesh_filter.m_Mesh.m_PathID) != (external_id, mesh_id)
            or any((obj.m_GameObject.m_FileID, obj.m_GameObject.m_PathID) != (0, go_id)
                   for obj in (renderer, mesh_filter))):
        raise ValueError('Unverified scenery renderer')
    for tid, go_id, father, height in chain:
        t = objects[tid].parse_as_object()
        p, q, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
        if ((t.m_GameObject.m_FileID, t.m_GameObject.m_PathID) != (0, go_id)
                or not objects[go_id].parse_as_object().m_IsActive
                or (t.m_Father.m_FileID, t.m_Father.m_PathID) != (0, father)
                or (p.x, p.y, p.z) != (0, height, 0)
                or (q.x, q.y, q.z, abs(q.w)) != (0, 0, 0, 1)
                or (s.x, s.y, s.z) != (1, 1, 1)):
            raise ValueError('Unverified baked scenery transform')
    mesh = _read_streamed_mesh(bundle, nodes, load(asset).objects[mesh_id], *hashes)
    height = sum(row[3] for row in chain)
    mesh.m_Vertices = [(x - 4500, y + height, z - 4500) for x, y, z in mesh.m_Vertices]
    mesh.m_Normals = [(x, y, z) for x, y, z, _ in mesh.m_Normals]
    return _convert(mesh)


_HIGH_BRIDGE = ('Bridge_High', 124,
                '7391dcb8de84198ae69b02ebe1a2014441acd51e97a82f9bc04fd526eb933f5d',
                '3135cf417555eccbcb6f75dce39166fc8fb02c4f145cbb0e0e4ecc456db52ae6')
_BRIDGE_SPECS = (
    _HIGH_BRIDGE,
    ('Bridge_16', 95, '058fbf57abe7ad9e7c03c6552f62360140f7342525a6b78a094e40a17b4241fa',
     'e1b0cb74667905b6e808ab4beebd46a7518aae3d21e89c8d49f845581eec11d3'),
    ('Bridge_Armature_Rail', 227, '3858bd5fd0888cc22cb30267dd94baffca287ac716f76ec808a099c0406a9388',
     'faf4458884a91e142fc826daeb0d07976d4c152c325392f530fb501bdf59bd29'),
)
_BRIDGE_LAYOUTS = {
    'suwalki': ('Suwalki 012', 4, (21,)),
    'dam': ('Dam 029', 4, (49, 61, 15)),
    'airport': ('Riga_Airport 011', 3, (138, 12, 43)),
    'jelgava': ('Jelgava 040', 2, (57, 55, 7)),
    'narva': ('Narva_039', 2, (6, 57, 9)),
    'baltiisk': ('Baltiisk 038', 4, (0, 4, 0)),
    'chernyakhovsk': ('Chernyakhovsk_029', 4, (0, 13, 4)),
    'frontiers': ('Frontiers_027', 3, (0, 18, 0)),
    'ignalina powerplant': ('Ignalina Powerplant 027', 5, (0, 3, 0)),
    'kaliningrad': ('Kaliningrad_100', 3, (65, 112, 19)),
    'klaipeda': ('Klaipeda_012', 4, (17, 9, 4)),
    'oil refinery': ('Oil refinery 054', 4, (6, 22, 8)),
    'parnu': ('Parnu_064', 5, (17, 48, 13)),
    'river': ('River_006', 4, (0, 31, 0)),
    'tallinn harbour': ('Tallinn Harbour 018', 4, (0, 41, 14)),
    'kadaga military base': ('KadagaMilitaryBase 05', 3, (4, 17, 0)),
    'daugavpils': ('Daugavpils 04', 4, (0, 43, 10)),
}


def _bridges(bundle, nodes, layout, load, *, root_name, external_id, expected_count, spec):
    kind, mesh_id, mesh_hash, stream_hash = spec
    objects = layout.objects
    asset_name = 'sharedassets7.assets'
    if layout.externals[external_id - 1].path != asset_name:
        raise ValueError('Unverified bridge asset reference')
    placements = []
    for obj in objects.values():
        if obj.type.name != 'MeshFilter':
            continue
        component = obj.parse_as_object()
        if (component.m_Mesh.m_FileID, component.m_Mesh.m_PathID) != (external_id, mesh_id):
            continue
        leaf = component.m_GameObject.m_PathID
        go = objects[leaf].parse_as_object()
        if component.m_GameObject.m_FileID or go.m_Name != kind or not go.m_IsActive:
            raise ValueError('Unverified bridge object')
        components = [objects[c.component.m_PathID] for c in go.m_Component if not c.component.m_FileID]
        renderer, = (c.parse_as_object() for c in components if c.type.name == 'MeshRenderer')
        t, = (c.parse_as_object() for c in components if c.type.name == 'Transform')
        if not renderer.m_Enabled or (renderer.m_GameObject.m_FileID, renderer.m_GameObject.m_PathID) != (0, leaf):
            raise ValueError('Unverified bridge renderer')

        pos = [0.0, 0.0, 0.0]
        for depth, name in enumerate((kind, 'bridge_marker_0_Instance',
                                      'bridge_marker_0_bakedClone', root_name)):
            go = objects[t.m_GameObject.m_PathID].parse_as_object()
            p, q, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
            match = go.m_Name.startswith(name) and go.m_Name[len(name):].isdigit() if depth == 1 else go.m_Name == name
            if (t.m_GameObject.m_FileID or t.m_Father.m_FileID or not go.m_IsActive or not match
                    or (q.x, q.z, s.y) != (0, 0, 1)
                    or (s.x not in (1, 0.9999999403953552) if depth == 1 else s.x != 1)):
                raise ValueError('Unverified bridge transform')
            if depth == 1:
                yaw, w, width, span = q.y, q.w, s.x, s.z
                if not all(isfinite(v) for v in (yaw, w, span)) or span <= 0 or abs(w*w + yaw*yaw - 1) > 1e-5:
                    raise ValueError('Invalid bridge instance transform')
            elif (q.y, abs(q.w), s.z) != (0, 1, 1) or (depth == 0 and (p.x, p.y, p.z) != (0, 0, 0)):
                raise ValueError('Unverified bridge ancestor transform')
            for i, value in enumerate((p.x, p.y, p.z)):
                pos[i] += value
            father = t.m_Father.m_PathID
            if depth < 3:
                t = objects[father].parse_as_object()
            elif father:
                raise ValueError('Unverified bridge root')
        placements.append((pos, yaw, w, width, span))
    if len(placements) != expected_count:
        raise ValueError(f'Unexpected {root_name} {kind} section count')

    mesh = _read_streamed_mesh(bundle, nodes, load(asset_name).objects[mesh_id], mesh_hash, stream_hash)
    source_vertices, source_normals = mesh.m_Vertices, mesh.m_Normals
    sections = []
    for pos, yaw, w, width, span in placements:
        c = (w*w - yaw*yaw) / (w*w + yaw*yaw)
        s = 2*w*yaw / (w*w + yaw*yaw)
        mesh.m_Vertices = [(c*x*width + s*z*span + pos[0] - 4500, y + pos[1], -s*x*width + c*z*span + pos[2] - 4500)
                           for x, y, z in source_vertices]
        normals = []
        for x, y, z, _ in source_normals:
            nx, nz = c*x/width + s*z/span, -s*x/width + c*z/span
            length = sqrt(nx*nx + y*y + nz*nz)
            normals.append((nx/length, y/length, nz/length) if length else (0, 0, 0))
        mesh.m_Normals = normals
        sections.append((_convert(mesh), 'bridge'))
    return sections


def read_stock_scenery(scene, *, on_error=None, suwalki_land_clip=None):
    """Return verified scenery, optionally clipping known Suwalki land roads."""
    scene = (scene or '').casefold()
    locations = {'suwalki': (23, 5), 'airbase': (6, 2), 'airport': (7, 3), 'ruda': (22, 3),
                 'jelgava': (15, 4), 'narva': (18, 6), 'dam': (12, 5),
                 'baltiisk': (8, 3), 'frontiers': (13, 4), 'coast': (11, 3),
                 'klaipeda': (17, 5), 'tallinn harbour': (24, 3), 'chernyakhovsk': (10, 3),
                 'ignalina powerplant': (14, 3), 'kaliningrad': (16, 5),
                 'river': (21, 3), 'daugavpils': (27, 3), 'coal mountain': (26, 5),
                 'oil refinery': (19, 6), 'parnu': (20, 3), 'kadaga military base': (25, 5)}
    if scene not in locations:
        return ()
    from badata.catalog.ba_icons import _addressables
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    root = _addressables(None)
    if root is None:
        return ()
    bundle = Bundle(root.parents[1] / 'data.unity3d')
    try:
        nodes = {n['name']: n for n in bundle.nodes}
        env = Environment()

        loaded = {}

        def load(name):
            if name not in loaded:
                loaded[name] = SerializedFile(EndianBinaryReader(NodeStream(bundle, nodes[name])), env, name)
            return loaded[name]

        level, external_id = locations[scene]
        layout = load(f'level{level}')
        sections = []
        if scene in _BRIDGE_LAYOUTS:
            root_name, bridge_external_id, counts = _BRIDGE_LAYOUTS[scene]
            for spec, count in zip(_BRIDGE_SPECS, counts):
                if not count:
                    continue
                try:
                    sections.extend(_bridges(bundle, nodes, layout, load, root_name=root_name,
                                             external_id=bridge_external_id, expected_count=count, spec=spec))
                except _SCENERY_ERRORS as exc:
                    if on_error is None:
                        raise
                    on_error(f'{spec[0]}: {exc}')
        surfaces = (
            ('road_geo_0_bakedClone', 668, 869, 84, ((384, 237, 456, 100), (456, 25, 0, 0)),
             ('19d2cbfdc09a0b95853af5c6a44a9ba3984bcb2a974b3c8c48297eecd07a3f48',
              'e25f35be3a6226c37da513ea94e066161537f31d3af0202cfb5bac3f26ea7a53')),
            ('road_bridge_0_bakedClone', 835, 875, 137, ((418, 33, 456, 100), (456, 25, 0, 0)),
             ('f73415ddd518e7dd8cebb770310445ef181b60e53e15d04ed9d79eaec1cd0856',
              'd0ecb369d5ace7b2db35ef597ec827afe482723112fd4f97b3d675771990c742')),
            ('industrial_comm_0_bakedClone', 866, 967, 144, ((476, 62, 456, 100), (456, 25, 0, 0)),
             ('aee7736d87947e04516b67a8a0968b9946505598aa4d899b181b33dc927870df',
              '7f6d5904331359111a7428e11e836aa69970390b65b66f8440c35d867f95b642')),
            ('special_0_bakedClone', 786, 991, 118, ((637, 22, 456, 100), (456, 25, 0, 0)),
             ('07fe96e8031c04965f6d4fd64e09b52a71de05beaf053a8e8cfaabb47b8717ae',
              'c55e43a1417c7e43a3fb2552579a74a2a7d721f093fc63dd79ebb62dfe3db274')),
            ('city_park_0_bakedClone', 802, 1009, 122, ((352, 232, 456, 100), (456, 25, 0, 0)),
             ('3c6d5798593b34bb15c5e39f420148f73badb656fcc3c75a81ff2a67d0a4fe0c',
              '86a3b1c8dde355ad94c89ecc97cfff0b5873ee23b7b4b241424a6be20331494a')),
            ('city_0_bakedClone', 664, 901, 185, ((532, 79, 456, 100), (456, 25, 0, 0)),
             ('eaf30062eb54add0b8cb1df360033d18330c3aebb81bace17355b856605d0c72',
              'f8be814b5c6aba0691d0a1c4fbab50ad0c2001b27e55b5a19b2c2c3ca4615449')),
            ('city_center_0_bakedClone', 855, 980, 89, ((511, 128, 456, 100), (456, 25, 0, 0)),
             ('0966bd9cbdfb9b6840b87010e1f0605f664fb61f04e637b545038d439714c9d0',
              'b7ca91d39b285c9de0a05c0cf56d1992c85ec9287ffd8f050c9236ac8d99466e')),
            ('industrial_0_bakedClone', 819, 921, 165, ((490, 151, 456, 100), (456, 25, 0, 0)),
             ('a91772507d6a20febd775bb9a8f5d98cbf9f0e02e82bc30ced720fa687701e41',
              'c65f9574674e048ebd0606d1b906943b21f79d05e6c0eca925c9cf61d802a77f')),
            ('construction_site_0_bakedClone', 865, 951, 100, ((387, 139, 456, 100), (456, 25, 0, 0)),
             ('3b79c7851487e3cfe1762c4924dfbebbce00de656106c6631cdd6f317a5595fb',
              '3aaf28b59fce4739586b4ff10bbf983e8192126f30024df457e7cea253b334e5')),
            ('airport_2_Instance1', 756, 946, 154, ((608, 288, 529, 0), (529, 262, 456, 100), (456, 25, 0, 0)),
             ('29933468d6cb888d4308b938e16223f7706dea953f649bb85899f14402d42d65',
              'd28bcaaa175ff5b2c547d8a5b7e14888fd984029f24d8a78556559d8ddb2fd09')),
            ('road_ellement_0_bakedClone', 849, 965, 138, ((340, 148, 456, 100), (456, 25, 0, 0)),
             ('398d547fb5c33c0509f6de269ee3aa0ebd711bbf661d28dbc81810b36731fc5a',
              '783eea73724f4d5d3a4bad4c9d98246930c55508483f882fbfcfbe4af196d848')),
            ('airport_0_Instance1', 672, 1039, 134, ((427, 15, 583, 0), (583, 121, 456, 100), (456, 25, 0, 0)),
             ('2dc536e2757f50ebdabf17eb6df470857601da5befb373945dfd330bbcce199b',
              '06c75f5b5d88c26753c74f51e8d0c7bc2d6844b0f89ab4420d62de794789bc98')),
        )
        if scene == 'airbase':
            surfaces = (
                ('road_geo_0_bakedClone', 613, 716, 471, ((433, 155, 260, 100), (260, 12, 360, 0), (360, 68, 0, 0)),
                 ('e73a344fd018e2c6b8435ca3799fab0eb0f0195923a49cb7da8e1d79f601ebfa',
                  '5bcf2ae6d0572654ed5971cf30307870cae8a173715eee3321de9b17a02d4d1b')),
                ('road_geo_0_bakedClone (1)', 499, 648, 416, ((265, 17, 260, 100), (260, 12, 360, 0), (360, 68, 0, 0)),
                 ('6a460e4604c90fcf8205a7743ab9925192bef89890f566cf4e14d31133d73917',
                  '9654251e6a78a97067c9183669a383e2436169d23b995fce36e1d1e0e358e56b')),
                ('road_geo_0_bakedClone (2)', 498, 647, 423, ((262, 14, 260, 100), (260, 12, 360, 0), (360, 68, 0, 0)),
                 ('96785a176ff7430ed2d40c19a9e9669262ce89c5ee5f15b58d0fb540ac937caa',
                  'b3449aa1098ef9a1c819ab8ef0cc238b8af599d0e43925c01d8ade7c7bca678c')),
                ('airport_2_Instance1', 548, 727, 443, ((281, 82, 436, 0), (436, 92, 360, 100), (360, 68, 0, 0)),
                 ('d3d3c9987ac0aa950a7bdb168afed210320e065d889d23648d6597f2d9087dbc',
                  '9950e8af660152318e4f854ff46b6afc84c3aae86cdd383523d0163a7c54c8f0')),
                ('airport_0_Instance1', 509, 692, 609, ((419, 214, 494, 0), (494, 210, 360, 100), (360, 68, 0, 0)),
                 ('205efcb732c2c0f63c3cd7bca5ab41661af329d09c01efef64241281c613999b',
                  'feddc36fa6f366488d612d488bfeac38bb9d82c9aae793da7adb38e920cccfe5')),
            )
        elif scene == 'airport':
            surfaces = (
                ('road_geo_0_bakedClone', 1399, 1815, 200, ((772, 497, 775, 100), (775, 105, 0, 0)),
                 ('026c90bcbfefd53f7320720937a1199942eec9a326ac1968cac6eea3c18fc2d8',
                  '819a64d09d910624c50773e13688d7c2423a86bab65a139d6ef0019dda6e967e')),
                ('airport_2_Instance1', 1338, 1794, 133, ((1103, 157, 916, 0), (916, 390, 775, 100), (775, 105, 0, 0)),
                 ('4af7bc0c402c00843398b0875eb4412a2d1ca2d3eb64d25d2c0637d5eb49e963',
                  'add07590ceb001b0aae0087751d558f6ae04d28d1a4d9e0b2f8c6316b21f8b06')),
                ('airport_0_Instance1', 1266, 1707, 88, ((857, 196, 769, 0), (769, 37, 775, 100), (775, 105, 0, 0)),
                 ('ad153d9d94d6f220f102fd41f91739fe7de1bc1c5d6745c604bf1962bbfe0f73',
                  '8b289f52f65a416b92758cb8998227fd4151bb5b9635300dc6d1f43b6414b26e')),
            )
        elif scene == 'ruda':
            surfaces = (
                ('road_geo_0_bakedClone', 700, 761, 126, ((479, 170, 524, 100), (524, 95, 0, 0)),
                 ('124381f893d56f9a373ced30196ca6be7f2a7d53cc4425360f33e234a327091d',
                  'cedc85428a8518e372856f3a07327774e0205f8d1a77a2d7cd9ccb6d5d1dfcc6')),
                ('city_park_0_bakedClone', 719, 913, 163, ((414, 119, 524, 100), (524, 95, 0, 0)),
                 ('f5b6df1dd2ef4cc05cefd840632247203820dcce849552f1b76e21a4bc077095',
                  '9db8fe2333759555c4b7cfff012963d3df14d8d73597d8d7b90d9588e825beca')),
                ('industrial_comm_0_bakedClone', 730, 805, 183, ((457, 142, 524, 100), (524, 95, 0, 0)),
                 ('5dd8f0a7e178e3a51600525dc7ff87f6d140ce624ae3413eff1a5a6ee6ab4090',
                  '1ed60c2cb3ee6344ed1962c177d984afa065c146b258838713b3f9fffcb4612f')),
                ('city_0_bakedClone', 692, 906, 88, ((346, 164, 524, 100), (524, 95, 0, 0)),
                 ('635edab0dd32f479ed02bee8e91055ddb264c93cacdc3090318aa7dc7879e1c2',
                  'f15e55527eb2d6bd73bdaa5cbe8adb4e12ef0c115a52be1f7d1abf4ce99d99c4')),
                ('city_center_0_bakedClone', 577, 840, 81, ((514, 217, 524, 100), (524, 95, 0, 0)),
                 ('18f77a0a919a0f6ff972e0f377628f4d0f48445ecc8932740d0dc68192b17d83',
                  'cd422391cd430eeaa7fe0ebc3f4907096762f0059ecb1479b0df115c4c73adfb')),
                ('road_ellement_0_bakedClone', 626, 741, 67, ((376, 71, 524, 100), (524, 95, 0, 0)),
                 ('b0f8aa1061977a18ed0393b65efe0f069b318f8aa3348b20538f496f4bcfbd91',
                  '28db503d889fb3ba8d540e46a7a8817854999cf3251430cde00f04163836fadf')),
                ('construction_site_0_bakedClone', 708, 762, 107, ((434, 158, 524, 100), (524, 95, 0, 0)),
                 ('66920aaa6bad00326fd66173f8c2917fd31380afd9260399bc43cc86c1da8cc0',
                  '0b4a57d1439848b9a4085c8d2e34ac1ec6d9e5be5a1c6313eb33072e389b8588')),
                ('military_0_bakedClone', 734, 885, 146, ((372, 162, 524, 100), (524, 95, 0, 0)),
                 ('37a6d6411f471b1e72317f00a2e5834fd7f0d566b472f6562550c8913bf67383',
                  '603bc0d7ef3970c60adf76a898aefb186cfc251d88767b7c7e55f106a66e157a')),
                ('special_0_bakedClone', 686, 907, 110, ((380, 257, 524, 100), (524, 95, 0, 0)),
                 ('116a4527b9b6e073b94b398436d506899f952626f6903083a2c065f6fdd5a663',
                  '0b89e2437f2670e4c621730f6442a7bb3020c4ab4840d5f464308dc2d8a1833d')),
            )
        elif scene == 'jelgava':
            surfaces = (
                ('road_geo_0_bakedClone', 1095, 1411, 197, ((899, 284, 734, 100), (734, 201, 0, 0)),
                 ('dcec3ed0348fa1de6d9ac972822fe27450ed4d0e4339a27c199fbfc7608c0bb9',
                  '6ce093e6d78143535c6000378f47901661ded3f19a444901fadc3b743c4b70e0')),
            )
        elif scene == 'narva':
            surfaces = (
                ('road_geo_0_Instance1', 1066, 1300, 155, ((724, 290, 785, 0), (785, 398, 809, 100), (809, 211, 0, 0)),
                 ('b88a68e4b5900dbe83b9570310bb1f0773dd47b3b39e5532cd431a5911a8470e',
                  '86f73835c630649549b12e21998088d46278e0c5b3280704d7190bc647a00a2a')),
                ('road_geo_2_Instance1', 1146, 1339, 199, ((834, 425, 785, 0), (785, 398, 809, 100), (809, 211, 0, 0)),
                 ('969fc590b4263b8c23b86a8f092a3387191be5e385780ee2bb1b5da2dd173962',
                  '1cd9832e7f3fff22f76cb34f2a86d5dda74b1c7c34f92a155ad60f34a575b8ff')),
                ('road_geo_4_Instance1', 978, 1438, 269, ((757, 139, 785, 0), (785, 398, 809, 100), (809, 211, 0, 0)),
                 ('34c473595dcc0562a6d677c6d0136d69ffe3072105756d6acbd12d815ee42070',
                  'c0e10f738c1d887dac0995f230048bb61d7bbc75d583754da6c120afa7e8d49f')),
            )
        elif scene == 'dam':
            surfaces = (
                ('road_geo_0_Instance1', 1038, 1428, 93, ((909, 43, 931, 0), (931, 32, 975, 100), (975, 454, 0, 0)),
                 ('ad0ee9c7ab97171536810e012da313658caafb9a2c0e3bcc1f6a89030e1acd77',
                  'fb183e646d1f1dfe5655436a9c6872e5d54674bb90fcf0e8ce94a475368aac4f')),
                ('road_geo_2_Instance1', 1024, 1314, 114, ((642, 340, 515, 0), (515, 486, 975, 100), (975, 454, 0, 0)),
                 ('e4c2b392e4944dd464dce5f8131bf62941eadcd43098d09cdc4a9a45ea1d9339',
                  'fc914ec4e1d7e26fd7a64767b96073bd792dd18ad3286d55c640a3a2a1d8768c')),
                ('road_geo_4_Instance1', 1000, 1350, 99, ((892, 370, 957, 0), (957, 27, 975, 100), (975, 454, 0, 0)),
                 ('3d9beb45876517264a3708fc1573ca53d24be52c188300b5be56a49efca15a41',
                  '0b7dedca08cc2acdbbda2cfb3305e357344224aebc8b3f80d361fcc782733442')),
                ('road_bridge_0_bakedClone', 1200, 1310, 91, ((609, 70, 975, 100), (975, 454, 0, 0)),
                 ('d6cbf4a2b8be1d4a2ad39114dbde7a041ad75d12832e016c0b1ff6021f3a7ffe',
                  'c927e1f753aa26791603b0feb4fae5dbe597419c4d02d58197324445e3faf705')),
            )
        elif scene == 'baltiisk':
            surfaces = (
                ('road_geo_0_bakedClone', 390, 536, 125, ((342, 109, 253, 100), (253, 168, 0, 0)),
                 ('41e1c7054f682849142662b7dc06152d96f73ab950d05e658790a92490930ac4',
                  'ed34ad2aff1b6c85b88a25ae8e617b7396dd4912af3d3fbfff1dc9da3532dc6c')),
            )
        elif scene == 'frontiers':
            surfaces = (
                ('road_geo_0_bakedClone', 480, 557, 184, ((243, 143, 212, 100), (212, 41, 0, 0)),
                 ('8893c097a5e7ad862994df57d2c08cbc0c4743e05208e123cf5520c02c727544',
                  '3f6e636e6332d7f8aa3bb277b52e7b0a19be65fb9c346574d53470806a2ca631')),
            )
        elif scene in ('coast', 'klaipeda', 'tallinn harbour'):
            surfaces = {
                'coast': (
                    ('road_geo_0_bakedClone', 1092, 1559, 129, ((993, 282, 640, 100), (640, 209, 0, 0)),
                     ('3e875a1377c459846ac5787cdc0a4a11ba1eec29036cb4436ada2c500a0b635c',
                      '71e7e73ff49cf28dfb1b1b9fe40974eef4459ab3b15efa3aa007ceccb1b238e3')),
                ),
                'klaipeda': (
                    ('road_geo_0_bakedClone', 900, 1146, 81, ((453, 109, 717, 100), (717, 225, 0, 0)),
                     ('bf6dcacfc5e3d8284248d16a7b3461df09ff0434cc34ebef8a46ce854ab93270',
                      'd5cee72eeb124707b5a9d6c28f11f2c20c5b4ded1198c3e7f5111786a726def1')),
                ),
                'tallinn harbour': (
                    ('road_geo_0_bakedClone', 854, 1054, 180, ((488, 161, 413, 100), (413, 55, 0, 0)),
                     ('75d3d9217dc9748bae2567e56b505b20d46ca01f2894ed8d8d56e3577524b8d3',
                      '98e2de92b96e2014071cf011d772ff026202b484a6a2e7e080b75fbba822f3eb')),
                ),
            }[scene]
        elif scene == 'chernyakhovsk':
            surfaces = (
                ('road_geo_0_bakedClone', 532, 649, 89, ((388, 79, 340, 100), (340, 32, 0, 0)),
                 ('b5cbfe0ee7d0cfa82a239734f74a22bd21eeb268e54f0453e6fcb714f3f50ddc',
                  '2e6e98dccf78e75b9c5b1a3906058e4020c22b35a77d0c9824834fcf4c0967a1')),
            )
        elif scene == 'ignalina powerplant':
            surfaces = (
                ('road_geo_0_Instance1', 486, 517, 64, ((219, 31, 365, 0), (365, 107, 272, 100), (272, 148, 0, 0)),
                 ('76d10f7aa89738376eee9d8fa0d577fa33e05908868c781037e6f05bff815650',
                  '674819ecebd5068b8f0da2b5f341af5931d6c7caa00bbe83e05ee4aed58df3aa')),
                ('road_geo_2_Instance1', 391, 555, 81, ((314, 38, 365, 0), (365, 107, 272, 100), (272, 148, 0, 0)),
                 ('c638e4cc66061a31369e95743cc1894f54f15a461f05462f6b6e47725bbbd6df',
                  'fbd6a1825bcd7a3840ff68762586ccfc917afb2702ded287b0b3db6ae2fdf014')),
            )
        elif scene == 'kaliningrad':
            surfaces = (
                ('road_geo_0_bakedClone', 1634, 1873, 122, ((681, 136, 1257, 100), (1257, 172, 0, 0)),
                 ('33aa18a41edd8e5e0cdeb26fe15de1abcbac379f4323b4f6a3ba4e3c2b3bbb41',
                  '4a352ebb8f27b2cedf791b7734bc26dc1e2a1e33629c86086d754f72840a0051')),
            )
        elif scene == 'river':
            surfaces = (
                ('road_geo_0_bakedClone', 674, 837, 121, ((421, 85, 498, 100), (498, 236, 0, 0)),
                 ('5e2fce958b760c7029459b8b2b9186e9a37435a7295e6477490734ad558888af',
                  'a1782c74bd996c71ee4409c0bcc166954039639a86aae99b11a7f0ed4726a188')),
            )
        elif scene == 'daugavpils':
            surfaces = (
                ('road_geo_0_Instance1', 1172, 1322, 61, ((732, 320, 879, 0), (879, 109, 1012, 100), (1012, 301, 0, 0)),
                 ('94932896bda240828f8f8507ac1bfd4219c69bc6aa5ec738eece079d6944d534',
                  '45d7d0774d1ace4ad8ffcc7841e46dde703dae3cd5b3beab6d9dff9fafa45ed9')),
                ('road_geo_2_Instance1', 1115, 1532, 87, ((773, 505, 793, 0), (793, 125, 1012, 100), (1012, 301, 0, 0)),
                 ('0e2e0cdb6b8b5ddcaff2c0a8e043d09643620c438ae33647f598379dc7a3f5ea',
                  '7d7e032f8ad294e704491058f423c434111a3b1f7aae95015e77bd586d061856')),
            )
        elif scene == 'coal mountain':
            surfaces = (
                ('road_geo_0_Instance1', 840, 1051, 123, ((374, 31, 629, 0), (629, 333, 542, 100), (542, 81, 0, 0)),
                 ('46904823efadae22dcf4647b535ddb709e55ddb1db69602041b2f5c7b3abd8d9',
                  '6c82aad22d6748e3c9cde4b11dfcf05be6cbd6e1fb7b400249278569070402e7')),
                ('road_geo_2_Instance1', 822, 1157, 175, ((639, 303, 434, 0), (434, 283, 542, 100), (542, 81, 0, 0)),
                 ('9a51b60c738a65770a27a419e4838a267f303de455f29f1845757ea24caa5cf4',
                  '0c09ea526710b6705aac7369e54fc0e1821e1a2ecd3e336994c8d3ef7f135659')),
                ('road_geo_4_Instance1', 834, 1154, 156, ((453, 12, 584, 0), (584, 103, 542, 100), (542, 81, 0, 0)),
                 ('3fd41e075a20ff8a98e77a469650b6be762ca8d959a897ffeeabd74b57d2661e',
                  'a41e55eb69c92deb80a52114e1c730eaa553322e62f45a69a886da23d6baebe6')),
            )
        elif scene == 'oil refinery':
            surfaces = (
                ('road_geo_0_Instance1', 941, 1132, 97, ((644, 226, 430, 0), (430, 114, 589, 100), (589, 373, 0, 0)),
                 ('d6fbfdd5624acd7651a1f8dcf679803fb7342ebe0a67f142d4ace2b876e712b9',
                  '26d5814c53e214e366f9f67479aeed64cbfd910efe05472367811db34f0786b8')),
                ('road_geo_2_Instance1', 856, 1160, 174, ((482, 115, 465, 0), (465, 62, 589, 100), (589, 373, 0, 0)),
                 ('aaac8ed03f325ed22dc5eef37c4f1174b6017f1102d900c50560414a990a2111',
                  '29f8289285abe156e0e5055385d0563a2b62eb173d195a6717f4c3826a4ea4b3')),
                ('road_geo_4_Instance1', 947, 1153, 78, ((487, 34, 534, 0), (534, 329, 589, 100), (589, 373, 0, 0)),
                 ('7301244bc5ef1bb254eec45b0d52bdd76bbc586b3d09e7e3490e5e45ac245d31',
                  'c0035f66e166994b368c80770ef6abf0728f14814cc7e54cc5a91791b14ade66')),
            )
        elif scene == 'parnu':
            surfaces = (
                ('road_geo_0_Instance1', 1170, 1388, 138, ((905, 228, 848, 0), (848, 78, 800, 100), (800, 454, 0, 0)),
                 ('a441250825669a6716671041d2594b6540aefdc478545e73a4313d0da8b85321',
                  'f29ed26290dfbeede62bf90392aac6b8a6830bcff971ec4b8ec1089ca0114a09')),
                ('road_geo_2_Instance1', 1222, 1440, 131, ((942, 417, 848, 0), (848, 78, 800, 100), (800, 454, 0, 0)),
                 ('0150e00452abfbeca1556118b8b5be0a57d1ec72e318e117a04d2ff94071ade2',
                  'eddb13034044f4fb8ba8fc6990015b38167b6c3f0a0b06a474f00f515c121911')),
                ('road_geo_4_Instance1', 1239, 1346, 168, ((657, 64, 848, 0), (848, 78, 800, 100), (800, 454, 0, 0)),
                 ('f4444966bd91b21d3902f2b6c30aa7ad053cd560cf0f5a274fb678dcae89abef',
                  'b82fd70a9c54461ff6e9149d1b7adbeaa0fe45246d7608d66827c9c39ec47346')),
            )
        elif scene == 'kadaga military base':
            surfaces = (
                ('road_geo_0_Instance1', 653, 911, 154, ((470, 224, 407, 0), (407, 181, 543, 100), (543, 142, 0, 0)),
                 ('729870255d3a2becf6fd8248b9c51178fe688933faec0dfad36e56b708bf245c',
                  'f3cf0dacb75589d313aa6cdbad95f8403f714768f47802c56851e399ae0e81af')),
                ('road_geo_2_Instance1', 620, 892, 168, ((609, 79, 560, 0), (560, 220, 543, 100), (543, 142, 0, 0)),
                 ('9b139c8df34462d28743c7924a724917a18fb183c63300ad0e7a6bfe993fc408',
                  'c7471e6b80d042834d2a1d261afa3d05c2bddef5b3a31c18fe308edc9ae589f5')),
                ('road_geo_4_Instance1', 766, 875, 140, ((491, 121, 392, 0), (392, 78, 543, 100), (543, 142, 0, 0)),
                 ('8fe008084d4c1ac7bd7f51c869dc12716caa3ac34c46ba0db543a2896c7d57a2',
                  '8dc5697942cbe2ef0bc8be121675c9c1453933c48c722bf8edec0433782a7816')),
            )
        # Unity path IDs are scoped to their serialized file, not to the whole game.
        materials, default_material = {
            'suwalki': ({84: 'road', 137: 'road', 144: 'road', 118: 'road', 122: 'road',
                         185: 'road', 89: 'road', 165: 'road', 138: 'roadDecals',
                         154: 'airportFoundation', 134: 'airportMarkings'}, ''),
            'airbase': ({443: 'airportFoundation', 609: 'airportMarkings'}, 'road'),
            'airport': ({133: 'airportMarkings', 88: 'airportMarkings'}, 'road'),
            'ruda': ({67: 'roadDecals', 107: ''}, 'road'),
        }.get(scene, ({}, 'road'))
        for name, renderer, mesh_filter, mesh_id, chain, hashes in surfaces:
            try:
                geometry = _baked_surface(bundle, nodes, layout, load, name=name, renderer_id=renderer,
                                          filter_id=mesh_filter, mesh_id=mesh_id, chain=chain, hashes=hashes,
                                          asset=f'sharedassets{level}.assets', external_id=external_id)
                # PathIDs are verified by _baked_surface and scoped to Suwalki level23.
                # 137 is a bridge surface despite sharing the 'road' material.
                if scene == 'suwalki' and suwalki_land_clip is not None and mesh_id in (84, 144, 118, 122, 185, 89, 165):
                    from badata.replay.replay_map_clip import clip_scenery_mesh
                    geometry = clip_scenery_mesh(geometry, suwalki_land_clip)
                if geometry is not None:
                    material = materials.get(mesh_id, default_material)
                    if name.startswith('road_bridge_'):
                        material = 'bridge'
                    # Apply only to the verified authored ground surfaces;
                    # neither bridge decks nor marking meshes become slabs.
                    if material in ('road', 'airportFoundation'):
                        geometry = _raised_surface(geometry, 0.35)
                    elif material in ('roadDecals', 'airportMarkings'):
                        geometry = _lift_sheet(geometry, 0.45)
                    sections.append((geometry, material))
            except _SCENERY_ERRORS as exc:
                if on_error is None:
                    raise
                on_error(f'{name}: {exc}')
        return tuple(sections)
    finally:
        bundle.file.close()
