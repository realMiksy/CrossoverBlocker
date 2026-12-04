"""Build cosmetic replacements from the user's own assets. Never modifies SWZ archives."""
import copy
import csv
import functools
import io
import json
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
import zlib

from asset_probe import read_swf, read_anm
from asset_toggle import encode_swf
from signature_toggle import Session, costume_table
from animation_frames import decode_frames, single_bone_animation, effect_animation, swf_matrix, swf_alpha
import swz

DEFINITIONS = {2, 22, 32, 83, 39, 6, 20, 21, 35, 36, 90}


def shape_bitmap_offsets(body, kind):
    """Locate bitmap IDs in vector fill styles without altering edge geometry."""
    bit = 16
    offsets = []

    def bits(n):
        nonlocal bit
        v = 0
        for _ in range(n):
            v = (v << 1) | ((body[bit // 8] >> (7 - bit % 8)) & 1)
            bit += 1
        return v

    def align():
        nonlocal bit
        bit = (bit + 7) // 8 * 8

    def skip(n):
        nonlocal bit
        bit += n * 8

    def rect():
        n = bits(5)
        bits(4 * n)
        align()

    def matrix():
        if bits(1):
            n = bits(5)
            bits(n * 2)
        if bits(1):
            n = bits(5)
            bits(n * 2)
        n = bits(5)
        bits(n * 2)
        align()

    def fill():
        style = bits(8)
        if style == 0:
            skip(4 if kind in (32, 83) else 3)
        elif style in (16, 18, 19):
            matrix()
            count = bits(8) & 15
            skip(count * (5 if kind in (32, 83) else 4))
            if style == 19:
                skip(2)
        elif style in (64, 65, 66, 67):
            offsets.append(bit // 8)
            skip(2)
            matrix()
        else:
            raise ValueError(f'Unsupported SWF fill style {style}')

    def arrays():
        count = bits(8)
        if count == 255 and kind != 2:
            count = bits(8) | (bits(8) << 8)
        for _ in range(count):
            fill()
        count = bits(8)
        if count == 255 and kind != 2:
            count = bits(8) | (bits(8) << 8)
        for _ in range(count):
            skip(2)
            if kind == 83:
                flags = bits(16)
                if (flags >> 12) & 3 == 2:
                    skip(2)
                if flags & 0x800:
                    fill()
                else:
                    skip(4)
            else:
                skip(4 if kind == 32 else 3)

    rect()
    if kind == 83:
        rect()
        skip(1)
    arrays()
    fill_bits, line_bits = bits(4), bits(4)
    while True:
        if bits(1):
            straight, n = bits(1), bits(4) + 2
            if straight:
                if bits(1):
                    bits(n * 2)
                else:
                    bits(1)
                    bits(n)
            else:
                bits(n * 4)
        else:
            flags = bits(5)
            if not flags:
                break
            if flags & 1:
                n = bits(5)
                bits(n * 2)
            if flags & 2:
                bits(fill_bits)
            if flags & 4:
                bits(fill_bits)
            if flags & 8:
                bits(line_bits)
            if flags & 16:
                align()
                arrays()
                fill_bits, line_bits = bits(4), bits(4)
    return offsets


def tags_from(raw, start=0):
    tags, pos = [], start
    while pos < len(raw):
        h = struct.unpack_from('<H', raw, pos)[0]
        pos += 2
        size = h & 63
        if size == 63:
            size = struct.unpack_from('<I', raw, pos)[0]
            pos += 4
        tags.append((h >> 6, raw[pos:pos + size]))
        pos += size
    if pos != len(raw):
        raise ValueError('SWF tag boundary mismatch')
    return tags


def tags_bytes(tags):
    out = bytearray()
    for kind, body in tags:
        out.extend(struct.pack('<H', (kind << 6) | min(len(body), 63)))
        if len(body) >= 63:
            out.extend(struct.pack('<I', len(body)))
        out.extend(body)
    return bytes(out)


def character_position(kind, body):
    if kind in (4, 5):
        return 0
    if kind == 26 and body[0] & 2:
        return 3
    if kind in (70, 94) and body[0] & 2:
        pos = 4
        if body[1] & 8 or (body[1] & 16 and body[0] & 2):
            pos = body.index(0, pos) + 1
        return pos
    return None


class SwfAsset:
    def __init__(self, data):
        self.header, self.tags, self.exports = read_swf(data)
        self.defs = {struct.unpack_from('<H', b)[0]: (k, b) for k, b in self.tags if k in DEFINITIONS}
        self.original = data
        self.replacements, self.imported, self.import_map = {}, [], {}
        self.snapshot_map = {}
        reserved = [*self.defs, *self.exports.values()]
        self.next_id = max(reserved, default=0) + 1
        self.has_bitmaps = any(k in (6, 20, 21, 35, 36, 90) for k, _ in self.tags)

    def import_symbol(self, other, char_id, source_file):
        if other is self:
            return char_id
        key = (source_file, char_id)
        if key in self.import_map:
            return self.import_map[key]
        if char_id not in other.defs:
            raise ValueError(f'Source symbol {char_id} has no vector definition')
        if self.next_id >= 65535:
            raise ValueError('SWF symbol ID limit reached')
        new_id = self.next_id
        self.next_id += 1
        self.import_map[key] = new_id
        kind, body = other.defs[char_id]
        body = bytearray(body)
        struct.pack_into('<H', body, 0, new_id)
        if kind == 39:
            children = []
            for child_kind, child_body in tags_from(body, 4):
                off = character_position(child_kind, child_body)
                if off is not None:
                    child_body = bytearray(child_body)
                    old_id = struct.unpack_from('<H', child_body, off)[0]
                    imported_id = self.import_symbol(other, old_id, source_file)
                    struct.pack_into('<H', child_body, off, imported_id)
                    child_body = bytes(child_body)
                children.append((child_kind, child_body))
            body = body[:4] + tags_bytes(children)
        elif kind in (2, 22, 32, 83):
            for off in shape_bitmap_offsets(body, kind):
                old_id = struct.unpack_from('<H', body, off)[0]
                if old_id != 65535:
                    new_bitmap = self.import_symbol(other, old_id, source_file)
                    struct.pack_into('<H', body, off, new_bitmap)
        self.imported.append((kind, bytes(body)))
        return new_id

    def replace_symbol(self, destination_name, source, source_name, source_file, authoritative=False):
        destination = self.exports.get(destination_name)
        source_id = source.exports.get(source_name)
        if destination is None or source_id is None:
            raise ValueError('Graphical export not found')
        dk, db = self.defs.get(destination, (39, None))
        sk, sb = source.defs.get(source_id, (39, None))
        if dk != 39:
            raise ValueError('Only sprite timeline replacement is supported')
        if sb is None:
            replacement = (39, struct.pack('<HH', destination, 1) + tags_bytes([(1, b''), (0, b'')]))
        elif sk != 39:
            imported = self.import_symbol(source, source_id, source_file)
            placement = b'\x06' + struct.pack('<HH', 1, imported) + swf_matrix((1., 0., 0., 1.), (0., 0.))
            replacement = (39, struct.pack('<HH', destination, 1) + tags_bytes([(26, placement), (1, b''), (0, b'')]))
        elif source is self:
            replacement = (sk, struct.pack('<H', destination) + sb[2:])
        else:
            # Import only the reachable vector graph, retaining the target's exported class ID.
            imported = self.import_symbol(source, source_id, source_file)
            definition = next((b for k, b in self.imported if k == sk and struct.unpack_from('<H', b)[0] == imported), None)
            replacement = (sk, struct.pack('<H', destination) + definition[2:])
        if not authoritative and destination in self.replacements and self.replacements[destination] != replacement:
            raise ValueError('Shared destination has conflicting base replacements')
        self.replacements[destination] = replacement

    def snapshot_symbol(self, source, char_id, frame, source_file):
        """Make a single-frame visual snapshot, including nested sprite playback."""
        if char_id not in source.defs:
            key = (source_file, char_id, 0)
            if key not in self.snapshot_map:
                ident = self.next_id
                self.next_id += 1
                if ident >= 65535:
                    raise ValueError('Snapshot exceeds SWF symbol limit')
                self.snapshot_map[key] = ident
                self.imported.append((39, struct.pack('<HH', ident, 1) + tags_bytes([(1, b''), (0, b'')])))
            return self.snapshot_map[key]
        kind, body = source.defs[char_id]
        if kind != 39:
            return self.import_symbol(source, char_id, source_file)
        total = struct.unpack_from('<H', body, 2)[0]
        frame = ((max(frame, 1) - 1) % max(total, 1)) + 1
        key = (source_file, char_id, frame)
        if key in self.snapshot_map:
            return self.snapshot_map[key]
        new_id = self.next_id
        if new_id >= 65535:
            raise ValueError('Snapshot exceeds SWF symbol limit')
        self.next_id += 1
        self.snapshot_map[key] = new_id
        controls, current_frame = [], 1
        for k, b in tags_from(body, 4):
            if k == 1:
                if current_frame == frame:
                    break
                current_frame += 1
            elif k in (4, 5, 26, 28, 70, 94):
                controls.append((k, b, current_frame))
        result = []
        for k, b, birth in controls:
            off = character_position(k, b)
            if off is not None:
                b = bytearray(b)
                original_id = struct.unpack_from('<H', b, off)[0]
                if k == 5:
                    replacement = self.import_symbol(source, original_id, source_file)
                else:
                    replacement = self.snapshot_symbol(source, original_id, frame - birth + 1, source_file)
                struct.pack_into('<H', b, off, replacement)
                b = bytes(b)
            result.append((k, b))
        data = struct.pack('<HH', new_id, 1) + tags_bytes(result + [(1, b''), (0, b'')])
        self.imported.append((39, data))
        return new_id

    def build(self):
        if not self.replacements:
            return self.original
        # Discard imported graphs superseded by later mappings. This reduces asset
        # loading work without dropping anything reachable from a final replacement.
        imported = {struct.unpack_from('<H', b)[0]: (k, b) for k, b in self.imported}
        used = set()

        def references(kind, body):
            if kind == 39:
                for child_kind, child_body in tags_from(body, 4):
                    off = character_position(child_kind, child_body)
                    if off is not None:
                        yield struct.unpack_from('<H', child_body, off)[0]
            elif kind in (2, 22, 32, 83):
                for off in shape_bitmap_offsets(body, kind):
                    yield struct.unpack_from('<H', body, off)[0]

        def visit(ident):
            if ident in used or ident not in imported:
                return
            used.add(ident)
            for child in references(*imported[ident]):
                visit(child)

        for definition in self.replacements.values():
            for ident in references(*definition):
                visit(ident)
        self.pruned_imports = len(self.imported) - len(used)
        kept_imports = [pair for pair in self.imported if struct.unpack_from('<H', pair[1])[0] in used]
        tags, inserted = [], False
        for kind, body in self.tags:
            if not inserted and kind in (2, 22, 32, 39, 82, 76):
                tags.extend(kept_imports)
                inserted = True
            ident = struct.unpack_from('<H', body)[0] if kind in DEFINITIONS else None
            tags.append(self.replacements.get(ident, (kind, body)))
        missing = [v for k, v in self.replacements.items() if k not in self.defs]
        if missing:
            point = next((i for i, (k, _) in enumerate(tags) if k in (82, 76)), len(tags) - 1)
            tags[point:point] = missing
        result = encode_swf(self.header, tags)
        _, checked, exports = read_swf(result)
        if checked != tags or exports != self.exports:
            raise ValueError('SWF serialization verification failed')
        original_non_defs = [(k, b) for k, b in self.tags if k not in DEFINITIONS]
        if original_non_defs != [(k, b) for k, b in checked if k not in DEFINITIONS]:
            raise ValueError('Scripts or symbol bindings changed')
        return result


def pack_string(value):
    data = value.encode()
    return struct.pack('<H', len(data)) + data


def encode_anm(classes):
    data = bytearray()
    for c in classes:
        data.extend(b'\x01' + pack_string(c['key']) + pack_string(c['index']) + pack_string(c['file']))
        data.extend(struct.pack('<I', len(c['animations'])))
        for a in c['animations']:
            data.extend(pack_string(a['name']) + a['body'])
    data.extend(b'\x00')
    return struct.pack('<I', len(data)) + zlib.compress(data, 9)


class Planner:
    def __init__(self, game, read_original, progress=lambda s: None):
        self.game, self.read_original, self.progress = Path(game), read_original, progress
        session = Session(game).load()
        self.records = session.records
        self.powers = {r['PowerName']: r for r in csv.DictReader(io.StringIO(self.records[38].decode().split('\n', 1)[1]))}
        self.swaps = list(ET.fromstring(self.records[39]))
        hero_rows = list(ET.fromstring(self.records[23]))
        canonical = {h.findtext('CostumeName') for h in hero_rows}
        self.hero_names = {h.get('HeroName'): h.findtext('HeroDisplayName', h.get('HeroName')).title() for h in hero_rows}
        visual_owners = {n.get('OwnerCostume') for n in self.swaps
                         if 'Smash' in n.findtext('TargetPower', '') or any(len(n.find(k)) if n.find(k) is not None else 0 for k in ('CastGfx', 'FireGfx', 'HitGfx'))}
        self.costumes = {}
        for row in costume_table(self.records[9])[2]:
            name = row['CostumeName']
            crossover = row['IsCrossover'].lower() == 'true'
            special = name not in canonical and row['OwnerHero'] != '--' and (name in visual_owners or any(v for k, v in row.items() if k.startswith('SwapCustomArt')))
            if crossover or special:
                row['_kind'] = 'crossover' if crossover else 'special'
                self.costumes[name] = row
        self.crossover_names = {n for n, r in self.costumes.items() if r['_kind'] == 'crossover'}
        self.special_names = set(self.costumes) - self.crossover_names
        init_records = swz.read((self.game / 'Init.swz').read_bytes(), session.key)
        self.bone_names = [None] + [x.text for x in ET.fromstring(init_records[2])]
        self.bone_sources = {}
        for original in ET.fromstring(init_records[1]):
            for target in original:
                for bone in target:
                    self.bone_sources[(original.get('name'), bone.text)] = 'bones/' + target.get('name')
        self.swfs, self.anms = {}, {}
        self.export_index, self.animation_index, self.class_index = {}, {}, {}
        self.report = {n: {'sprite_replacements': 0, 'animation_replacements': 0,
                           'rig_replacements': 0, 'format_conversions': 0,
                           'kind': self.costumes[n]['_kind'], 'preserved_shared_effects': [],
                           'helper_warnings': [], 'approximations': [], 'unresolved': []} for n in self.costumes}
        self.operations = set()
        self.protected_graphics = set()
        self.protected_animations = {self.anim_name(p.get(field, '')) for p in self.powers.values()
                                     for field in ('CastAnim', 'GrabAnim', 'HitReactAnim') if p.get(field)}
        self.signature_animations = {self.anim_name(p.get(field, '')) for p in self.powers.values()
                                     for field in ('CastAnim', 'GrabAnim', 'HitReactAnim') if p.get(field) and 'Smash' in p['PowerName']}
        self.signature_animations.update(self.anim_name(n.findtext(field, '')) for n in self.swaps
                                          for field in ('CastAnim', 'GrabAnim', 'HitReactAnim')
                                          if 'Smash' in n.findtext('TargetPower', '') and n.findtext(field))
        for power in self.powers.values():
            for kind in ('CastGfx', 'FireGfx', 'HitGfx'):
                file, name = power.get(kind + '.AnimFile', ''), power.get(kind + '.AnimClass', '')
                if not file or not name:
                    continue
                names = [name.replace('_Both', '_' + layer) for layer in ('Front', 'Rear')] if '_Both' in name else [name]
                for item in names:
                    random = re.fullmatch(r'(.*)_Random_(\d+)_(\d+)', item)
                    if random:
                        for i in range(int(random[2]), int(random[3]) + 1):
                            self.protected_graphics.update((file, random[1] + v) for v in (str(i), f'{i:02}'))
                    else:
                        self.protected_graphics.add((file, item))
        self.explicit_targets = {}
        self.authoritative = False
        self.virtual_rigs, self.pending_conversions, self.reserved_bones = {}, [], set()
        self.used_bone_cache = {}

    def rig(self, file, name):
        if (file, name) in self.virtual_rigs:
            return self.virtual_rigs[(file, name)]
        ref = self.class_index.get((file, name))
        if not ref:
            raise ValueError('Animation rig was not found')
        af, ak = ref
        return next(c for c in self.anm(af) if c['key'] == ak)

    def bone_file(self, logical, name):
        exact = self.bone_sources.get((logical, name))
        if exact:
            return exact
        candidates = [f for f in self.export_index.get(name, []) if f.startswith('bones/')]
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            expected = 'bones/Bones_' + logical[len('Animation_'):]
            if expected in candidates:
                return expected
        return None

    def composite_rig(self, file, both_name):
        name = both_name + '_BaseComposite'
        if (file, name) in self.virtual_rigs:
            return name
        layers = [self.rig(file, both_name.replace('_Both', '_' + layer)) for layer in ('Rear', 'Front')]
        ready = [decode_frames(next(a for a in c['animations'] if a['name'] == 'Ready')) for c in layers]
        frames = []
        for i in range(max(len(r) for r in ready)):
            bones = []
            for layer in ready:
                if i < len(layer):
                    bones.extend(copy.deepcopy(layer[i]['bones']))
            frames.append({'id': i, 'bones': bones})
        self.virtual_rigs[(file, name)] = {'key': file + '/' + name, 'index': name, 'file': layers[0]['file'],
                                          'animations': [effect_animation(frames)]}
        return name

    def composite_sprite(self, file, both_name):
        virtual = '@composite/' + file + '/' + both_name
        if virtual in self.swfs:
            return virtual, both_name
        original = self.swf(file)
        asset = SwfAsset(original.original)
        ident = asset.next_id
        asset.next_id += 1
        controls, count = [], 1
        for depth, layer in enumerate(('Rear', 'Front'), 1):
            source_id = asset.exports.get(both_name.replace('_Both', '_' + layer))
            if source_id not in asset.defs:
                continue
            kind, body = asset.defs[source_id]
            if kind == 39:
                count = max(count, struct.unpack_from('<H', body, 2)[0])
            controls.append((26, b'\x06' + struct.pack('<HH', depth, source_id) + swf_matrix((1., 0., 0., 1.), (0., 0.))))
        controls.extend([(1, b'')] * count)
        controls.append((0, b''))
        asset.defs[ident] = (39, struct.pack('<HH', ident, count) + tags_bytes(controls))
        asset.exports[both_name] = ident
        self.swfs[virtual] = asset
        return virtual, both_name

    def random_names(self, file, name):
        match = re.fullmatch(r'(.*)_Random_(\d+)_(\d+)', name)
        if not match:
            return [name]
        names = []
        exports = self.swf(file).exports if not file.startswith('Animation_') else None
        for i in range(int(match[2]), int(match[3]) + 1):
            variants = [match[1] + f'{i:02}', match[1] + str(i)]
            found = next((v for v in variants if v in exports), None) if exports is not None else next(
                (v for v in variants if (file, v) in self.class_index), None)
            if found:
                names.append(found)
        if not names:
            raise ValueError('Random graphic variants were not found')
        return names

    def swf(self, file):
        if file not in self.swfs:
            self.swfs[file] = SwfAsset(self.read_original(file))
        return self.swfs[file]

    def anm(self, file):
        if file not in self.anms:
            self.anms[file] = read_anm(self.read_original(file))
        return self.anms[file]

    @staticmethod
    def physical(file):
        if file.startswith('Animation_'):
            return 'anims/' + file[:-4] + '.anm'
        return file

    def index(self):
        files = list(self.game.glob('SFX_*.swf')) + list((self.game / 'bones').glob('*.swf'))
        # A few costume-specific signature parts reside in Gfx containers.
        for r in self.costumes.values():
            for k, v in r.items():
                if k.startswith('SwapCustomArt') and v.startswith('Gfx_'):
                    files.append(self.game / v.split('/')[0])
        for f in sorted(set(files)):
            name = f.relative_to(self.game).as_posix()
            _, _, exports = read_swf(self.read_original(name))
            for symbol in exports:
                self.export_index.setdefault(symbol, []).append(name)
        for f in sorted((self.game / 'anims').glob('*.anm')):
            name = f.relative_to(self.game).as_posix()
            for c in read_anm(self.read_original(name)):
                self.class_index[(c['file'], c['index'])] = (name, c['key'])
                for a in c['animations']:
                    if a['name'].startswith(('Attack', 'Grab', 'Hit')):
                        self.animation_index.setdefault(a['name'], []).append((name, c['key']))

    def issue(self, owner, text):
        if text not in self.report[owner]['unresolved']:
            self.report[owner]['unresolved'].append(text)

    def replace_swf(self, owner, file, name, source_file, source_name):
        if source_name not in self.swf(source_file).exports:
            candidates = self.export_index.get(source_name, [])
            if len(candidates) == 1:
                source_file = candidates[0]
        # A missing destination is not permission to patch a similarly named base asset.
        # In particular, global fallback here modified vanilla hit flashes in v0.3.
        if (file, name) in self.protected_graphics:
            raise ValueError('Shared base-game effect is protected')
        op = ('swf', file, name, source_file, source_name)
        if op in self.operations:
            return
        asset = self.swf(file)
        saved = (list(asset.imported), dict(asset.import_map), asset.next_id, dict(asset.replacements))
        try:
            asset.replace_symbol(name, self.swf(source_file), source_name, source_file, self.authoritative)
        except Exception:
            asset.imported, asset.import_map, asset.next_id, asset.replacements = saved
            raise
        self.operations.add(op)
        self.report[owner]['sprite_replacements'] += 1

    def replace_animation(self, owner, destination_name, source_name):
        if destination_name in self.protected_animations:
            raise ValueError('Shared base-game animation is protected')
        destinations = self.animation_index.get(destination_name, [])
        if not destinations:
            raise ValueError('Destination animation was not found')
        count = 0
        for file, key in destinations:
            cls = next(c for c in self.anm(file) if c['key'] == key)
            source = next((a for a in cls['animations'] if a['name'] == source_name), None)
            if source is None:
                continue
            target = next(a for a in cls['animations'] if a['name'] == destination_name)
            op = ('animation', file, key, destination_name, source_name)
            if op in self.operations:
                count += 1
                continue
            target.clear()
            target.update(copy.deepcopy(source))
            target['name'] = destination_name
            self.operations.add(op)
            self.report[owner]['animation_replacements'] += 1
            count += 1
        if not count:
            raise ValueError('Base animation was not found in the same rig')

    def replace_rig(self, owner, dest_file, dest_name, source_file, source_name):
        destination_ref = self.class_index.get((dest_file, dest_name))
        source_ref = self.class_index.get((source_file, source_name))
        if not destination_ref or (not source_ref and (source_file, source_name) not in self.virtual_rigs):
            raise ValueError('Animation rig was not found')
        df, dk = destination_ref
        sf, sk = source_ref if source_ref else (self.physical(source_file), source_name)
        op = ('rig', df, dk, sf, sk)
        if op in self.operations:
            return
        destination = next(c for c in self.anm(df) if c['key'] == dk)
        source = self.rig(source_file, source_name)
        destination['animations'] = copy.deepcopy(source['animations'])
        destination['file'] = source['file']
        self.operations.add(op)
        self.report[owner]['rig_replacements'] += 1

    def replace_graphic(self, owner, dest_file, dest_name, source_file, source_name):
        if (dest_file, dest_name) in self.protected_graphics:
            note = f'{dest_file}/{dest_name}: vanilla shared effect retained'
            if note not in self.report[owner]['preserved_shared_effects']:
                self.report[owner]['preserved_shared_effects'].append(note)
            return
        target = (dest_file, dest_name)
        source = (source_file, source_name)
        if target in self.explicit_targets and self.explicit_targets[target] != source:
            note = f'{dest_name}: shared artwork uses one normal base variant for several moves'
            if note not in self.report[owner]['approximations']:
                self.report[owner]['approximations'].append(note)
            return
        if dest_file.startswith('Animation_') or source_file.startswith('Animation_'):
            if dest_file.startswith('Animation_') and source_file.startswith('Animation_'):
                result = self.replace_rig(owner, dest_file, dest_name, source_file, source_name)
            elif source_file.startswith('Animation_'):
                result = self.rig_to_sprite(owner, dest_file, dest_name, source_file, source_name)
            else:
                self.pending_conversions.append((owner, dest_file, dest_name, source_file, source_name))
                result = None
        else:
            result = self.replace_swf(owner, dest_file, dest_name, source_file, source_name)
        self.explicit_targets[target] = source
        return result

    def rig_to_sprite(self, owner, dest_file, dest_name, source_file, source_name):
        op = ('rig-to-sprite', dest_file, dest_name, source_file, source_name)
        if op in self.operations:
            return
        source_cls = self.rig(source_file, source_name)
        ready = next((a for a in source_cls['animations'] if a['name'] == 'Ready'), None)
        if not ready:
            raise ValueError('Source effect rig has no Ready animation')
        asset = self.swf(dest_file)
        ident = asset.exports.get(dest_name)
        if ident not in asset.defs or asset.defs[ident][0] != 39:
            raise ValueError('Destination effect has no sprite timeline')
        saved = (list(asset.imported), dict(asset.import_map), dict(asset.snapshot_map), asset.next_id)
        try:
            frames = decode_frames(ready)
            controls, old_depths = [], 0
            for frame in frames:
                for depth in range(1, old_depths + 1):
                    controls.append((28, struct.pack('<H', depth)))
                for depth, bone in enumerate(frame['bones'], 1):
                    bone_name = self.bone_names[bone['id']]
                    file = self.bone_file(source_cls['file'], bone_name)
                    if not file:
                        raise ValueError(f'Bone source not found for {bone_name}')
                    bone_asset = self.swf(file)
                    bone_id = bone_asset.exports.get(bone_name)
                    if bone_id is None:
                        raise ValueError(f'Bone export not found for {bone_name}')
                    image = asset.snapshot_symbol(bone_asset, bone_id, bone['frame'], file)
                    body = bytes([2 | 4 | 8]) + struct.pack('<HH', depth, image)
                    body += swf_matrix(bone['transform'], bone['xy']) + swf_alpha(bone['opacity'])
                    controls.append((26, body))
                old_depths = len(frame['bones'])
                controls.append((1, b''))
            controls.append((0, b''))
            body = struct.pack('<HH', ident, len(frames)) + tags_bytes(controls)
            asset.replacements[ident] = (39, body)
        except Exception:
            asset.imported, asset.import_map, asset.snapshot_map, asset.next_id = saved
            raise
        self.operations.add(op)
        self.report[owner]['format_conversions'] += 1

    def sprite_to_rig(self, owner, dest_file, dest_name, source_file, source_name):
        op = ('sprite-to-rig', dest_file, dest_name, source_file, source_name)
        if op in self.operations:
            return
        ref = self.class_index.get((dest_file, dest_name))
        if not ref:
            raise ValueError('Destination animation rig not found')
        af, ak = ref
        destination = next(c for c in self.anm(af) if c['key'] == ak)
        ready = next((a for a in destination['animations'] if a['name'] == 'Ready'), None)
        if not ready:
            raise ValueError('Destination rig has no Ready animation')
        frames = decode_frames(ready)
        bones = [b for frame in frames for b in frame['bones']]
        # Reuse an existing, now-unused crossover-only bone slot. No new game-data IDs.
        marker_names = [v.split('/', 1)[1] for k, v in self.costumes[owner].items()
                        if k.startswith('SwapCustomArt') and v]
        marker_names.extend(['Swap' + owner, owner])
        markers = [m.lower() for m in marker_names]
        pending = {self.class_index.get((df, dn)) for _, df, dn, _, _ in self.pending_conversions}
        if af not in self.used_bone_cache:
            used = set()
            for c in self.anm(af):
                if (af, c['key']) in pending:
                    continue
                for animation in c['animations']:
                    used.update(b['id'] for f in decode_frames(animation) for b in f['bones'])
            self.used_bone_cache[af] = used
        used = self.used_bone_cache[af]
        preferred = [b['id'] for b in bones]
        candidates = preferred + [i for i, n in enumerate(self.bone_names) if n and any(m in n.lower() for m in markers)]
        bone_id = None
        for candidate in candidates:
            name = self.bone_names[candidate]
            if candidate in used or candidate in self.reserved_bones or not any(m in name.lower() for m in markers):
                continue
            candidate_file = self.bone_sources.get((dest_file, name))
            if candidate_file and name in self.swf(candidate_file).exports:
                bone_id = candidate
                break
        if bone_id is None:
            if '_global' not in self.used_bone_cache:
                self.progress('Checking unused crossover artwork slots…')
                globally_used = set()
                for path in (self.game / 'anims').glob('*.anm'):
                    logical_path = path.relative_to(self.game).as_posix()
                    classes = self.anms.get(logical_path)
                    if classes is None:
                        classes = read_anm(self.read_original(logical_path))
                    for cls in classes:
                        if (logical_path, cls['key']) in pending:
                            continue
                        for anim in cls['animations']:
                            globally_used.update(b['id'] for f in decode_frames(anim) for b in f['bones'])
                self.used_bone_cache['_global'] = globally_used
            globally_used = self.used_bone_cache['_global']
            for candidate, name in enumerate(self.bone_names):
                if not name or 'swap' not in name.lower() or candidate in globally_used or candidate in self.reserved_bones:
                    continue
                candidate_file = self.bone_sources.get((dest_file, name))
                if candidate_file and name in self.swf(candidate_file).exports:
                    bone_id = candidate
                    break
        if bone_id is None:
            raise ValueError('No unused crossover-only bone slot is available')
        bone_name = self.bone_names[bone_id]
        file = self.bone_sources.get((dest_file, bone_name))
        if not file:
            raise ValueError('Destination bone source not found')
        source = self.swf(source_file)
        source_id = source.exports.get(source_name)
        if source_id not in source.defs or source.defs[source_id][0] != 39:
            raise ValueError('Source effect has no sprite timeline')
        count = struct.unpack_from('<H', source.defs[source_id][1], 2)[0]
        animation = single_bone_animation('Ready', bone_id, count)
        self.replace_swf(owner, file, bone_name, source_file, source_name)
        destination['animations'] = [animation]
        destination['file'] = dest_file
        self.reserved_bones.add(bone_id)
        self.operations.add(op)
        self.report[owner]['format_conversions'] += 1

    def legacy(self, selected):
        def helper_issue(owner, text):
            if text not in self.report[owner]['helper_warnings']:
                self.report[owner]['helper_warnings'].append(text)
        for owner in sorted(selected):
            row = self.costumes[owner]
            for field, value in row.items():
                if not field.startswith('SwapCustomArt') or not value:
                    continue
                logical, marker = value.split('/', 1)
                file = 'bones/Bones_' + logical[len('Animation_'):] if logical.startswith('Animation_') else logical
                asset = self.swf(file)
                for symbol in asset.exports:
                    if marker not in symbol:
                        continue
                    base = symbol.replace('_' + marker, '').replace(marker, '')
                    if base == symbol:
                        continue
                    source_files = self.export_index.get(base, [])
                    if file in source_files:
                        source = file
                    else:
                        same_kind = [f for f in source_files if f.startswith('bones/') == file.startswith('bones/')]
                        source = same_kind[0] if len(same_kind) == 1 else None
                    if not source:
                        helper_issue(owner, f'{file}: {symbol}: no unique base graphical symbol')
                        continue
                    try:
                        self.replace_swf(owner, file, symbol, source, base)
                    except ValueError as e:
                        helper_issue(owner, f'{file}: {symbol}: {e}')
                if logical.startswith('Animation_'):
                    anm_file = self.physical(logical)
                    if (self.game / anm_file).exists():
                        for c in self.anm(anm_file):
                            for a in c['animations']:
                                if marker in a['name'] and a['name'].startswith('Attack') and (row['_kind'] == 'special' or a['name'] in self.signature_animations):
                                    base = a['name'].replace('_' + marker, '').replace(marker, '')
                                    try:
                                        self.replace_animation(owner, a['name'], base)
                                    except ValueError as e:
                                        helper_issue(owner, f'{a["name"]}: {e}')

    @staticmethod
    def anim_name(value):
        return re.sub(r'^\[[^]]+\]', '', value).split(':')[-1]

    def explicit(self, selected):
        self.authoritative = True
        for node in self.swaps:
            owner, power_name = node.get('OwnerCostume'), node.findtext('TargetPower', '')
            if owner not in selected or power_name.startswith(('Taunt', 'UITaunt')):
                continue
            signature = 'Smash' in power_name
            special = self.costumes[owner]['_kind'] == 'special'
            if not signature and not special and not len(node.find('HitGfx') or []):
                continue
            base = self.powers.get(power_name)
            if not base:
                self.report[owner]['helper_warnings'].append(f'{power_name}: inactive power is absent from the current game table')
                continue
            for field in ('CastAnim', 'GrabAnim', 'HitReactAnim'):
                if not signature and not special:
                    continue
                dest = node.findtext(field, '')
                src = base.get(field, '')
                if dest and src:
                    dest, src = self.anim_name(dest), self.anim_name(src)
                    if dest != src:
                        try:
                            self.replace_animation(owner, dest, src)
                        except ValueError as e:
                            self.issue(owner, f'{power_name} {field} {dest}: {e}')
            for field in ('CastGfx', 'FireGfx', 'HitGfx'):
                if not signature and not special and field != 'HitGfx':
                    continue
                gfx = node.find(field)
                if gfx is None or not len(gfx):
                    continue
                dest_name = gfx.findtext('AnimClass', base.get(field + '.AnimClass', ''))
                dest_file = gfx.findtext('AnimFile', base.get(field + '.AnimFile', ''))
                src_name, src_file = base.get(field + '.AnimClass', ''), base.get(field + '.AnimFile', '')
                if not dest_name or not dest_file or (dest_name, dest_file) == (src_name, src_file):
                    continue
                if not src_name or not src_file:
                    self.issue(owner, f'{power_name} {field}: crossover-only effect has no base graphic')
                    continue
                # The renderer expands _Both into front and rear layers.
                if '_Both' in dest_name:
                    layers = ('Front', 'Rear')
                elif '_Both' in src_name:
                    if '_Rear' in dest_name:
                        layers = ('Rear',)
                    elif '_Front' in dest_name:
                        layers = ('Front',)
                    else:
                        if src_file.startswith('Animation_'):
                            src_name = self.composite_rig(src_file, src_name)
                        else:
                            src_file, src_name = self.composite_sprite(src_file, src_name)
                        self.report[owner]['approximations'].append(f'{dest_name}: base front/rear layers combined into one render layer')
                        layers = (None,)
                else:
                    layers = (None,)
                for layer in layers:
                    dn = dest_name.replace('_Both', '_' + layer) if layer else dest_name
                    sn = src_name.replace('_Both', '_' + layer) if layer else src_name
                    try:
                        destinations = self.random_names(dest_file, dn)
                        sources = self.random_names(src_file, sn)
                        if len(sources) > 1 and len(destinations) == 1:
                            self.report[owner]['approximations'].append(f'{dn}: one normal variant replaces a randomized base flash')
                        for i, destination in enumerate(destinations):
                            self.replace_graphic(owner, dest_file, destination, src_file, sources[i % len(sources)])
                    except (ValueError, FileNotFoundError) as e:
                        self.issue(owner, f'{power_name} {field} {dn}: {e}')

    def build(self, selected=None):
        selected = set(selected or self.costumes)
        if not selected <= self.costumes.keys():
            raise ValueError('Unrecognized crossover selection')
        self.progress('Indexing graphical assets and animations…')
        self.index()
        self.progress('Mapping crossover artwork to base legends…')
        self.legacy(selected)
        self.explicit(selected)
        self.progress('Converting remaining effect formats…')
        for owner, df, dn, sf, sn in list(dict.fromkeys(self.pending_conversions)):
            try:
                self.sprite_to_rig(owner, df, dn, sf, sn)
            except ValueError as e:
                self.issue(owner, f'{dn}: {e}')
        patches = {}
        self.progress('Verifying generated asset files…')
        for file, asset in self.swfs.items():
            if asset.replacements:
                for protected_file, name in self.protected_graphics:
                    if protected_file == file:
                        ident = asset.exports.get(name)
                        if ident in asset.replacements:
                            raise ValueError(f'Protected vanilla effect was modified: {file}/{name}')
                patches[file] = asset.build()
        for file, classes in self.anms.items():
            if any(op[1] == file and op[0] in ('animation', 'rig') for op in self.operations):
                data = encode_anm(classes)
                checked = read_anm(data)
                expected = [(c['key'], c['index'], c['file'], [(a['name'], a['body']) for a in c['animations']]) for c in classes]
                actual = [(c['key'], c['index'], c['file'], [(a['name'], a['body']) for a in c['animations']]) for c in checked]
                if actual != expected:
                    raise ValueError('Animation serialization verification failed')
                patches[file] = data
        report = {k: v for k, v in self.report.items() if k in selected}
        return patches, {'crossovers': report, 'files_changed': len(patches),
                         'crossover_entries': len(set(report) & self.crossover_names),
                         'special_skin_entries': len(set(report) & self.special_names),
                         'unused_definitions_removed': sum(getattr(a, 'pruned_imports', 0) for a in self.swfs.values()),
                         'asset_bytes_original': sum(len(self.read_original(f)) for f in patches),
                         'asset_bytes_patched': sum(len(v) for v in patches.values()),
                         'sprite_replacements': sum(v['sprite_replacements'] for v in report.values()),
                         'animation_replacements': sum(v['animation_replacements'] for v in report.values()),
                         'rig_replacements': sum(v['rig_replacements'] for v in report.values()),
                         'format_conversions': sum(v['format_conversions'] for v in report.values())}
