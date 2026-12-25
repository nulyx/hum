<div align="center">

<img src="docs/banner.svg" alt="hum" width="100%">

**A music player for the Linux terminal.**<br>
Searches and downloads from YouTube, plays the files on your computer and keeps playlists.

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-e8b26a?style=flat-square&labelColor=1e1e24&logo=python&logoColor=e8b26a)
![Linux](https://img.shields.io/badge/Linux-only-8fb573?style=flat-square&labelColor=1e1e24&logo=linux&logoColor=8fb573)
![Interface: Textual](https://img.shields.io/badge/interface-Textual-89b4fa?style=flat-square&labelColor=1e1e24)
![Playback: mpv](https://img.shields.io/badge/playback-mpv-cba6f7?style=flat-square&labelColor=1e1e24&logo=mpv&logoColor=cba6f7)
![Downloads: yt-dlp](https://img.shields.io/badge/downloads-yt--dlp-e06c75?style=flat-square&labelColor=1e1e24&logo=youtube&logoColor=e06c75)

[Installation](#installation) · [Adding songs](#adding-songs) · [Shortcuts](#shortcuts) · [Good to know](#good-to-know) · [Troubleshooting](#troubleshooting)

<img src="docs/preview.png" alt="hum playing a song: playlists on the left, songs on the right, the visualizer and the progress bar below" width="100%">

</div>

To use it, just type `hum`. Searching, downloading, playlists and settings all happen inside the app.

## Features

| Feature | What it does |
| --- | --- |
| 🔎 **One box for everything** | Search YouTube, or paste a link, a file, a folder or an m3u file |
| 🎧 **Listen first** | Play a search result before you download it |
| 🔁 **Follow playlists** | Get the new songs of a YouTube playlist with one key |
| 🟢 **Spotify import** | Bring over public playlists and albums, without an account |
| 🌊 **Gapless and crossfade** | Songs follow each other without a gap, or overlap if you like |
| 🔊 **Equal loudness** | Every song plays at a similar level, the files stay as they are |
| 📊 **Visualizer** | Bars that move with the music |
| ⌨️ **Your keys** | Media keys work in the background, and every shortcut can be changed |
| 🎨 **Themes** | hum's own, Catppuccin, Gruvbox, Nord and more |

<table>
  <tr>
    <td width="50%"><img src="docs/search.png" alt="Search results from YouTube, two of them selected"></td>
    <td width="50%"><img src="docs/queue.png" alt="The queue: what plays next"></td>
  </tr>
  <tr>
    <td align="center"><kbd>/</kbd> search, listen, select, download</td>
    <td align="center"><kbd>w</kbd> see and change what plays next</td>
  </tr>
</table>

<div align="center">

<img src="docs/themes.png" alt="The same screen in six themes" width="100%">

<kbd>,</kbd> choose a theme in the settings, with a live preview

</div>

## Installation

You need Python 3.11 or newer, mpv and ffmpeg.

**1. Install mpv, ffmpeg and pipx**

| Distribution | Command |
| --- | --- |
| Arch | `sudo pacman -S mpv ffmpeg python-pipx` |
| Debian, Ubuntu | `sudo apt install libmpv2 ffmpeg pipx` |
| Fedora | `sudo dnf install mpv-libs ffmpeg-free pipx` |

pipx installs hum in its own environment and makes the `hum` command available everywhere.

**2. Install hum**

```sh
pipx install git+https://github.com/nulyx/hum.git
pipx ensurepath
```

If you have cloned the repository, `pipx install .` inside the folder works too.

**3. Open a new terminal and start it**

```sh
hum
```

> [!TIP]
> If mpv or ffmpeg is missing, `hum` tells you what to install when it starts.

<details>
<summary><b>The terminal cannot find <code>hum</code></b></summary>

<br>

pipx puts the command into `~/.local/bin`, and the terminal only finds it if that folder is on your `PATH`. `pipx ensurepath` takes care of this, but only terminals opened afterwards notice the change. If it still does not work, add the folder yourself:

| Shell | What to do |
| --- | --- |
| bash | add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` |
| zsh | add `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc` |
| fish | run `fish_add_path ~/.local/bin` once |

`pipx list` shows whether hum is installed and where its command is.

</details>

## Adding songs

The <kbd>/</kbd> key opens a single box. What happens depends on what you type:

| You enter | Result |
| --- | --- |
| 🔎 Plain text | Searches YouTube. More results load as you scroll down. Listen with <kbd>p</kbd>, select with <kbd>Space</kbd>, download with <kbd>Enter</kbd>. <kbd>Ctrl</kbd>+<kbd>L</kbd> searches for playlists instead of songs |
| 🎵 Link to a YouTube video | The download starts right away |
| 📃 Link to a YouTube playlist | Shows how many songs will be downloaded and asks first. Can also [follow the playlist](#following-a-youtube-playlist) |
| 🟢 Link to a Spotify playlist or album | Looks for its songs [on YouTube](#from-spotify) |
| 📁 Path of a file or folder | Adds the audio files on your computer. You can drag a file onto the terminal |
| 📄 Path of an m3u file | Adds the [songs listed in it](#m3u-files) |

Songs are added to the open playlist. To choose another playlist or folder, press <kbd>Ctrl</kbd>+<kbd>T</kbd> while the dialog is open.

> [!NOTE]
> A video link copied from within a playlist (`watch?v=…&list=…`) counts as a single song. For the whole playlist, use the `playlist?list=…` link.

### Following a YouTube playlist

A playlist in hum can follow one on YouTube. Press <kbd>u</kbd> to download the songs that were added there since the last time; under "All songs", <kbd>u</kbd> checks every followed playlist. They are marked with ↻.

- **New playlist:** paste the playlist link into the <kbd>/</kbd> dialog and choose "Download into a new playlist that follows this one".
- **Existing playlist:** press <kbd>Tab</kbd>, then <kbd>e</kbd>, and paste the link.

A song you remove from the playlist does not come back, and nothing is deleted when a song disappears from YouTube. New songs go to the download folder chosen in the settings.

### From Spotify

Paste the link of a public playlist or an album. No account is needed: hum reads the names of the songs from Spotify, looks for each one on YouTube and shows how many it found before anything is downloaded. Songs that only exist as a live version, a cover or with a very different length are left out and listed.

Without an account Spotify only shows the first 100 songs of a playlist.

### m3u files

<kbd>E</kbd> saves the open playlist as an m3u file, which most other players can read. Songs whose file is missing are written as their YouTube link. To import such a file, enter its path in the <kbd>/</kbd> dialog. The songs are added in the same order, and YouTube links in it are downloaded.

## Shortcuts

**Playback**

| Key | Action |
| --- | --- |
| <kbd>Enter</kbd> | play |
| <kbd>Space</kbd> | pause, resume |
| <kbd>n</kbd> <kbd>p</kbd> | next, previous |
| <kbd>←</kbd> <kbd>→</kbd> | seek 5 seconds |
| <kbd>+</kbd> <kbd>-</kbd> | volume |
| <kbd>x</kbd> | play the song next (»), without changing the playlist. Again: take it back |
| <kbd>w</kbd> | queue: see what plays next, play, pick (<kbd>x</kbd>) or move songs there |
| <kbd>s</kbd> | shuffle |
| <kbd>r</kbd> | repeat: off, all, one song |
| <kbd>z</kbd> | sleep timer: pause after a while or after this song |
| <kbd>v</kbd> | visualizer |

**Songs and playlists**

| Key | Action |
| --- | --- |
| <kbd>/</kbd> | add songs |
| <kbd>f</kbd> | find in the open list by title or artist, <kbd>Esc</kbd> shows all songs again |
| <kbd>a</kbd> | add to a playlist |
| <kbd>e</kbd> | edit title and artist |
| <kbd>d</kbd> | remove from the playlist, keeps the file |
| <kbd>D</kbd> | delete from the library or from disk, asks first |
| <kbd>t</kbd> | retry a failed download |
| <kbd>u</kbd> | get the new songs of a followed YouTube playlist |
| <kbd>E</kbd> | save the playlist as an m3u file |
| <kbd>o</kbd> | sort |
| <kbd>Shift</kbd>+<kbd>↑</kbd> <kbd>Shift</kbd>+<kbd>↓</kbd> | move within the playlist |

**General**

| Key | Action |
| --- | --- |
| <kbd>Tab</kbd> | switch between playlists and songs |
| <kbd>,</kbd> | settings: download format (original or MP3) and folder, equal loudness, crossfade, thumbnail, keyboard shortcuts, theme |
| <kbd>?</kbd> | help |
| <kbd>q</kbd> | quit |

While the playlists on the left are focused, <kbd>e</kbd> renames the playlist or links it to YouTube, <kbd>d</kbd> deletes it (the songs stay) and <kbd>Shift</kbd>+<kbd>↑</kbd> <kbd>Shift</kbd>+<kbd>↓</kbd> move it.

> [!TIP]
> These are the defaults. To change one, open the settings (<kbd>,</kbd>), choose "Keyboard shortcuts…", press <kbd>Enter</kbd> on an action and then the new key. If another action has that key, the two are swapped.

### Media keys

The play, pause, next and previous keys of the keyboard work while hum is in the background, and the current song appears with its thumbnail or cover in the media controls of desktops such as KDE and GNOME. This uses MPRIS, so tools like `playerctl` work too.

## Good to know

- hum opens with the last song, paused where you left off. Press <kbd>Space</kbd> to go on.
- Songs are played at a similar loudness. Each file is measured once in the background and is not modified. This can be turned off in the settings.
- Songs follow each other without a gap, as on live albums. If you prefer them to overlap, turn on the crossfade in the settings.
- The thumbnail of the current song's video is shown below the playlists if the terminal can show images (for example kitty, Ghostty, WezTerm, Konsole or foot) and has at least 26 lines. Songs that are not from YouTube show the cover in the file or a picture such as `cover.jpg` next to it. Other terminals, and kitty inside tmux, show "Thumbnail: unsupported" there; turn the thumbnail off in the settings to hide it.
- Listening to a search result with <kbd>p</kbd> pauses your music and lets it go on afterwards. Nothing is saved.
- A song can be in several playlists, but there is only one copy on disk.
- Downloads go to the `hum` folder inside your music folder. Files you add from your computer are not copied, they are played from where they are.
- Edits made with <kbd>e</kbd> are also written to the file's tags.
- If you quit during a download, it continues where it left off on the next start.

## Troubleshooting

> [!IMPORTANT]
> **Downloads suddenly started to fail?** YouTube changes often, and updating yt-dlp is usually enough:
>
> ```sh
> pipx runpip hum install -U "yt-dlp[default,deno]"
> ```

**Updating hum:** `pipx upgrade hum`

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e . --group dev
.venv/bin/pytest
```

<details>
<summary><b>What is where</b></summary>

<br>

| Module | Purpose |
| --- | --- |
| `db.py` | SQLite: tracks, playlists, settings |
| `player.py`, `playqueue.py` | playback with mpv, play queue |
| `downloader.py`, `youtube.py` | download queue, yt-dlp |
| `links.py`, `titles.py` | recognizing the input, cleaning titles |
| `library.py`, `m3u.py` | local files and tags, m3u files |
| `spotify.py` | reading Spotify playlists, finding the songs on YouTube |
| `covers.py` | thumbnails and covers |
| `spectrum.py` | the numbers behind the visualizer |
| `loudness.py` | measuring loudness with ffmpeg |
| `mpris.py` | media keys and desktop controls |
| `ui/` | Textual interface |

</details>

The tests run for every pull request and every push to `main` with GitHub Actions (`.github/workflows/tests.yml`), on Ubuntu with the real mpv library but without a sound card.

## License

hum is free software under the [GNU General Public License](LICENSE), version 3 or later.
