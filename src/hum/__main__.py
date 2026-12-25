"""Entry point: `hum`."""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) > 1:
        print("hum takes no options or subcommands. Just run hum; everything happens inside the app.", file=sys.stderr)
        return 2

    from . import deps

    problem = deps.check()
    if problem:
        print(problem, file=sys.stderr)
        return 1

    from .db import Database
    from .paths import DB_PATH
    from .ui.app import HumApp
    from .ui.images import image_widget

    media_controls = None
    if sys.platform == "linux":
        from .mpris import MediaControls

        media_controls = MediaControls.connect

    app = HumApp(Database(DB_PATH), media_controls=media_controls, image_widget=image_widget())
    try:
        app.run()
    finally:
        app.close()
    return app.return_code or 0


if __name__ == "__main__":
    sys.exit(main())
