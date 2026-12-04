"""Brawlhalla-art control panel. Artwork is loaded locally, never bundled."""
import json
import os
from pathlib import Path
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from PIL import Image, ImageEnhance, ImageOps, ImageTk

from crossover_engine import Planner
from crossover_toggle import CrossoverSession, VERSION
from performance import build_performance_patch
from signature_toggle import detect_game

BG, CARD, EDGE = '#08182c', '#102b48', '#235173'
WHITE, MUTED, CYAN, GOLD = '#eff8ff', '#a8bfd3', '#6ee5ff', '#ffcf3f'


def pretty(name):
    aliases = {'Blue': 'Shovel Knight', 'SFRyu': 'Ryu', 'SFKen': 'Ken', 'SFChunLi': 'Chun-Li',
               'SFAkuma': 'Akuma', 'SFDhalsim': 'Dhalsim', 'SFBison': 'M. Bison',
               'SFSakura': 'Sakura', 'SFLuke': 'Luke (Street Fighter)', 'Croft': 'Lara Croft (classic)',
               'Lara': 'Lara Croft', 'Cena': 'John Cena', 'Xavier': 'Xavier Woods', 'Mando': 'The Mandalorian'}
    return aliases.get(name, re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name))


class ControlPanel:
    def __init__(self, root):
        self.root, self.jobs, self.game = root, queue.Queue(), detect_game()
        self.options = {'Crossovers + epic / special skins': None}
        self.last_report = None
        root.title('CrossoverBlocker • v0.4')
        height = min(1020, max(620, root.winfo_screenheight() - 100))
        root.geometry(f'1040x{height}')
        root.minsize(900, min(700, height))
        root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('BH.TCombobox', fieldbackground='#071b30', background='#1c496b', foreground=WHITE,
                        arrowcolor=CYAN, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE, padding=8)
        style.map('BH.TCombobox', fieldbackground=[('readonly', '#071b30')], foreground=[('readonly', WHITE)])
        style.configure('BH.Horizontal.TProgressbar', troughcolor='#0a2037', background=CYAN,
                        bordercolor=BG, lightcolor=CYAN, darkcolor=CYAN)

        self.header = tk.Canvas(root, height=235, highlightthickness=0, bg='#063655')
        self.header.pack(fill='x')
        self.art, self.logo = self.load_art()
        self.header.bind('<Configure>', self.resize_header)
        self.header_job = None
        main = tk.Frame(root, bg=BG, padx=24, pady=14)
        main.pack(fill='both', expand=True)
        strip = tk.Frame(main, bg=BG)
        strip.pack(fill='x', pady=(0, 12))
        self.style_count = self.label(strip, 'SCANNING LOADOUTS…', 10, CYAN, BG, bold=True)
        self.style_count.pack(side='left')
        self.label(strip, 'VANILLA HIT EFFECTS PROTECTED', 10, '#8ee2bb', BG, bold=True).pack(side='right')
        scroll = tk.Frame(main, bg=BG)
        scroll.pack(fill='both', expand=True)
        canvas = tk.Canvas(scroll, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(scroll, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        body = tk.Frame(canvas, bg=BG)
        body_window = canvas.create_window((0, 0), window=body, anchor='nw')
        body.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(body_window, width=event.width))
        root.bind('<MouseWheel>', lambda event: canvas.yview_scroll(-int(event.delta / 120), 'units'))

        signatures = self.card(body)
        self.label(signatures, '01  /  SIGNATURES & SKINS', 11, CYAN, bold=True).pack(anchor='w')
        self.label(signatures, 'Default attack visuals. Keep your look.', 18, WHITE, bold=True).pack(anchor='w', pady=(5, 3))
        self.label(signatures, 'Normalize crossover and epic effects while keeping skin and weapon artwork.', 10).pack(anchor='w')
        self.selection = tk.StringVar(value=next(iter(self.options)))
        row = tk.Frame(signatures, bg=CARD)
        row.pack(fill='x', pady=(13, 10))
        self.combo = ttk.Combobox(row, textvariable=self.selection, values=list(self.options), state='disabled', style='BH.TCombobox')
        self.combo.pack(side='left', fill='x', expand=True)
        self.report_button = self.button(row, 'Coverage report', self.show_report, small=True)
        self.report_button.pack(side='right', padx=(12, 0))
        row = tk.Frame(signatures, bg=CARD)
        row.pack(fill='x')
        self.apply_button = self.button(row, 'USE DEFAULT EFFECTS', lambda: self.run('signature'), accent=True)
        self.apply_button.pack(side='left')
        self.undo_signature = self.button(row, 'Restore signature effects', lambda: self.run('undo-signature'))
        self.undo_signature.pack(side='left', padx=12)

        performance = self.card(body)
        self.label(performance, '02  /  OPTIONAL PERFORMANCE VISUALS', 11, CYAN, bold=True).pack(anchor='w')
        self.label(performance, 'Less scenery animation. More focus.', 18, WHITE, bold=True).pack(anchor='w', pady=(5, 3))
        self.label(performance, 'Hide ambient birds, smoke, lights and particles. Platforms and hazard warnings stay.', 10).pack(anchor='w')
        self.perf_detail = tk.StringVar(value='Analyzing decorative map animations…')
        tk.Label(performance, textvariable=self.perf_detail, bg=CARD, fg=GOLD, font=('Segoe UI', 10)).pack(anchor='w', pady=(8, 9))
        row = tk.Frame(performance, bg=CARD)
        row.pack(fill='x')
        self.performance_button = self.button(row, 'Apply performance visuals', lambda: self.run('performance'))
        self.performance_button.pack(side='left')
        self.undo_performance = self.button(row, 'Restore performance visuals', lambda: self.run('undo-performance'))
        self.undo_performance.pack(side='left', padx=12)
        self.label(performance, 'Separate from signatures. FPS gains depend on hardware; input latency has not been measured.', 9, MUTED).pack(anchor='w', pady=(9, 0))

        footer = tk.Frame(main, bg=BG)
        footer.pack(fill='x', pady=(5, 0))
        self.restore_all = self.button(footer, 'RESTORE EVERYTHING', lambda: self.run('restore-all'), danger=True, bg=BG)
        self.restore_all.pack(side='left')
        self.launch_button = self.button(footer, 'LAUNCH BRAWLHALLA  ›', self.launch_game, bg=BG)
        self.launch_button.pack(side='right')
        self.progress = ttk.Progressbar(main, mode='indeterminate', style='BH.Horizontal.TProgressbar')
        self.progress.pack(fill='x', pady=(12, 7))
        self.status = tk.StringVar(value='Checking backups and installed skins…')
        tk.Label(main, textvariable=self.status, bg=BG, fg=WHITE, font=('Segoe UI', 10), anchor='w', wraplength=975).pack(fill='x')
        tk.Label(main, text='Community utility  •  Artwork loaded from your local installation  •  v' + VERSION,
                 bg=BG, fg='#688ba8', font=('Segoe UI', 9), anchor='w').pack(fill='x', pady=(7, 0))
        self.controls = [self.apply_button, self.undo_signature, self.report_button, self.performance_button,
                         self.undo_performance, self.restore_all, self.launch_button]
        self.busy(True)
        root.after(100, self.poll)
        self.scan()

    @staticmethod
    def label(parent, text, size=10, color=MUTED, bg=CARD, bold=False):
        return tk.Label(parent, text=text, bg=bg, fg=color,
                        font=('Segoe UI', size, 'bold' if bold else 'normal'), anchor='w')

    @staticmethod
    def card(parent):
        border = tk.Frame(parent, bg=EDGE, padx=1, pady=1)
        border.pack(fill='x', pady=(0, 12))
        frame = tk.Frame(border, bg=CARD, padx=17, pady=14)
        frame.pack(fill='x')
        return frame

    @staticmethod
    def button(parent, text, command, accent=False, danger=False, small=False, bg=CARD):
        face = GOLD if accent else '#183f61'
        fg = '#14253a' if accent else '#ffb2a1' if danger else WHITE
        return tk.Button(parent, text=text, command=command, bg=face, fg=fg,
                         activebackground='#ffe277' if accent else '#24577d', activeforeground=fg,
                         disabledforeground='#7791a6', relief='flat', bd=0, highlightthickness=1,
                         highlightbackground='#b78416' if accent else '#426586', cursor='hand2',
                         font=('Segoe UI', 10 if small else 10, 'bold'), padx=13, pady=8 if small else 10)

    def load_art(self):
        steam = self.game.parents[2]
        cache = steam / 'appcache/librarycache/291550'
        hero = cache / 'library_hero.jpg'
        logo = cache / 'logo.png'
        fallback = self.game / 'mapArt/Backgrounds/BG_AC.jpg'
        try:
            art = Image.open(hero if hero.exists() else fallback).convert('RGB')
        except OSError:
            art = Image.new('RGB', (1600, 500), '#07476d')
        mark = None
        try:
            mark = Image.open(logo).convert('RGBA')
        except OSError:
            pass
        icon = self.game / 'images/avatars/BrawlhallaStandard.png'
        if icon.exists():
            self.icon = ImageTk.PhotoImage(Image.open(icon).convert('RGBA'))
            self.root.iconphoto(True, self.icon)
        return art, mark

    def resize_header(self, _):
        if self.header_job:
            self.root.after_cancel(self.header_job)
        self.header_job = self.root.after(70, self.draw_header)

    def draw_header(self):
        self.header_job = None
        width, height = max(self.header.winfo_width(), 940), 235
        art = ImageOps.fit(self.art, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.48)).convert('RGBA')
        overlay = Image.new('RGBA', art.size)
        # Fade the left for the logo and keep the game artwork vivid on the right.
        from PIL import ImageDraw
        draw = ImageDraw.Draw(overlay)
        for x in range(width):
            alpha = int(145 * max(0, 1 - x / (width * .67)))
            draw.line((x, 0, x, height), fill=(2, 20, 42, alpha))
        art = Image.alpha_composite(art, overlay)
        if self.logo:
            logo = self.logo.copy()
            logo.thumbnail((260, 183), Image.Resampling.LANCZOS)
            art.alpha_composite(logo, (28, 4))
        self.header_photo = ImageTk.PhotoImage(art)
        self.header.delete('all')
        self.header.create_image(0, 0, image=self.header_photo, anchor='nw')
        if not self.logo:
            self.header.create_text(30, 65, text='BRAWLHALLA', fill=GOLD, anchor='w', font=('Segoe UI', 32, 'bold'))
        self.header.create_text(35, 205, text='CROSSOVERBLOCKER', fill=WHITE, anchor='w', font=('Segoe UI', 20, 'bold'))
        self.header.create_rectangle(0, height - 3, width, height, fill=CYAN, outline='')
        self.header.create_text(width - 22, 21, text='CUSTOMIZE  /  FOCUS  /  RESTORE', fill=WHITE, anchor='e', font=('Segoe UI', 9, 'bold'))

    def busy(self, active):
        for control in self.controls:
            control.configure(state='disabled' if active else 'normal')
        self.combo.configure(state='disabled' if active else 'readonly')
        if active:
            self.progress.start(12)
        else:
            self.progress.stop()

    def scan(self):
        def worker():
            try:
                session = CrossoverSession(self.game)
                planner = Planner(self.game, session.read_original)
                _, performance = build_performance_patch(session)
                self.jobs.put(('scan', (planner.costumes, planner.hero_names, performance), None))
            except Exception as e:
                self.jobs.put(('scan', None, str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def run(self, action):
        selected = self.options.get(self.selection.get())
        self.busy(True)
        self.status.set('Preparing verified assets…')
        def worker():
            try:
                session = CrossoverSession(self.game)
                progress = lambda s: self.jobs.put(('progress', s, None))
                if action == 'signature':
                    result = session.apply(selected, progress)
                elif action == 'performance':
                    prepared = build_performance_patch(session, progress)
                    result = session.apply(prepared=prepared, group='performance', progress=progress)
                else:
                    group = 'signature' if action == 'undo-signature' else 'performance' if action == 'undo-performance' else None
                    result = session.restore(group)
                self.jobs.put((action, result, None))
            except Exception as e:
                self.jobs.put((action, None, str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def show_report(self):
        try:
            path = CrossoverSession(self.game).state / 'coverage.txt'
            if path.exists():
                os.startfile(path)
            else:
                messagebox.showinfo('Coverage report', 'Apply a signature selection to generate its report.')
        except Exception as e:
            messagebox.showerror('Coverage report', str(e))

    def launch_game(self):
        os.startfile('steam://rungameid/291550')

    def poll(self):
        try:
            while True:
                action, result, error = self.jobs.get_nowait()
                if action == 'progress':
                    self.status.set(result)
                    continue
                self.busy(False)
                if error:
                    self.status.set(error)
                    messagebox.showerror('Signature Control', error)
                elif action == 'scan':
                    costumes, heroes, perf = result
                    crossovers = sorted(n for n, r in costumes.items() if r['_kind'] == 'crossover')
                    specials = sorted(set(costumes) - set(crossovers))
                    self.options['Crossovers only'] = crossovers
                    self.options['Epic / special skins only'] = specials
                    for name, row in sorted(costumes.items()):
                        label = ('Crossover' if row['_kind'] == 'crossover' else 'Special skin') + '  ·  ' + pretty(name) + '  →  ' + heroes.get(row['OwnerHero'], row['OwnerHero'])
                        self.options[label] = [name]
                    self.combo.configure(values=list(self.options))
                    self.style_count.configure(text=f'{len(crossovers)} CROSSOVERS   +   {len(specials)} EPIC / SPECIAL SKINS')
                    self.perf_detail.set(f'{perf["ambient_animations_removed"]} decorative loops  ·  {perf["decorative_frames_removed"]:,} stored frames can be removed')
                    self.status.set('Ready. Signature and performance presets have separate apply and restore controls.')
                elif action == 'signature':
                    count = len(result['crossovers'])
                    remaining = sum(len(v['unresolved']) for v in result['crossovers'].values())
                    self.status.set(f'Default effects applied to {count} skin entries. Vanilla flashes protected. {remaining} unresolved mappings. Restart the game.')
                elif action == 'performance':
                    self.status.set(f'Performance visuals applied: {result["ambient_animations_removed"]} decorative loops removed. Signature settings preserved. Restart the game.')
                elif action == 'restore-all':
                    self.status.set(f'Everything restored: {result} original asset files verified. Restart the game.')
                else:
                    name = 'Signature' if action == 'undo-signature' else 'Performance'
                    self.status.set(f'{name} originals restored: {result} files verified. The other preset is unchanged.')
        except queue.Empty:
            pass
        self.root.after(100, self.poll)
