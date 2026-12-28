"""Verify the two UBI volumes and the device tree selected by the kernel FIT."""
import struct


def properties(blob):
    magic, size, offset, strings = struct.unpack_from('>4I', blob)
    if magic != 0xd00dfeed or not offset < strings <= size <= len(blob):
        raise ValueError('Invalid FDT header')
    nodes = []
    props = {}
    while offset < strings:
        token, = struct.unpack_from('>I', blob, offset)
        offset += 4
        if token == 1:  # FDT_BEGIN_NODE
            end = blob.index(0, offset, strings)
            nodes.append(blob[offset:end].decode())
            offset = (end + 4) & ~3
        elif token == 2:
            nodes.pop()
        elif token == 3:  # FDT_PROP
            length, name = struct.unpack_from('>II', blob, offset)
            offset += 8
            name += strings
            key = blob[name:blob.index(0, name, size)].decode()
            path = '/'.join(nodes) or '/'
            props.setdefault(path, {})[key] = blob[offset:offset + length]
            offset = (offset + length + 3) & ~3
        elif token == 9 and not nodes:
            return props
        elif token != 4:  # FDT_NOP
            break
    raise ValueError('Incomplete FDT')


def verify_tree(kernel, board):
    fit = properties(kernel)
    config = fit['/configurations']['default'].rstrip(b'\0').decode()
    fdt = fit['/configurations/' + config]['fdt'].rstrip(b'\0').decode()
    tree = properties(fit['/images/' + fdt]['data'])
    if tree['/']['compatible'].split(b'\0')[0] != board.replace('_', ',').encode():
        raise ValueError('Wrong board in kernel device tree')
    ubi, = [props for props in tree.values() if props.get('label') == b'ubi\0']
    if ubi['reg'] != struct.pack('>II', 0x600000, 0x7000000):
        raise ValueError('Unexpected UBI layout in device tree')

    def enabled(compatible):
        path, = [p for p, props in tree.items() if compatible in props.get('compatible', b'').split(b'\0')]
        while path:
            if tree.get(path, {}).get('status', b'okay\0') not in (b'okay\0', b'ok\0'):
                return False
            path = path.rpartition('/')[0]
        return True

    if not enabled(b'airoha,an8855-switch') or enabled(b'mediatek,mt7531') == board.endswith('-an8855'):
        raise ValueError('Wrong switch configuration in device tree')


def volumes(factory):
    # MT7981 SPI NAND uses 128 KiB eraseblocks and 2 KiB pages.
    blocks = {0: {}, 1: {}}
    with factory.open('rb') as stream:
        while block := stream.read(128 * 1024):
            if block[:4] != b'UBI#' or struct.unpack_from('>II', block, 16) != (2048, 4096):
                raise ValueError('Invalid UBI eraseblock')
            vid = block[2048:4096]
            if vid == b'\xff' * len(vid):  # free block
                continue
            if vid[:4] != b'UBI!':
                raise ValueError('Invalid UBI volume header')
            volume, index = struct.unpack_from('>II', vid, 8)
            if volume in blocks:
                if index in blocks[volume]:
                    raise ValueError('Duplicate UBI logical block')
                blocks[volume][index] = block[4096:]
    for parts in blocks.values():
        if not parts or sorted(parts) != list(range(len(parts))):
            raise ValueError('Incomplete UBI volume')
        yield b''.join(parts[i] for i in range(len(parts)))


def verify_pair(factory, kernel, root, board):
    kernel_vol, root_vol = volumes(factory)
    if not kernel_vol.startswith(kernel) or any(c != 255 for c in kernel_vol[len(kernel):]):
        raise ValueError('Factory kernel does not match sysupgrade')
    verify_tree(kernel, board)
    # UBI uses erased NAND padding, sysupgrade uses zero padding.
    if root[:4] != b'hsqs' or len(root) < 96:
        raise ValueError('Missing SquashFS')
    used, = struct.unpack_from('<Q', root, 40)
    if not 96 <= used <= len(root) or root_vol[:used] != root[:used] or any(root[used:]) or \
            root_vol[used:].strip(b'\xff'):
        raise ValueError('Factory rootfs does not match sysupgrade')
