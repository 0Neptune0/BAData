"""Resolve build-local Unity script references in stock scene components."""
from struct import unpack_from


def checked_component(obj, scripts, identity):
    """Validate the MonoScript identity before consuming untyped component bytes."""
    if obj.type.name != 'MonoBehaviour' or obj.assets_file.externals[0].path != 'globalgamemanagers.assets':
        raise ValueError(f'Unexpected component file for {identity[0]}')
    raw = obj.get_raw_data()
    file_id, path_id = unpack_from('<iq', raw, 16)
    script = scripts.objects.get(path_id)
    if file_id != 1 or not script or script.type.name != 'MonoScript':
        raise ValueError(f'Unexpected script reference for {identity[0]}')
    source = script.parse_as_object()
    if (source.m_ClassName, source.m_Namespace, source.m_AssemblyName) != identity:
        raise ValueError(f'Unexpected script identity for {identity[0]}')
    return raw
