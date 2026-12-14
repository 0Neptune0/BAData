"""Side-view previews for Broken Arrow ammunition records (not the game solver)."""

from bisect import bisect_right
from dataclasses import dataclass, replace
from functools import lru_cache
import math


DIRECT = 10
PROFILE_TYPES = frozenset({20, 30, 40})
BALLISTIC_MISSILE = 300
STRIKE_OFFSET_TYPES = frozenset({200, BALLISTIC_MISSILE})
MISSILE_TYPES = frozenset({100, 110, 120}) | STRIKE_OFFSET_TYPES
HIGH_DRAG_BOMB = 410
BOMB_TYPES = frozenset({400, HIGH_DRAG_BOMB})
SUPPORTED_TYPES = {DIRECT} | PROFILE_TYPES | MISSILE_TYPES | BOMB_TYPES
DEFAULT_GRAVITY = 70.0  # Verified default game profile; effective multiplier may vary.

# Display-only apex heights at the selected distance, not values from the game.
PROFILE_APEX_RATIOS = {20: 0.22, 30: 0.55, 40: 0.28}


@dataclass(frozen=True)
class Preview:
    points: tuple[tuple[float, float], ...]  # horizontal distance, height relative to launch
    seconds: float | None = None
    times: tuple[float, ...] = ()
    terminal_start: int | None = None
    speeds: tuple[float, ...] = ()
    powered_length: float | None = None
    target: tuple[float, float] | None = None  # Configured aim point at launch.
    target_radial_speed: float = 0.0  # Positive when the target is receding.
    dispersion_guides: tuple[tuple[tuple[float, float], ...], ...] = ()
    proximity_triggered: bool = False
    closest_separation: float | None = None

    def speed_at(self, progress):
        if not self.speeds:
            return None
        t = max(self.times[0], min(1.0, max(0.0, progress)) * self.times[-1])
        i = max(0, bisect_right(self.times, t) - 1)
        if i == len(self.times) - 1:
            return self.speeds[i]
        fraction = (t - self.times[i]) / (self.times[i + 1] - self.times[i])
        return self.speeds[i] + fraction * (self.speeds[i + 1] - self.speeds[i])

    def position(self, progress):
        progress = min(1.0, max(0.0, progress))
        if progress >= 1:
            return self.points[len(self.times) - 1] if self.times else self.points[-1]
        if self.times:
            t = max(self.times[0], progress * self.times[-1])
            i = max(0, bisect_right(self.times, t) - 1)
            if i == len(self.times) - 1:
                return self.points[i]
            f = (t - self.times[i]) / (self.times[i + 1] - self.times[i])
        else:
            if self.terminal_start is not None:
                end = self.points[self.terminal_start][0]
                x = progress * self.points[-1][0]
                if x >= end:
                    return x, height_at_distance(self.points[-2:], x)
                progress = x / end * self.terminal_start / (len(self.points) - 1)
            index = progress * (len(self.points) - 1)
            i = int(index)
            if i == len(self.points) - 1:
                return self.points[i]
            f = index - i
        a, b = self.points[i], self.points[i + 1]
        return tuple(x + (y - x) * f for x, y in zip(a, b))


def projectile_target_mask(ammo):
    """Target class created for targetable projectile entities in Broken Arrow."""
    if ammo.get("CanBeTargeted") is not True:
        return 0
    return {200: 0x200, 300: 0x400}.get(ammo.get("TrajectoryType"),
                                        0x100 if ammo.get("Seeker") == 200 else 0x80)


def projectile_altitude_band(ammo):
    """Fixed game engagement band assigned when the projectile becomes targetable."""
    kind = ammo.get("TrajectoryType")
    if kind == BALLISTIC_MISSILE:
        return "high"
    # The native spawn code uses the signed integer remainder of LoftHeight.
    loft = int(ammo_number(ammo, "LoftHeight"))
    return "high" if kind == 200 and loft >= 0 and loft % 10 >= 5 else "low"


def projectile_engagement_range(interceptor, incoming, settings, radar):
    from badata.catalog.configuration import projectile_search_ceiling, shooting_range

    band = projectile_altitude_band(incoming)
    projectile = "sead" if incoming.get("Seeker") == 200 else "other"
    maximum = shooting_range(interceptor, band, radar, projectile, settings)
    ceiling = projectile_search_ceiling(interceptor, radar, settings)
    if maximum is not None and ceiling is not None:
        maximum = min(maximum, ceiling)
    return band, max(0.0, ammo_number(interceptor, "MinimalRange")), maximum


