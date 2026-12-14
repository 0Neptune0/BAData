"""Vehicle critical effects in Broken Arrow's default game configuration."""
from dataclasses import replace
from math import floor


def combat_modifiers(base, levels):
    optics, _, targeting, loading = levels
    if not (optics or targeting or loading):
        return base
    return replace(base, aim=base.aim * (1., 1.5, 2.)[optics],
                   dispersion=base.dispersion * (1., 1.15, 1.52)[targeting],
                   burst_gap=base.burst_gap * (1., 1.5, 2.)[loading],
                   reload=base.reload * (1., 1.5, 2.)[loading])


COMPONENTS = ('optics', 'mobility', 'targeting', 'loading')


def apply_critical_hit(levels, hp_loss_rate, ammo_multiplier, rng):
    """Apply one queued damage event; return the changed component indices."""
    candidates = [index for index, level in enumerate(levels) if level < 2]
    if not candidates:
        return ()
    guaranteed = floor(ammo_multiplier / 100)
    residue = ammo_multiplier - guaranteed * 100
    increments = guaranteed + (rng.random() <= .02 + residue * hp_loss_rate)
    changes = []
    while increments > 0 and candidates:
        index = rng.choice(candidates)
        if levels[index] == 1 and sum(level > 0 for level in levels) < 2:
            continue
        levels[index] += 1
        changes.append((index, levels[index]))
        increments -= 1
        if levels[index] == 2:
            candidates.remove(index)
    return tuple(changes)
