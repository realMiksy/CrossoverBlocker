"""Asset-only signature control and optional scenery optimization, version 0.4.0."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from crossover_engine import Planner
from signature_toggle import atomic_write, detect_game, game_running, sha
VERSION = '0.4.0'
PROTECTED = ('Game.swz', 'Init.swz', 'Engine.swz', 'Dynamic.swz', 'BrawlhallaAir.swf')

def allowed_asset(name):
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or '\\' in name:
        return False
    if len(p.parts) == 2:
        return p.parts[0] == 'bones' and p.suffix == '.swf' or (p.parts[0] == 'anims' and p.suffix == '.anm')
    return len(p.parts) == 1 and p.suffix == '.swf' and p.name.startswith(('SFX_', 'Gfx_'))

class CrossoverSession:

    def __init__(self, game, state_root=None):
        self.game = Path(game).resolve()
        root = Path(state_root or Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'BrawlhallaSignatureAssets')
        self.state = root / sha(str(self.game).lower().encode())[:16]
        self.manifest_path = self.state / 'state.json'
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else None
        self.originals, self.current = ({}, {})
        self.protected = {name: sha((self.game / name).read_bytes()) for name in PROTECTED if (self.game / name).exists()}
        if self.manifest:
            expected = self.manifest.get('protected_sha256', {'Game.swz': self.manifest['game_swz_sha256']})
            if any((self.protected.get(n) != v for n, v in expected.items())):
                raise ValueError('Game version changed. This build will not overwrite assets from a different version. Use Steam Verify integrity if recovery is needed.')
            for name in self.manifest['files']:
                self.read_original(name)

    def read_original(self, name):
        if not allowed_asset(name):
            raise ValueError(f'Asset path is not allowed: {name}')
        if name in self.originals:
            return self.originals[name]
        data = (self.game / name).read_bytes()
        self.current[name] = data
        info = (self.manifest or {}).get('files', {}).get(name)
        if info:
            allowed = [info['original_sha256'], info['patched_sha256'], *info.get('accepted_sha256', [])]
            if sha(data) not in allowed:
                raise ValueError(f'{name} changed outside this tool; refusing to overwrite it')
            original = (self.state / 'original' / name).read_bytes()
            if sha(original) != info['original_sha256']:
                raise ValueError(f'Backup verification failed: {name}')
        else:
            original = data
        self.originals[name] = original
        return original

    def guard(self, targets):
        if game_running():
            raise ValueError('Close Brawlhalla before switching signatures')
        for name, value in self.protected.items():
            if sha((self.game / name).read_bytes()) != value:
                raise ValueError('Game data changed during the operation; scan again')
        for name in targets:
            if (self.game / name).read_bytes() != self.current[name]:
                raise ValueError(f'{name} changed during the operation; scan again')

    def write_transaction(self, contents):
        if not all((allowed_asset(n) for n in contents)):
            raise ValueError('Refusing to write a non-asset file')
        self.guard(contents)
        written = []
        try:
            for name in sorted(contents):
                if game_running():
                    raise ValueError('Brawlhalla started during the switch')
                if contents[name] == self.current[name]:
                    continue
                atomic_write(self.game / name, contents[name])
                written.append(name)
                if (self.game / name).read_bytes() != contents[name]:
                    raise ValueError(f'Installed asset verification failed: {name}')
            for name, value in self.protected.items():
                if sha((self.game / name).read_bytes()) != value:
                    raise ValueError('Game data changed during the operation')
        except Exception:
            for name in reversed(written):
                atomic_write(self.game / name, self.current[name])
            raise
        self.current.update(contents)

    def prepare(self, selected=None, progress=lambda s: None):
        planner = Planner(self.game, self.read_original, progress)
        return planner.build(selected)

    def apply(self, selected=None, progress=lambda s: None, prepared=None, group='signature'):
        if group not in ('signature', 'performance'):
            raise ValueError('Unknown asset group')
        self.guard(self.current)
        patches, report = prepared if prepared is not None else self.prepare(selected, progress)
        if not patches:
            raise ValueError('No replacements were generated for this selection')
        if not all((allowed_asset(n) for n in patches)):
            raise ValueError('Planner tried to write a non-asset file')
        tracked = set((self.manifest or {}).get('files', {})) | set(patches)
        contents = {}
        for name in tracked:
            original = self.read_original(name)
            old_info = (self.manifest or {}).get('files', {}).get(name)
            old_group = old_info.get('group', 'signature') if old_info else group
            if name in patches:
                if old_info and old_group != group:
                    raise ValueError(f'The two presets overlap on {name}; refusing to overwrite the other preset')
                contents[name] = patches[name]
            elif old_group == group:
                contents[name] = original
            else:
                contents[name] = self.current[name]
        self.guard(tracked)
        manifest = {'version': VERSION, 'game_directory': str(self.game), 'game_swz_sha256': self.protected['Game.swz'], 'protected_sha256': self.protected, 'selection': list(report.get('crossovers', {})) if group == 'signature' else (self.manifest or {}).get('selection', []), 'files': {}}
        progress('Saving and verifying original backups…')
        for name in sorted(tracked):
            original = self.read_original(name)
            backup = self.state / 'original' / name
            if backup.exists() and backup.read_bytes() != original:
                raise ValueError(f'Unexpected original backup: {name}')
            atomic_write(backup, original)
            previous = (self.manifest or {}).get('files', {}).get(name, {})
            accepted = set(previous.get('accepted_sha256', []))
            if previous.get('patched_sha256'):
                accepted.add(previous['patched_sha256'])
            manifest['files'][name] = {'original_sha256': sha(original), 'patched_sha256': sha(contents[name]), 'accepted_sha256': sorted(accepted), 'group': previous.get('group', 'signature') if previous else group}
        atomic_write(self.manifest_path, json.dumps(manifest, indent=2).encode())
        if group == 'signature':
            atomic_write(self.state / 'coverage.json', json.dumps(report, indent=2).encode())
            atomic_write(self.state / 'coverage.txt', coverage_text(report).encode('utf-8'))
        else:
            atomic_write(self.state / 'performance.json', json.dumps(report, indent=2).encode())
        progress('Installing and verifying signature assets…')
        self.write_transaction(contents)
        self.manifest = manifest
        return report

    def restore(self, group=None):
        if not self.manifest:
            return 0
        names = [name for name, info in self.manifest['files'].items() if group is None or info.get('group', 'signature') == group]
        contents = {n: self.read_original(n) for n in names}
        self.write_transaction(contents)
        return len(contents)

def coverage_text(report):
    rows = report['crossovers']
    lines = [f'Crossover signature visuals {VERSION}', '', f"Crossover entries: {report.get('crossover_entries', len(rows))}", f"Epic / special skins: {report.get('special_skin_entries', 0)}", f"Asset files changed: {report['files_changed']}", f"Artwork mappings: {report['sprite_replacements']}", f"Attack animation mappings: {report['animation_replacements']}", f"Effect rig mappings: {report['rig_replacements']}", f"Effect format conversions: {report['format_conversions']}", '', f"Unused imported definitions removed: {report.get('unused_definitions_removed', 0)}", '', 'Skins and sounds stay. Vanilla shared hit flashes and animations are protected.', 'Shared flashes use a normal base variant; combined layers may have different occlusion.', 'Generated mappings are not proof that every effect has been visually tested in-game.', '']
    for name, info in sorted(rows.items()):
        lines.append(name)
        count = sum((info[k] for k in ('sprite_replacements', 'animation_replacements', 'rig_replacements', 'format_conversions')))
        lines.append(f"  {count} mappings; {len(info['unresolved'])} unresolved signature mappings")
        if not count:
            lines.append('  Uses shared mappings from another style, or already uses base signatures.')
        for text in info['approximations']:
            lines.append('  Note: ' + text)
        for text in info.get('preserved_shared_effects', []):
            lines.append('  Protected: ' + text)
        for text in info['unresolved']:
            lines.append('  UNRESOLVED: ' + text)
    return '\n'.join(lines) + '\n'

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--restore', action='store_true')
    parser.add_argument('--performance', action='store_true')
    parser.add_argument('--crossovers-only', action='store_true')
    parser.add_argument('--special-only', action='store_true')
    parser.add_argument('--costume', action='append')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.check or args.apply or args.restore:
        session = CrossoverSession(detect_game())
        selected = args.costume
        if args.crossovers_only or args.special_only:
            planner = Planner(session.game, session.read_original)
            selected = sorted(planner.crossover_names if args.crossovers_only else planner.special_names)
        progress = lambda s: print(s, flush=True) if __import__('sys').stdout else None
        if args.performance and (args.check or args.apply):
            from performance import build_performance_patch
            prepared = build_performance_patch(session, progress)
            report = session.apply(prepared=prepared, group='performance', progress=progress) if args.apply else prepared[1]
        elif args.restore:
            report = {'restored_files': session.restore('performance' if args.performance else None)}
        elif args.apply:
            report = session.apply(selected, progress)
        else:
            _, report = session.prepare(selected, progress)
        if args.report:
            args.report.write_text(json.dumps(report, indent=2))
        if __import__('sys').stdout:
            print(json.dumps({k: v for k, v in report.items() if k != 'crossovers'}, indent=2))
    else:
        from control_panel import ControlPanel
        root = tk.Tk()
        ControlPanel(root)
        root.mainloop()
if __name__ == '__main__':
    main()
