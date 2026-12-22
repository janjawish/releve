"""Interface Windows de Relevé."""
from __future__ import annotations

import ctypes
import json
import math
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
import webbrowser
from bisect import bisect_right
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4

import assistant as ai
import asr
import history
import theme
import updater
from documents import read_pdf, relevant, terms
from engine import (HandyEngine, MeetingSession, enumerate_devices, export_text, find_handy, fold, remove_old_audio,
                    speaking_time, stamp)
from theme import (ICE, INK, LINE, MUTED, PAGE, PRUSSIAN, PRUSSIAN_SOFT, READING, RED, RED_DEEP, RED_TINT, SIDE,
                   UI, UI_LIGHT, UI_STRONG, YELLOW, YELLOW_DEEP, mix, px)

MODEL_LOAD_ERROR = "Impossible de préparer le modèle de transcription."
AUDIO_SCAN_ERROR = "Impossible de détecter les sources audio."
NO_SOURCE = "Aucune source"
HANDY_URL = "https://github.com/cjpais/Handy/releases/latest"
SETTINGS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Releve" / "reglages.json"
TRACE_HEIGHT = 56
MARGIN = 84  # Transcript margin that holds the timecodes.
SAVE_SECONDS = 3
UPDATE_SECONDS = 6 * 60 * 60
SHORTCUTS = (("F9", "Démarrer ou arrêter la réunion"), ("Ctrl+F", "Rechercher dans la réunion"),
             ("Ctrl+N", "Nouvelle réunion"),
             ("Ctrl+O", "Historique"), ("Ctrl+J", "Assistant"), ("Ctrl+M", "Fenêtre flottante"),
             ("Ctrl+S", "Exporter en .txt"), ("Ctrl+Maj+C", "Copier toute la transcription"), ("F1", "Cette aide"))


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def unique_labels(items):
    """[(nom, identifiant, valeur)] -> {libellé: valeur}, l'identifiant ne servant qu'aux homonymes."""
    names = [name for name, _, _ in items]
    return {name if names.count(name) == 1 else f"{name} ({key})": value for name, key, value in items}


