"""Slow work (network, disk) outside the UI thread."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from textual.message import Message

if TYPE_CHECKING:
    from .app import HumApp


class JobDone(Message):
    """Handled by the app, which calls then(result, error) on the UI thread."""

    def __init__(self, then: Callable[[Any, Exception | None], None], result: Any, error: Exception | None) -> None:
        super().__init__()
        self.then, self.result, self.error = then, result, error


def run_in_background(
    app: HumApp, work: Callable[[], Any], then: Callable[[Any, Exception | None], None]
) -> threading.Thread:
    """The thread is a daemon, so quitting does not wait for it; see HumApp.change_files for work that must finish."""

    def run() -> None:
        result, error = None, None
        try:
            result = work()
        except Exception as caught:
            error = caught
        with contextlib.suppress(RuntimeError):  # the app has closed in the meantime
            app.post_message(JobDone(then, result, error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread
