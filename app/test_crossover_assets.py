import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from animation_frames import decode_frames, effect_animation, single_bone_animation
from asset_probe import read_swf
from crossover_engine import Planner, SwfAsset, encode_swf, tags_bytes, character_position
import crossover_toggle as app
from signature_toggle import atomic_write, sha


def sample_swf(symbol_name, root_id, child_id):
    # Minimal rectangle/frame header and vector-like child content, with an exported sprite.
    header = b'FWS\x0f' + b'\x00' * 4 + b'\x08\x00\x00\x18\x01\x00'
    child = struct.pack('<H', child_id) + b'\x08\x00\x00\x00\x00\x00'
    place = b'\x02' + struct.pack('<HH', 1, child_id)
    sprite = struct.pack('<HH', root_id, 1) + tags_bytes([(26, place), (1, b''), (0, b'')])
    exported = struct.pack('<HH', 1, root_id) + symbol_name.encode() + b'\x00'
    return encode_swf(header, [(69, b'\x08\x00\x00\x00'), (32, child), (39, sprite),
                               (82, b'unchanged-script'), (76, exported), (1, b''), (0, b'')])


def report():
    return {'crossovers': {'Example': {'sprite_replacements': 2, 'animation_replacements': 0,
            'rig_replacements': 0, 'format_conversions': 0, 'approximations': [], 'unresolved': []}},
            'files_changed': 2, 'sprite_replacements': 2, 'animation_replacements': 0,
            'rig_replacements': 0, 'format_conversions': 0}


class AssetTests(unittest.TestCase):
    def test_missing_crossover_export_never_falls_back_to_vanilla_destination(self):
        planner = Planner.__new__(Planner)
        baseline = SwfAsset(sample_swf('base', 2, 1))
        target = SwfAsset(sample_swf('crossover', 2, 1))
        planner.swfs = {'SFX_HitReacts.swf': baseline, 'SFX_Custom.swf': target}
        planner.export_index = {'base': ['SFX_HitReacts.swf']}
        planner.protected_graphics = set()
        planner.operations, planner.authoritative = set(), True
        planner.report = {'Example': {'sprite_replacements': 0}}
        with self.assertRaisesRegex(ValueError, 'export not found'):
            planner.replace_swf('Example', 'SFX_Custom.swf', 'base', 'SFX_HitReacts.swf', 'base')
        self.assertEqual(baseline.replacements, {})
        self.assertEqual(target.replacements, {})

    def test_shared_vanilla_effect_is_preserved(self):
        planner = Planner.__new__(Planner)
        planner.protected_graphics = {('SFX_HitReacts.swf', 'a_HitReact01')}
        planner.report = {'Example': {'preserved_shared_effects': []}}
        planner.replace_graphic('Example', 'SFX_HitReacts.swf', 'a_HitReact01', 'SFX_Custom.swf', 'other')
        self.assertEqual(len(planner.report['Example']['preserved_shared_effects']), 1)

    def test_shared_vanilla_attack_animation_is_locked(self):
        planner = Planner.__new__(Planner)
        planner.protected_animations = {'AttackNeutral'}
        with self.assertRaisesRegex(ValueError, 'protected'):
            planner.replace_animation('Example', 'AttackNeutral', 'SomeOtherAttack')

    def test_performance_filters_keep_hazards_and_platforms(self):
        from performance import decorative
        for name in ['a__AnimationFireWallWARNING', 'a__AnimationJumpPadL', 'a__AnimationREFPlatformLight',
                     'a__AnimationAOTPlatDust01', 'a__AnimationLightningWall', 'a__AnimationREFForceField1']:
            self.assertFalse(decorative(name), name)
        for name in ['a__AnimationATLABirdGroup01', 'a__AnimationCandleGlow1', 'a__AnimationBP10MoonGlow01']:
            self.assertTrue(decorative(name), name)

    def test_graph_import_remaps_ids_and_preserves_bindings(self):
        source = SwfAsset(sample_swf('base', 2, 1))
        destination = SwfAsset(sample_swf('crossover', 2, 1))
        destination.replace_symbol('crossover', source, 'base', 'source.swf')
        result = destination.build()
        _, tags, exports = read_swf(result)
        self.assertEqual(exports, {'crossover': 2})
        self.assertEqual([b for k, b in tags if k == 82], [b'unchanged-script'])
        ids = [struct.unpack_from('<H', b)[0] for k, b in tags if k in (32, 39)]
        self.assertEqual(len(ids), len(set(ids)))
        sprite = next(b for k, b in tags if k == 39 and struct.unpack_from('<H', b)[0] == 2)
        from crossover_engine import tags_from
        placement = next(b for k, b in tags_from(sprite, 4) if k == 26)
        imported = struct.unpack_from('<H', placement, character_position(26, placement))[0]
        self.assertNotEqual(imported, 1)
        self.assertIn(imported, ids)

    def test_anm_effect_frames_preserve_pose_values(self):
        animation = single_bone_animation('Ready', 700, 4)
        frames = decode_frames(animation)
        self.assertEqual([f['bones'][0]['frame'] for f in frames], [1, 2, 3, 4])
        frames[1]['bones'][0]['transform'] = (1.25, 0.125, -0.125, 1.25)
        frames[1]['bones'][0]['xy'] = (-20., 5.)
        frames[1]['bones'][0]['opacity'] = 128 / 255
        self.assertEqual(decode_frames(effect_animation(frames)), frames)

    def test_asset_path_rejects_game_data_and_traversal(self):
        for value in ['Game.swz', 'Init.swz', 'BrawlhallaAir.swf', '../SFX_X.swf', '/SFX_X.swf',
                      'bones/../Game.swz', r'bones\Bones_X.swf']:
            self.assertFalse(app.allowed_asset(value), value)
        for value in ['SFX_Orb.swf', 'bones/Bones_Orb.swf', 'anims/Animation_Orb.anm']:
            self.assertTrue(app.allowed_asset(value), value)

    def fixture(self, root):
        game = root / 'game'
        game.mkdir()
        (game / 'Game.swz').write_bytes(b'protected-original-data')
        for name in ['SFX_Orb.swf', 'SFX_Scythe.swf']:
            (game / name).write_bytes(('original-' + name).encode())
        return game

    @patch.object(app, 'game_running', return_value=False)
    def test_apply_and_exact_restore_keep_data_unchanged(self, _):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = self.fixture(root)
            session = app.CrossoverSession(game, root / 'state')
            original = {n: (game / n).read_bytes() for n in ('Game.swz', 'SFX_Orb.swf', 'SFX_Scythe.swf')}
            patches = {'SFX_Orb.swf': b'patched-orb', 'SFX_Scythe.swf': b'patched-scythe'}
            session.apply(prepared=(patches, report()))
            self.assertEqual((game / 'Game.swz').read_bytes(), original['Game.swz'])
            app.CrossoverSession(game, root / 'state').restore()
            for name, value in original.items():
                self.assertEqual((game / name).read_bytes(), value)

    @patch.object(app, 'game_running', return_value=False)
    def test_interrupted_install_rolls_back_and_remains_recoverable(self, _):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = self.fixture(root)
            original = {n: (game / n).read_bytes() for n in ('SFX_Orb.swf', 'SFX_Scythe.swf')}
            session = app.CrossoverSession(game, root / 'state')
            fault = [True]
            def failing_write(path, data):
                if Path(path).resolve() == (game / 'SFX_Scythe.swf').resolve() and fault[0]:
                    fault[0] = False
                    raise OSError('simulated installation failure')
                atomic_write(path, data)
            with patch.object(app, 'atomic_write', side_effect=failing_write):
                with self.assertRaises(OSError):
                    session.apply(prepared=({'SFX_Orb.swf': b'new-orb', 'SFX_Scythe.swf': b'new-scythe'}, report()))
            self.assertFalse(fault[0], 'The simulated write failure must be reached')
            for name, value in original.items():
                self.assertEqual((game / name).read_bytes(), value)
            app.CrossoverSession(game, root / 'state').restore()
            for name, value in original.items():
                self.assertEqual((game / name).read_bytes(), value)

    @patch.object(app, 'game_running', return_value=False)
    def test_enchantress_backup_migrates_without_becoming_new_original(self, _):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = self.fixture(root)
            session = app.CrossoverSession(game, root / 'state')
            name, original = 'SFX_Orb.swf', (game / 'SFX_Orb.swf').read_bytes()
            old_patch = b'enchantress-test'
            (game / name).write_bytes(old_patch)
            backup = session.state / 'original' / name
            backup.parent.mkdir(parents=True)
            backup.write_bytes(original)
            session.manifest_path.write_text(json.dumps({'version': '0.2.0', 'game_swz_sha256': session.protected['Game.swz'],
                'files': {name: {'original_sha256': sha(original), 'patched_sha256': sha(old_patch)}}}))
            migrated = app.CrossoverSession(game, root / 'state')
            migrated.apply(prepared=({'SFX_Orb.swf': b'all-crossovers', 'SFX_Scythe.swf': b'all-scythe'}, report()))
            self.assertEqual(backup.read_bytes(), original)
            app.CrossoverSession(game, root / 'state').restore()
            self.assertEqual((game / name).read_bytes(), original)

    @patch.object(app, 'game_running', return_value=False)
    def test_independent_presets_and_restore_everything(self, _):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = self.fixture(root)
            scene = game / 'anims/Animation_MapArtAnims.anm'
            scene.parent.mkdir()
            scene.write_bytes(b'original-scenery')
            originals = {n: (game / n).read_bytes() for n in ('Game.swz', 'SFX_Orb.swf', 'SFX_Scythe.swf', 'anims/Animation_MapArtAnims.anm')}
            session = app.CrossoverSession(game, root / 'state')
            session.apply(prepared=({'SFX_Orb.swf': b'signature-orb', 'SFX_Scythe.swf': b'signature-scythe'}, report()))
            perf = ({'anims/Animation_MapArtAnims.anm': b'lean-scenery'}, {'kind': 'performance', 'files_changed': 1})
            app.CrossoverSession(game, root / 'state').apply(prepared=perf, group='performance')
            self.assertEqual((game / 'SFX_Orb.swf').read_bytes(), b'signature-orb')
            app.CrossoverSession(game, root / 'state').restore('signature')
            self.assertEqual(scene.read_bytes(), b'lean-scenery')
            self.assertEqual((game / 'SFX_Orb.swf').read_bytes(), originals['SFX_Orb.swf'])
            app.CrossoverSession(game, root / 'state').apply(prepared=({'SFX_Orb.swf': b'new-signatures', 'SFX_Scythe.swf': b'new-scythe'}, report()))
            self.assertEqual(scene.read_bytes(), b'lean-scenery')
            app.CrossoverSession(game, root / 'state').restore('performance')
            self.assertEqual((game / 'SFX_Orb.swf').read_bytes(), b'new-signatures')
            self.assertEqual(scene.read_bytes(), originals['anims/Animation_MapArtAnims.anm'])
            app.CrossoverSession(game, root / 'state').restore()
            for name, value in originals.items():
                self.assertEqual((game / name).read_bytes(), value)


if __name__ == '__main__':
    unittest.main()

