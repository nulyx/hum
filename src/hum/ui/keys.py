"""The keyboard shortcuts of the main screen, which the user can change."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from textual.binding import Binding
from textual.keys import format_key


@dataclass(frozen=True)
class Action:
    id: str
    key: str  # the default; more than one separated by commas
    action: str  # what Textual calls on the main screen
    label: str
    priority: bool = False  # the table and the lists must not take this key


ACTIONS = [
    Action("add", "slash", "add", "add songs"),
    Action("find", "f", "find", "find in the list"),
    Action("play_next", "x", "play_next", "play the song next"),
    Action("queue", "w", "queue", "show what plays next"),
    Action("add_to_playlist", "a", "add_to_playlist", "add to a playlist"),
    Action("edit", "e", "edit", "edit"),
    Action("remove", "d", "remove", "remove from the playlist"),
    Action("delete", "D", "delete", "delete"),
    Action("retry", "t", "retry", "retry a failed download"),
    Action("sort", "o", "sort", "sort"),
    Action("move_up", "shift+up", "move(-1)", "move up", True),
    Action("move_down", "shift+down", "move(1)", "move down", True),
    Action("update", "u", "update_followed", "get new songs from YouTube"),
    Action("export", "E", "export", "save the playlist as an m3u file"),
    Action("pause", "space", "toggle_pause", "pause / resume"),
    Action("next", "n", "next", "next song"),
    Action("previous", "p", "previous", "previous song"),
    Action("seek_back", "left", "seek(-5)", "back 5 seconds", True),
    Action("seek_forward", "right", "seek(5)", "forward 5 seconds", True),
    Action("louder", "plus,equals_sign", "volume(5)", "louder"),
    Action("quieter", "minus", "volume(-5)", "quieter"),
    Action("shuffle", "s", "shuffle", "shuffle"),
    Action("repeat", "r", "repeat", "repeat"),
    Action("sleep", "z", "sleep", "sleep timer"),
    Action("visualizer", "v", "visualizer", "visualizer"),
    Action("settings", "comma", "settings", "settings"),
    Action("help", "question_mark", "help", "help"),
    Action("quit", "q", "app.quit", "quit"),
]
_BY_ID = {action.id: action for action in ACTIONS}

# needed for moving around, or taken by Textual or the terminal
RESERVED = set(
    "escape enter tab shift+tab up down home end pageup pagedown ctrl+c ctrl+q ctrl+z ctrl+@ ctrl+m ctrl+i".split()
)

_NAMES = {
    "left": "←",
    "right": "→",
    "up": "↑",
    "down": "↓",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Del",
    "insert": "Ins",
}


def key_label(key: str) -> str:
    """How a key is shown: "shift+up" -> "Shift+↑", "question_mark" -> "?"."""
    *modifiers, name = key.split("+")
    character = _NAMES.get(name) or format_key(name)
    if len(character) > 1:
        character = character.capitalize()
    if modifiers and len(character) == 1:
        character = character.upper()
    return "+".join([*(modifier.capitalize() for modifier in modifiers), character])


class Keys:
    """custom maps ids of actions to the keys chosen by the user."""

    def __init__(self, custom: dict[str, str] | None = None) -> None:
        self.custom: dict[str, str] = {}
        for action_id, key in (custom or {}).items():
            # skip what another version of hum has stored, if it does not fit any more
            if action_id in _BY_ID and key not in RESERVED:
                self.custom[action_id] = key
        taken: set[str] = set()
        if any(key in taken or taken.add(key) for action in ACTIONS for key in self[action.id].split(",")):
            self.custom = {}

    def __getitem__(self, action_id: str) -> str:
        return self.custom.get(action_id) or _BY_ID[action_id].key

    def label(self, *action_ids: str) -> str:
        """The keys of one or more actions, for example "n p"."""
        labels = [key_label(self[action_id].split(",")[0]) for action_id in action_ids]
        return " ".join(labels)

    def user_of(self, key: str) -> Action | None:
        """The action that has this key."""
        return next((action for action in ACTIONS if key in self[action.id].split(",")), None)

    def change(self, action_id: str, key: str) -> None:
        """Give the key to the action. An action that had it gets the old key in exchange."""
        old = self[action_id].split(",")
        other = self.user_of(key)
        if key in old:
            return
        self._set(action_id, key)
        if other:
            self._set(other.id, ",".join(old))

    def reset(self) -> None:
        self.custom = {}

    def _set(self, action_id: str, key: str) -> None:
        if key == _BY_ID[action_id].key:
            self.custom.pop(action_id, None)
        else:
            self.custom[action_id] = key

    def bindings(self) -> Iterable[Binding]:
        return [Binding(self[a.id], a.action, priority=a.priority) for a in ACTIONS]
