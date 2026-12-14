"""Verified scalar subroutines from Broken Arrow Steam build 27085931.

These operate on native component-clock inputs, not replay ZIP timestamps.
They do not select transforms, infer clock state, or drive the replay cursor.
"""
from math import isfinite
from struct import Struct


_FLOAT32 = Struct('<f')


def _finite_f32(value: float) -> float:
    try:
        value = _FLOAT32.unpack(_FLOAT32.pack(value))[0]
    except OverflowError as exc:
        raise ValueError('Expected a finite float32 component value') from exc
    if not isfinite(value):
        raise ValueError('Expected a finite float32 component value')
    return value


def native_frame_time(time_factor: float, configured_hz: int | None) -> float:
    """Extract the timing arithmetic at 0x6FF0AF–0x6FF119.

    None means only the innermost rate-config object is absent; the outer
    object chain must already be resolved. A present rate is an unsigned byte.
    """
    factor = _finite_f32(time_factor)  # NetworkEntityComponent +0xF8
    if factor <= 0:
        raise ValueError('Component time factor must be positive')
    if configured_hz is not None and (type(configured_hz) is not int or not 0 <= configured_hz <= 255):
        raise ValueError('Configured frequency must be an unsigned byte or None')
    # At zero the client loads 0.05f; at 20 Hz the reciprocal gives the same bits.
    period = _finite_f32(1.0 / (configured_hz or 20))
    return _finite_f32(period * factor)


def native_clock_step(component_time: float, lerp_time: float, time_factor: float,
                      elapsed_time: float, unity_delta_time: float,
                      configured_hz: int | None) -> tuple[float, float, float, float]:
    """Return (delta, simulation time, simulation scale, lerp time) after Update.

    Models 0x6FEE26–0x6FEF05 for finite prior state and finite arithmetic
    results; assumes the repeated Unity deltaTime reads return one value.
    The caller supplies the native elapsedTime, not a replay record interval.
    """
    delta = _FLOAT32.unpack(_FLOAT32.pack(elapsed_time))[0]
    unity_delta = _FLOAT32.unpack(_FLOAT32.pack(unity_delta_time))[0]
    delta = max(delta, 0.0) if isfinite(delta) else 0.0
    factor = _finite_f32(time_factor)
    if isfinite(unity_delta) and unity_delta > 0:
        factor = max(_finite_f32(0.0001), _finite_f32(delta / unity_delta))
    frame_time = native_frame_time(factor, configured_hz)
    if frame_time <= 0:
        raise ValueError('Component frame time underflows float32')
    simulation_time = _finite_f32(_finite_f32(component_time) + delta)
    lerp_time = _finite_f32(_finite_f32(lerp_time) + _finite_f32(delta / frame_time))
    return delta, simulation_time, factor, lerp_time


def native_prepare_interval(component_time: float, anchor_time: float,
                            time_factor: float, configured_hz: int | None, *,
                            previous_server_ms: int, incoming_server_ms: int) -> float:
    """Internal PrepareExtrapolation interval at 0x6FE55D–0x6FE5BA.

    Server inputs are uint32 bit patterns already selected by the caller;
    they are not archive record times. This does not select the native branch.
    """
    for stamp in (previous_server_ms, incoming_server_ms):
        if type(stamp) is not int or not 0 <= stamp <= 0xffffffff:
            raise ValueError('Expected an unsigned 32-bit server timestamp')
    elapsed = max(0.0, _finite_f32(_finite_f32(component_time) - _finite_f32(anchor_time)))
    frame_time = native_frame_time(time_factor, configured_hz)
    if previous_server_ms and incoming_server_ms:
        delta = (incoming_server_ms - previous_server_ms) & 0xffffffff
        if 0 < delta < 0x80000000:
            seconds = _finite_f32(_finite_f32(delta) * _finite_f32(0.001))
            return _finite_f32(seconds * _finite_f32(time_factor))
    return max(elapsed, frame_time)


def native_position_correction_weight(component_time: float, anchor_time: float,
                                      time_factor: float, configured_hz: int | None) -> float:
    """Extract the clamped float32 weight at 0x6FCF66–0x6FCFDB.

    Times are the component fields +0xF4 and +0x40. This is only the stored
    position correction's fade weight: a later branch can override it with 1
    or bypass the correction altogether. No native clock inputs are inferred.
    """
    current = _finite_f32(component_time)
    anchor = _finite_f32(anchor_time)
    elapsed = max(0.0, _finite_f32(current - anchor))
    factor = _finite_f32(time_factor)
    frame_time = native_frame_time(factor, configured_hz)
    window = max(_finite_f32(0.5 * factor), _finite_f32(5.0 * frame_time))
    if window <= 0:
        raise ValueError('Component correction window underflows float32')
    numerator = _finite_f32(_finite_f32(window + window) - elapsed)
    weight = _finite_f32(numerator / window)
    return min(max(weight, 0.0), 1.0)
