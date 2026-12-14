"""Bounded, renderer-local caches for replay draw data."""
from functools import lru_cache
from struct import pack


def cached_conversion(convert, capacity):
    """Keep a per-view cache, not a global reference to a closed viewport."""
    @lru_cache(maxsize=capacity)
    def cached(_fingerprint, vectors):
        return convert(*vectors)

    def lookup(*vectors):
        if any(type(v) is list and len(v) > 4 for v in vectors):
            return convert(*vectors)
        snapshots = tuple(tuple(v) if type(v) is list else v for v in vectors)
        fingerprint = exact_vectors(*snapshots)
        if fingerprint is None:
            return convert(*vectors)
        return cached(fingerprint, snapshots)

    lookup.clear = cached.cache_clear
    return lookup


def exact_vectors(*vectors):
    """Match native scalar snapshots, including the sign bit of zero.

    Unusual component types can keep using the original uncached conversion.
    """
    fingerprints = []
    for vector in vectors:
        if vector is None:
            fingerprints.append(None)
        elif type(vector) in (tuple, list) and len(vector) <= 4 and all(
                type(value) is float or (type(value) is int and value.bit_length() <= 64) for value in vector):
            fingerprints.append(tuple(pack('=d', value) if type(value) is float else value for value in vector))
        else:
            return None
    return tuple(fingerprints)
