"""Select replay body meshes without falling back by mod unit ID alone."""
from collections import defaultdict


def stock_body_aliases(unit_ids, catalog, *, excluded=()):
    groups = defaultdict(list)
    indexed = defaultdict(list)
    mods = defaultdict(list)
    def key(row):
        value = row.get('ModelFileName')
        return ((row.get('Type'), value.strip().replace('\\', '/').casefold())
                if isinstance(value, str) and value.strip() else None)
    for row in (catalog.stock_tables or {}).get('Units', ()):
        k = key(row)
        if k is not None and type(row.get('Id')) is int:
            groups[k].append(row)
            indexed[row['Id']].append(row)
    for row in catalog.tables.get('Units', ()):
        if type(row.get('Id')) is int:
            mods[row['Id']].append(row)
    result = {}
    for uid in set(unit_ids) - set(excluded):
        if len(mods[uid]) != 1 or (k := key(mods[uid][0])) is None:
            continue
        if len(indexed[uid]) == 1 and key(indexed[uid][0]) == k:
            result[uid] = uid
        else:
            choices = [row for row in groups[k] if not row.get('IsUnitModification')]
            if len(choices) == 1:
                result[uid] = choices[0]['Id']
    return result
