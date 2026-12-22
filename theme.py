"""Identité visuelle de Relevé : couleurs, typographies, icônes au trait et fenêtre Windows.

Le nom guide tout : un relevé topographique. Bleu de Prusse des plans, jaune des
géomètres, lettres DIN des instruments, serif de lecture pour les paroles.
"""
from __future__ import annotations

import ctypes
import math
import struct
import sys
import tkinter as tk
import zlib

PRUSSIAN = "#14313B"
PRUSSIAN_SOFT = "#24505E"
YELLOW = "#F6C51B"
YELLOW_DEEP = "#E3AF00"
ICE = "#A9CDD6"
PAGE = "#FFFFFF"
SIDE = "#E9EEEE"
LINE = "#CBD5D6"
INK = "#152227"
MUTED = "#53666C"
RED = "#BE3420"
RED_DEEP = "#9B2716"
RED_TINT = "#FAE9E4"

UI = "Bahnschrift"
UI_STRONG = "Bahnschrift SemiBold"
UI_LIGHT = "Bahnschrift Light"
READING = "Sitka Text"

# Strokes on a 16-unit grid: x1, y1, x2, y2[, thickness].
ICONS = {
    "record": [(8, 8, 8, 8, 9)],
    "stop": [(4.5, y, 11.5, y, 2) for y in (4.5, 6, 7.5, 9, 10.5, 11.5)],
    "save": [(8, 2, 8, 10), (4.5, 6.5, 8, 10), (11.5, 6.5, 8, 10), (3, 13.5, 13, 13.5)],
    "down": [(8, 2.5, 8, 13), (4, 9, 8, 13), (12, 9, 8, 13)],
    "copy": [(6, 6, 13.5, 6), (13.5, 6, 13.5, 13.5), (13.5, 13.5, 6, 13.5), (6, 13.5, 6, 6),
             (2.5, 10, 2.5, 2.5), (2.5, 2.5, 10, 2.5)],
    "refresh": [(8 + 5.5 * math.cos(a / 10), 8 + 5.5 * math.sin(a / 10),
                 8 + 5.5 * math.cos((a + 5) / 10), 8 + 5.5 * math.sin((a + 5) / 10))
                for a in range(2, 52, 5)] + [(11, 3.2, 11, .2), (11, 3.2, 7.8, 3.2)],
    "folder": [(2, 3.5, 6, 3.5), (6, 3.5, 7.5, 5.5), (7.5, 5.5, 14, 5.5), (14, 5.5, 14, 13),
               (14, 13, 2, 13), (2, 13, 2, 3.5)],
    "talk": [(2, 3, 14, 3), (14, 3, 14, 11), (14, 11, 7.5, 11), (7.5, 11, 4.5, 14),
             (4.5, 14, 4.5, 11), (4.5, 11, 2, 11), (2, 11, 2, 3)],
    "search": [(6.8 + 4.3 * math.cos(a * .5236), 6.8 + 4.3 * math.sin(a * .5236),
                6.8 + 4.3 * math.cos((a + 1) * .5236), 6.8 + 4.3 * math.sin((a + 1) * .5236))
               for a in range(12)] + [(10, 10, 14, 14)],
    "clock": [(8 + 5.8 * math.cos(a * .5236), 8 + 5.8 * math.sin(a * .5236),
               8 + 5.8 * math.cos((a + 1) * .5236), 8 + 5.8 * math.sin((a + 1) * .5236))
              for a in range(12)] + [(8, 4.5, 8, 8.2), (8, 8.2, 10.6, 9.8)],
    "window": [(2, 3, 14, 3), (14, 3, 14, 13), (14, 13, 2, 13), (2, 13, 2, 3), (8, 8.5, 12, 8.5, 3)],
    "box": [(2.5, 2.5, 13.5, 2.5), (13.5, 2.5, 13.5, 13.5), (13.5, 13.5, 2.5, 13.5), (2.5, 13.5, 2.5, 2.5)],
    "logo": [(3, 5, 3, 8, 1.6), (6.3, 2.5, 6.3, 8, 1.6), (9.6, 6, 9.6, 12.5, 1.6), (13, 7, 13, 10, 1.6)],
}
ICONS["checked"] = ICONS["box"] + [(5, 8.2, 7.2, 10.4, 2), (7.2, 10.4, 11.2, 5.6, 2)]

scale = 1.0
motion = True


def px(value: float) -> int:
    return round(value * scale)


def mix(start: str, end: str, amount: float) -> str:
    return "#" + "".join(
        f"{round(int(start[i:i + 2], 16) * (1 - amount) + int(end[i:i + 2], 16) * amount):02X}"
        for i in (1, 3, 5))


def png(name: str, color: str, *, size=16, ground="") -> bytes:
    """Draw an antialiased stroke icon at the exact screen density."""
    unit = px(size) / 16
    rows = []
    for row in range(px(size)):
        rows.append(b"\0")
        for column in range(px(size)):
            x, y = (column + .5) / unit, (row + .5) / unit
            cover = 0
            for x1, y1, x2, y2, *thickness in ICONS[name]:
                dx, dy = x2 - x1, y2 - y1
                along = min(1, max(0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy or 1)))
                distance = math.hypot(x - x1 - along * dx, y - y1 - along * dy)
                cover = max(cover, min(1, ((thickness[0] if thickness else 1.4) / 2 - distance) * unit + .5))
            pixel = mix(ground, color, cover) if ground else color
            rows.append(bytes.fromhex(pixel[1:]) + bytes([255 if ground else round(cover * 255)]))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", px(size), px(size), 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


def icon(name: str, color: str, *, size=16, ground="") -> tk.PhotoImage:
    return tk.PhotoImage(data=png(name, color, size=size, ground=ground))


def before_window():
    """Sharp text on scaled screens, and our own taskbar icon instead of Python's."""
    if sys.platform == "win32":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Releve")


def dress_window(root: tk.Tk):
    global scale, motion
    scale = root.winfo_fpixels("1i") / 96
    root.iconphoto(True, *(icon("logo", YELLOW, size=size, ground=PRUSSIAN) for size in (32, 16)))
    if sys.platform != "win32":
        return
    enabled = ctypes.c_int(1)
    # SPI_GETCLIENTAREAANIMATION: the "animation effects" accessibility setting.
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    motion = bool(enabled.value)
    root.update_idletasks()
    window = ctypes.c_void_p(ctypes.windll.user32.GetParent(root.winfo_id()))
    for attribute, color in ((35, PRUSSIAN), (36, "#FFFFFF")):  # Title bar, title. Ignored before Windows 11.
        value = ctypes.c_int(int.from_bytes(bytes.fromhex(color[1:]), "little"))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(window, attribute, ctypes.byref(value), 4)
