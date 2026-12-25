"""Pictures in the terminal, where it can show them."""

from __future__ import annotations

import fcntl
import os
import struct
import sys
import termios
from base64 import b64encode
from io import BytesIO
from random import randrange
from typing import TYPE_CHECKING, Any

from textual.geometry import Region, Size
from textual.widget import Widget

if TYPE_CHECKING:
    from PIL.Image import Image


def image_widget() -> Any | None:
    """The widget class for pictures, or None if the terminal cannot show them.

    Asks the terminal, so it has to be called before the app starts.
    """
    if not (sys.__stdout__ and sys.__stdout__.isatty() and sys.__stdin__ and sys.__stdin__.isatty()):
        return None
    try:
        from textual_image.renderable import Image, SixelImage, TGPImage

        if Image is TGPImage:
            # tmux does not know where the picture is, so it would stay there when the window changes
            return None if "TMUX" in os.environ else KittyImage
        if Image is not SixelImage:
            return None  # only colored blocks, too coarse
        from textual_image.widget import Image as SixelWidget
    except Exception:  # a picture is not worth failing to start for
        return None
    return SixelWidget


def cell_size() -> tuple[int, int]:
    """Width and height of a character in pixels."""
    try:
        rows, columns, width, height = struct.unpack("4H", fcntl.ioctl(1, termios.TIOCGWINSZ, bytes(8)))
        return width // columns or 10, height // rows or 20
    except (OSError, ZeroDivisionError):
        return 10, 20


def command(data: str = "", **keys: object) -> str:
    """A command of the kitty graphics protocol. q=2: the terminal must not answer."""
    return f"\x1b_G{','.join(f'{key}={value}' for key, value in keys.items())},q=2;{data}\x1b\\"


class KittyImage(Widget):
    """A picture drawn with the kitty graphics protocol.

    It lies on top of the text at a place on the screen. The protocol can also tie a picture to
    characters (textual-image does this), but older versions of kitty and terminals such as Warp do
    not know that and show a box for each character.
    """

    def __init__(self) -> None:
        super().__init__()
        self._image: Image | None = None
        self._id = 0  # of the picture in the terminal; 0: none
        self._place: tuple[Region, Size] | None = None  # where it is shown

    @property
    def image(self) -> Image | None:
        return self._image

    @image.setter
    def image(self, image: Image | None) -> None:
        self._remove()
        self._image = image
        self.refresh(layout=True)

    def on_mount(self) -> None:
        # nothing tells a widget that it has moved or that a dialog covers it
        self.set_interval(0.1, self.update_place)
        self.app.app_resume_signal.subscribe(self, lambda _app: self._remove())

    def on_unmount(self) -> None:
        self._remove()

    def render(self) -> str:
        return ""

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        if self._image is None:
            return 0
        cell_width, cell_height = cell_size()
        return max(1, round(width * cell_width * self._image.height / self._image.width / cell_height))

    def update_place(self) -> None:
        """Show, move or hide the picture, if that is needed."""
        region = self.region
        if self._image is None or not region or not self.screen.is_active:  # a dialog is open
            if self._place:
                self._write(command(a="d", d="i", i=self._id))
                self._place = None
            return
        place = region, self.app.size
        if place == self._place:
            return
        if not self._id:
            self._send(region.size)
        put = command(a="p", i=self._id, p=1, c=region.width, r=region.height, C=1)
        # save the cursor, go to the corner, draw, restore the cursor
        self._write(f"\x1b7\x1b[{region.y + 1};{region.x + 1}H{put}\x1b8")
        self._place = place

    def _send(self, size: Size) -> None:
        cell_width, cell_height = cell_size()
        data = BytesIO()
        self._image.resize((size.width * cell_width, size.height * cell_height)).save(data, "PNG")
        text = b64encode(data.getvalue()).decode()
        self._id = randrange(1, 2**31)
        for start in range(0, len(text), 4096):
            keys = {"a": "t", "f": 100, "i": self._id} if start == 0 else {}
            self._write(command(text[start : start + 4096], **keys, m=int(start + 4096 < len(text))))

    def _remove(self) -> None:
        if self._id:
            self._write(command(a="d", d="I", i=self._id))
        self._id, self._place = 0, None

    def _write(self, text: str) -> None:
        # through the driver, so that it does not end up in the middle of what Textual writes
        driver = self.app._driver
        if driver is not None:
            driver.write(text)
