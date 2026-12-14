"""Post-match alignment of recorded shots with the loaded, estimated contact timeline.

Refresh on replay replacement, index publication/replacement and spotting completion,
not on cursor movement. A review row is a sample to inspect, not proof of invisibility.
"""
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class AuditSnapshot:
    """Pin published indexes and detach small mutable maps from the live player."""
    index: object
    history: object
    timeline: object
    diagnostics: dict
    sides: dict

    @classmethod
    def from_replay(cls, replay):
        return cls(getattr(replay, '_firing_index', None), getattr(replay, '_unit_history_index', None),
                   getattr(replay, '_spotting', None), dict(getattr(replay, '_spotting_diagnostics', None) or {}),
                   dict(getattr(replay, '_player_sides', None) or {}))


def collect(replay) -> list[dict]:
    """Accept snapshots directly, with a compatibility path for older callers."""
    snapshot = replay if isinstance(replay, AuditSnapshot) else AuditSnapshot.from_replay(replay)
    index = snapshot.index
    if index is None:
        return []
    history, timeline = snapshot.history, snapshot.timeline
    diagnostics, sides = snapshot.diagnostics, snapshot.sides

    @lru_cache(maxsize=4096)
    def identity(uid, ms):
        if history is None or uid is None:
            return None
        key = history.lifetime_key(uid, ms)
        if key is None:
            return None
        life = index.ammo_lifetime_for(key, ms)
        owner = life.loadout if life is not None else None
        if owner is None or owner.conflicted or owner.player_id is None:
            return None
        return key[1], owner.player_id, sides.get(owner.player_id)

    @lru_cache(maxsize=4096)
    def evidence(ms, source, target):
        if timeline is None:
            return 'unknown', '视野时间轴不可用'
        sample = timeline.sample_time_at(ms)
        if sample is None or sample > ms:
            return 'unknown', '开火时间不在采样覆盖内'
        shooter, subject = identity(source, ms), identity(target, ms)
        if not shooter or not subject or {shooter[2], subject[2]} != {'Alpha', 'Bravo'}:
            return 'unknown', '无法核实双方身份或敌对阵营'
        if not timeline._supported or any(
                birth >= sample or not timeline.supports_at(ms, uid, birth)
                for uid, birth in ((source, shooter[0]), (target, subject[0]))):
            return 'unknown', '采样未覆盖本次双方单位生命周期'
        contacts = timeline.contacts_at(ms, target, incoming=True, include_conditional=True)
        lives = {target: subject[0]}
        for observer, _, _ in contacts:
            ally = identity(observer, ms)
            if (ally and ally[2] == shooter[2] and ally[0] < sample
                    and timeline.supports_at(ms, observer, ally[0])):
                lives[observer] = ally[0]
        # Recheck the identities stored on the contact itself, including recycled IDs.
        verified = timeline.contacts_at(ms, target, incoming=True, active_lives=lives)
        for observer, state, start in verified:
            if state is True and start is not None and start <= sample:
                kind = '自身' if observer == source else '同阵营'
                return 'supported', f'{kind}目标接触估算，采样 {sample} ms'
        if contacts:
            return 'unknown', '仅有条件接触或观察者身份不完整'
        if (sample != ms or diagnostics.get('status') != 'ready'
                or diagnostics.get('timeline_status') != 'ready'
                or diagnostics.get('unknown_pairs') != 0 or history.truncated or history.stream_error):
            return 'unknown', '缺少同刻完整的接触证据'
        return 'review', '同刻估算未列出阵营接触，仅供回看，不证明不可见'

    rows = []
    for shot in index.shot_observations:
        ms, source, target = shot.time_ms, shot.source_net_id, shot.target_net_id
        owner = identity(source, ms) if shot.source_instance_id is not None else None
        if shot.evidence != 'weapon_shot':
            status, note = 'unknown', '仅有生成时间，不能作为开火时间'
        elif shot.ground_aim is not None or target is None or shot.target_instance_id is None:
            status, note = 'unknown', '地面指向或无明确目标实例'
        elif owner is None:
            status, note = 'unknown', '开火单位身份未确认'
        else:
            status, note = evidence(ms, source, target)
        rows.append(dict(player=str(owner[1]) if owner else None, ms=ms, unit=source,
                         target=target, status=status, note=note))
    return rows