def interception_targets(interceptor, records):
    mask = interceptor.get("TargetType") or 0
    return sorted((ammo for ammo in records if ammo.get("TrajectoryType") in MISSILE_TYPES
                   and projectile_target_mask(ammo) & mask),
                  key=lambda ammo: (ammo.get("HUDName") or ammo.get("Name") or "", ammo.get("Id", 0)))


def missile_target_options(ammo, *, include_point=False):
    mask = ammo.get("TargetType")
    if type(mask) is not int or mask <= 0:
        return ()
    categories = (("坐标目标", "ground", 1),) if include_point else ()
    categories += (("地面目标", "ground", 6), ("水面目标", "ground", 32),
                   ("低空目标", "low", 24), ("高空目标", "high", 16))
    return tuple((label, band, flags == 1) for label, band, flags in categories if mask & flags)


def cruise_dive_distance(speed, turn_rate, pitch, height, dive_angle):
    """Flat-scene inputs to the game's CalculateCruiseDiveStartDistance helper (radians)."""
    if speed <= 0 or turn_rate <= 0 or dive_angle <= 0:
        return 0.0
    radius = speed / turn_rate
    # The game negates its down-positive pitch; this viewer already uses up-positive.
    drop = radius * (math.cos(pitch) - math.cos(dive_angle))
    if drop <= height:
        straight = (height - drop) / math.atan(dive_angle)
    else:
        cosine = 1 - max(0, height + radius * (1 - math.cos(pitch))) / radius
        dive_angle = math.acos(max(-1, min(1, cosine)))
        straight = 0.0
    return straight + radius * (math.sin(dive_angle) + math.sin(pitch))


def loft_switch_distance(ammo, settings, effective_range):
    """Launch-time horizontal threshold for the game's non-cruise loft branch."""
    key = "LOFT_GOING_STRAIGHT_DISTANCE_PROPORTION"
    if ammo.get("TrajectoryType") in (100, 110, 120) and ammo_number(ammo, "LoftAngle") > 0 and key in settings:
        return effective_range * ammo_number(settings, key)
    return None


