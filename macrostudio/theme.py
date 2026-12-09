"""Dark ttk theme."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

BG = "#17181f"
PANEL = "#1f2029"
CARD = "#262734"
FIELD = "#2e3040"
BORDER = "#3a3c50"
FG = "#e8e8f0"
MUTED = "#9496ab"
ACCENT = "#7c5cff"
ACCENT_HI = "#9479ff"
ACCENT_LO = "#5d3fe6"
GOOD = "#3ecf8e"
WARN = "#ffb84d"
BAD = "#ff5c7a"
LOOP = "#59b7ff"

if sys.platform == "darwin":  # macOS points are smaller, so sizes go up a bit
    _SANS, _BOLD, _MONO, _SZ = "Helvetica Neue", "Helvetica Neue Medium", "Menlo", 13
elif sys.platform == "win32":
    _SANS, _BOLD, _MONO, _SZ = "Segoe UI", "Segoe UI Semibold", "Consolas", 10
else:
    _SANS, _BOLD, _MONO, _SZ = "DejaVu Sans", "DejaVu Sans", "DejaVu Sans Mono", 10

FONT = (_SANS, _SZ)
FONT_BOLD = (_BOLD, _SZ, "bold") if _BOLD == _SANS else (_BOLD, _SZ)
FONT_SMALL = (_SANS, _SZ - 1)
FONT_TITLE = (_BOLD, _SZ + 5)
FONT_H2 = (_BOLD, _SZ + 1)
FONT_BIG = (_BOLD, _SZ + 8)
FONT_MONO = (_MONO, _SZ - 1)


def apply_theme(root: tk.Tk) -> None:
    root.configure(bg=BG)
    root.option_add("*Font", FONT)
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", FONT)
    root.option_add("*Menu.background", CARD)
    root.option_add("*Menu.foreground", FG)
    root.option_add("*Menu.activeBackground", ACCENT)
    root.option_add("*Menu.activeForeground", "#ffffff")
    root.option_add("*Menu.relief", "flat")
    root.option_add("*Menu.borderWidth", 0)

    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=FG, fieldbackground=FIELD, bordercolor=BORDER,
                lightcolor=BORDER, darkcolor=BORDER, troughcolor=PANEL, focuscolor=ACCENT,
                selectbackground=ACCENT, selectforeground="#ffffff", insertcolor=FG, font=FONT)

    s.configure("TFrame", background=BG)
    s.configure("Panel.TFrame", background=PANEL)
    s.configure("Card.TFrame", background=CARD)
    s.configure("TLabel", background=BG, foreground=FG)
    s.configure("Panel.TLabel", background=PANEL)
    s.configure("Card.TLabel", background=CARD)
    s.configure("Muted.TLabel", foreground=MUTED)
    s.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED, font=FONT_SMALL)
    s.configure("CardMuted.TLabel", background=CARD, foreground=MUTED, font=FONT_SMALL)
    s.configure("Title.TLabel", font=FONT_TITLE, background=PANEL)
    s.configure("H2.TLabel", font=FONT_H2, background=CARD)
    s.configure("H2Panel.TLabel", font=FONT_H2, background=PANEL)
    s.configure("Big.TLabel", font=FONT_BIG, background=BG, foreground=ACCENT_HI)
    s.configure("Status.TLabel", background=PANEL, foreground=MUTED, font=FONT_SMALL)
    for name, color in (("Good", GOOD), ("Warn", WARN), ("Bad", BAD)):
        s.configure(f"{name}.TLabel", background=PANEL, foreground=color, font=FONT_BOLD)

    # Buttons
    s.configure("TButton", background=FIELD, foreground=FG, borderwidth=0, padding=(12, 6), width=-6,
                focusthickness=0, relief="flat")
    s.map("TButton", background=[("disabled", PANEL), ("pressed", BORDER), ("active", "#383a4e")],
          foreground=[("disabled", "#5c5e70")])
    s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", font=FONT_BOLD)
    s.map("Accent.TButton", background=[("disabled", PANEL), ("pressed", ACCENT_LO), ("active", ACCENT_HI)])
    s.configure("Danger.TButton", background="#4a2230", foreground="#ffd0da", font=FONT_BOLD)
    s.map("Danger.TButton", background=[("pressed", "#6b2a3c"), ("active", "#5e2738")])
    s.configure("Good.TButton", background="#1f4a3a", foreground="#c9ffe6", font=FONT_BOLD)
    s.map("Good.TButton", background=[("disabled", PANEL), ("pressed", "#23604a"), ("active", "#245a46")])
    s.configure("Small.TButton", padding=(8, 3), font=FONT_SMALL, width=0)
    s.configure("Tool.TButton", padding=(10, 4), background=CARD, width=0)
    s.map("Tool.TButton", background=[("disabled", CARD), ("pressed", BORDER), ("active", FIELD)],
          foreground=[("disabled", "#5c5e70")])
    s.configure("TMenubutton", background=FIELD, foreground=FG, borderwidth=0, padding=(10, 5), width=0,
                arrowcolor=FG)
    s.map("TMenubutton", background=[("active", "#383a4e")])
    s.configure("Accent.TMenubutton", background=ACCENT, foreground="#ffffff", arrowcolor="#ffffff",
                font=FONT_BOLD, padding=(10, 4))
    s.map("Accent.TMenubutton", background=[("active", ACCENT_HI)])

    # Inputs
    for w in ("TEntry", "TSpinbox", "TCombobox"):
        s.configure(w, fieldbackground=FIELD, foreground=FG, background=FIELD, bordercolor=BORDER,
                    lightcolor=FIELD, darkcolor=FIELD, arrowcolor=FG, padding=4, insertcolor=FG)
        s.map(w, bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)],
              fieldbackground=[("readonly", FIELD), ("disabled", PANEL)],
              foreground=[("disabled", "#5c5e70")])
    s.map("TCombobox", selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)])
    for w, bg in (("TCheckbutton", BG), ("Card.TCheckbutton", CARD), ("Panel.TCheckbutton", PANEL)):
        s.configure(w, background=bg, foreground=FG, indicatorbackground=FIELD,
                    indicatorforeground="#ffffff", indicatormargin=(0, 0, 6, 0))
        s.map(w, background=[("active", bg)],
              indicatorbackground=[("selected", ACCENT), ("pressed", ACCENT_LO)])

    # Notebook
    s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(12, 8, 12, 0))
    s.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(16, 8), borderwidth=0,
                font=FONT_BOLD)
    s.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", FG), ("active", FG)])

    # Treeview
    s.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=FG, rowheight=27,
                borderwidth=0, relief="flat")
    s.map("Treeview", background=[("selected", ACCENT_LO)], foreground=[("selected", "#ffffff")])
    s.configure("Treeview.Heading", background=PANEL, foreground=MUTED, relief="flat", borderwidth=0,
                font=FONT_SMALL, padding=(6, 5))
    s.map("Treeview.Heading", background=[("active", PANEL)])
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    s.configure("Vertical.TScrollbar", background=FIELD, troughcolor=CARD, bordercolor=CARD,
                arrowcolor=MUTED, lightcolor=FIELD, darkcolor=FIELD, gripcount=0)
    s.map("Vertical.TScrollbar", background=[("active", BORDER)])
    s.configure("TSeparator", background=BORDER)
    s.configure("Sash", background=BG, sashthickness=6)
    s.configure("TPanedwindow", background=BG)
    s.configure("TLabelframe", background=CARD, bordercolor=CARD, relief="flat")
    s.configure("TLabelframe.Label", background=CARD, foreground=MUTED, font=FONT_SMALL)
