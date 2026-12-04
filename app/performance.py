"""Optional asset-level optimization for decorative map animations."""
import re

from animation_frames import decode_frames, effect_animation
from asset_probe import read_anm
from crossover_engine import encode_anm

EXCLUDE = re.compile(r'plat|jump.?pad|wall|warning|trap|door|force.?field|crack|attack|hit|teleport|switch|laser', re.I)
AMBIENT = re.compile(
    r'bird|candle.?glow|city.?lights|skele.?whisp|smoke|wire.?crow|wire.?wave|blu.?light|cloud.?flash|'
    r'lava(?:chunks|falls|river)|pink.?blink|red.?eye|stain.?glass.?shine|window|ember|moon.?glow|star01|'
    r'crow|blossums|screen.?flicker|sun.?ray|big.?lum|cattail|cave.?bats|circle.?ripples|'
    r'DR(?:BackShine|CenterAdd|CircleBack|CircleShine|Line|RingShine|ShineMain)|dragon.?fly|eye.?move|god.?ray|'
    r'lum.?dust|ramen|traffic|MiamiDome(?:BigLogo|Cop|Face|Sign)|MosMilFalc|MosTrail|orange.?dot|'
    r'rayman.?lil.?lum|rayman.?sun|SB(?:Bubble|Jelly|SquidW)|Seven(?:Flower|GreenLight|RedLight|Screen|SmallYellow|YellaLight|YellowLight)|'
    r'skinny.?light.?ray|sparkle.?group|sprite.?group|swamp|Terminoid(?:CatPaw|Fan|GemShine|Sign|Sparkle)', re.I)


def decorative(name):
    return bool(AMBIENT.search(name)) and not EXCLUDE.search(name)


def build_performance_patch(session, progress=lambda s: None):
    patches, details = {}, []
    frame_count, placement_count, original_bytes = 0, 0, 0
    progress('Preparing the optional scenery preset…')
    for path in sorted((session.game / 'anims').glob('*MapArt*.anm')):
        file = path.relative_to(session.game).as_posix()
        original = session.read_original(file)
        classes = read_anm(original)
        changed = []
        original_by_key = {c['key']: c['raw'] for c in classes}
        for cls in classes:
            if not decorative(cls['index']):
                continue
            ready = next((a for a in cls['animations'] if a['name'] == 'Ready'), None)
            if ready is None or ready['meta'][0] <= 1:
                continue
            frames = decode_frames(ready)
            frame_count += len(frames)
            placement_count += sum(len(f['bones']) for f in frames)
            cls['animations'] = [effect_animation([{'id': 0, 'bones': []}])]
            changed.append(cls['index'])
        if not changed:
            continue
        data = encode_anm(classes)
        checked = read_anm(data)
        for cls in checked:
            if cls['index'] in changed:
                frames = decode_frames(cls['animations'][0])
                if len(frames) != 1 or frames[0]['bones']:
                    raise ValueError('Decorative animation is not empty')
            elif cls['raw'] != original_by_key[cls['key']]:
                raise ValueError('A protected map animation was changed')
        patches[file] = data
        original_bytes += len(original)
        details.append({'file': file, 'decorative_animations_removed': changed})
    return patches, {'kind': 'performance', 'files_changed': len(patches),
                     'ambient_animations_removed': sum(len(d['decorative_animations_removed']) for d in details),
                     'decorative_frames_removed': frame_count,
                     'bone_placements_removed': placement_count,
                     'asset_bytes_original': original_bytes, 'asset_bytes_patched': sum(map(len, patches.values())),
                     'details': details}
