"""Color themes: hum's own, Catppuccin with the mauve accent, and those that ship with Textual."""

from __future__ import annotations

from textual.theme import BUILTIN_THEMES, Theme

DEFAULT = "hum"

OWN = [
    Theme(
        name="hum",
        primary="#e8b26a",
        secondary="#8fb573",
        warning="#e5c07b",
        error="#e06c75",
        success="#8fb573",
        accent="#e8b26a",
        foreground="#d8d4cc",
        background="#16161a",
        surface="#1e1e24",
        panel="#34343d",
        dark=True,
    ),
    Theme(
        name="catppuccin-mocha-mauve",
        primary="#cba6f7",
        secondary="#89b4fa",
        warning="#f9e2af",
        error="#f38ba8",
        success="#a6e3a1",
        accent="#cba6f7",
        foreground="#cdd6f4",
        background="#1e1e2e",
        surface="#181825",
        panel="#45475a",
        dark=True,
    ),
]

# the ansi themes have no real colors to draw with, and the textual ones are plain defaults
NAMES = [theme.name for theme in OWN] + sorted(
    name for name in BUILTIN_THEMES if not name.startswith(("ansi", "textual"))
)


def label(name: str) -> str:
    return "hum" if name == "hum" else name.replace("-", " ").title()