def guided_game_preview(ammo, settings, distance, height, *, pitch=0, carrier=0,
                        radial_speed=0, support=True, point_target=False, effective_range=0,
                        vertical_launch=False, launch_height=0.0, moving_target=None, time_limit=None,
                        signed_distance=False, initial_speed=None):
    """Deterministic Broken Arrow scenario estimate; not a port of the native solver."""
    value = lambda key: ammo_number(ammo, key)
    kind, seeker = ammo.get("TrajectoryType"), ammo.get("Seeker") or 0
    if kind not in (100, 110, 120, 200) or (distance <= 0 and moving_target is None):
        return None, "当前场景缺少可用的发动机或目标参数"
    maximum, acceleration = value("MaxSpeed"), max(0, value("Acceleration"))
    mount_angle = math.radians(pitch)
    angle = math.pi / 2 if vertical_launch else mount_angle
    speed = (max(0, value("MuzzleVelocity") + carrier * math.cos(mount_angle))
             if initial_speed is None else max(0, initial_speed))
    burn, ignition = max(0, value("BurnTime")), max(0, value("MainEngineIgnitionDelay"))
    if maximum <= 0 or (speed == 0 and (acceleration == 0 or burn == 0)):
        return None, "当前场景缺少可用的发动机或目标参数"
    gravity = max(0, ammo_number(settings, "MISSILE_GRAVITY_ACCELERATION_BEFORE_MOTOR_ACTIVATION"))
    coast = maximum * max(0, ammo_number(settings, "MISSILE_DECELERATION_PROPORTION"))
    cruise = kind == 200
    cruise_height = max(0, value("LoftHeight")) or ammo_number(settings, "CRUISE_MISSILE_TARGET_HEIGHT")
    dive_angle = math.radians(max(0, value("LoftAngle")) or ammo_number(settings, "CRUISE_MISSILE_DIVE_ANGLE"))
    # In this flat scene the target ground level defines terrain for point attacks.
    terrain = height if point_target else -launch_height
    loft_angle = math.radians(value("LoftAngle"))
    loft_height = value("LoftHeight")
    loft_threshold = loft_switch_distance(ammo, settings, effective_range)
    loft = loft_threshold is not None and distance >= loft_threshold
    initial_loft_offset = loft_angle - math.atan2(height, distance)
    cap = max(0, value("MaxSeekerDistance"))
    half_fov = math.radians(max(0, value("SeekerAngle")) / 2)
    need_support = not point_target and (seeker in (50, 100, 200, 300) or ammo.get("LaserGuided"))
    tracking = False
    acquired = False
    diving = False
    x = y = traveled = time = 0.0
    points = [(0.0, 0.0)]
    times = [0.0]
    speeds = [speed]
    powered_length = 0.0
    fuse_radius = projectile_fuse_radius(ammo) if moving_target else 0.0
    proximity_triggered = False
    closest_separation = None
    result = "达到推算时限"
    for _ in range(6000):
        dt = 0.02
        powered = time + 1e-9 >= ignition
        if not powered:
            dt = min(dt, ignition - time)
        if time_limit is not None:
            dt = min(dt, time_limit - time)
            if dt <= 1e-9:
                result = "来袭弹预览结束前未相遇"
                break
        tx, ty = moving_target(time) if moving_target else (distance + radial_speed * time, height)
        dx, dy = tx - x, ty - y
        separation = math.hypot(dx, dy)
        bearing = math.atan2(dy, dx)
        def angle_delta(desired):
            return math.remainder(desired - angle, math.tau)
        loft_offset = 0.0
        if loft and loft_height == 0:
            total = separation + abs(x)
            if total:
                loft_offset = initial_loft_offset * separation / total
        in_view = abs(angle_delta(bearing + loft_offset)) <= half_fov or not half_fov
        in_range = separation <= cap or not cap
        ready = time >= max(0, value("AimStartDelay"))
        if point_target or seeker == 0:
            tracking = ready and (support or not need_support)
        elif ready:
            gate = in_view and in_range
            may_acquire = tracking or not acquired or ammo.get("CanReaquire")
            tracking = gate and may_acquire and (support or not need_support)
            acquired |= bool(tracking)
        steering = tracking
        # Staged seeker: nominal initial cue before terminal acquisition.
        staged = seeker == 50 and not point_target
        if (staged or vertical_launch) and not acquired and not tracking:
            steering = ready and (support or not need_support)
        if steering and not (vertical_launch and time == 0):
            lead = 0.0
            if not moving_target and kind in (110, 120):
                lead = separation / max(1.0, speed, maximum * 0.25)
                if kind == 110:
                    start = ammo_number(settings, "START_LEAD_MISSILE_SPEED_PROPORTION")
                    full = ammo_number(settings, "FULL_LEAD_MISSILE_SPEED_PROPORTION")
                    weight = min(1.0, max(0.0, (speed / maximum - start) / (full - start))) if full > start else 1.0
                    lead *= weight
            # Do not use a prerecorded incoming path as a future aim point:
            # the lookahead can jump to its clamped ground-impact endpoint.
            desired = bearing if moving_target else math.atan2(dy, dx + radial_speed * lead)
            if cruise and cruise_height > 0:
                level = terrain + cruise_height
                turn = math.radians(max(0, value("RotationSpeed")))
                threshold = cruise_dive_distance(speed, turn, angle, y - height, dive_angle)
                diving |= threshold > 0 and abs(dx) <= threshold
                if not diving:
                    desired = math.atan2(level - y, max(1, speed))
            elif loft and loft_height == 0:
                desired = bearing + loft_offset
            elif loft:
                level = max(0, height) + loft_height
                turn = math.radians(max(1, value("RotationSpeed")))
                if dx > max(0, level - height) + speed / turn:
                    desired = min(loft_angle, math.atan2(level - y, max(1, speed)))
            step = math.radians(max(0, value("RotationSpeed" if powered else "PreEgnitionRotationSpeed"))) * dt
            angle += max(-step, min(step, angle_delta(desired)))
        vx, vy = speed * math.cos(angle), speed * math.sin(angle)
        burning = powered and time < ignition + burn - 1e-9
        if powered:
            if burning:
                dt = min(dt, ignition + burn - time)
                speed += min(max(0, maximum - speed), acceleration * dt)
            else:
                speed = max(0, speed - coast * dt)
            vx, vy = speed * math.cos(angle), speed * math.sin(angle)
        elif speed > 0:
            vy -= gravity * dt
            speed, angle = math.hypot(vx, vy), math.atan2(vy, vx)
        # Closest point over this step relative to the moving game target.
        if moving_target:
            nx, ny = moving_target(time + dt)
            rx, ry = vx * dt - (nx - tx), vy * dt - (ny - ty)
        else:
            rx, ry = (vx - radial_speed) * dt, vy * dt
        denominator = rx * rx + ry * ry
        projection = (dx * rx + dy * ry) / denominator if denominator else 0.0
        fraction = min(1.0, max(0.0, projection))
        gap = math.hypot(dx - rx * fraction, dy - ry * fraction)
        # Preserve the ordinary preview's endpoint tolerance separately.
        radius = (fuse_radius or 1.0) if moving_target else max(1.0, value("RadioFuseDistance"))
        close = gap <= radius
        if fuse_radius:
            # A step that ends while still closing only establishes a lower gap
            # so far. Trigger when the relative motion reaches/passes its minimum.
            close = close and denominator > 0 and projection <= 1.0
            proximity_triggered = close
        if moving_target:
            closest_separation = gap if closest_separation is None else min(closest_separation, gap)
        used = dt * fraction if close else dt
        x, y = x + vx * used, y + vy * used
        traveled += abs(vx * used)
        time += used
        points.append((x if signed_distance or moving_target else traveled, y))
        times.append(time)
        speeds.append(speed)
        if burning:
            powered_length += speed * used
        if close:
            result = "预计近炸触发（不代表击落）" if proximity_triggered else "进入目标邻域（不代表命中）"
            break
        if powered and speed == 0 and not burning:
            result = "速度耗尽"
            break
    return Preview(tuple(points), time, tuple(times), speeds=tuple(speeds), powered_length=powered_length,
                   target=(distance, height), target_radial_speed=radial_speed,
                   proximity_triggered=proximity_triggered, closest_separation=closest_separation), result


