"""Prepare table generations independently; publish on the manager's owning thread."""
from typing import NamedTuple

from badata.data.indexes import DataIndexes


class ModSnapshot(NamedTuple):
    """Shallow, tuple-compatible generation. Records are shared, not copied."""
    tables: dict
    indexes: DataIndexes
    rules: object


def prepare_snapshot(base_tables, mod_dir, *, overlay, build_indexes, load_rules):
    tables = base_tables if mod_dir is None else overlay(base_tables, mod_dir)
    indexes = DataIndexes(*build_indexes(tables))
    return ModSnapshot(tables, indexes, load_rules(mod_dir))


def publish_base(owner, base_tables, prepare):
    """Reapply the selected overlay or fall back to this new base, never a mix."""
    mod_dir = owner.mod_dir
    try:
        snapshot = prepare(base_tables, mod_dir)
        error = ''
    except (OSError, ValueError) as exc:
        if mod_dir is None:
            raise
        mod_dir = None
        snapshot = prepare(base_tables, None)
        error = str(exc)
    owner.install_mod_snapshot(mod_dir, snapshot)
    owner.base_tables = base_tables
    owner.mod_error = error


def publish_snapshot(owner, mod_dir, snapshot):
    # Unpack BOTH legacy tuples before any assignment or cache invalidation. A
    # malformed worker result must not replace half of the active generation.
    tables, indexes, rules = snapshot
    prepared = DataIndexes(*indexes)
    owner._install_tables(mod_dir, tables, rules)
    owner.id_maps, owner.relation_maps, owner.weapon_unit_ids = prepared
