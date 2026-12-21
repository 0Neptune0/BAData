"""Identity of the live Freedom Arrow release shared by data-only readers."""
from hashlib import sha256
import re

FA_VERSION = re.compile(r'([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,4})([a-z]?)([-+][A-Za-z0-9._-]{1,24})?')


def release_key(version):
    """Order normal releases and lettered hotfixes. Preview tags require exact matches."""
    match = FA_VERSION.fullmatch(version) if isinstance(version, str) else None
    if not match or match[5] or any(len(part) > 1 and part[0] == '0' for part in match.groups()[:3]):
        return None
    return int(match[1]), int(match[2]), int(match[3]), match[4]


FA_0914_VERSION = '0.9.14'
FA_0914_BUILD = 532
FA_0914_RUNTIME_SHA256 = '998371acf36895bea79993a8b3115c7918a201c931a56a46ad3800c330ab16a4'
FA_0914_DATABASE_SHA256 = 'aa18cb51223261e6bc0f99d0a317015ed8b6bb81bbf4691611723df99b3a076a'


def matches_fa_0914_database(manifest):
    """Pin the exported tables after read_database_snapshot verifies their bytes."""
    if manifest.get('raw_sha256') != FA_0914_DATABASE_SHA256:
        return False
    rows = ''.join(f"{key}:{info['sha256']}\n" for key, info in sorted(manifest['tables'].items()))
    return sha256(rows.encode('ascii')).hexdigest() == 'dc7bf1086aa559767618c17f5c52b544ef5544982b0588b91203ef7404d91809'