def interception_preview(interceptor, incoming, settings, distance, height, launch_height, *, radar,
                         pitch=None, carrier=0, support=True, vertical_launch=False,
                         incoming_initial_speed=None, interceptor_initial_speed=None, strike_offset=0.0,
                         aim_delay=0.0):
    """Broken Arrow side-view scene; strike_offset is signed relative to the interceptor."""

    kind = incoming.get("TrajectoryType")
    if kind not in MISSILE_TYPES or not (projectile_target_mask(incoming) & (interceptor.get("TargetType") or 0)):
        return None, None, None, "当前防空弹药不能以该弹体为目标"
    strike_offset = strike_offset if kind in STRIKE_OFFSET_TYPES else 0.0
    direction = 1 if strike_offset > distance else -1
    flight_distance = abs(strike_offset - distance)
    if not math.isfinite(flight_distance) or flight_distance <= 0:
        return None, None, None, "来袭弹发射点与打击点的水平距离须大于零"
    if kind == BALLISTIC_MISSILE:
        threat = ballistic_missile_preview(
            flight_distance, ammo_number(settings, "BALLISTIC_MISSILES_APOAPSIS"),
            muzzle_speed=(ammo_number(incoming, "MuzzleVelocity") if incoming_initial_speed is None
                          else incoming_initial_speed), acceleration=ammo_number(incoming, "Acceleration"),
            max_speed=ammo_number(incoming, "MaxSpeed"), burn_time=ammo_number(incoming, "BurnTime"),
            reach_target=True)
    else:
        threat, _ = guided_game_preview(incoming, settings, flight_distance, -(height + launch_height),
                                       point_target=True, launch_height=height + launch_height,
                                       signed_distance=True, initial_speed=incoming_initial_speed)
    if not threat or not threat.seconds:
        return None, None, None, "来袭弹缺少可用的定时轨迹"
    threat = replace(threat, points=tuple(
        (distance + direction * x,
         height + y - (height + launch_height) * x / flight_distance if kind == BALLISTIC_MISSILE else height + y)
        for x, y in threat.points), target=None)
    if radar is None:
        return threat, None, None, "弹体自动接战要求雷达开启"
    _, minimum, maximum = projectile_engagement_range(interceptor, incoming, settings, radar)
    progress_window = None
    if kind == BALLISTIC_MISSILE:
        progress_window = (settings.get("INTERCEPTION_MINIMAL_TRAJECTORY_PROPORTION"),
                           settings.get("INTERCEPTION_MAXIMAL_TRAJECTORY_PROPROTION"))
    if maximum is None or (progress_window is not None and None in progress_window):
        return threat, None, None, "当前档案缺少弹体射程或拦截进度参数"
    times = threat.times
    samples = times
    if kind == BALLISTIC_MISSILE:
        steps = min(6000, math.ceil(threat.seconds / 0.02))
        samples = sorted(set(times) | {threat.seconds * i / steps for i in range(steps)})
    def eligible(x, y):
        if not minimum <= math.hypot(x, y) <= maximum:
            return False
        if progress_window is not None:
            progress = min(1.0, max(0.0, direction * (x - distance) / flight_distance))
            return progress_window[0] <= progress <= progress_window[1]
        return True

    samples = list(samples)
    aim_ready = None
    began_aiming = False
    aim_delay = max(0.0, aim_delay)
    for index, start in enumerate(samples):
        if start >= threat.seconds:
            break
        x, y = threat.position(start / threat.seconds)
        if not eligible(x, y):
            aim_ready = None
            continue
        if aim_ready is None:
            began_aiming = True
            aim_ready = start + aim_delay
            if start < aim_ready < threat.seconds:
                insert = bisect_right(samples, aim_ready, lo=index + 1)
                if samples[insert - 1] != aim_ready:
                    samples.insert(insert, aim_ready)
        if start < aim_ready:
            continue
        # Mirror the aiming plane for a threat that has crossed behind the launcher.
        side = -1 if x < 0 else 1

        def target_at(t):
            tx, ty = threat.position((start + t) / threat.seconds)
            return side * tx, ty

        # In auto mode an inclined launcher starts aimed at the launch-time
        # target, not at the horizon. Vertical launch retains its ejection heading.
        launch_pitch = pitch
        if launch_pitch is None:
            launch_pitch = 0.0 if vertical_launch else math.degrees(math.atan2(y, abs(x)))
        defense, reason = guided_game_preview(
            interceptor, settings, side * x, y, pitch=launch_pitch, carrier=carrier, support=support,
            effective_range=maximum, vertical_launch=vertical_launch, launch_height=launch_height,
            moving_target=target_at, signed_distance=True,
            time_limit=threat.seconds - start, initial_speed=interceptor_initial_speed)
        if defense is not None and side == -1:
            defense = replace(defense, points=tuple((-dx, dy) for dx, dy in defense.points), target=(x, y))
        if defense is None:
            return threat, None, None, reason
        finish = start + defense.seconds
        if defense.proximity_triggered or reason == "进入目标邻域（不代表命中）":
            i = bisect_right(times, finish - 1e-9)
            p = finish / threat.seconds
            threat = replace(threat, points=threat.points[:i] + (threat.position(p),),
                             times=times[:i] + (finish,), speeds=threat.speeds[:i] + (threat.speed_at(p),),
                             seconds=finish)
        defense = replace(defense, seconds=finish, times=tuple(t + start for t in defense.times))
        return threat, defense, start, reason
    if began_aiming and aim_delay:
        return threat, None, None, "来袭弹离开接战区间前未完成瞄准"
    return threat, None, None, "来袭弹未进入允许发射的区间"


