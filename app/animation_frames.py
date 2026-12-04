"""Current ANM frame format, based on WallyAnmSpinzor (MIT; see ANM_REFERENCE_LICENSE)."""
import copy
import struct


def decode_frames(animation):
    raw, pos, frames = animation['frames'], 0, []

    def flag():
        nonlocal pos
        v = raw[pos]
        pos += 1
        if v not in (0, 1):
            raise ValueError('Invalid ANM flag')
        return bool(v)

    def read(fmt):
        nonlocal pos
        v = struct.unpack_from('<' + fmt, raw, pos)
        pos += struct.calcsize('<' + fmt)
        return v[0] if len(v) == 1 else v

    for frame_index in range(animation['meta'][0]):
        ident = read('H')
        if flag():
            read('dd')
        if flag():
            read('dd')
        count = read('h')
        if count < 0 or count > 10000:
            raise ValueError('Invalid ANM bone count')
        bones = []
        for i in range(count):
            if flag():
                if not frames or i >= len(frames[-1]['bones']):
                    raise ValueError('Invalid previous-frame bone reference')
                bone = dict(frames[-1]['bones'][i])
                if not flag():
                    bone['frame'] = read('b')
            else:
                bone_id, opaque = read('H'), flag()
                if flag():
                    if not bones:
                        raise ValueError('Missing previous-bone transform')
                    transform = bones[-1]['transform']
                else:
                    compressed = flag()
                    identity = flag() if compressed else False
                    if identity:
                        transform = (1., 0., 0., 1.)
                    elif compressed:
                        a, b = read('ff')
                        transform = (a, b, b, -a)
                    else:
                        transform = read('ffff')
                if flag():
                    if not bones:
                        raise ValueError('Missing previous-bone position')
                    xy = bones[-1]['xy']
                else:
                    xy = read('ff')
                frame = read('b') if flag() else 1
                opacity = 1. if opaque else read('B') / 255.
                bone = {'id': bone_id, 'transform': transform, 'xy': xy,
                        'frame': frame, 'opacity': opacity}
            bones.append(bone)
        frames.append({'id': ident, 'bones': bones})
    if pos != len(raw):
        raise ValueError(f'ANM frame payload mismatch: {pos} != {len(raw)}')
    return frames


def single_bone_animation(name, bone_id, count):
    if not 1 <= count <= 127:
        raise ValueError('Sprite frame count exceeds the ANM bone-frame range')
    frames = bytearray()
    for i in range(count):
        frames.extend(struct.pack('<HBBh', i, 0, 0, 1))
        frames.extend(b'\x00' + struct.pack('<H', bone_id))
        frames.extend(b'\x01\x00\x01\x01\x00')  # opaque, transform, identity, position
        frames.extend(struct.pack('<ff', 0., 0.))
        frames.extend(b'\x00' if i == 0 else b'\x01' + struct.pack('<b', i + 1))
    body = struct.pack('<8I', count, 0, count, count, 0, 1, 0, len(frames)) + frames
    result = {'name': name, 'body': bytes(body), 'frames': bytes(frames),
              'meta': (count, 0, count, count, 0, 1, 0)}
    decode_frames(result)
    return result


def effect_animation(frames, name='Ready'):
    raw = bytearray()
    for i, frame in enumerate(frames):
        raw.extend(struct.pack('<HBBh', i, 0, 0, len(frame['bones'])))
        for bone in frame['bones']:
            raw.extend(b'\x00' + struct.pack('<H', bone['id']))
            opaque = bone['opacity'] == 1
            raw.extend(bytes([opaque, 0]))
            if bone['transform'] == (1., 0., 0., 1.):
                raw.extend(b'\x01\x01')
            else:
                raw.extend(b'\x00' + struct.pack('<ffff', *bone['transform']))
            raw.extend(b'\x00' + struct.pack('<ff', *bone['xy']))
            raw.extend(b'\x00' if bone['frame'] == 1 else b'\x01' + struct.pack('<b', bone['frame']))
            if not opaque:
                raw.extend(struct.pack('<B', round(bone['opacity'] * 255)))
    count = len(frames)
    result = {'name': name, 'frames': bytes(raw), 'meta': (count, 0, count, count, 0, 1, 0),
              'body': struct.pack('<8I', count, 0, count, count, 0, 1, 0, len(raw)) + raw}
    decode_frames(result)
    return result


class Bits:
    def __init__(self):
        self.data = []

    def put(self, value, count):
        value &= (1 << count) - 1
        self.data.extend((value >> i) & 1 for i in range(count - 1, -1, -1))

    def finish(self):
        self.data.extend([0] * ((-len(self.data)) % 8))
        return bytes(sum(self.data[i + j] << (7 - j) for j in range(8))
                     for i in range(0, len(self.data), 8))


def signed_width(values):
    return max(1, max((abs(v).bit_length() + 1 for v in values), default=1))


def swf_matrix(transform, xy):
    a, b, c, d = transform
    bits = Bits()
    scale = (round(a * 65536), round(d * 65536))
    scaled = scale != (65536, 65536)
    bits.put(scaled, 1)
    if scaled:
        n = signed_width(scale)
        if n > 31:
            raise ValueError('SWF scale outside range')
        bits.put(n, 5)
        for v in scale:
            bits.put(v, n)
    skew = (round(b * 65536), round(c * 65536))
    bits.put(any(skew), 1)
    if any(skew):
        n = signed_width(skew)
        if n > 31:
            raise ValueError('SWF skew outside range')
        bits.put(n, 5)
        for v in skew:
            bits.put(v, n)
    translate = tuple(round(v * 20) for v in xy)
    n = signed_width(translate)
    if n > 31:
        raise ValueError('SWF translation outside range')
    bits.put(n, 5)
    for v in translate:
        bits.put(v, n)
    return bits.finish()


def swf_alpha(opacity):
    bits = Bits()
    bits.put(0, 1)
    bits.put(1, 1)
    bits.put(10, 4)
    for v in (256, 256, 256, round(opacity * 256)):
        bits.put(v, 10)
    return bits.finish()
