"""Read-only inspection of current ANM animation records and SWF exports."""
from pathlib import Path
import struct
import zlib

def read_anm(data):
    raw = zlib.decompress(data[4:])
    if len(raw) != struct.unpack_from('<I', data)[0]:
        raise ValueError('ANM length mismatch')
    pos = 0
    classes = []

    def string():
        nonlocal pos
        size = struct.unpack_from('<H', raw, pos)[0]
        pos += 2
        value = raw[pos:pos + size].decode()
        pos += size
        return value
    while raw[pos]:
        start = pos
        pos += 1
        key, index, filename = (string(), string(), string())
        count = struct.unpack_from('<I', raw, pos)[0]
        pos += 4
        animations = []
        for _ in range(count):
            anim_start = pos
            name = string()
            body_start = pos
            meta = struct.unpack_from('<7I', raw, pos)
            pos += 28 + meta[6] * 4
            frames_bytes = struct.unpack_from('<I', raw, pos)[0]
            pos += 4
            frames_start = pos
            pos += frames_bytes
            if pos > len(raw):
                raise ValueError('ANM animation exceeds file')
            animations.append({'name': name, 'body': raw[body_start:pos], 'meta': meta, 'frames': raw[frames_start:pos], 'raw': raw[anim_start:pos]})
        classes.append({'key': key, 'index': index, 'file': filename, 'animations': animations, 'raw': raw[start:pos]})
    if pos != len(raw) - 1:
        raise ValueError('Unexpected ANM trailer')
    return classes

def read_swf(data):
    raw = data[:8] + zlib.decompress(data[8:]) if data[:3] == b'CWS' else data
    pos = 8 + (5 + 4 * (raw[8] >> 3) + 7) // 8 + 4
    header = raw[:pos]
    tags, exports = ([], {})
    while pos < len(raw):
        h = struct.unpack_from('<H', raw, pos)[0]
        pos += 2
        kind, size = (h >> 6, h & 63)
        if size == 63:
            size = struct.unpack_from('<I', raw, pos)[0]
            pos += 4
        body = raw[pos:pos + size]
        pos += size
        tags.append((kind, body))
        if kind in (56, 76):
            count = struct.unpack_from('<H', body)[0]
            p = 2
            for _ in range(count):
                char_id = struct.unpack_from('<H', body, p)[0]
                p += 2
                end = body.index(0, p)
                exports[body[p:end].decode()] = char_id
                p = end + 1
    return (header, tags, exports)
