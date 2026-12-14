"""CPU-only shot estimates for Broken Arrow game records, not the native solver.

The caller chooses a legal target and supplies its range in game metres. The
nominal time assumes a stationary, level scene; it does not change with the
sampled deviation. No wind, terrain, target motion, carrier velocity, ECM,
decoys, collision, or launch permissions are modeled here.
"""

from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
from random import Random
from typing import Mapping

from badata.battle.battle_geometry import Point, mix
from badata.battle.combat_mechanics import missile_accuracy_parameters, missile_hit_chance
from badata.battle.trajectory_preview import (
    BALLISTIC_MISSILE, BOMB_TYPES, DEFAULT_GRAVITY, DIRECT, MISSILE_TYPES,
    PROFILE_APEX_RATIOS, PROFILE_TYPES, ammo_number, ballistic_missile_preview,
    direct_preview, dispersion_slopes, guided_game_preview, profile_preview,
)


@dataclass(frozen=True)
class ProjectileShot:
    flight_time: float        # seconds from release, excluding aim time
    miss_distance: float      # game metres; zero is a direct hit
    hit_chance: float | None  # neutral seeker probability, not geometric odds
    downrange_error: float = 0.0  # positive shifts impact away from the shooter
    ground_offset: tuple[float, float] | None = None  # raw lateral/downrange scatter
    spatial: bool = False  # Raw scatter is unresolved; the duel uses a trajectory.

    def impact_offset(self, squad_width=None):
        """Resolve the sampled point against the squad's current square ground projection."""
        if squad_width is None or self.ground_offset is None:
            return self.miss_distance, self.downrange_error
        lateral, depth = self.ground_offset
        half_width = squad_width / 2
        if abs(lateral) <= half_width and abs(depth) <= half_width:
            return 0.0, 0.0
        return math.hypot(lateral, depth), depth


# Not a native hitbox: one common footprint for geometry-only point targets.
_DIRECT_HIT_RADIUS = 1.0
_CRUISE = 200


@lru_cache(maxsize=1)
def _default_settings():
    # The shot API has no profile input. Use the bundled default, not a UI state.
    path = Path(__file__).resolve().parents[2] / "unity_resource_data" / "unit_common_configs.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["configs"]["BattleSystemSettings"]["fields"]
    except (OSError, ValueError, KeyError):
        return {}


def _straight_time(ammo, distance, *, use_engine):
    """Fallback estimate with ignition, capped acceleration and constant coast."""
    # The launch sample has already reached zero cumulative travel, even
    # when the projectile is stationary until engine ignition.
    if distance == 0:
        return 0.0
    speed = max(0.0, ammo_number(ammo, "MuzzleVelocity"))
    limit = max(0.0, ammo_number(ammo, "MaxSpeed"))
    if not use_engine or not limit:
        speed = speed or limit
        return distance / speed if speed else 0.0
    acceleration = max(0.0, ammo_number(ammo, "Acceleration"))
    burn = max(0.0, ammo_number(ammo, "BurnTime"))
    if not speed and (not acceleration or not burn):
        return distance / limit
    delay = max(0.0, ammo_number(ammo, "MainEngineIgnitionDelay"))
    before = speed * delay
    if speed and distance <= before:
        return distance / speed
    distance -= before
    ramp = min(burn, max(0.0, limit - speed) / acceleration) if acceleration else 0.0
    final_speed = speed + acceleration * ramp
    ramp_distance = (speed + final_speed) * ramp / 2
    if ramp and distance <= ramp_distance:
        # Stable inverse of x = v*t + a*t²/2.
        return delay + 2 * distance / (speed + math.sqrt(speed * speed + 2 * acceleration * distance))
    return delay + ramp + (distance - ramp_distance) / final_speed


def _flight_time(ammo, distance):
    if not distance:
        return 0.0
    kind = ammo.get("TrajectoryType")
    speed = ammo_number(ammo, "MuzzleVelocity")
    if kind == DIRECT and speed > 0:
        gravity = ammo_number(_default_settings(), "G") or DEFAULT_GRAVITY
        preview = direct_preview(distance, 0.0, speed, gravity)
        if preview is not None:
            return preview.seconds
    elif kind in PROFILE_TYPES:
        # Preview's visual apex is a stand-in for unavailable native curves.
        points = profile_preview(distance, 0.0, distance * PROFILE_APEX_RATIOS[kind]).points
        distance = math.fsum(math.dist(a, b) for a, b in zip(points, points[1:]))
    elif kind == BALLISTIC_MISSILE:
        preview = ballistic_missile_preview(
            distance, ammo_number(_default_settings(), "BALLISTIC_MISSILES_APOAPSIS") or 2500.0,
            muzzle_speed=speed, acceleration=ammo_number(ammo, "Acceleration"),
            max_speed=ammo_number(ammo, "MaxSpeed"), burn_time=ammo_number(ammo, "BurnTime"),
            reach_target=True,
        )
        if preview and preview.seconds is not None:
            return preview.seconds
    elif kind in MISSILE_TYPES:
        point_target = not ammo_number(ammo, "Seeker")
        preview, _ = guided_game_preview(
            ammo, _default_settings(), distance, 0.0,
            point_target=point_target, signed_distance=True,
            effective_range=max(0.0, ammo_number(ammo, "GroundRange")) or distance,
        )
        # A timeout, exhaustion or zero-duration fuse event is not a nominal
        # transit time. Use the speed-only approximation in those cases.
        tolerance = max(1.0, ammo_number(ammo, "RadioFuseDistance"))
        if preview and preview.seconds and math.dist(preview.points[-1], (distance, 0.0)) <= tolerance:
            return preview.seconds
    # Bombs lack release altitude/carrier speed; data without usable speed is
    # instant. Impossible direct low arcs also fall back to travel at speed.
    return _straight_time(ammo, distance, use_engine=kind in MISSILE_TYPES or kind in PROFILE_TYPES)