class Releve:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.events = queue.Queue()
        self.session = None
        self.phase = "idle"
        self.model_loading = False
        self.model_progress = None
        self.bundled = getattr(sys, "frozen", False)
        self.local_model = None
        self.audio_loading = False
        self.capture_supported = sys.platform == "win32"
        self.completed = False
        self.lines = []
        self.line_marks = []
        self.pending = 0
        self.failures = 0
        self.saved = True
        self.save_due = 0.0
        self.meeting = None  # What the history file holds, and its path.
        self.meeting_path = None
        self.names = {}  # Voice as heard -> name given by the user.
        self.mini = None
        self.error = ""
        self.model_error = ""
        self.audio_error = ""
        self.notice_detail = ""
        self.audio_folder = None
        self.feedback_timer = None
        self.started = None
        self.duration = 0
        self.models = {}
        self.microphones = {}
        self.speakers = {}
        self.heard = set()
        self.active_sources = set()
        self.release = None
        self.update_deferred = False
        self.next_update_check = 0.0
        self.updating = False
        self.restart = False
        self.animations = {}
        self.poll_after = self.trace_after = None
        saved = load_settings()
        handy = saved.get("handy", "")
        self.path = tk.StringVar(value=str(asr.LIBRARY) if self.bundled else
                                 handy if Path(handy).is_file() else find_handy())
        self.model = tk.StringVar(value=saved.get("modele", ""))
        self.mic = tk.StringVar(value=saved.get("micro", ""))
        self.speaker = tk.StringVar(value=saved.get("son", ""))
        self.consent = tk.BooleanVar(value=False)

        root.title(f"Relevé {updater.VERSION}")
        theme.dress_window(root)
        screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
        width, height = min(px(1040), screen_width), min(px(720), screen_height - px(90))
        root.geometry(f"{width}x{height}+{(screen_width - width) // 2}+{(screen_height - px(90) - height) // 2}")
        root.minsize(px(800), px(600))
        root.configure(bg=PAGE)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Destroy>", self.cancel_timers, add="+")
        self.style()
        self.build()
        if saved.get("ia") in ai.PROVIDERS:
            self.assistant.provider = saved["ia"]
            self.assistant.model = saved.get("modele_ollama", "")
            self.assistant.show_placeholder()
            self.assistant.set_status()
        selected = saved.get("reunion", "")
        if selected and Path(selected).name == selected and Path(selected).suffix == history.SUFFIX:
            path = history.FOLDER / selected
            try:
                meeting = history.load(path)
            except (OSError, ValueError, TypeError):
                pass
            else:
                self.open_meeting(path, meeting)
        if self.capture_supported:
            self.refresh_devices()
            if self.path.get():
                self.load_models()
        self.update_actions()
        self.resume_update_check()
        threading.Thread(target=remove_old_audio, daemon=True).start()
        self.poll_after = self.root.after(100, self.poll)

    def cancel_timers(self, event):
        if event.widget is self.root:
            for timer in (self.poll_after, self.trace_after, self.feedback_timer, *self.animations.values()):
                if timer:
                    self.root.after_cancel(timer)

    def style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TCombobox", padding=(px(10), px(7)), fieldbackground=PAGE, arrowsize=px(13),
                        background=PAGE, foreground=INK, bordercolor=LINE,
                        lightcolor=PAGE, darkcolor=PAGE, arrowcolor=PRUSSIAN)
        style.map("TCombobox", fieldbackground=[("disabled", SIDE), ("readonly", PAGE)],
                  background=[("disabled", SIDE), ("active", YELLOW)],
                  foreground=[("disabled", MUTED)], arrowcolor=[("disabled", MUTED)],
                  selectbackground=[("readonly", PAGE)], selectforeground=[("readonly", INK)],
                  bordercolor=[("focus", PRUSSIAN)], lightcolor=[("disabled", SIDE)], darkcolor=[("disabled", SIDE)])
        style.configure("TEntry", padding=px(6), bordercolor=LINE, lightcolor=PAGE, darkcolor=PAGE)
        style.map("TEntry", bordercolor=[("focus", PRUSSIAN)])
        for option, value in (("font", (UI, 10)), ("background", PAGE), ("foreground", INK), ("relief", "flat"),
                              ("selectBackground", PRUSSIAN), ("selectForeground", PAGE)):
            self.root.option_add(f"*TCombobox*Listbox.{option}", value)
        # A bare thumb: the arrows and the trough add nothing to the wheel and the keyboard.
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        style.configure("Vertical.TScrollbar", background=LINE,
                        lightcolor=LINE, darkcolor=LINE, gripcount=0, arrowsize=px(9))
        for name, ground in (("Vertical.TScrollbar", PAGE), ("Side.Vertical.TScrollbar", SIDE)):
            states = [("disabled", ground), ("active", MUTED)]
            style.configure(name, troughcolor=ground, bordercolor=ground)
            style.map(name, background=states, lightcolor=states, darkcolor=states)

    def label(self, parent, text="", *, size=10, color=INK, family=UI, bg=PAGE, justify="left", **kw):
        return tk.Label(parent, text=text, font=(family, size), fg=color, bg=bg,
                        anchor="w", justify=justify, bd=0, **kw)

    def animate(self, key, step, duration=140):
        """Run step(0..1) with an ease-out. A new animation replaces the one with the same key."""
        if key in self.animations:
            self.root.after_cancel(self.animations.pop(key))
        if not theme.motion:
            step(1)
            return
        begin = time.monotonic()

        def frame():
            progress = min(1, (time.monotonic() - begin) * 1000 / duration)
            step(1 - (1 - progress) ** 3)
            if progress < 1:
                self.animations[key] = self.root.after(16, frame)
            else:
                self.animations.pop(key, None)

        frame()

    def button(self, parent, text, cmd, *, kind="quiet", icon=None, bg=PAGE):
        fill, hover, color = {
            "primary": (YELLOW, YELLOW_DEEP, INK),
            "solid": (PRUSSIAN, PRUSSIAN_SOFT, PAGE),
            "stop": (RED, RED_DEEP, PAGE),
            "quiet": (bg, mix(bg, PRUSSIAN, .1), PRUSSIAN),
        }[kind]
        quiet = kind == "quiet"
        off = bg if quiet else mix(bg, PRUSSIAN, .09)
        button = tk.Button(
            parent, text=text, command=cmd, relief="flat", overrelief="flat", bd=0, takefocus=True,
            font=(UI if quiet else UI_STRONG, 10 if quiet else 11), cursor="hand2",
            padx=px(5 if quiet else 16), pady=px(5 if quiet else 8), bg=fill, activebackground=fill,
            fg=color, activeforeground=color, disabledforeground=MUTED,
            highlightthickness=px(2), highlightbackground=bg, highlightcolor=YELLOW if bg == PRUSSIAN else PRUSSIAN,
        )
        button.fills = fill, off
        # Tk hatches disabled images: fine for a thin quiet icon, ugly on a filled button.
        button.icons = (theme.icon(icon, color), theme.icon(icon, MUTED) if quiet else "") if icon else None
        if icon:
            button.configure(image=button.icons[0], compound="left")

        def fade(target):
            if button["state"] == "disabled":
                return
            start = button["bg"]
            self.animate(str(button), lambda t: self.paint(button, mix(start, target, t)))

        button.bind("<Return>", lambda _: button.invoke())
        button.bind("<Enter>", lambda _: fade(hover))
        button.bind("<Leave>", lambda _: fade(fill))
        return button

    def paint(self, widget, color):
        if widget.winfo_exists():
            widget.configure(bg=color, activebackground=color)

    def enable(self, button, enabled):
        if (button["state"] != "disabled") == enabled:
            return
        if str(button) in self.animations:
            self.root.after_cancel(self.animations.pop(str(button)))
        self.paint(button, button.fills[0 if enabled else 1])
        button.configure(state="normal" if enabled else "disabled", cursor="hand2" if enabled else "arrow")
        if button.icons:
            button.configure(image=button.icons[0 if enabled else 1])

    def checkbox(self, parent, text, variable, command, *, bg, **kw):
        box = tk.Checkbutton(
            parent, text=" " + text.replace("\n", "\n "), variable=variable, command=command, font=(UI, 10), bg=bg, fg=INK,
            activebackground=bg, activeforeground=INK, selectcolor=bg, disabledforeground=MUTED,
            indicatoron=False, relief="flat", offrelief="flat", overrelief="flat", bd=0, compound="left",
            anchor="w", justify="left", cursor="hand2", padx=0, pady=px(4),
            highlightthickness=px(2), highlightbackground=bg, highlightcolor=PRUSSIAN, **kw)
        box.icons = theme.icon("box", MUTED), theme.icon("checked", PRUSSIAN)
        box.configure(image=box.icons[0], selectimage=box.icons[1])
        return box

    def build(self):
        self.build_band()
        workspace = tk.Frame(self.root, bg=PAGE)
        workspace.pack(fill="both", expand=True)
        workspace.columnconfigure(1, weight=1)
        workspace.rowconfigure(0, weight=1)
        self.build_setup(workspace)
        self.build_page(workspace)
        self.root.bind("<Map>", lambda event: self.close_mini() if event.widget is self.root else None)
        for key, command in (("<F9>", self.toggle), ("<Control-f>", self.open_search), ("<Control-o>", self.open_history),
                             ("<Control-n>", self.new_meeting),
                             ("<Control-j>", self.toggle_assistant), ("<Control-m>", self.toggle_mini),
                             ("<Control-s>", self.export_file), ("<Control-Shift-C>", self.copy_text),
                             ("<F1>", self.show_shortcuts)):
            self.root.bind(key, lambda _, command=command: command())

    def show_shortcuts(self):
        messagebox.showinfo("Raccourcis clavier", "\n".join(f"{key} : {what}" for key, what in SHORTCUTS), parent=self.root)

    def build_band(self):
        """The instrument: state, live trace of both voices, clock, stop."""
        band = tk.Frame(self.root, bg=PRUSSIAN, padx=px(24), pady=px(12))
        band.pack(fill="x")
        brand = tk.Frame(band, bg=PRUSSIAN)
        brand.pack(side="left")
        self.label(brand, "Relevé", size=24, color=PAGE, family=UI_STRONG, bg=PRUSSIAN).pack(anchor="w")
        state = tk.Frame(brand, bg=PRUSSIAN)
        state.pack(anchor="w")
        self.dot = self.label(state, "●", size=9, bg=PRUSSIAN)
        self.dot.pack(side="left", padx=(0, px(5)))
        self.state_label = self.label(state, color=ICE, bg=PRUSSIAN)
        self.state_label.pack(side="left")
        tk.Frame(brand, bg=PRUSSIAN, width=px(140)).pack()  # Keeps the trace still when the state changes.

        self.stop = self.button(band, "Arrêter", self.toggle, kind="stop", icon="stop", bg=PRUSSIAN)
        timing = self.timing = tk.Frame(band, bg=PRUSSIAN)
        timing.pack(side="right", padx=(px(18), 0))
        # Bahnschrift digits have different widths: fixed cells keep the clock still.
        self.clock = tk.Canvas(timing, width=px(132), height=px(38), bg=PRUSSIAN, highlightthickness=0)
        self.clock.pack(anchor="e")
        x = 0
        for char in stamp(0):
            cell = 9 if char == ":" else 19
            self.clock.create_text(px(x + cell / 2), px(20), text=char, fill=PAGE, font=(UI_LIGHT, 24))
            x += cell
        self.live_hint = self.label(timing, color=ICE, size=9, bg=PRUSSIAN)
        self.live_hint.pack(anchor="w")

        names = tk.Frame(band, bg=PRUSSIAN)
        names.pack(side="left", padx=(px(26), px(8)))
        self.legend = {}
        for source, color in (("Moi", YELLOW), ("Participants", ICE)):
            self.legend[source] = self.label(names, source, size=9, color=color, bg=PRUSSIAN, width=12)
            self.legend[source].pack(anchor="w", pady=px(3))
        self.trace = tk.Canvas(band, height=px(TRACE_HEIGHT), width=1, bg=PRUSSIAN, highlightthickness=0)
        self.trace.pack(side="left", fill="x", expand=True)
        for source, y in (("Moi", 12), ("Participants", TRACE_HEIGHT - 12)):
            self.trace.create_text(px(4), px(y), text="aucun son", anchor="w", fill=PAGE, font=(UI, 9),
                                   state="hidden", tags=f"mute-{source}")
        self.trace_width = 0
        self.trace.bind("<Configure>", self.resize_trace)

    def build_setup(self, workspace):
        setup = self.setup = tk.Frame(workspace, bg=SIDE, padx=px(24), pady=px(18))
        setup.grid(row=0, column=0, sticky="ns")
        setup.columnconfigure(0, weight=1, minsize=px(262))
        setup.rowconfigure(1, weight=1)

        settings = tk.Frame(setup, bg=SIDE)
        settings.grid(row=0, column=0, sticky="ew")
        self.heading(settings, "Microphone").pack(fill="x", pady=(0, px(4)))
        self.mic_box = self.combo(settings, self.mic)
        self.heading(settings, "Son de la réunion").pack(fill="x", pady=(px(12), px(4)))
        self.speaker_box = self.combo(settings, self.speaker)
        self.label(settings, "Choisis la sortie de l’appel. Les sons système sont aussi captés.",
                   size=9, color=MUTED, bg=SIDE, wraplength=px(260)).pack(fill="x", pady=(px(5), 0))
        self.audio_refresh = self.button(settings, "Actualiser les sources", self.refresh_devices,
                                         icon="refresh", bg=SIDE)
        self.audio_refresh.pack(anchor="w", pady=(px(2), 0))
        self.heading(settings, "Modèle de transcription").pack(fill="x", pady=(px(12), px(4)))
        self.model_box = self.combo(settings, self.model)
        handy = tk.Frame(settings, bg=SIDE)
        handy.pack(fill="x", pady=(px(3), 0))
        self.reload = self.button(handy, "Actualiser", self.load_models, icon="refresh", bg=SIDE)
        self.reload.pack(side="left")
        self.choose = self.button(handy, "Choisir Handy.exe", self.choose_handy, icon="folder", bg=SIDE)
        if not self.bundled:
            self.choose.pack(side="right")
        self.download = self.button(settings, "Télécharger Handy", lambda: webbrowser.open(HANDY_URL),
                                    kind="solid", icon="save", bg=SIDE)

        actions = tk.Frame(setup, bg=SIDE)
        actions.grid(row=2, column=0, sticky="ew")
        self.check = self.checkbox(actions, "J’ai informé les participants\nde la transcription.",
                                   self.consent, self.update_actions, bg=SIDE)
        self.check.pack(fill="x")
        self.record = self.button(actions, "Démarrer la réunion", self.toggle, kind="primary", icon="record", bg=SIDE)
        self.record.pack(fill="x", pady=(px(6), px(4)))
        self.new_button = self.button(actions, "Nouvelle réunion", self.new_meeting, bg=SIDE)
        self.guide = self.label(actions, color=MUTED, size=9, bg=SIDE, wraplength=px(260))
        self.guide.pack(fill="x")

    def build_page(self, workspace):
        page = tk.Frame(workspace, bg=PAGE)
        page.grid(row=0, column=1, sticky="nsew")
        page.rowconfigure(2, weight=1)
        page.columnconfigure(0, weight=1)

        toolbar = tk.Frame(page, bg=PAGE, padx=px(20), pady=px(10))
        toolbar.grid(row=0, column=0, sticky="ew")
        self.count = self.label(toolbar, color=MUTED)
        self.count.pack(side="left", padx=px(4))
        self.voices_button = self.button(toolbar, "", self.name_voices)
        self.mini_button = self.button(toolbar, "Flottante", self.toggle_mini, icon="window")
        self.history_button = self.button(toolbar, "Historique", self.open_history, icon="clock")
        self.assistant_toggle = self.button(toolbar, "Assistant", self.toggle_assistant, icon="talk")
        self.assistant_toggle.pack(side="right", padx=(0, px(4)))

        self.search_button = self.button(toolbar, "Rechercher", self.open_search, icon="search")
        self.search_button.pack(side="right", padx=(0, px(4)))
        self.search_bar = tk.Frame(page, bg=PAGE, padx=px(24))
        self.query = tk.StringVar(master=self.root)
        self.query.trace_add("write", lambda *_: self.find())
        self.hits, self.hit = [], 0
        self.search_field = ttk.Entry(self.search_bar, textvariable=self.query, font=(UI, 11))
        self.search_field.pack(side="left", fill="x", expand=True)
        self.search_field.bind("<Return>", lambda _: self.find(1))
        self.search_field.bind("<Shift-Return>", lambda _: self.find(-1))
        self.search_field.bind("<Escape>", lambda _: self.close_search())
        self.search_count = self.label(self.search_bar, color=MUTED)
        self.search_count.pack(side="left", padx=px(12))
        self.button(self.search_bar, "Fermer", self.close_search).pack(side="right")

        body = tk.Frame(page, bg=PAGE)
        body.grid(row=2, column=0, sticky="nsew")
        self.text = tk.Text(body, bg=PAGE, fg=INK, font=(READING, 12), wrap="word",
                            relief="flat", padx=px(24), pady=px(8), spacing2=px(3), tabs=(px(MARGIN),),
                            highlightthickness=px(1), highlightbackground=PAGE, highlightcolor=LINE,
                            state="disabled", selectbackground=ICE, selectforeground=INK,
                            inactiveselectbackground=SIDE, cursor="xterm", width=1, height=1)
        self.scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        self.scrollbar.pack(side="right", fill="y", padx=px(3), pady=px(4))
        self.latest = self.button(body, "Aller à la fin", self.scroll_to_latest, icon="down", bg=SIDE)
        self.text.configure(yscrollcommand=self.on_scroll)
        self.text.pack(fill="both", expand=True)
        # Timecodes hang in the margin, speech keeps a single reading edge.
        self.text.tag_configure("time", foreground=MUTED, font=(UI, 10), spacing1=px(6), spacing3=px(3))
        self.text.tag_configure("Moi", foreground=INK, background=YELLOW, font=(UI_STRONG, 10))
        self.text.tag_configure("Participants", foreground=PRUSSIAN, background=mix(PAGE, ICE, .55),
                                font=(UI_STRONG, 10))
        self.text.tag_configure("speech", lmargin1=px(MARGIN), lmargin2=px(MARGIN), rmargin=px(12))
        # A thin line, not spacing: Tk would stretch the search highlight over it.
        self.text.tag_configure("gap", font=(UI, 6))
        self.text.tag_configure("found", background=ICE)
        self.text.tag_configure("current", background=YELLOW, foreground=INK)
        self.text.tag_raise("sel")

        self.empty = tk.Frame(body, bg=PAGE)
        self.empty_title = self.label(self.empty, size=22, family="Sitka Display", color=PRUSSIAN)
        self.empty_title.pack(fill="x")
        self.empty_hint = self.label(self.empty, size=11, color=MUTED)
        self.empty_hint.pack(fill="x", pady=(px(6), 0))

        footer = tk.Frame(page, bg=PAGE)
        footer.grid(row=3, column=0, sticky="ew")
        self.notice_bar = tk.Frame(footer, bg=RED_TINT, padx=px(24), pady=px(5))
        self.notice_label = self.label(self.notice_bar, color=RED, bg=RED_TINT)
        self.notice_label.pack(side="left", fill="x", expand=True)
        self.detail_button = self.button(self.notice_bar, "Détails", self.show_details, bg=RED_TINT)
        self.folder_button = self.button(self.notice_bar, "Ouvrir le dossier", self.open_audio_folder,
                                         icon="folder", bg=RED_TINT)

        self.update_bar = tk.Frame(footer, bg=SIDE, padx=px(24), pady=px(5))
        self.update_label = self.label(self.update_bar, bg=SIDE)
        self.update_label.pack(side="left", fill="x", expand=True)
        self.update_button = self.button(self.update_bar, "Installer maintenant", self.install_update,
                                         kind="primary", icon="save", bg=SIDE)
        self.update_button.pack(side="right")

        export_row = tk.Frame(footer, bg=PAGE, padx=px(24), pady=px(12))
        export_row.pack(fill="x")
        self.export = self.button(export_row, "Exporter en .txt", self.export_file, kind="solid", icon="save")
        self.export.pack(side="right")
        self.copy = self.button(export_row, "Copier le texte", self.copy_text, icon="copy")
        self.copy.pack(side="right", padx=(0, px(8)))
        self.feedback = self.label(export_row, color=MUTED)
        self.feedback.pack(side="left", fill="x", expand=True, padx=(0, px(7)))
        self.assistant = MeetingAssistant(self, footer, export_row)
        page.bind("<Configure>", self.resize_page)

    def heading(self, parent, text, bg=SIDE):
        return self.label(parent, text, size=11, family=UI_STRONG, color=PRUSSIAN, bg=bg)

    def combo(self, parent, variable):
        box = ttk.Combobox(parent, textvariable=variable, state="readonly", width=1, font=(UI, 10))
        box.pack(fill="x")
        box.bind("<<ComboboxSelected>>", lambda _: (box.selection_clear(), self.update_actions()))
        return box

    def resize_page(self, event):
        self.notice_label.configure(wraplength=max(px(140), event.width - px(290)))
        self.feedback.configure(wraplength=max(px(80), event.width - px(370)))
        self.empty_title.configure(wraplength=event.width - px(MARGIN + 60))
        self.empty_hint.configure(wraplength=event.width - px(MARGIN + 60))

    def resize_trace(self, event):
        self.trace.move("trace", event.width - self.trace_width, 0)
        self.trace_width = event.width
        self.trace.delete("rule")
        middle = px(TRACE_HEIGHT / 2)
        self.trace.create_line(0, middle, event.width, middle, fill=PRUSSIAN_SOFT, tags="rule")
        for i, x in enumerate(range(event.width - 1, 0, -px(10))):
            half = px(7 if i % 6 == 0 else 3)
            self.trace.create_line(x, middle - half, x, middle + half + 1, fill=PRUSSIAN_SOFT, tags="rule")
        self.trace.tag_lower("rule")

    def on_scroll(self, first, last):
        self.scrollbar.set(first, last)
        if float(last) < .999:
            self.latest.place(relx=1, rely=1, x=-px(22), y=-px(8), anchor="se")
        else:
            self.latest.place_forget()

    def scroll_to_latest(self):
        self.text.tag_remove("sel", "1.0", "end")
        self.text.yview_moveto(1)

    def open_search(self):
        if self.lines:
            self.search_bar.grid(row=1, column=0, sticky="ew", pady=(0, px(8)))
            self.search_field.focus_set()
            self.search_field.selection_range(0, "end")
            self.find()

    def close_search(self):
        self.query.set("")
        self.search_bar.grid_remove()
        self.root.focus_set()

    def find(self, step=None):
        """Highlight every match. step moves between them, 0 only refreshes after a new passage."""
        self.text.tag_remove("found", "1.0", "end")
        self.text.tag_remove("current", "1.0", "end")
        needle, content = fold(self.query.get().strip()), fold(self.text.get("1.0", "end-1c"))
        self.hits = [match.start() for match in re.finditer(re.escape(needle), content)] if needle else []
        self.hit = (0 if step is None else self.hit + step) % max(1, len(self.hits))
        self.search_count.configure(text="" if not needle else f"{self.hit + 1} sur {len(self.hits)}"
                                    if self.hits else "Aucun résultat")
        if self.hits:
            # One call with line.column indices: a common letter can match thousands of times.
            starts = [0] + [match.end() for match in re.finditer("\n", content)]
            ranges = []
            for position in self.hits:
                row = bisect_right(starts, position)
                column = position - starts[row - 1]
                ranges += f"{row}.{column}", f"{row}.{column + len(needle)}"
            self.text.tag_add("found", *ranges)
            current = ranges[2 * self.hit]
            self.text.tag_add("current", current, ranges[2 * self.hit + 1])
            if step != 0:
                self.text.see(current)

    def show_passage(self, time_text):
        """Scroll to the passage behind a timecode quoted by the assistant."""
        for line, mark in zip(self.lines, self.line_marks):
            if stamp(line.start) == time_text:
                start = self.text.index(mark)
                self.text.yview(start)
                self.text.tag_remove("current", "1.0", "end")
                self.text.tag_add("current", start, f"{start}+{len(time_text)}c")
                return

    def show_speaking_time(self):
        totals = speaking_time(self.lines) if self.completed else {}
        mine = totals.get("Moi", 0) / sum(totals.values()) if totals else 0
        for source, label in self.legend.items():
            share = f"  {mine if source == 'Moi' else 1 - mine:.0%}".replace("%", " %") if totals else ""
            label.configure(text=source + share, width=18 if share else 12)

    def toggle_assistant(self):
        self.assistant.toggle()
        self.assistant_toggle.configure(text="Masquer" if self.assistant.visible else "Assistant")

    def dialog(self, title, width, height):
        dialog = tk.Toplevel(self.root, padx=px(24), pady=px(20), bg=PAGE)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.minsize(px(width), px(height))
        dialog.grab_set()
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        self.label(dialog, title, size=20, family=UI_STRONG, color=PRUSSIAN).pack(fill="x", pady=(0, px(10)))
        return dialog

    def name_voices(self):
        """Put a name on each voice. The same name twice joins two voices heard as different."""
        people = list(dict.fromkeys(line.source for line in self.lines if line.source != "Moi"))
        if not people:
            return
        dialog = self.dialog("Qui parle ?", 420, 200)
        self.label(dialog, "Les voix sont distinguées automatiquement, avec des erreurs possibles. Donne le même nom "
                   "à deux voix pour les réunir.", size=9, color=MUTED, wraplength=px(400)).pack(fill="x", pady=(0, px(8)))
        totals = speaking_time(self.lines)
        fields = {}
        for person in people:
            row = tk.Frame(dialog, bg=PAGE)
            row.pack(fill="x", pady=px(3))
            fields[person] = ttk.Entry(row, font=(UI, 11), width=24)
            fields[person].insert(0, person)
            fields[person].pack(side="left", fill="x", expand=True)
            share = f"{totals[person] / sum(totals.values()):.0%}".replace("%", " %") if totals else ""
            self.label(row, share, color=MUTED, width=6).pack(side="right", padx=(px(8), 0))
            first = next(stamp(line.start) for line in self.lines if line.source == person)
            self.button(row, first, lambda first=first: self.show_passage(first)).pack(side="right", padx=(px(8), 0))

        def apply(_=None):
            self.rename({person: " ".join(field.get().split())[:40] or person for person, field in fields.items()})
            dialog.destroy()

        buttons = tk.Frame(dialog, bg=PAGE)
        buttons.pack(fill="x", pady=(px(12), 0))
        self.button(buttons, "Appliquer", apply, kind="primary").pack(side="right")
        self.button(buttons, "Annuler", dialog.destroy).pack(side="right", padx=(0, px(6)))
        for field in fields.values():
            field.bind("<Return>", apply)
        fields[people[0]].focus_set()
        fields[people[0]].selection_range(0, "end")

    def rename(self, names):
        names = {old: new for old, new in names.items() if new != old}
        if not names:
            return

        def renamed(line):
            return replace(line, source=names.get(line.source, line.source))

        # Passages still being transcribed arrive with the voice as heard.
        voices = {**names, **{voice: names.get(name, name) for voice, name in self.names.items()}}
        helper = self.assistant
        helper.sent = {renamed(line) for line in helper.sent}
        helper.shown.clear()
        helper.report = re.sub("|".join(rf"\b{re.escape(old)}\b" for old in names), lambda m: names[m[0]], helper.report)
        lines, view = [renamed(line) for line in self.lines], self.text.yview()[0]
        self.clear_text()
        self.names = {}  # Already applied to these passages.
        self.show_lines(lines)
        self.names = voices
        self.saved = False
        self.text.yview_moveto(view)

    def open_history(self):
        if self.phase != "idle":
            return
        if not self.autosave():
            return
        dialog = self.dialog("Historique", 640, 420)
        query = tk.StringVar(dialog)
        search = ttk.Entry(dialog, textvariable=query, font=(UI, 11))
        search.pack(fill="x", pady=(0, px(10)))
        buttons = tk.Frame(dialog, bg=PAGE)
        buttons.pack(side="bottom", fill="x", pady=(px(12), 0))
        body = tk.Frame(dialog, bg=PAGE)
        body.pack(fill="both", expand=True)
        table = ttk.Treeview(body, columns=("date", "duree", "passage"), show="headings", selectmode="browse", height=12)
        for column, title, width in (("date", "Date", 130), ("duree", "Durée", 80), ("passage", "Passage", 400)):
            table.heading(column, text=title, anchor="w")
            table.column(column, width=px(width), stretch=column == "passage", anchor="w")
        bar = ttk.Scrollbar(body, orient="vertical", command=table.yview)
        bar.pack(side="right", fill="y")
        table.configure(yscrollcommand=bar.set)
        table.pack(fill="both", expand=True)
        empty = self.label(buttons, color=MUTED)
        empty.pack(side="left")
        meetings = {}
        loading = True

        def show(*_):
            table.delete(*table.get_children())
            needle = fold(query.get().strip())
            for key, (_, meeting, texts) in meetings.items():
                found = next((i for i, text in enumerate(texts) if needle in text), None)
                context = meeting.context.splitlines()
                if found is None and needle not in fold(meeting.context):
                    continue
                begun = meeting.begun
                preview = next((text.strip() for text in context if text.strip()), "")
                if found is not None and (needle or not preview):
                    line = meeting.lines[found]
                    preview = f"{line.source} : {line.text}"
                if not preview and meeting.documents:
                    preview = meeting.documents[0].name
                table.insert("", "end", key, values=(f"{begun[8:10]}/{begun[5:7]}/{begun[:4]} {begun[11:16]}",
                                                     "Brouillon" if meeting.draft else stamp(meeting.seconds),
                                                     preview or "Aucun passage"))
            rows = table.get_children()
            empty.configure(text="Chargement…" if loading else "" if rows else
                            "Aucun résultat" if meetings else "Aucune réunion enregistrée")
            if rows:
                table.selection_set(rows[0])
                table.focus(rows[0])
            self.enable(opening, bool(rows))
            self.enable(deleting, bool(rows))

        def open_selected(_=None):
            if table.selection():
                (path, meeting, texts), words = meetings[table.selection()[0]], query.get().strip()
                dialog.destroy()
                self.open_meeting(path, meeting)
                if words and any(fold(words) in text for text in texts):
                    self.open_search()
                    self.query.set(words)

        def delete(_=None):
            if table.selection() and messagebox.askyesno(
                    "Supprimer la réunion", "Supprimer définitivement cette réunion de l’historique ?", parent=dialog):
                key = table.selection()[0]
                try:
                    meetings[key][0].unlink(missing_ok=True)
                except OSError as exc:
                    messagebox.showerror("Suppression impossible", str(exc), parent=dialog)
                    return
                if meetings.pop(key)[0] == self.meeting_path:
                    self.clear_meeting()
                    self.show_speaking_time()
                    self.update_actions()
                    self.save_settings()
                show()

        opening = self.button(buttons, "Ouvrir", open_selected, kind="primary")
        opening.pack(side="right")
        deleting = self.button(buttons, "Supprimer", delete)
        deleting.pack(side="right", padx=(0, px(6)))
        query.trace_add("write", show)
        table.bind("<Double-1>", open_selected)
        table.bind("<Return>", open_selected)
        table.bind("<Delete>", delete)
        search.bind("<Return>", open_selected)
        search.bind("<Down>", lambda _: table.focus_set())
        show()
        search.focus_set()

        def loaded(found, _):
            nonlocal loading
            if dialog.winfo_exists():
                meetings.update(found)
                loading = False
                show()

        def read_history():
            found = {str(path): (path, meeting, [fold(f"{line.source} {line.text}") for line in meeting.lines])
                     for path, meeting in history.everything()}
            self.events.put(("loaded", (loaded, found, "")))

        threading.Thread(target=read_history, daemon=True).start()

    def open_meeting(self, path, meeting):
        self.clear_meeting()
        self.meeting, self.meeting_path = meeting, path
        self.show_lines(meeting.lines)
        self.names = meeting.names
        self.assistant.context = meeting.context
        self.assistant.documents = meeting.documents[:]
        self.assistant.report = meeting.report
        self.duration = meeting.seconds
        self.completed = not meeting.draft
        self.consent.set(False)
        self.text.yview_moveto(0)
        self.show_speaking_time()
        self.update_actions()
        self.save_settings()

    def create_draft(self):
        self.meeting = history.Meeting(time.strftime("%Y-%m-%d %H:%M:%S"), draft=True)
        name = f"{time.strftime('%Y-%m-%d-%H%M%S')}-{uuid4().hex}{history.SUFFIX}"
        self.meeting_path = history.FOLDER / name

    def new_meeting(self):
        if self.phase != "idle" or self.updating or not self.autosave():
            return
        self.clear_meeting()
        self.consent.set(False)
        self.save_settings()
        self.show_speaking_time()
        self.update_actions()
        self.assistant.configure()

    def show_lines(self, lines):
        self.lines = sorted(lines, key=lambda line: (line.start, line.source))
        headings, content = [], []
        number = 1
        for line in self.lines:
            headings.append(f"{number}.0")
            content.extend(self.line_parts(line, ("speech",)))
            number += 3 + line.text.count("\n")
        if content:
            # An archive can hold thousands of passages. One edit avoids redrawing each one.
            self.text.configure(state="normal")
            self.text.insert("1.0", *content)
            self.line_marks = [f"passage-{i}" for i in range(len(headings))]
            for mark, index in zip(self.line_marks, headings):
                self.text.mark_set(mark, index)
            self.text.configure(state="disabled")
        self.show_speaking_time()
        self.update_actions()

    def clear_text(self):
        self.lines.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if self.line_marks:
            for mark in self.line_marks:
                if timer := self.animations.pop(mark, None):
                    self.root.after_cancel(timer)
                    self.text.tag_delete(mark)
            self.text.mark_unset(*self.line_marks)
        self.line_marks.clear()
        self.text.configure(state="disabled")

    def clear_meeting(self):
        self.lines = []  # The previous list belongs to the meeting it was saved with.
        self.clear_text()
        self.trace.delete("trace")
        self.names = {}
        self.meeting = self.meeting_path = None
        self.completed = False
        self.saved = True
        self.error = ""
        self.duration = 0
        self.root.focus_set()
        self.notice()
        self.clear_feedback()
        self.close_search()
        self.assistant.reset()
        self.assistant.context = ""
        self.assistant.documents = []

    def autosave(self):
        """Keep the history file current. False when the meeting only exists in memory."""
        if self.saved or not self.meeting_path:
            return self.saved
        self.save_due = time.monotonic() + SAVE_SECONDS
        meeting = self.meeting
        meeting.seconds = max(self.duration, max((line.end for line in self.lines), default=0))
        meeting.lines, meeting.names, meeting.report = self.lines, self.names, self.assistant.report
        meeting.context, meeting.documents = self.assistant.context, self.assistant.documents[:]
        try:
            history.save(self.meeting_path, meeting)
        except OSError as exc:
            self.save_due += 30
            self.notice("La sauvegarde automatique a échoué. Exporte la transcription.", str(exc), self.audio_folder)
            return False
        self.saved = True
        self.update_feedback()
        return True

    def toggle_mini(self):
        """A small window above the call. Its texts are views of this window's texts, not copies."""
        if self.mini:
            self.root.deiconify()  # Closes it: see <Map>.
            return
        mini = self.mini = tk.Toplevel(self.root, bg=PAGE)
        mini.title("Relevé")
        mini.attributes("-topmost", True)
        width, height = px(400), px(300)
        mini.geometry(f"{width}x{height}+{self.root.winfo_screenwidth() - width - px(24)}+{px(24)}")
        mini.minsize(px(300), px(180))
        mini.protocol("WM_DELETE_WINDOW", self.root.deiconify)
        mini.bind("<F9>", lambda _: self.toggle())
        mini.bind("<Control-m>", lambda _: self.toggle_mini())
        bar = tk.Frame(mini, bg=SIDE, padx=px(12), pady=px(4))
        bar.pack(fill="x")
        self.mini_state = self.label(bar, color=PRUSSIAN, bg=SIDE)
        self.mini_state.pack(side="left")
        self.button(bar, "Agrandir", self.root.deiconify, bg=SIDE).pack(side="right")
        self.mini_stop = self.button(bar, "Arrêter", self.toggle, bg=SIDE)
        self.mini_stop.pack(side="right", padx=(0, px(4)))
        self.mini_views = []
        for source, ground in ((self.text, PAGE), (self.assistant.text, SIDE))[:1 + self.assistant.visible]:
            view = tk.Text.__new__(tk.Text)  # tkinter has no class for a peer of a Text.
            tk.BaseWidget._setup(view, mini, {})
            self.root.tk.call(source._w, "peer", "create", view._w)
            view.configure(bg=ground, fg=INK, font=(READING, 10), wrap="word", relief="flat", state="disabled", width=1,
                           height=1, padx=px(12), pady=px(6), tabs=(px(MARGIN),), highlightthickness=0,
                           selectbackground=ICE, selectforeground=INK, takefocus=False)
            view.pack(fill="both", expand=True)
            self.mini_views.append(view)
        self.root.iconify()
        self.update_mini()
        self.mini_views[0].yview_moveto(1)

    def update_mini(self):
        if self.mini:
            self.mini_state.configure(text=f"{stamp(self.duration)}   {self.state_label['text']}")
            self.enable(self.mini_stop, self.phase in ("starting", "recording"))

    def close_mini(self):
        if self.mini:
            self.mini.destroy()
            self.mini = None

    def notice(self, text="", detail="", folder=None):
        self.notice_detail = detail
        self.audio_folder = folder
        self.notice_label.configure(text=text)
        self.detail_button.pack_forget()
        self.folder_button.pack_forget()
        if folder:
            self.folder_button.pack(side="right")
        if detail:
            self.detail_button.pack(side="right", padx=(px(4), 0))
        if text:
            self.notice_bar.pack(fill="x", before=self.feedback.master)
        else:
            self.notice_bar.pack_forget()

    def check_update(self):
        def is_idle():
            return self.phase == "idle"

        try:
            if release := updater.check(is_idle):
                updater.fetch(release, is_idle)
                self.events.put(("update", release))
        except InterruptedError:
            self.events.put(("update_deferred", None))
        except Exception:
            pass  # Offline or GitHub unavailable: the next start checks again.

    def resume_update_check(self):
        if self.phase == "idle" and not self.release and (self.update_deferred or time.monotonic() >= self.next_update_check):
            self.update_deferred = False
            self.next_update_check = time.monotonic() + UPDATE_SECONDS
            threading.Thread(target=self.check_update, daemon=True).start()

    def install_update(self):
        if self.phase != "idle" or self.updating:
            return
        if not self.autosave() and not messagebox.askyesno(
                "Mettre à jour Relevé", "Relevé va redémarrer et la transcription n’est pas enregistrée. Continuer quand même ?",
                parent=self.root):
            return
        self.updating = True
        self.update_actions()

        def run():
            try:
                updater.install(self.release, restart=True)
            except Exception as exc:
                self.events.put(("update_error", str(exc)))
            else:
                self.events.put(("updated", None))

        # Not a daemon: closing the window must not stop the replacement of the files.
        threading.Thread(target=run, name="releve-update").start()

    def show_details(self):
        if self.notice_detail:
            messagebox.showwarning("Détails", self.notice_detail, parent=self.root)

    def restore_recovery_notice(self):
        if self.audio_folder:
            self.notice("Extraits audio conservés.",
                        f"{self.error}\n\nDossier : {self.audio_folder}", self.audio_folder)
        else:
            self.notice()

    def open_audio_folder(self):
        if self.audio_folder:
            try:
                os.startfile(self.audio_folder)
            except OSError as exc:
                messagebox.showerror("Dossier audio", str(exc), parent=self.root)

    def choose_handy(self):
        name = filedialog.askopenfilename(parent=self.root, title="Sélectionner Handy.exe",
                                         filetypes=[("Application Handy", "*.exe"), ("Tous les fichiers", "*")])
        if name:
            self.path.set(name)
            self.load_models()

    def load_models(self):
        if self.phase != "idle" or self.model_loading:
            return
        if not self.bundled and not Path(self.path.get()).is_file():
            self.path.set(find_handy())
        path = self.path.get()
        self.model_error = ""
        if not self.bundled and (not path or not Path(path).is_file()):
            self.models = {}
            self.model_box.configure(values=[])
            self.model.set("")
            self.model_error = "Handy est introuvable. Installe-le, puis clique sur Actualiser."
            self.update_actions()
            return
        self.model_loading = True
        self.model_progress = None
        self.update_actions()

        def run():
            try:
                if self.bundled:
                    if not asr.LIBRARY.is_file():
                        raise OSError("Le moteur de transcription est manquant. Réinstalle Relevé.")
                    self.local_model = asr.prepare_model(lambda n: self.events.put(("model_progress", n)))
                    self.events.put(("models", [asr.MODEL_INFO]))
                else:
                    self.events.put(("models", HandyEngine(path).downloaded_models()))
            except Exception as exc:
                self.events.put(("model_error", str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def refresh_devices(self):
        if self.phase != "idle" or self.audio_loading:
            return
        self.audio_loading = True
        self.audio_error = ""
        self.update_actions()

        def run():
            try:
                self.events.put(("devices", enumerate_devices()))
            except Exception as exc:
                self.events.put(("audio_error", str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def apply_devices(self, mics, speakers, default_mic, default_speaker):
        def choices(devices, default, selected, previous_choices):
            names = {NO_SOURCE: None}
            names.update(unique_labels([(d.name.removesuffix(" [Loopback]"), d.index, d) for d in devices]))
            fallback = next(iter(list(names)[1:]), NO_SOURCE)
            value = next((name for name, d in names.items()
                          if d and d.index == default), fallback)
            return names, selected if selected in names and len(previous_choices) != 1 else value

        self.microphones, mic = choices(mics, default_mic, self.mic.get(), self.microphones)
        self.speakers, speaker = choices(speakers, default_speaker, self.speaker.get(), self.speakers)
        self.mic_box.configure(values=list(self.microphones))
        self.speaker_box.configure(values=list(self.speakers))
        self.mic.set(mic)
        self.speaker.set(speaker)

    def selected_devices(self):
        return [d for d in (self.microphones.get(self.mic.get()),
                            self.speakers.get(self.speaker.get())) if d]

    def start_hint(self):
        if not self.capture_supported:
            return "La capture audio est disponible sur Windows."
        if self.updating:
            return "Mise à jour en cours…"
        if self.model_loading:
            if self.bundled:
                return ("Préparation du modèle local…" if self.model_progress is None else
                        f"Téléchargement du modèle local · {self.model_progress} %")
            return "Recherche des modèles Handy…"
        if self.audio_loading:
            return "Détection des sources audio…"
        if not self.path.get():
            return "Installe Handy, puis clique sur Actualiser."
        if self.model_error:
            return self.model_error
        if self.model.get() not in self.models:
            return "Télécharge un modèle dans Handy, puis clique sur Actualiser."
        if self.audio_error:
            return self.audio_error
        if not self.selected_devices():
            return "Sélectionne au moins une source audio."
        if not self.consent.get():
            return "Coche la confirmation pour démarrer."
        return ""

    def update_actions(self):
        idle = self.phase == "idle"
        can_configure = idle and not self.model_loading
        self.enable(self.choose, can_configure)
        self.enable(self.reload, can_configure)
        if self.path.get():
            self.download.pack_forget()
            self.model_box.pack(fill="x", before=self.choose.master)
        else:
            self.model_box.pack_forget()
            self.download.pack(fill="x", before=self.choose.master)
        self.enable(self.audio_refresh, idle and self.capture_supported and not self.audio_loading)
        self.audio_refresh.configure(text="Détection des sources…" if self.audio_loading else "Actualiser les sources")
        self.model_box.configure(state="readonly" if idle and not self.model_loading and self.models else "disabled")
        for box, choices in ((self.mic_box, self.microphones), (self.speaker_box, self.speakers)):
            box.configure(state="readonly" if idle and not self.audio_loading and choices else "disabled")
        self.check.configure(state="normal" if idle else "disabled")

        hint, color = "", ICE
        if idle:
            blocker = self.start_hint()
            self.enable(self.record, not blocker)
            self.record.configure(text="Démarrer une nouvelle réunion" if self.completed else "Démarrer la réunion")
            self.guide.configure(text=blocker or "Tout est prêt pour démarrer.")
            if self.completed and self.error:
                status, color = "Terminée avec avertissement", mix(RED, PAGE, .45)
            else:
                status = "Réunion terminée" if self.completed else "En attente" if blocker else "Prêt à démarrer"
                color = PRUSSIAN_SOFT if blocker and not self.completed else YELLOW
        elif self.phase == "finishing":
            status = "Finalisation"
            hint = f"{self.pending} à transcrire" if self.pending else "Derniers extraits"
        elif self.phase == "starting":
            status, hint = "Connexion audio", "Ouverture…"
        else:
            status, color = "Enregistrement", mix(RED, PAGE, .25)
            hint = f"{self.pending} à transcrire" if self.pending else "À jour"
        self.dot.configure(fg=color)
        self.state_label.configure(text=status)
        self.live_hint.configure(text=hint)
        self.enable(self.stop, self.phase != "finishing")
        if self.phase != "recording":
            for source in self.legend:
                self.trace.itemconfigure(f"mute-{source}", state="hidden")
        if idle:
            self.stop.pack_forget()
            self.setup.grid()
            self.mini_button.pack_forget()
            self.history_button.pack(side="right")
            if self.meeting:
                self.new_button.pack(fill="x", before=self.guide)
            else:
                self.new_button.pack_forget()
            self.enable(self.new_button, not self.updating)
        else:
            self.setup.grid_remove()
            self.history_button.pack_forget()
            self.mini_button.pack(side="right")
            self.stop.pack(side="right", padx=(px(18), 0), before=self.timing)

        if self.release and idle:
            self.update_label.configure(text="Installation, Relevé va redémarrer…" if self.updating
                                        else f"Relevé {self.release.version} est prêt. Il s’installera à la fermeture.")
            self.enable(self.update_button, not self.updating)
            self.update_bar.pack(fill="x", before=self.feedback.master)
        else:
            self.update_bar.pack_forget()

        self.enable(self.copy, bool(self.lines))
        self.enable(self.search_button, bool(self.lines))
        self.enable(self.export, bool(self.lines))
        if self.lines:
            self.empty.place_forget()
            count = len(self.lines)
            self.count.configure(text=f"{count} passage" if count == 1 else f"{count} passages")
            people = len({line.source for line in self.lines} - {"Moi"})
            self.voices_button.configure(text=f"{people} voix")
            if people:
                self.voices_button.pack(side="left")
            else:
                self.voices_button.pack_forget()
        else:
            self.count.configure(text="")
            self.voices_button.pack_forget()
            if self.phase == "starting":
                title, hint = "Préparation de la capture", "Relevé ouvre les sources audio sélectionnées."
            elif self.phase == "recording":
                title, hint = "En attente des premiers mots", "Le texte s’affiche après le traitement du premier extrait par Handy."
            elif self.phase == "finishing":
                title, hint = "Transcription en cours", "Les derniers passages peuvent encore apparaître ici."
            elif self.completed:
                title, hint = "Aucun passage transcrit", (
                    "Consulte le message ci-dessous pour voir ce qui s’est passé." if self.error
                    else "Vérifie les sources audio avant de démarrer une autre réunion.")
            else:
                title, hint = "Ta réunion s’écrira ici", "Chaque passage indiquera sa source et son horodatage."
            self.empty_title.configure(text=title)
            self.empty_hint.configure(text=hint)
            self.empty.place(x=px(MARGIN + 24), y=px(28))
        self.update_feedback()

    def toggle(self):
        if self.phase in ("starting", "recording"):
            self.session.stop()
            self.finish()
            self.update_actions()
            return
        if self.phase != "idle" or self.start_hint():
            return
        if not self.autosave() and not messagebox.askyesno(
                "Nouvelle réunion", "La transcription actuelle n’est pas enregistrée. Commencer une nouvelle réunion ?",
                parent=self.root):
            return
        engine = (asr.BundledEngine(self.local_model) if self.bundled
                  else HandyEngine(self.path.get(), self.models[self.model.get()]["id"]))
        try:
            session = MeetingSession(engine, self.selected_devices(), self.events)
            session.start()
        except Exception as exc:
            self.notice("Impossible de démarrer la réunion.", str(exc))
            return

        self.session = session
        self.phase = "starting"
        self.heard.clear()
        self.active_sources = {device.source for device in session.devices}
        if self.meeting and self.meeting.draft:
            self.assistant.reset()
        else:
            self.clear_meeting()
            self.create_draft()
        self.meeting.draft = False
        self.saved = False
        self.save_due = 0.0
        self.save_settings()
        self.completed = False
        self.pending = 0
        self.failures = 0
        self.started = None
        self.set_clock()
        self.show_speaking_time()
        self.keep_awake(True)
        self.update_actions()

    def keep_awake(self, active):
        """Windows must not fall asleep in a long meeting. The screen may still turn off."""
        if sys.platform == "win32":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if active else 0x80000000)

    def save_settings(self):
        data = {"handy": self.path.get(), "modele": self.model.get(), "micro": self.mic.get(),
                "son": self.speaker.get(), "ia": self.assistant.provider,
                "modele_ollama": self.assistant.model,
                "reunion": self.meeting_path.name if self.meeting_path else ""}
        try:
            history.write_atomic(SETTINGS, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))
        except OSError:
            pass  # Preferences only: never block a meeting for them.

    def set_clock(self):
        for item, char in zip(self.clock.find_all(), stamp(self.duration)):
            if self.clock.itemcget(item, "text") != char:
                self.clock.itemconfigure(item, text=char)

    def draw_trace(self):
        """One stroke per tick and per voice: Moi above the axis, Participants below."""
        if self.phase != "recording":
            self.trace_after = None
            return
        if self.mini:  # Nothing to draw while this window is minimised.
            self.trace_after = self.root.after(500, self.draw_trace)
            return
        middle, right, pitch = px(TRACE_HEIGHT / 2), self.trace_width, px(3)
        self.trace.move("trace", -pitch, 0)
        for source, direction, color in (("Moi", -1, YELLOW), ("Participants", 1, ICE)):
            # Loopback sends nothing while the PC is silent, so a missing level means zero.
            rms = self.session.levels.pop(source, 0)
            if rms > 24:
                self.heard.add(source)
            decibels = 20 * math.log10(max(rms, 1) / 32768)
            height = max(1, (middle - 2) * min(1, max(0, (decibels + 60) / 50)))
            if source in self.active_sources:
                self.trace.create_rectangle(right - pitch, middle, right - pitch + px(2), middle + direction * height,
                                            fill=color, width=0, tags="trace")
            self.trace.itemconfigure(f"mute-{source}", state="normal" if source in self.active_sources
                                     and source not in self.heard else "hidden")
        self.trace.delete(*self.trace.find_enclosed(-px(9999), -px(99), 0, px(999)))
        if theme.motion:
            self.dot.configure(fg=mix(mix(RED, PAGE, .25), PRUSSIAN, .35 + .35 * math.sin(time.monotonic() * 3)))
        self.trace_after = self.root.after(50, self.draw_trace)

    def finish(self):
        if self.started is not None:
            self.duration = time.monotonic() - self.started
            self.started = None
        self.phase = "finishing"

    @staticmethod
    def line_parts(line, speech_tags):
        source_tag = "Moi" if line.source == "Moi" else "Participants"
        return (f"{stamp(line.start)}\t", ("time",), f" {line.source} ", (source_tag,), "\n", ("time",),
                line.text + "\n", speech_tags, "\n", ("gap",))

    def insert_line(self, line, animate=True):
        line = replace(line, source=self.names.get(line.source, line.source))
        # Keep existing text and selection intact when Handy returns a passage late.
        position = bisect_right(self.lines, (line.start, line.source),
                                key=lambda item: (item.start, item.source))
        mark = f"passage-{len(self.lines)}"
        index = self.text.index(self.line_marks[position] if position < len(self.lines) else "end-1c")
        follow = self.text.yview()[1] >= .999 and not self.text.tag_ranges("sel")
        mini_view = self.mini_views[0] if self.mini else None
        follow_mini = mini_view and mini_view.yview()[1] >= .999
        keep_view = not follow and self.text.compare(index, "<=", "@0,0")
        if keep_view:
            self.text.mark_set("lecture", "@0,0")

        self.text.configure(state="normal")
        self.text.insert(index, *self.line_parts(line, ("speech", mark) if animate else ("speech",)))
        self.text.mark_set(mark, index)
        self.text.configure(state="disabled")
        self.line_marks.insert(position, mark)
        self.lines.insert(position, line)
        self.saved = False

        def reveal(progress):
            if progress < 1:
                self.text.tag_configure(mark, foreground=mix(PAGE, INK, .15 + .85 * progress))
            else:
                self.text.tag_delete(mark)

        if animate:
            self.animate(mark, reveal, 450)
        if self.query.get():
            self.find(0)

        if follow:
            self.text.yview_moveto(1)
        elif keep_view:
            self.text.yview("lecture")
            self.text.mark_unset("lecture")
        if follow_mini:
            mini_view.yview_moveto(1)

    def update_feedback(self):
        if self.feedback_timer is None:
            self.feedback.configure(
                text=("Enregistré sur ce PC" if self.saved else "Enregistrement…") if self.lines else "",
                fg=MUTED)

    def clear_feedback(self):
        if self.feedback_timer is not None:
            self.root.after_cancel(self.feedback_timer)
            self.feedback_timer = None
        self.update_feedback()

    def report(self, text, error=False):
        self.clear_feedback()
        self.feedback.configure(text=text, fg=RED if error else PRUSSIAN)
        self.feedback_timer = self.root.after(3500, self.clear_feedback)

    def copy_text(self):
        if not self.lines:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(export_text(self.lines))
            self.report("Texte copié")
        except tk.TclError:
            self.report("Copie impossible", error=True)

    def export_file(self):
        if not self.lines:
            return
        path = filedialog.asksaveasfilename(parent=self.root, title="Exporter la transcription",
                                           defaultextension=".txt",
                                           initialfile=f"Reunion-{time.strftime('%Y-%m-%d-%H%M')}.txt",
                                           filetypes=[("Texte UTF-8", "*.txt")])
        if not path:
            return
        # The file dialog runs an event loop, so export the latest text after it closes.
        try:
            Path(path).write_text(self.assistant.report + export_text(self.lines), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Export impossible", str(exc), parent=self.root)
        else:
            self.report("Fichier exporté")

    def poll(self):
        changed = False
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            self.handle_event(kind, value)
            changed = True
        if self.restart:
            self.assistant.cancel()
            self.root.destroy()
            return
        if changed:
            self.update_actions()
        if not self.saved and time.monotonic() >= self.save_due:
            self.autosave()
        self.assistant.tick()
        self.resume_update_check()
        if self.started is not None:
            self.duration = time.monotonic() - self.started
        self.set_clock()
        self.update_mini()
        self.poll_after = self.root.after(100, self.poll)

    def handle_event(self, kind, value):
        if kind == "suggestion":
            self.assistant.receive(*value)
        elif kind == "loaded":
            complete, result, error = value
            complete(result, error)
        elif kind == "update":
            self.release = value
        elif kind == "update_deferred":
            self.update_deferred = True
            self.resume_update_check()
        elif kind == "update_error":
            self.updating = False
            self.notice("La mise à jour n’a pas pu être installée.", value, self.audio_folder)
        elif kind == "updated":
            self.restart = True
        elif kind == "model_progress":
            self.model_progress = value
        elif kind == "models":
            self.model_loading = False
            self.model_error = ""
            self.models = unique_labels([(m["name"], m["id"], m) for m in value])
            self.model_box.configure(values=list(self.models))
            if self.model.get() not in self.models:
                best = max(self.models, key=lambda name: (
                    "fr" in self.models[name].get("supported_languages", []),
                    self.models[name].get("speed_score", 0)), default="")
                self.model.set(best)
            if self.notice_label.cget("text") == MODEL_LOAD_ERROR:
                self.restore_recovery_notice()
        elif kind == "model_error":
            self.model_loading = False
            self.model_error = ("Le modèle local n’est pas prêt. Clique sur Actualiser pour réessayer."
                                if self.bundled else "Vérifie Handy.exe, puis réessaie.")
            self.models = {}
            self.model_box.configure(values=[])
            self.model.set("")
            self.notice(MODEL_LOAD_ERROR, value, self.audio_folder)
        elif kind == "devices":
            self.audio_loading = False
            self.audio_error = ""
            self.apply_devices(*value)
            if self.notice_label.cget("text") == AUDIO_SCAN_ERROR:
                self.restore_recovery_notice()
        elif kind == "audio_error":
            self.audio_loading = False
            self.audio_error = "Vérifie tes périphériques, puis actualise les sources."
            self.notice(AUDIO_SCAN_ERROR, value, self.audio_folder)
        elif kind == "recording" and self.phase == "starting":
            self.phase = "recording"
            self.started = time.monotonic()
            self.draw_trace()
        elif kind == "queued":
            self.pending += 1
        elif kind == "processed":
            self.pending = max(0, self.pending - 1)
        elif kind == "line":
            self.insert_line(value)
        elif kind == "clip_error":
            self.failures += 1
            self.error = value
            text = "Un passage est resté sans transcription." if self.failures == 1 else (
                f"{self.failures} passages sont restés sans transcription.")
            self.notice(text, value)
        elif kind == "warning":
            self.notice(value)
        elif kind == "error":
            self.error = value
            self.notice("La capture audio s’est interrompue.", value)
        elif kind == "finishing":
            self.finish()
        elif kind == "done":
            self.phase = "idle"
            self.resume_update_check()
            self.completed = True
            self.session = None
            self.keep_awake(False)
            self.consent.set(False)
            self.assistant.auto.set(False)
            if self.lines:
                self.saved = False
                self.save_due = 0.0
            self.show_speaking_time()
            if value:
                self.error = self.error or "Certains extraits audio sont toujours disponibles."
                self.audio_folder = value
                self.restore_recovery_notice()

    def close(self):
        if self.phase != "idle":
            messagebox.showinfo("Réunion en cours", "Arrête la réunion et attends la fin de la transcription avant de fermer.",
                                parent=self.root)
            return
        if self.updating:
            return
        if not self.autosave() and not messagebox.askyesno(
                "Fermer Relevé", "La transcription n’est pas enregistrée. Fermer quand même ?", parent=self.root):
            return
        self.assistant.cancel()
        self.root.destroy()
        if self.release:
            try:
                updater.install(self.release)
            except Exception:
                pass  # The next start downloads and tries again.


class MeetingAssistant:
    def __init__(self, app, parent, before):
        self.app = app
        self.before = before
        self.visible = False
        self.provider = ai.OFF
        self.model = ""
        self.context = ""
        self.documents = []
        self.approved_provider = None
        self.auto = tk.BooleanVar(master=app.root, value=False)
        self.history = []
        self.memory = ""
        self.job = None
        self.job_manual = False
        self.last_request = float("-inf")
        self.sent = set()  # Passages the automatic mode already read, never sent twice.
        self.turns = []
        self.report = ""
        self.shown = {}  # Results still valid: mark in the feed and passages they cover.
        self.links = 0
        self.review = None
        self.frame = tk.Frame(parent, bg=SIDE, padx=px(24), pady=px(10))
        top = tk.Frame(self.frame, bg=SIDE)
        top.pack(fill="x")
        app.button(top, "Contexte et IA", self.configure, bg=SIDE).pack(side="right")
        self.idea_button = app.button(top, "Proposer une idée", self.suggest, bg=SIDE)
        self.summary_button = app.button(top, "Résumer 5 min", self.summarize, bg=SIDE)
        self.report_button = app.button(top, "Décisions et actions", self.make_report, bg=SIDE)

        output = tk.Frame(self.frame, bg=SIDE)
        output.pack(fill="x")
        self.text = tk.Text(output, height=3, width=1, wrap="word", state="disabled",
                            bg=SIDE, fg=INK, font=(READING, 11), relief="flat", padx=0, pady=px(4),
                            selectbackground=ICE, selectforeground=INK, spacing2=px(2),
                            highlightthickness=px(1), highlightbackground=SIDE, highlightcolor=LINE)
        self.text.tag_configure("say", foreground=INK, background=YELLOW, font=(UI_STRONG, 10))
        self.text.tag_configure("info", foreground=PRUSSIAN, background=ICE, font=(UI_STRONG, 10))
        self.text.tag_configure("about", foreground=MUTED, font=(UI, 10))
        self.text.tag_configure("link", foreground=PRUSSIAN, underline=True, font=(UI, 10))
        self.text.tag_bind("link", "<Enter>", lambda _: self.text.configure(cursor="hand2"))
        self.text.tag_bind("link", "<Leave>", lambda _: self.text.configure(cursor="xterm"))
        scrollbar = ttk.Scrollbar(output, orient="vertical", style="Side.Vertical.TScrollbar", command=self.text.yview)
        scrollbar.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=scrollbar.set)
        self.text.pack(fill="x", expand=True)

        ask = tk.Frame(self.frame, bg=SIDE)
        ask.pack(fill="x", pady=(px(4), 0))
        app.label(ask, "Question ou idée", color=MUTED, bg=SIDE).pack(side="left", padx=(0, px(8)))
        self.entry = ttk.Entry(ask, font=(UI, 11))
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _: self.discuss())
        self.ask_button = app.button(ask, "Demander", self.discuss, kind="solid", bg=SIDE)
        self.ask_button.pack(side="right", padx=(px(6), 0))

        actions = tk.Frame(self.frame, bg=SIDE)
        actions.pack(fill="x")
        self.verify_button = app.button(actions, "Vérifier", self.verify, bg=SIDE)
        self.verify_button.pack(side="right")
        self.rephrase_button = app.button(actions, "Reformuler", self.rephrase, bg=SIDE)
        self.rephrase_button.pack(side="right")
        self.auto_button = app.checkbox(actions, "Auto", self.auto, self.toggle_auto, bg=SIDE)
        self.auto_button.pack(side="left")
        self.status = app.label(actions, size=9, color=MUTED, bg=SIDE, wraplength=px(210))
        self.status.pack(side="left", fill="x", expand=True, padx=px(6))
        self.show_placeholder()
        self.set_status()

    def toggle(self):
        self.visible = not self.visible
        if self.visible:
            self.frame.pack(fill="x", before=self.before)
            self.tick()
        else:
            self.frame.pack_forget()
            self.auto.set(False)
            self.cancel()

    def configure(self):
        app = self.app
        dialog = app.dialog("Contexte et IA", 460, 460)
        provider = tk.StringVar(dialog, value=self.provider)
        providers = ttk.Combobox(dialog, textvariable=provider, state="readonly",
                                 values=ai.PROVIDERS, font=(UI, 10))
        providers.pack(fill="x")
        model = tk.StringVar(dialog, value=self.model)
        model_field = tk.Frame(dialog, bg=PAGE)
        app.label(model_field, "Modèle Ollama", bg=PAGE).pack(side="left", padx=(0, px(8)))
        ttk.Entry(model_field, textvariable=model).pack(side="left", fill="x", expand=True)
        description = app.label(dialog, color=MUTED, bg=PAGE, size=9, wraplength=px(410))
        description.pack(fill="x", pady=(px(6), px(14)))
        app.heading(dialog, "Contexte de la réunion", bg=PAGE).pack(fill="x")
        app.label(dialog, "Projet, objectifs, ton rôle et points importants",
                  color=MUTED, bg=PAGE, size=9).pack(fill="x", pady=(px(2), px(6)))
        context = tk.Text(dialog, height=5, width=42, wrap="word", font=(READING, 11),
                          bg=SIDE, fg=INK, padx=px(10), pady=px(8), relief="flat",
                          highlightthickness=px(1), highlightbackground=LINE, highlightcolor=PRUSSIAN)
        context.insert("1.0", self.context)
        context.pack(fill="both", expand=True)
        documents = self.documents[:]
        files = tk.Frame(dialog, bg=PAGE)
        files.pack(fill="x", pady=(px(8), 0))
        listed = app.label(files, size=9, color=MUTED, wraplength=px(230))
        error = app.label(dialog, color=RED, size=9, bg=PAGE, wraplength=px(410))
        error.pack(fill="x", pady=(px(4), 0))
        buttons = tk.Frame(dialog, bg=PAGE)
        buttons.pack(fill="x", pady=(px(8), 0))

        def show_documents():
            listed.configure(text=" · ".join(f"{d.name} ({d.pages} p.)" for d in documents) or "Aucun document")
            app.enable(removing, bool(documents))

        def add_documents():
            paths = filedialog.askopenfilenames(parent=dialog, title="Ajouter des PDF", filetypes=[("PDF", "*.pdf")])
            if not paths:
                return
            error.configure(text="")
            listed.configure(text="Lecture des PDF…")
            for button in (adding, removing, applying):
                app.enable(button, False)

            def loaded(found, failure):
                if dialog.winfo_exists():
                    documents.extend(found)
                    error.configure(text=failure)
                    for button in (adding, applying):
                        app.enable(button, True)
                    show_documents()

            def read_documents():
                found, failure = [], ""
                for path in paths:
                    try:
                        found.append(read_pdf(path))
                    except (OSError, ValueError) as exc:
                        failure = failure or f"{Path(path).name} : {exc}"
                app.events.put(("loaded", (loaded, found, failure)))

            threading.Thread(target=read_documents, name="releve-pdf", daemon=True).start()

        def remove_documents():
            documents.clear()
            show_documents()

        adding = app.button(files, "Ajouter un PDF", add_documents, icon="folder")
        adding.pack(side="left")
        removing = app.button(files, "Retirer", remove_documents)
        removing.pack(side="right")
        listed.pack(side="left", fill="x", expand=True, padx=px(8))
        show_documents()

        def update_provider(_=None):
            selection = provider.get()
            if selection == ai.OLLAMA:
                model_field.pack(fill="x", pady=(px(8), 0), before=description)
                hint = "Indique un modèle installé dans Ollama sur ce PC."
            else:
                model_field.pack_forget()
                hint = {
                    ai.OFF: "La transcription Handy continue de fonctionner seule.",
                    ai.CODEX: "Connexion via « codex login ». Le texte est traité par OpenAI.",
                    ai.CLAUDE: "Connexion via « claude auth login --claudeai ». Le texte est traité par Anthropic.",
                }[selection]
            description.configure(text=hint)

        def apply():
            selection, selected_model = provider.get(), model.get().strip()
            notes = context.get("1.0", "end-1c").strip()
            if selection == ai.OLLAMA and not selected_model:
                error.configure(text="Indique le nom du modèle Ollama.")
                return
            if len(notes) > ai.CONTEXT_LIMIT:
                error.configure(text=f"Le contexte peut contenir jusqu’à {ai.CONTEXT_LIMIT} caractères.")
                return
            context_changed = (self.context, self.documents) != (notes, documents)
            if context_changed or (self.provider, self.model) != (selection, selected_model):
                self.auto.set(False)
                self.cancel()
                self.approved_provider = None
                self.provider, self.model, self.context, self.documents = selection, selected_model, notes, documents
                self.shown.clear()  # A new context deserves new answers.
                self.show_placeholder()
                self.set_status()
                if context_changed:
                    if not app.meeting:
                        app.create_draft()
                    app.saved = False
                    app.autosave()
                app.save_settings()
                app.update_actions()
            dialog.destroy()
            self.tick()

        providers.bind("<<ComboboxSelected>>", update_provider)
        applying = app.button(buttons, "Appliquer", apply, kind="primary")
        applying.pack(side="right")
        app.button(buttons, "Annuler", dialog.destroy).pack(side="right", padx=(0, px(6)))
        update_provider()
        if self.provider == ai.OFF:
            providers.focus_set()
        else:
            context.focus_set()

    def set_status(self, text="", error=False):
        self.status.configure(text=text or self.provider, fg=RED if error else MUTED)

    def authorize(self):
        if self.provider not in ai.CLOUD or self.provider == self.approved_provider:
            return True
        data = (f"Pour cette réunion, les demandes à {self.provider} envoient le contexte et la transcription : "
                "les passages récents, ou le texte complet pour le bilan et les questions, "
                "et les extraits de tes PDF qui s’y rapportent. "
                "Vérifier une affirmation lance une recherche web. L’audio reste sur ce PC.")
        if not messagebox.askokcancel("Partager avec " + self.provider, data, parent=self.app.root):
            return False
        self.approved_provider = self.provider
        return True

    def toggle_auto(self):
        if self.auto.get() and not self.authorize():
            self.auto.set(False)
        self.tick()

    def tick(self):
        app = self.app
        active = app.phase in ("starting", "recording", "finishing")
        enabled = self.provider != ai.OFF
        self.auto_button.configure(state="normal" if enabled and active else "disabled")
        review = app.phase == "idle" and app.completed and bool(app.lines)
        if review != self.review:
            self.review = review
            for button in (self.idea_button, self.summary_button, self.report_button):
                button.pack_forget()
            for button in (self.report_button,) if review else (self.idea_button, self.summary_button):
                button.pack(side="left", padx=(0, px(8)))
        # A click may replace an automatic request, never another click.
        ready = enabled and not (self.job and self.job_manual)
        given = enabled and bool(self.given_text())
        known = bool(app.lines or self.context or self.documents)
        app.enable(self.idea_button, ready and known)
        app.enable(self.summary_button, ready and bool(app.lines))
        app.enable(self.report_button, ready)
        app.enable(self.ask_button, ready and given and known)
        app.enable(self.rephrase_button, ready and given)
        app.enable(self.verify_button, ready and given)

        waited = time.monotonic() - self.last_request
        if (self.visible and self.auto.get() and app.phase == "recording" and not self.job
                and waited >= ai.QUESTION_INTERVAL and len(app.lines) != len(self.sent)):
            fresh = [line for line in app.lines if line not in self.sent]
            asked = any(line.source != "Moi" and ai.is_question(line.text) for line in fresh)
            if asked or waited >= ai.AUTO_INTERVAL and sum(len(line.text) for line in fresh) >= ai.AUTO_MIN_CHARS:
                self.suggest(manual=False)

    def given_text(self):
        """What the user typed, or else the passage selected in the transcript."""
        typed = self.entry.get().strip()
        if not typed and self.app.text.tag_ranges("sel"):
            text = self.app.text
            limit = text.index("sel.first + 1000 chars")
            end = limit if text.compare(limit, "<", "sel.last") else "sel.last"
            typed = text.get("sel.first", end)
        return " ".join(typed.split())[:1000]

    def start(self, note, work, done, manual=True):
        """Run work(provider, model, cancel) off the main thread, then done(result) on it."""
        if not self.visible or self.provider == ai.OFF or self.job and (self.job_manual or not manual):
            return
        if manual and not self.authorize():
            return
        if self.provider in ai.CLOUD and self.provider != self.approved_provider:
            return
        if self.job:
            self.job.set()
        provider, model = self.provider, self.model
        cancel = self.job = threading.Event()
        self.job_manual = manual
        self.last_request = time.monotonic()
        self.set_status(note)

        def run():
            try:
                result, error = work(provider, model, cancel), ""
            except ai.SuggestionError as exc:
                result, error = None, str(exc)
            except OSError:
                result, error = None, f"Impossible de lancer {provider}."
            self.app.events.put(("suggestion", (cancel, done, result, error)))

        threading.Thread(target=run, name="releve-assistant").start()

    def receive(self, cancel, done, result, error):
        if self.job is not cancel:
            return
        self.job = None
        if cancel.is_set():
            return
        if error:
            if not self.job_manual:
                self.auto.set(False)
            self.set_status(error, error=True)
        else:
            self.set_status()
            done(result)

    def suggest(self, manual=True):
        lines, history, context, memory = self.app.lines[:], self.history[:], self.context, self.memory
        fresh = [line for line in lines if line not in self.sent]
        # The memory covers what was read: send the new passages and a little of what precedes.
        first = lines.index(fresh[0]) if fresh else len(lines)
        recent, _ = ai.transcript(lines[max(0, first - 4):], ai.RECENT_LIMIT)
        documents = relevant(self.documents, recent or context, ai.DOCUMENTS_LIMIT)

        def work(provider, model, cancel):
            data = ai.pack(mode="demande manuelle" if manual else "nouveaux échanges", contexte=context, documents=documents,
                           memoire_precedente=memory, echanges_recents=recent,
                           deja_propose=[item.about or item.text for item in history[-12:]])
            return ai.parse_reply(ai.ask(provider, model, ai.SUGGEST, data, cancel), history, lines)

        def done(reply):
            self.sent.update(lines)
            self.memory = reply.memory or self.memory
            self.history.extend(reply.suggestions)
            follow = manual or self.text.yview()[1] >= .999
            marks = []
            for item in reply.suggestions:
                claim = item.kind == ai.KINDS["vérifier"]
                marks.append(self.publish(
                    "On te demande" if item.mine else item.kind, item.text, about=item.about, follow=False,
                    say=not claim and item.kind != ai.KINDS["contradiction"], claim=claim))
            if marks and follow:
                self.text.yview(marks[0])  # The most important comes first.
            if manual and not reply.suggestions:
                self.set_status("Aucune nouvelle piste.")

        self.start("Recherche d’une piste…" if manual else "Écoute…", work, done, manual)

    def summarize(self):
        if self.reopen("Résumé"):
            return
        lines = self.app.lines[:]
        since = max(line.end for line in lines) - ai.SUMMARY_SECONDS
        self.write("Résumé", "Résumé en cours…", ai.SUMMARY, [line for line in lines if line.end > since], lines,
                   about=f"depuis {stamp(max(since, lines[0].start))}")

    def make_report(self):
        if self.reopen("Bilan"):
            return
        lines, context = self.app.lines[:], self.context

        def finish(answer):
            text = ai.parse_report(answer, lines, context)
            totals = speaking_time(lines)
            if totals:
                text += "\n\nTemps de parole\n" + "\n".join(
                    f"• {source} : {stamp(seconds)} ({seconds / sum(totals.values()):.0%})"
                    for source, seconds in totals.items())
            return text

        def keep(text):
            self.report = text + "\n\nTranscription\n\n"
            self.app.saved = False
            self.app.update_feedback()

        self.write("Bilan", "Lecture de la réunion…", ai.REPORT, lines, lines, finish=finish, keep=keep)

    def discuss(self):
        question, lines = self.given_text(), self.app.lines[:]
        if not question or not (lines or self.context or self.documents):
            return
        if self.reopen("Réponse", question):
            return

        def keep(text):
            self.turns.append({"demande": question, "reponse": text})
            if self.entry.get().strip() == question:
                self.entry.delete(0, "end")

        keys = terms(question)
        matches = [(len(keys & terms(line.text)), i) for i, line in enumerate(lines)]
        chosen = set(range(max(0, len(lines) - 8), len(lines)))
        for score, index in sorted(matches, reverse=True)[:16]:
            if score:
                chosen.update(range(max(0, index - 1), min(len(lines), index + 2)))
        passages = [lines[index] for index in sorted(chosen)]
        typed = bool(self.entry.get().strip())
        self.write("Réponse", "Lecture des passages pertinents…", ai.DISCUSS, passages, passages,
                   about=question, keep=keep, demande=question if typed else "Explique le passage sélectionné.",
                   selection="" if typed else question, echanges_precedents=self.turns[-3:])

    def rephrase(self):
        idea = self.given_text()
        if idea and not self.reopen("À dire", idea):
            typed = bool(self.entry.get().strip())
            self.write("À dire", "Reformulation…", ai.REPHRASE, self.app.lines[-4:], self.app.lines[:],
                       about=idea, say=True, demande=idea if typed else "Reformule le passage sélectionné.",
                       selection="" if typed else idea)

    def write(self, label, note, instructions, passages, lines, *, about="", say=False, finish=None, keep=None, **data):
        """Ask for one text about some passages and add it to the feed."""
        context, documents = self.context, self.documents[:]

        def work(provider, model, cancel):
            text, since = ai.transcript(passages, ai.FULL_LIMIT[provider])
            references = relevant(documents, data.get("selection") or data.get("demande") or text[-4500:] or context,
                                  ai.DOCUMENTS_LIMIT)
            answer = ai.ask(provider, model, instructions,
                            ai.pack(contexte=context, transcription=text, documents=references, **data), cancel)
            return finish(answer) if finish else ai.clean(answer, lines), since

        def done(result):
            text, since = result
            if since is not None:
                text = f"Transcription analysée à partir de {stamp(since)}.\n{text}"
            if keep:
                keep(text)
            self.shown[label] = self.publish(label, text, about=about, say=say), len(lines), about

        self.start(note, work, done)

    def reopen(self, label, about=None):
        """Show a result again when nothing was said since, instead of paying for it twice."""
        mark, count, previous = self.shown.get(label, ("", -1, ""))
        if count != len(self.app.lines) or about is not None and about != previous:
            return False
        self.text.yview(mark)
        return True

    def verify(self, claim=""):
        claim = claim or self.given_text()
        self.start("Recherche de sources…", lambda provider, model, cancel: ai.verify(provider, model, claim, cancel),
                   lambda text: self.publish("Vérification", text, about=claim))

    def show_placeholder(self):
        if self.links:
            return
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", "Choisis une IA et ajoute ton contexte dans « Contexte et IA »."
                         if self.provider == ai.OFF else
                         "Coche Auto pendant la réunion pour repérer les questions, contradictions et faits à vérifier.",
                         ("about",))
        self.text.configure(state="disabled")

    def publish(self, label, body, *, about="", say=False, claim=False, follow=True):
        """Add an entry to the feed. Timecodes and web addresses become links."""
        text = self.text
        text.configure(state="normal")
        if self.links:
            text.insert("end", "\n\n")
        else:
            text.delete("1.0", "end")
        self.links += 1
        mark = f"entree-{self.links}"
        text.mark_set(mark, "end-1c")
        text.mark_gravity(mark, "left")
        text.insert("end", f" {label} ", ("say" if say else "info",))
        for tag, content in ((("about",), f"  {about}" if about else ""), ((), "\n" + body)):
            for part in re.split(r"(\d\d:\d\d:\d\d|https?://\S+)", content):
                if re.fullmatch(r"\d\d:\d\d:\d\d", part):
                    self.link(part, lambda part=part: self.app.show_passage(part))
                elif part.startswith(("https://", "http://")):
                    self.link(part, lambda part=part: webbrowser.open(part))
                else:
                    text.insert("end", part, tag)
        if claim:
            text.insert("end", "  ")
            self.link("Vérifier", lambda: self.verify(body))
        text.configure(state="disabled")
        text.update_idletasks()
        needed = text.count("1.0", "end", "displaylines")
        needed = needed[0] if isinstance(needed, tuple) else needed or 1
        text.configure(height=min(max(3, needed), max(4, self.app.root.winfo_height() // px(95))))
        if follow:
            text.yview(mark)
        if self.app.mini and len(self.app.mini_views) > 1:
            self.app.mini_views[1].yview(mark)
        return mark

    def link(self, label, command):
        self.links += 1
        tag = f"lien-{self.links}"
        self.text.insert("end", label, ("link", tag))
        self.text.tag_bind(tag, "<Button-1>", lambda _: command())

    def cancel(self):
        if self.job:
            self.job.set()
            self.set_status()

    def reset(self):
        self.auto.set(False)
        self.cancel()
        self.approved_provider = None
        self.last_request = float("-inf")
        self.sent.clear()
        self.history.clear()
        self.turns.clear()
        self.shown.clear()
        self.memory = self.report = ""
        self.links = 0
        self.text.configure(height=3)
        self.show_placeholder()
        self.set_status()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--releve-update"]:
        updater.apply_update(*sys.argv[2:])
        raise SystemExit(0)
    if sys.argv[1:2] == ["--releve-probe"] and len(sys.argv) == 4:
        report = Path(sys.argv[3])
        try:
            local = asr.BundledEngine(asr.prepare_model())
            try:
                local.warm_up()
                transcript = local.transcribe(Path(sys.argv[2]))
            finally:
                local.close()
            report.write_text(json.dumps({"text": transcript}, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            report.write_text(json.dumps({"error": str(exc)}, ensure_ascii=False), encoding="utf-8")
            raise SystemExit(1)
        raise SystemExit(0)
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # Handy and the IA clients need their own DLLs rather than the bundled ones.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        ctypes.windll.kernel32.CreateMutexW(None, False, "Releve-installation-active")
    theme.before_window()
    window = tk.Tk()
    health = sys.argv[1:2] == ["--releve-health"]
    if health:
        if len(sys.argv) != 4 or sys.argv[3] not in ("0", "1") or not asr.LIBRARY.is_file():
            raise SystemExit(1)
        try:
            asr.runtime()
        except Exception:
            raise SystemExit(1)
        if sys.argv[3] == "0":
            window.withdraw()
            window.update_idletasks()
            Path(sys.argv[2]).touch()
            window.destroy()
            raise SystemExit(0)
    try:
        application = Releve(window)
        if health:
            window.update_idletasks()
            Path(sys.argv[2]).touch()
    except Exception as exc:  # pythonw has no console to show a startup failure.
        if not health:
            messagebox.showerror("Relevé", f"Relevé n’a pas pu démarrer.\n\n{exc}", parent=window)
        sys.exit(1)
    window.mainloop()
