"""Pictures in the terminal, where it can show them."""

from __future__ import annotations

import sys
from typing import Any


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
        from textual_image.widget import Image as Widget
    except Exception:  # a cover is not worth failing to start for
        return None
    return Widget