def projectile_shot(ammo: Mapping, distance: float, rng: Random, *, accuracy_factor=1.0,
                    dispersion_factor=1.0, squad_target=False, spatial=False, seeker_chance=None) -> ProjectileShot:
    """Estimate one shot using only the supplied RNG and a nonnegative range.

    Usable seeker odds are rolled once with the shooter's morale factor. A failed roll
    scatters uniformly over the area of a surrogate annulus (1 m to twice the
    health splash radius, with 2 m minimum outer radius); real diversion data
    is unavailable. SEAD/laser seeker IDs skip generic odds and default direct.

    Direct fire samples the game's two-component diamond. Its raw offsets
    encode launch-direction offsets scaled by range; other records use an
    ellipse. Cruise coordinate offsets are already in metres. Miss
    distances within the 1 m footprint count as direct hits for point targets.
    For squads, retain the offsets for collision at impact. Missing scatter
    defaults direct. None means no explicit seeker probability was used.
    """
    if not math.isfinite(distance) or distance < 0:
        raise ValueError("distance must be finite and nonnegative")
    kind = ammo.get("TrajectoryType")
    spatial = bool(spatial and kind)
    flight = 0.0 if spatial else _flight_time(ammo, distance)
    squad_target = squad_target or spatial

    def sample(offset=0.0, chance=None, depth=0.0, raw=None):
        return ProjectileShot(flight, offset, chance, depth, raw, spatial)
    seeker = ammo_number(ammo, "Seeker")
    accuracy = missile_accuracy_parameters(ammo) if kind not in BOMB_TYPES and seeker > 0 else None
    if accuracy is not None and all(isinstance(value, (int, float)) and math.isfinite(value) for value in accuracy):
        chance = (min(1.0, max(0.0, missile_hit_chance(*accuracy, stress=accuracy_factor)))
                  if seeker_chance is None else seeker_chance(*accuracy, seeker))
        if rng.random() < chance:
            return sample(chance=chance)
        outer_radius = 2 * max(1.0, ammo_number(ammo, "HealthAOERadius"))
        fraction = rng.random()
        radius = math.hypot(math.sqrt(1 - fraction), outer_radius * math.sqrt(fraction))
        angle = math.tau * rng.random()
        depth = radius * math.sin(angle)
        return sample(radius, chance, depth, (radius * math.cos(angle), depth) if spatial else None)
    if seeker > 0 or not distance:
        # No baseline odds for unsupported seekers; these are not geometric
        # scales. At zero range there is no aim direction for ground scatter.
        return sample()
    if kind == _CRUISE:
        lateral = max(0.0, ammo_number(ammo, "DispersionHorizontalRadius"))
        depth = max(0.0, ammo_number(ammo, "DispersionVerticalRadius"))
    else:
        lateral, depth = (slope * distance for slope in dispersion_slopes(ammo, distance))
    lateral *= dispersion_factor
    depth *= dispersion_factor
    if not max(lateral, depth) or (not squad_target and max(lateral, depth) <= _DIRECT_HIT_RADIUS):
        return sample()
    if kind == DIRECT:
        # AddBallisticDeviation draws one axis first, then bounds the second
        # by the remaining diamond width (the game truncates in thousandths).
        x = 2 * rng.random() - 1
        y = (2 * rng.random() - 1) * (1 - int(abs(x) * 1000) / 1000)
        crossrange, downrange = lateral * x, depth * y
    else:
        radius = math.sqrt(rng.random())
        angle = math.tau * rng.random()
        downrange = depth * radius * math.sin(angle)
        crossrange = lateral * radius * math.cos(angle)
    miss = math.hypot(crossrange, downrange)
    if squad_target:
        return sample(miss, depth=downrange, raw=(crossrange, downrange))
    if miss <= _DIRECT_HIT_RADIUS:
        return sample()
    return sample(miss, depth=downrange)