def ammo_number(ammo, key):
    value = ammo.get(key)
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else 0.0


def projectile_fuse_radius(ammo):
    """Use the selected interceptor's game data, regardless of ammo ID or launcher."""
    return max(0.0, ammo_number(ammo, "RadioFuseDistance"))


def dispersion_slopes(ammo, ground_target_distance=None):
    """Unmodified game dispersion scales for geometric branches, not seeker odds."""
    horizontal = max(0.0, ammo_number(ammo, "DispersionHorizontalRadius"))
    vertical = max(0.0, ammo_number(ammo, "DispersionVerticalRadius"))
    reference = next((value for key in ("GroundRange", "LowAltRange", "HighAltRange")
                      if (value := ammo_number(ammo, key)) > 0), 1000.0)
    minimum = ammo_number(ammo, "DispersionMinimal")
    if minimum > 0 and ground_target_distance is not None:
        fraction = min(1.0, max(0.0, ground_target_distance / reference))
        if not fraction:
            return 0.0, 0.0
        reference *= fraction / (minimum + (1 - minimum) * fraction)
    return horizontal / reference, vertical / reference


def direct_dispersion_guides(preview, speed, gravity, vertical_slope):
    """Two side-plane extreme directions at the nominal horizontal target distance."""
    if not vertical_slope:
        return ()
    distance, height = preview.target
    time = preview.seconds
    pitch = math.atan2((height + gravity * time**2 / 2) / time, distance / time)
    offset = math.atan(vertical_slope)
    guides = []
    for angle in (pitch - offset, pitch + offset):
        if not -math.pi / 2 < angle < math.pi / 2:
            continue
        vx = speed * math.cos(angle)
        vy = speed * math.sin(angle)
        # Cap the displayed time at the nominal flight time; this is not an impact model.
        duration = min(time, distance / vx)
        steps = (duration * i / 160 for i in range(161))
        guides.append(tuple((min(distance, vx * t), (vy - 0.5 * gravity * t) * t) for t in steps))
    return tuple(guides)


