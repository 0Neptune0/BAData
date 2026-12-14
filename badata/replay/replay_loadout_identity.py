"""Reconcile optional report loadouts against verified main-stream D2 births."""
from collections import Counter
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages
from badata.replay.replay_transforms import decode_creation_batch, decode_single_creation
from badata.replay.replay_unit_identity import (creation_option_ids, creation_owner_id,
                                  creation_unit_id, d2_creation_player_id)


@dataclass(frozen=True, slots=True)
class ReplayLoadoutIdentity:
    unit_id: int | None
    player_id: int | None
    option_ids: tuple[int, ...] | None = None
    source: Literal['creation', 'replay_details'] | None = None
    conflicted: bool = False


def build_replay_loadout_identities(streams, *, cancelled=None):
    """Index identities by exact (NetId, main-stream D2 creation time)."""
    reported = {net: (client, unit, options) for net, client, unit, options in streams.report_loadouts}
    counts = Counter()
    births = {}
    timestamps = Counter()
    scan_complete = True
    try:
        for i, (time, _, packet) in enumerate(iter_session_messages(streams.session, validate_envelope=False)):
            if cancelled is not None and i % 1024 == 0 and cancelled():
                raise InterruptedError('Replay loadout index cancelled')
            for code, _, raw in iter_native_packets(packet):
                if code not in (0xcb, 0xd2):
                    continue
                payload = bytes(raw)
                try:
                    if code == 0xcb:
                        for entity in decode_creation_batch(payload):
                            counts[entity.net_id] += 1
                            timestamps[entity.net_id, time] += 1
                        continue
                    entity = decode_single_creation(payload)
                    player = d2_creation_player_id(payload)
                except ValueError:
                    scan_complete = False  # An unread creation might reuse any reported ID.
                    continue
                counts[entity.net_id] += 1
                key = entity.net_id, time
                timestamps[key] += 1
                if entity.type_name != 'Unit' or key in births:
                    continue
                try:
                    unit = creation_unit_id(entity.custom_data)
                    owner = creation_owner_id(entity.custom_data)
                    options = creation_option_ids(entity.custom_data)
                    invalid = (not unit or player <= 0 or (owner is not None and owner != player)
                               or any(v <= 0 for v in options) or len(set(options)) != len(options))
                except ReplayError:
                    unit, options, invalid = None, (), True
                births[key] = (unit, player, options, invalid)
    except ReplayError:
        scan_complete = False

    if cancelled is not None and cancelled():
        raise InterruptedError('Replay loadout index cancelled')
    identities = {}
    for key, (unit, player, options, invalid) in births.items():
        net, _ = key
        if invalid or timestamps[key] != 1:
            identities[key] = ReplayLoadoutIdentity(unit, player, conflicted=True)
            continue
        report = reported.get(net)
        if report is not None and (not scan_complete or counts[net] != 1):
            # The report has no birth time. Only direct creation options can
            # be attributed here; block report-dependent enrichment.
            identities[key] = ReplayLoadoutIdentity(unit, player, options or None,
                                                     'creation' if options else None, True)
            continue
        if report is not None:
            report_player, report_unit, report_options = report
            if (player != report_player or unit != report_unit
                    or (options and report_options is not None and options != report_options)):
                identities[key] = ReplayLoadoutIdentity(unit, player, conflicted=True)
                continue
            if not options and report_options is not None:
                identities[key] = ReplayLoadoutIdentity(unit, player, report_options, 'replay_details')
                continue
        identities[key] = ReplayLoadoutIdentity(unit, player, options or None, 'creation' if options else None)
    return MappingProxyType(identities)
