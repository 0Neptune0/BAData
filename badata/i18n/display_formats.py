"""Presentation-only formats. Never use these strings for persistence or sorting."""


def replay_time(ms, *, precision=True):
    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    clock = f'{hours:02d}:{minutes:02d}:{seconds:02d}'
    return f'{clock}.{millis:03d}' if precision else clock


def metric_number(value):
    if value is None:
        return '—'
    if abs(value) >= 1000:
        text = f'{abs(value):,.3f}'.rstrip('0').rstrip('.')
    else:
        text = f'{abs(value):.6g}'
    return '−' + text if value < 0 else text


def metric_change(value):
    return ('+' if value > 0 else '') + metric_number(value)