@lru_cache(maxsize=128, typed=True)
def direct_preview(distance, target_height, speed, gravity):
    """Continuous low arc through a stationary target without scatter or drag."""
    if speed <= 0 or distance <= 0 or gravity < 0:
        return None
    # The low-root expression below avoids subtracting nearly equal values
    # for fast rounds, small gravity and level targets.
    scale = gravity / speed / speed
    disc = 1 - scale * (scale * distance**2 + 2 * target_height)
    if not math.isfinite(disc) or disc < 0:
        return None
    tangent = (scale * distance + 2 * target_height / distance) / (1 + math.sqrt(disc))
    horizontal_speed = speed / math.hypot(1, tangent)
    if horizontal_speed <= 0:
        return None
    flight_time = distance / horizontal_speed
    # A scan can sample nextafter(0, inf): a positive distance whose flight
    # time rounds to zero cannot support the time-based direct arc.
    if not math.isfinite(flight_time) or flight_time <= 0:
        return None
    bulge = gravity * flight_time**2 / 2
    # Evaluate as a height above the launch-to-target chord to preserve endpoints.
    steps = sorted({i / 160 for i in range(161)} | (
        {0.5 + target_height / (2 * bulge)} if bulge > abs(target_height) else set()))
    points = tuple((distance * u, u * target_height + bulge * u * (1 - u)) for u in steps)
    times = tuple(u * flight_time for u in steps)
    speeds = tuple(math.hypot(horizontal_speed, horizontal_speed * tangent - gravity * t) for t in times)
    return Preview(points, flight_time, times, speeds=speeds, powered_length=0.0,
                   target=(distance, target_height))


def profile_preview(distance, target_height, rise):
    """Illustrate an unavailable game profile with a user-set rise above the chord."""
    apex = 0.5
    points = []
    for i in range(161):
        u = i / 160
        phase = u / apex if u <= apex else (1 - u) / (1 - apex)
        height = rise * math.sin(math.pi / 2 * phase)
        points.append((distance * u, target_height * u + height))
    return Preview(tuple(points), target=(distance, target_height))


