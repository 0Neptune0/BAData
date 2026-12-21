"""Main-stream Unit creations and explicit, conditional slot checks for a replay."""
from collections import defaultdict
from heapq import heappop, heappush

from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages, read_playback
from badata.replay.replay_scene import decode_destroy_id, decode_unit_deaths
from badata.replay.replay_transforms import decode_creation_batch, decode_single_creation
from badata.replay.replay_unit_identity import creation_owner_id, creation_unit_id, d2_creation_player_id


def _profile(data, source):
    """Build a detached BAData profile. Never read the live UI's selected options."""
    if not source:
        return None, 'unavailable'
    from badata.data.data_manager import DataManager, FILE_NAMES
    from badata.data.data_snapshot import read_common_snapshot, read_database_snapshot
    from badata.core.freedom_arrow import FA_0914_VERSION, matches_fa_0914_database
    from badata.replay.replay_mod_catalog import find_replay_mod_catalog
    from badata.replay.source_identity import confirmed_stock_resource_dir

    root, paths, pinned, expected_db, expected_tables = source
    if pinned and data.freedom_match is None and not data.has_freedom_sidecar:
        root = confirmed_stock_resource_dir(root)
    _, base, manifest = read_database_snapshot(root, FILE_NAMES)
    common = read_common_snapshot(root, manifest)
    fixed = (manifest['raw_sha256'] == expected_db and all(
        manifest['tables'].get(k, {}).get('sha256') == value for k, value in expected_tables.items()))
    tables = base
    status = 'estimate'
    if data.freedom_match is not None or data.has_freedom_sidecar:
        catalog = find_replay_mod_catalog(data, None, base, paths)
        if catalog is None:
            return None, 'mismatch'
        if catalog.version == FA_0914_VERSION:
            if pinned or not matches_fa_0914_database(manifest):
                return None, 'mismatch'
        elif not fixed:
            return None, 'mismatch'
        tables = catalog.tables
        # Matching the mod version does not identify the base client's GameConfig.
        status = 'mod_estimate'
    elif pinned:
        if not fixed:
            return None, 'mismatch'
        status = 'matched'
    for name in ('Units', 'Options', 'Modifications'):
        ids = [row.get('Id') for row in tables[name]]
        if any(type(uid) is not int for uid in ids) or len(set(ids)) != len(ids):
            return None, 'unavailable'
    dm = DataManager.__new__(DataManager)
    dm.raw_data = tables
    dm.unit_common_configs = common
    dm._options_by_modification = dm._modifications_by_unit = None
    dm.build_indexes()
    return dm, status


def _delay(dm, model, config):
    """Resolve only complete, unambiguous recorded selections, never UI defaults."""
    from math import floor, isfinite
    from badata.battle.respawn_mechanics import DISABLED, death_cooldown

    unit = dm.id_maps['Units'][model]
    mods = dm.get_unit_modifications(model)
    groups = {m['Id'] for m in mods}
    if len(groups) != len(mods) or len(groups) != len(config):
        return None, 'unknown'
    options = [dm.id_maps['Options'][uid] for uid in config]
    if {opt['ModificationId'] for opt in options} != groups:
        return None, 'unknown'
    replacements = [dm.get_option_unit_replacement(opt) for opt in options]
    if any(key and value is None for key, value in replacements) or sum(bool(k) for k, _ in replacements) > 1:
        return None, 'unknown'
    if unit.get('Cost') is None or any(v is not None and (type(v) not in (float, int) or not isfinite(v))
            for row in (unit, *options) for v in (row.get('Cost'), row.get('TimeModifierRefund'), row.get('TimeModifierResurrect'))):
        return None, 'unknown'
    effective = dm.get_effective_unit(model, options)
    values = dm.compute_unit_config_stats(model, options)
    seconds = death_cooldown(dm, effective, options, *values)
    if seconds == DISABLED:
        return None, 'disabled'
    if seconds is None or not isfinite(seconds) or not 0 < seconds <= 2147483.647:
        return None, 'unknown'
    return floor(seconds * 1000), None


