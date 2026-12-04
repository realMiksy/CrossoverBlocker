"""Read-only game-data discovery and shared filesystem helpers."""
import argparse
import csv
import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import re
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import xml.etree.ElementTree as ET
import swz
DEFAULT_GAME = Path('C:\\Program Files (x86)\\Steam\\steamapps\\common\\Brawlhalla')
GAME_PROCESS_NAMES = frozenset({'brawlhalla.exe', 'brawlhallagame.exe'})

def sha(data):
    return hashlib.sha256(data).hexdigest()

def is_game_process(name):
    return name.lower() in GAME_PROCESS_NAMES

def game_running():
    if sys.platform != 'win32':
        return False

    class ProcessEntry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG), ('dwFlags', wintypes.DWORD), ('szExeFile', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError('Cannot check whether Brawlhalla is running')
    entry = ProcessEntry()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        ok = kernel.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            if is_game_process(entry.szExeFile):
                return True
            ok = kernel.Process32NextW(handle, ctypes.byref(entry))
        return False
    finally:
        kernel.CloseHandle(handle)

def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def costume_table(record):
    title, body = record.decode('utf-8').split('\n', 1)
    reader = csv.DictReader(io.StringIO(body, newline=''))
    return (title, reader.fieldnames, list(reader))

def locate(records, prefix):
    matches = [i for i, record in enumerate(records) if record.startswith(prefix)]
    if len(matches) != 1:
        raise ValueError(f'Unsupported game data: expected exactly one {prefix!r} table')
    return matches[0]

def analyze(records):
    ci = locate(records, b'costumeTypes\n')
    _, headers, rows = costume_table(records[ci])
    for required in ['CostumeName', 'OwnerHero', 'IsCrossover', 'SwapCustomArt']:
        if required not in headers:
            raise ValueError('This game version uses an unsupported costume format')
    hi = locate(records, b'<HeroTypes>')
    heroes = {x.get('HeroName'): x.findtext('HeroDisplayName', '') for x in ET.fromstring(records[hi])}
    cross = {x['CostumeName']: heroes.get(x['OwnerHero'], x['OwnerHero']).title() for x in rows if x['IsCrossover'].lower() == 'true'}
    return cross

class Session:

    def __init__(self, game, state_root=None):
        self.game = Path(game).resolve()
        self.target = self.game / 'Game.swz'
        self.swf = self.game / 'BrawlhallaAir.swf'
        ident = sha(str(self.game).lower().encode())[:16]
        self.state = Path(state_root or Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'BrawlhallaSignatureTest') / ident
        self.manifest_path = self.state / 'state.json'
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else None
        self.current = self.target.read_bytes()
        if self.manifest:
            if sha(self.current) not in [self.manifest['original_sha256'], self.manifest['patched_sha256'], *self.manifest.get('previous_patch_sha256', [])]:
                raise ValueError('Game.swz changed since the last test (possibly a game update). This build will not overwrite it. Backup: ' + str(self.state))
            self.original = (self.state / 'Game.original.swz').read_bytes()
            if sha(self.original) != self.manifest['original_sha256']:
                raise ValueError('Backup checksum mismatch; refusing to modify the game')
        else:
            self.original = self.current

    def load(self):
        swf_data = self.swf.read_bytes()
        if self.manifest and sha(swf_data) != self.manifest['swf_sha256']:
            raise ValueError('Game version changed. Restore the original file before building a new test.')
        self.key = swz.find_key(swf_data, self.original)
        self.swf_hash = sha(swf_data)
        self.records = swz.read(self.original, self.key)
        self.crossovers = analyze(self.records)
        return self

def detect_game():
    roots = [Path(os.environ.get('PROGRAMFILES(X86)', 'C:\\Program Files (x86)')) / 'Steam']
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Software\\Valve\\Steam') as key:
            roots.insert(0, Path(winreg.QueryValueEx(key, 'SteamPath')[0]))
    except OSError:
        pass
    for root in list(roots):
        lib = root / 'steamapps/libraryfolders.vdf'
        if lib.exists():
            roots.extend((Path(p.replace('\\\\', '\\')) for p in re.findall('"path"\\s*"([^"]+)"', lib.read_text())))
    for root in roots:
        game = root / 'steamapps/common/Brawlhalla'
        if (game / 'Game.swz').exists():
            return game
    return DEFAULT_GAME
