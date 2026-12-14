"""Visualize stock game radius metadata at a recorded Missile removal pose.

An AoE cue is not evidence of a detonation, collision, or damage in the replay.
"""
from dataclasses import dataclass
from math import isfinite

from badata.replay.replay_projectile_tracks import PROJECTILE_TRAIL_MS


# Keep the cue inside the replay-local retention window of terminal records.
TERMINAL_AOE_MS = PROJECTILE_TRAIL_MS
_RADIUS_FIELDS = (('health', 'HealthAOERadius'), ('stress', 'StressAOERadius'))
_Position = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class TerminalAoERing:
    net_id: int
    instance_id: int
    ammo_id: int
    time_ms: int
    position: _Position
    kind: str
    max_radius: float  # Stock game-world units, matching replay coordinates.
    radius: float  # Animated display radius, not damage propagation.
    opacity: float


def sample_terminal_aoe(terminals, stock_ammunition, elapsed_ms):
    """Sample optional draw-only rings from the current scene's terminal rows.

    The caller supplies verified stock ammunition as an ID-to-row mapping and
    passes the authoritative replay cursor, not wall time or a predicted shot
    clock. Unknown ammo, unverified terminal poses, and missing or invalid
    radii contribute no geometry. Retiring or seeking the scene owns history.
    """
    if not isfinite(elapsed_ms):
        return ()
    rings = []
    for terminal in terminals:
        position = terminal.position
        ammo_id = terminal.ammo_id
        if (terminal.reason not in (1, 2) or position is None or not all(map(isfinite, position))
                or type(ammo_id) is not int or ammo_id <= 0):
            continue
        age_ms = elapsed_ms - terminal.time_ms
        if not 0 <= age_ms < TERMINAL_AOE_MS:
            continue
        row = stock_ammunition.get(ammo_id)
        if row is None:
            continue
        progress = age_ms / TERMINAL_AOE_MS
        # Reach the authored boundary quickly and hold it before fading.
        growth = min(1.0, 0.25 + 3.75 * progress)
        opacity = min(1.0, 2.0 * (1.0 - progress))
        for kind, field in _RADIUS_FIELDS:
            radius = row.get(field)
            if type(radius) not in (int, float) or not isfinite(radius) or radius <= 0:
                continue
            rings.append(TerminalAoERing(
                terminal.net_id, terminal.instance_id, ammo_id, terminal.time_ms,
                position, kind, float(radius), radius * growth, opacity,
            ))
    return tuple(rings)
