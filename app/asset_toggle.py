"""Shared SWF serializer."""
import struct
import zlib

def encode_swf(header, tags):
    body = bytearray(header[8:])
    for kind, data in tags:
        if len(data) < 63:
            body.extend(struct.pack('<H', kind << 6 | len(data)))
        else:
            body.extend(struct.pack('<HI', kind << 6 | 63, len(data)))
        body.extend(data)
    return b'CWS' + header[3:4] + struct.pack('<I', len(body) + 8) + zlib.compress(body, 9)
