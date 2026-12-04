"""Brawlhalla SWZ codec. Algorithm adapted from itselectroz/brawlhalla-swz (MIT)."""
import struct
import zlib

MASK = 0xFFFFFFFF


class PRNG:
    def __init__(self, seed):
        self.state = [seed & MASK]
        self.index = 0
        for i in range(1, 16):
            v = self.state[-1]
            self.state.append((i + 1812433253 * (v ^ (v >> 30))) & MASK)

    def next(self):
        s, i = self.state, self.index
        a, b, e = s[i], s[(i - 3) & 15], s[(i - 7) & 15]
        c = (a ^ b ^ ((b ^ (2 * a)) << 15)) & MASK
        d = (e >> 11) ^ e
        j = (i - 1) & 15
        s[i] = d ^ c
        s[j] = (s[j] ^ d ^ (32 * ((d ^ c) & 0xFED22169)) ^
                (4 * (s[j] ^ ((c ^ (d << 10)) << 16)))) & MASK
        self.index = j
        return s[j]


def header_prng(data, key):
    checksum, seed = struct.unpack_from('>II', data)
    rng = PRNG(seed ^ key)
    actual = 771006925
    for _ in range(key % 31 + 5):
        actual ^= rng.next()
    if actual != checksum:
        raise ValueError('SWZ key/header mismatch')
    return rng


def read(data, key):
    rng = header_prng(data, key)
    offset, records = 8, []
    while offset < len(data):
        if len(data) - offset < 12:
            raise ValueError('Truncated SWZ record')
        size, plain_size, expected = struct.unpack_from('>III', data, offset)
        size ^= rng.next()
        plain_size ^= rng.next()
        offset += 12
        if size > len(data) - offset or plain_size > 100_000_000:
            raise ValueError('Invalid SWZ record length')
        checksum = rng.next()
        compressed = bytearray(size)
        for i in range(size):
            v = data[offset + i] ^ ((rng.next() >> (i & 15)) & 255)
            compressed[i] = v
            n = i % 7 + 1
            checksum = v ^ (((checksum >> n) | (checksum << (32 - n))) & MASK)
        if checksum != expected:
            raise ValueError('SWZ data checksum mismatch')
        plain = zlib.decompress(compressed)
        if len(plain) != plain_size:
            raise ValueError('SWZ uncompressed length mismatch')
        records.append(plain)
        offset += size
    return records


def write(records, key, seed=731341442):
    rng = PRNG(seed)
    checksum = 771006925
    for _ in range(key % 31 + 5):
        checksum ^= rng.next()
    out = bytearray(struct.pack('>II', checksum, seed ^ key))
    for plain in records:
        compressed = zlib.compress(plain)
        out.extend(struct.pack('>II', len(compressed) ^ rng.next(), len(plain) ^ rng.next()))
        checksum = rng.next()
        encrypted = bytearray(len(compressed))
        for i, v in enumerate(compressed):
            encrypted[i] = v ^ ((rng.next() >> (i & 15)) & 255)
            n = i % 7 + 1
            checksum = v ^ (((checksum >> n) | (checksum << (32 - n))) & MASK)
        out.extend(struct.pack('>I', checksum))
        out.extend(encrypted)
    return bytes(out)


def find_key(swf, swz):
    """Test ABC integer constants against the SWZ header; never guess a patch key."""
    if swf[:3] == b'CWS':
        swf = swf[:8] + zlib.decompress(swf[8:])
    elif swf[:3] != b'FWS':
        raise ValueError('Unsupported SWF compression')
    offset = 8 + (5 + 4 * (swf[8] >> 3) + 7) // 8 + 4
    candidates = set()
    while offset < len(swf):
        h = struct.unpack_from('<H', swf, offset)[0]
        offset += 2
        tag, size = h >> 6, h & 63
        if size == 63:
            size = struct.unpack_from('<I', swf, offset)[0]
            offset += 4
        abc = swf[offset:offset + size]
        offset += size
        if tag not in (72, 82):
            continue
        if tag == 82:
            abc = abc[abc.index(0, 4) + 1:]
        pos = 4

        def u32():
            nonlocal pos
            result = 0
            for shift in range(0, 35, 7):
                v = abc[pos]
                pos += 1
                result |= (v & 127) << shift
                if not v & 128:
                    return result & MASK
            return result & MASK

        for _ in range(2):  # int and uint pools
            count = u32()
            for _ in range(max(0, count - 1)):
                candidates.add(u32())
    for key in candidates:
        try:
            header_prng(swz, key)
            return key
        except ValueError:
            pass
    raise ValueError('Could not locate a valid SWZ key in this game version')
