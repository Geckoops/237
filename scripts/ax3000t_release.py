"""Shared AX3000T release inventory and verification of GitHub asset digests."""
import hashlib

BOARD = 'xiaomi_mi-router-ax3000t-mtkuboot'
BOARDS = (BOARD, BOARD + '-an8855')
PREFIX = 'immortalwrt-mediatek-filogic'
IMAGES = {f'{PREFIX}-{board}-{kind}.bin' for board in BOARDS for kind in (
    'initramfs-kernel', 'squashfs-factory', 'squashfs-sysupgrade')}
FILES = IMAGES | {f'{PREFIX}.manifest', 'config.buildinfo', 'feeds.buildinfo',
                  'version.buildinfo', 'profiles.json', 'passwall-upstream.json',
                  'ax3000t.build.config'}


def complete_release(assets, checksums):
    """Require an exact, fully uploaded set and the same hashes as the builder."""
    if len(assets) != len(FILES) + 1 or {a['name'] for a in assets} != FILES | {'sha256sums'}:
        return False
    if any(a.get('state') != 'uploaded' or a.get('size', 0) <= 0 for a in assets):
        return False
    digests = {a['name']: a.get('digest') for a in assets}
    if digests.pop('sha256sums') != 'sha256:' + hashlib.sha256(checksums).hexdigest():
        return False
    expected = []
    for name in sorted(FILES):
        digest = digests[name]
        if not digest or not digest.startswith('sha256:') or len(digest) != 71:
            return False
        expected.append(f'{digest[7:]}  {name}\n')
    return checksums == ''.join(expected).encode()