def ballistic_missile_preview(distance, apoapsis, *, terminal=False, muzzle_speed=0,
                              acceleration=0, max_speed=0, burn_time=0, reach_target=False):
    """Broken Arrow Type 300's sampled segment and optional display-only tangent."""
    if not (math.isfinite(distance) and distance > 0 and math.isfinite(apoapsis) and apoapsis > 0):
        return None
    step = distance / (2000 if reach_target else 2001)
    points = tuple((i * step, apoapsis * math.sin(math.pi * min(i, 2000 - i) / 2000))
                   for i in range(2001))
    times = speeds = ()
    powered_length = None
    if max_speed > 0 and (muzzle_speed > 0 or acceleration > 0 and burn_time > 0):
        projection = 1 / math.hypot(1, points[1][1] / step)
        # The game updates horizontal speed with the launch-angle projection, not local slope.
        initial = max(0, muzzle_speed) * projection
        rate = max(0, acceleration) * projection
        limit = max_speed * projection
        burn_time = max(0, burn_time)
        ramp_time = min(burn_time, max(0, limit - initial) / rate) if rate else 0.0
        ramp_end = initial + rate * ramp_time
        ramp_distance = (initial + ramp_end) * ramp_time / 2
        burn_distance = ramp_distance + ramp_end * (burn_time - ramp_time)
        lengths, sample_times, sample_speeds = [], [], []
        for i, (x, _) in enumerate(points):
            segment = min(i, len(points) - 2)
            dy = points[segment + 1][1] - points[segment][1]
            factor = math.hypot(1, dy / step)
            if x < ramp_distance:
                speed = math.sqrt(initial**2 + 2 * rate * x)
                elapsed = 2 * x / (initial + speed) if x else 0.0
            else:
                speed = ramp_end
                elapsed = ramp_time + (x - ramp_distance) / speed
            sample_times.append(elapsed)
            sample_speeds.append(speed * factor)
            if i < len(points) - 1:
                lengths.append(max(0, min(step, burn_distance - x)) * factor)
        times, speeds = tuple(sample_times), tuple(sample_speeds)
        powered_length = math.fsum(lengths)
    terminal_start = None
    if terminal:
        end, previous = points[-1], points[-2]
        slope = (end[1] - previous[1]) / step
        extent = 0.05 * distance
        terminal_start = len(points) - 1
        points += ((end[0] + extent, end[1] + slope * extent),)
    return Preview(points, times[-1] if times else None, times, terminal_start, speeds, powered_length,
                   target=(distance, 0.0))


def slant_range_boundaries(minimum, maximum):
    """Side section of the inclusive 3D range filter, as outer and inner arcs."""
    if not 0 <= minimum <= maximum or maximum <= 0:
        return (), ()

    def arc(radius):
        points = [(radius * math.cos(i * math.pi / 160), radius * math.sin(i * math.pi / 160))
                  for i in range(-79, 80)]
        return (0.0, -radius), *points, (0.0, radius)

    return arc(maximum), arc(minimum) if minimum else ()


def bomb_release_boundary(speed, effective_gravity, max_height, *, min_height=0):
    """BombingRun distance gate: (height, horizontal boundary), not a flight path.

    At zero solver angle, the game compares 2*h*v²/g to h²+d² with strict >.
    The boundary itself is excluded; other release conditions are not modeled.
    """
    if speed <= 0 or effective_gravity <= 0 or not 0 <= min_height <= max_height or max_height <= 0:
        return ()
    diameter = 2 * speed**2 / effective_gravity
    if min_height >= diameter:
        return ()
    end = min(diameter, max_height)
    heights = {min_height, end, max(min_height, min(end, diameter / 2))}
    heights.update(min_height + (end - min_height) * i / 160 for i in range(1, 160))
    points = tuple((h, math.sqrt(max(0, h * (diameter - h)))) for h in sorted(heights))
    return points + ((max_height, 0.0),) if end < max_height else points


def precision_bomb_boundary(ground_range, speed, gravity, max_height, *, min_height=0):
    """Positive-height slice of acquisition and real ballistic-solution constraints."""
    radius = ground_range - 5
    if radius <= 0 or speed <= 0 or gravity <= 0 or not 0 <= min_height <= max_height or min_height >= radius:
        return ()
    a = speed**2 / gravity
    end = min(max_height, radius)
    # Acquisition decreases with height; the real-angle limit increases with it.
    crossing = radius - a
    heights = {min_height, end}
    heights.update(min_height + (end - min_height) * i / 160 for i in range(1, 160))
    if min_height < crossing < end:
        heights.add(crossing)
    return tuple((h, math.sqrt(max(0, min(radius**2 - h*h, a * (a + 2*h))))) for h in sorted(heights))


def height_at_distance(points, distance):
    """Read the plotted line, not a separate model, for the cursor tooltip."""
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        if distance <= bx:
            return ay + (by - ay) * max(0.0, (distance - ax) / (bx - ax))
    return points[-1][1]