def _direct_path(start, end, preview, speed, gravity, ground, spread):
    distance, dz = preview.target
    nominal_time = preview.seconds
    forward = ((end[0] - start[0]) / distance, (end[1] - start[1]) / distance)
    vx = distance / nominal_time
    vz = dz / nominal_time + gravity * nominal_time / 2
    # Add the orthogonal deviations to the nominal direction, not to a new aim point.
    lateral, vertical = (offset / distance for offset in spread)
    horizontal = vx - vertical * vz
    cross = lateral * speed
    up = vz + vertical * vx
    normalize = speed / math.hypot(horizontal, cross, up)
    dx = (forward[0] * horizontal + forward[1] * cross) * normalize
    dy = (forward[1] * horizontal - forward[0] * cross) * normalize
    up *= normalize
    height = start[2] - ground
    disc = up * up + 2 * gravity * height
    landing = None
    if gravity > 0 and disc >= 0:
        root = math.sqrt(disc)
        time = 2 * height / (root - up) if up < 0 and height > 0 else (up + root) / gravity
        if time >= 0:
            landing = time
    elif height >= 0 and up < 0:
        landing = -height / up
    # No downward intersection with the target-region plane: retain the nominal horizon.
    duration = nominal_time if landing is None else landing
    times = [duration * i / 160 for i in range(161)] if duration else [0.0, 0.0]
    # Keep the aim timescale sampled even for a nearly level round that lands far beyond it.
    if 0 < nominal_time < duration:
        times = sorted(set(times) | set(preview.times))
    points = [(t, (start[0] + dx * t, start[1] + dy * t, start[2] + (up - gravity * t / 2) * t))
              for t in times]
    if landing is not None:
        t, (x, y, _) = points[-1]
        points[-1] = (t, (x, y, ground))
    return tuple(points)


def spatial_path(ammo, start: Point, end: Point, settings=None, *, ground=None, spread=(0.0, 0.0)):
    """Time-stamped 3D path; direct rounds can continue to the target-region ground plane."""
    settings = settings or _default_settings()
    horizontal = math.hypot(end[0] - start[0], end[1] - start[1])
    dz = end[2] - start[2]
    kind = ammo.get('TrajectoryType')
    speed = ammo_number(ammo, 'MuzzleVelocity')
    preview = None
    if horizontal > 0:
        if kind == DIRECT:
            gravity = ammo_number(settings, 'G') or DEFAULT_GRAVITY
            preview = direct_preview(horizontal, dz, speed, gravity)
            if preview and ground is not None:
                return _direct_path(start, end, preview, speed, gravity, ground, spread)
        elif kind in PROFILE_TYPES:
            preview = profile_preview(horizontal, dz, horizontal * PROFILE_APEX_RATIOS[kind])
        elif kind == BALLISTIC_MISSILE:
            preview = ballistic_missile_preview(
                horizontal, ammo_number(settings, 'BALLISTIC_MISSILES_APOAPSIS') or 2500.0,
                muzzle_speed=speed, acceleration=ammo_number(ammo, 'Acceleration'),
                max_speed=ammo_number(ammo, 'MaxSpeed'), burn_time=ammo_number(ammo, 'BurnTime'),
                reach_target=True)
        elif kind in MISSILE_TYPES:
            candidate, _ = guided_game_preview(
                ammo, settings, horizontal, dz, point_target=not ammo_number(ammo, 'Seeker'),
                signed_distance=True, effective_range=ammo_number(ammo, 'GroundRange') or horizontal)
            if candidate and candidate.seconds and math.dist(candidate.points[-1], (horizontal, dz)) <= max(
                    1.0, ammo_number(ammo, 'RadioFuseDistance')):
                preview = candidate
    if not preview:
        time = _straight_time(ammo, math.dist(start, end), use_engine=kind in MISSILE_TYPES or kind in PROFILE_TYPES)
        return ((0.0, start), (time, end))
    points = list(preview.points)
    # The ballistic profile is relative to its launch level: add the scene elevation chord.
    if kind == BALLISTIC_MISSILE:
        points = [(x, z + x / horizontal * dz) for x, z in points]
    times = preview.times
    if not times:
        lengths = [0.0]
        for a, b in zip(points, points[1:]):
            lengths.append(lengths[-1] + math.dist(a, b))
        times = [_straight_time(ammo, d, use_engine=True) for d in lengths]
    def world(x, z):
        pos = mix(start, end, x / horizontal)
        return pos[0], pos[1], start[2] + z
    return tuple((t, world(x, z)) for t, (x, z) in zip(times, points))


def splash_factor(ammo: Mapping, distance: float, radius_field: str = "HealthAOERadius") -> float:
    """Linear unit AOE multiplier from effective blast distance (not centre distance)."""
    radius = ammo_number(ammo, radius_field)
    if not math.isfinite(distance) or not 0 <= distance < radius:
        return 0.0
    return 1.0 if ammo.get("NoDamageFalloff") else 1.0 - distance / radius