def collect(path, cancelled=None, *, source=None) -> list[dict]:
    """Group main-stream births, never snapshots, sampled observations or report totals."""
    def poll():
        if cancelled is not None and cancelled():
            raise InterruptedError('Deployment audit cancelled')

    poll()
    data, streams = read_playback(path)
    poll()
    if streams is None or not streams.session:
        return []
    try:
        dm, profile = _profile(data, source)
    except (OSError, ValueError, LookupError, TypeError, RuntimeError, AttributeError):
        dm, profile = None, 'unavailable'
    identities = {}
    if dm is not None:
        from badata.replay.replay_loadout_identity import build_replay_loadout_identities
        identities = build_replay_loadout_identities(streams, cancelled=cancelled)
    poll()
    groups = defaultdict(list)
    active = {}
    boundary = {}
    partial = False
    timestamp = None
    # A network ID alone is not a lifetime. A second creation without an
    # intervening boundary cannot prove another deployment or a later D1 join.
    try:
        for ms, _, packet in iter_session_messages(streams.session, validate_envelope=False):
            poll()
            if timestamp is not None and ms < timestamp:
                raise ReplayError('会话时间倒序')
            timestamp = ms
            for code, _, raw in iter_native_packets(packet):
                poll()
                if code in (0xd1, 0xd4):
                    ids = (decode_destroy_id(raw),) if code == 0xd4 else decode_unit_deaths(raw)
                    for net in ids:
                        birth = active.pop(net, None)
                        boundary[net] = ms
                        if code == 0xd1 and birth is not None and birth[0] < ms:
                            birth[1] = ms
                    continue
                if code not in (0xcb, 0xd2):
                    continue
                payload = bytes(raw)
                if code == 0xcb:
                    entities = decode_creation_batch(payload)
                    player = None
                else:
                    entities = (decode_single_creation(payload),)
                    player = d2_creation_player_id(payload)
                for entity in entities:
                    poll()
                    net = entity.net_id
                    ambiguous = net in active or boundary.get(net) == ms
                    boundary[net] = ms
                    if entity.type_name != 'Unit':
                        active.pop(net, None)
                        continue
                    active[net] = None
                    if ambiguous:
                        partial = True
                        continue
                    try:
                        owner = creation_owner_id(entity.custom_data)
                        model = creation_unit_id(entity.custom_data)
                    except ReplayError:
                        partial = True
                        continue
                    if player is not None:
                        if owner is not None and owner != player:
                            partial = True
                            continue
                        owner = player
                    if not owner or owner < 0 or not model:
                        partial = True
                        continue
                    identity = identities.get((net, ms)) if code == 0xd2 else None
                    config = None
                    if (identity is not None and not identity.conflicted and identity.player_id == owner
                            and identity.unit_id == model):
                        config = identity.option_ids
                        if config is None and not dm.get_unit_modifications(model):
                            config = ()
                    birth = [ms, None, config]
                    groups[owner, model].append(birth)
                    active[net] = birth
    except ValueError:
        # An undecodable lifecycle may refer to any ID. Do not bridge it or
        # publish births/deaths from the timestamp that was only partly read.
        partial = True
        for births in groups.values():
            while births and births[-1][0] == timestamp:
                births.pop()
            for birth in births:
                if birth[1] == timestamp:
                    birth[1] = None
    poll()
    result = []
    for (player, model), births in sorted(groups.items()):
        poll()
        if not births:
            continue
        times, deaths, configs = map(list, zip(*births))
        period, status = None, profile
        if dm is not None:
            if len(set(configs) - {None}) > 1:
                status = 'mixed'
            elif None in configs:
                status = 'unknown'
            else:
                try:
                    period, reason = _delay(dm, model, configs[0])
                    status = reason or profile
                except (LookupError, ValueError, TypeError, ArithmeticError, AttributeError):
                    status = 'unknown'
        result.append(dict(player=str(player), type=str(model), name=str(model), count=len(times),
                           times=times, deaths=deaths, cooldown_ms=period, cooldown_status=status,
                           partial=partial))
    return result


def _check(row, cooldown_ms, slots, *, after_death):
    if type(cooldown_ms) is not int or cooldown_ms < 0 or type(slots) is not int or slots < 1:
        raise ValueError('冷却须为非负整数毫秒，槽位须为正整数')
    times = row['times']
    deaths = row.get('deaths') if after_death else times
    if deaths is None or len(deaths) != len(times):
        return []
    if after_death and not any(type(d) is int and d > t for t, d in zip(times, deaths)):
        return []
    busy = []
    conflicts = []
    # Keep all earlier observations, including conflicts: this is a sliding
    # occupancy test, not a simulation that rejects excess creations.
    # Place unknown exits first on ties so their ordering cannot force a conflict.
    for ms, end in sorted(zip(times, deaths), key=lambda pair: (pair[0], pair[1] is not None)):
        while busy and busy[0] <= ms:
            heappop(busy)
        if len(busy) >= slots:
            conflicts.append(ms)
        if type(end) is int and (not after_death or end > ms) and end + cooldown_ms > ms:
            heappush(busy, end + cooldown_ms)
    return conflicts


def check(row, cooldown_ms, slots) -> list[int]:
    """Hypothetical per-slot creation spacing, not an inferred game rule."""
    return _check(row, cooldown_ms, slots, after_death=False)


def death_check(row, cooldown_ms, slots) -> list[int]:
    """Known lives occupy [birth, D1 + delay); unseen exits impose no hold.

    An empty result without D1 evidence means unknown, not a verified pass.
    """
    return _check(row, cooldown_ms, slots, after_death=True)
