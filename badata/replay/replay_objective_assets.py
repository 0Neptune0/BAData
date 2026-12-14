"""Audited network objective geometry, keyed to exact replay archives."""
from math import cos, sin, tau

# Source: stock Suwalki_network.bascr, SHA-256
# 5c44531495db7a5653ae4662acf72d03265489750f9d50d9b7d265aed8f94443,
# objects.bam _type 15 records. The ten _uid values match the replay's
# checkpoint objective records. Coordinates are original Unity world X/Z.
_AUDITED_SHA256 = '7bee189cd9b3bab41916faf646ab8e7d50858828d6ca78f361c6dd1f2fc4c14c'
_AUDITED_ID = (10_490_667, _AUDITED_SHA256)
_POINTS = (
    (31, 'Alpha', 3221.92847, 5156.857),
    (32, 'Bravo', 4308.67871, 5124.68164),
    (33, 'Charlie', 5312.544, 5138.264),
    (34, 'Delta', 6490.018, 4467.042),
    (35, 'Echo', 5209.526, 4400.93945),
    (36, 'Foxtrot', 4211.29, 4527.89355),
    (43, 'Golf', 5758.86963, 4333.18),
    (44, 'Hotel', 5520.431, 5744.6875),
    (45, 'India', 4156.196, 5948.53564),
    (46, 'Juliet', 3697.57178, 5632.43555),
)


# [FA] [3v3] Baltiisk 0.2.bascr, SHA-256
# 61e2fde653fdb74d0378d6fcbe4a15a134e912fafea8254eb94ab5b6aac6ea42.
# Scenario GUID/name/map and the full 11-UID observer baseline match.
_FA_SHA256 = '2c6dd4a3530ff0bbec586bd00bc84b0e948fe2b439efe0110a7236773e3c7a20'
_FA_ID = (3_914_730, _FA_SHA256)
_FA_POINTS = (
    (39, 'Alpha', 6176.86035, 5255.91455),
    (40, 'Bravo', 5550.56738, 4971.162),
    (81, 'Charlie', 4873.30957, 4507.21338),
    (82, 'Delta', 6024.73828, 4290.027),
    (108, 'Echo', 5083.613, 5630.682),
    (109, 'Foxtrot', 3935.77563, 4503.35156),
    (110, 'Golf', 4231.28027, 3814.35962),
    (132, 'Hotel', 4231.75928, 5362.90527),
    (133, 'India', 5133.74756, 3570.75342),
    (134, 'Juliett', 2271.59619, 2772.16162),
    (135, 'Kilo', 1324.54431, 1318.913),
)


def is_audited_fa_objective_replay(replay_id):
    return replay_id in (_FA_ID, _FA_SHA256)


def objective_recorded_team_sides(scene, replay_id):
    """Only the two playing sides in the audited observer's kind-4 map."""
    if scene == 'Baltiisk' and is_audited_fa_objective_replay(replay_id):
        return ((1, 'Alpha'), (4, 'Bravo'))
    return ()


def objective_points(scene, replay_id):
    """Return (UID, label, world X, world Z) for the audited replay only.

    ``replay_id`` is the caller-computed archive SHA-256 hex string, or the
    pair (archive byte count, SHA-256 hex string). Never pass replay metadata
    or a file name in place of the archive identity.
    """
    if scene == 'Baltiisk' and is_audited_fa_objective_replay(replay_id):
        return _FA_POINTS
    if scene == 'Suwalki' and replay_id in (_AUDITED_ID, _AUDITED_SHA256):
        return _POINTS
    return ()


# UID -> (zone type, authored size X/Z, authored yaw quaternion Y/W).
_PLANAR = {
    31: (1, 375., 375., 0., 1.),
    32: (0, 300., 390., -.6039491, .7970229),
    33: (0, 215., 350., .9095414, .415613264),
    34: (1, 350., 350., 0., 1.),
    35: (0, 150., 200., .883775, .467912138),
    36: (0, 175., 250., .797001839, .6039769),
    43: (0, 200., 275., .8808979, .4733064),
    44: (0, 145., 200., .9110622, -.412268966),
    45: (0, 225., 250., -.695062339, .718949556),
    46: (0, 260., 260., -.692724764, .7212021),
}
_FA_PLANAR = {
    39: (0, 240., 240., .5487638, .835977435),
    40: (0, 200., 200., .999945343, -.0104585765),
    81: (1, 280., 280., .955372453, .295403928),
    82: (0, 250., 250., .372194529, .928154767),
    108: (0, 250., 250., .969628453, -.244582683),
    109: (0, 250., 350., .434625119, .90061146),
    110: (0, 250., 225., .0218544044, .9997612),
    132: (0, 250., 300., .974343657, .225065351),
    133: (0, 250., 300., .98877877, .149387285),
    134: (0, 400., 500., .8350181, .550222456),
    135: (0, 400., 450., .350202829, .936673939),
}
_CIRCLE_SEGMENTS = 96


def _footprint(uid, x, z, *, planar=_PLANAR):
    kind, sx, sz, qy, qw = planar[uid]
    hx, hz = sx * .5, sz * .5
    # The projected native predicate is an oriented rectangle AND a strict XZ disk.
    # Only the two known equal-sided type-1 rows reduce to an inscribed disk.
    if kind == 1 and sx == sz:
        return tuple((x + hx * cos(tau * i / _CIRCLE_SEGMENTS),
                      z + hx * sin(tau * i / _CIRCLE_SEGMENTS))
                     for i in range(_CIRCLE_SEGMENTS))
    if kind != 0:
        raise ValueError('Unaudited objective geometry')
    # For type 0 the open disk strictly contains all four corners.
    norm = qy * qy + qw * qw
    c, s = (qw * qw - qy * qy) / norm, 2 * qw * qy / norm
    return tuple((x + c * dx + s * dz, z - s * dx + c * dz)
                 for dx, dz in ((-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)))


_FOOTPRINTS = tuple((uid, _footprint(uid, x, z)) for uid, _, x, z in _POINTS)
_FA_FOOTPRINTS = tuple((uid, _footprint(uid, x, z, planar=_FA_PLANAR)) for uid, _, x, z in _FA_POINTS)


def objective_footprints(scene, replay_id):
    """Return immutable (UID, open ring of Unity world X/Z vertices) rows.

    These project only the audited spatial predicate, not capture eligibility.
    Disk outlines use 96 inscribed chords, at most 0.101 m inside the circle.
    As for the center rows, all other replay identities return no geometry.
    """
    if scene == 'Baltiisk' and is_audited_fa_objective_replay(replay_id):
        return _FA_FOOTPRINTS
    return _FOOTPRINTS if objective_points(scene, replay_id) else ()
