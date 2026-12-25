"""Pictures in the terminal, where it can show them."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from typing import Any


def shows_placeholders(env: Mapping[str, str]) -> bool:
    """Whether the terminal knows the part of the kitty protocol that puts a picture between text.

    Others, such as Warp, say yes to the protocol but draw a colored box for every cell of the
    picture. There is no way to ask, so only the terminals known to work count.
    """
    return (
        env.get("TERM") in ("xterm-kitty", "xterm-ghostty")
        or env.get("TERM_PROGRAM", "").lower() in ("kitty", "ghostty")
        # these are still there inside tmux
        or "KITTY_WINDOW_ID" in env
        or "GHOSTTY_RESOURCES_DIR" in env
    )


def image_widget() -> Any | None:
    """The widget class for pictures, or None if the terminal cannot show them.

    Asks the terminal, so it has to be called before the app starts.
    """
    if not (sys.__stdout__ and sys.__stdout__.isatty() and sys.__stdin__ and sys.__stdin__.isatty()):
        return None
    try:
        from textual_image.renderable import Image, SixelImage, TGPImage

        if Image not in (SixelImage, TGPImage):
            return None  # only colored blocks, too coarse for a cover
        if Image is TGPImage and not shows_placeholders(os.environ):
            return None
        from textual_image.widget import Image as Widget
    except Exception:  # a cover is not worth failing to start for
        return None
    return Widget
