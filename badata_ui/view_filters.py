"""Qt-free filtering and ordering policies for the browser and comparison matrix."""


def _has_filter(text):
    return bool(text) and not text.startswith(("全部", "All"))


def filter_browser_records(records, search_text, *, category, unit_type, country,
                           category_for, unit_type_for, countries_for):
    """Return matching records in source order, resolving only active facets as needed."""
    query = search_text.strip().lower()
    by_category, by_type, by_country = map(_has_filter, (category, unit_type, country))
    if not (query or by_category or by_type or by_country):
        return list(records)
    matches = []
    for record in records:
        if query and query not in f"{record.get('Id')} {record.get('Name', '')} {record.get('HUDName', '')}".lower():
            continue
        if by_category and category_for(record) != category:
            continue
        if by_type and unit_type_for(record) != unit_type:
            continue
        if by_country and country not in countries_for(record):
            continue
        matches.append(record)
    return matches


def sort_browser_records(records, sort_mode, *, numeric_value_for=None):
    """Apply the browser sort order; numeric ties are stable and unknowns always last."""
    if sort_mode == 1:
        return sorted(records, key=lambda record: (record.get('Name') or record.get('HUDName') or '').lower())
    if sort_mode in (2, 3, 4, 5):
        descending = sort_mode in (2, 4)

        def numeric_key(record):
            value = numeric_value_for(record)
            if value is None:
                return True, 0.0
            return False, -value if descending else value

        return sorted(records, key=numeric_key)
    return sorted(records, key=lambda record: record.get('Id', 0))


def comparison_row_visibility(rows, search_text, *, differences_only):
    """Return the visibility of each (field label text, difference state) pair."""
    query = search_text.strip().casefold()
    return [((not differences_only or state == 'different')
             and (not query or query in field_text.casefold()))
            for field_text, state in rows]
