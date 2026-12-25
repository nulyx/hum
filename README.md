# hum

A music player for the terminal. It searches and downloads from YouTube, plays the files on your computer and keeps playlists.

To use it, just type `hum`. Searching, downloading, playlists and settings all happen inside the app.

## Installation

You need Python 3.11 or newer, mpv and ffmpeg.

**1. mpv and ffmpeg**

| System | Command |
| --- | --- |
| Arch | `sudo pacman -S mpv ffmpeg` |
| Debian, Ubuntu | `sudo apt install libmpv2 ffmpeg` |
| Fedora | `sudo dnf install mpv-libs ffmpeg-free` |
| macOS | `brew install mpv ffmpeg` |
| Windows | `winget install Gyan.FFmpeg`, see below for mpv |

On Windows the mpv library is added by hand: download `mpv-dev-x86_64-….7z` from [mpv-winbuild-cmake](https://github.com/shinchiro/mpv-winbuild-cmake/releases) and put the `libmpv-2.dll` file inside it into the folder `%LOCALAPPDATA%\hum`.

If something is missing, `hum` tells you what to install when it starts.

**2. pipx**

pipx installs hum in its own environment and makes the `hum` command available everywhere.

| System | Command |
| --- | --- |
| Arch | `sudo pacman -S python-pipx` |
| Debian, Ubuntu | `sudo apt install pipx` |
| Fedora | `sudo dnf install pipx` |
| macOS | `brew install pipx` |
| Windows | `py -m pip install --user pipx` |

**3. hum**

```sh
pipx install git+https://github.com/nulyx/hum.git
pipx ensurepath
```

On Windows, write `py -m pipx` instead of `pipx`. If you have cloned the repository, `pipx install .` inside the folder works too.

Now open a new terminal and type:

```sh
hum
```

### If the terminal cannot find `hum`

pipx puts the command into `~/.local/bin` (`%USERPROFILE%\.local\bin` on Windows), and the terminal only finds it if that folder is on your `PATH`. `pipx ensurepath` takes care of this, but only terminals opened afterwards notice the change. If it still does not work, add the folder yourself:

| Shell | What to do |
| --- | --- |
| bash | add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` |
| zsh | add `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc` |
| fish | run `fish_add_path ~/.local/bin` once |

`pipx list` shows whether hum is installed and where its command is.

## Adding songs

The `/` key opens a single box. What happens depends on what you type:

| You enter | Result |
| --- | --- |
| Link to a YouTube video | The download starts right away |
| Link to a YouTube playlist | Shows how many songs will be downloaded and asks first. Can also follow the playlist, see below |
| Plain text | Searches YouTube. More results load as you scroll down. Listen with `p`, select with Space, download with Enter. `Ctrl+L` searches for playlists instead of songs |
| Link to a Spotify playlist or album | Looks for its songs on YouTube, see below |
| Path of a file or folder | Adds the audio files on your computer. You can drag a file onto the terminal |
| Path of an m3u file | Adds the songs listed in it |

Songs are added to the open playlist. To choose another playlist or folder, press `Ctrl+T` while the dialog is open.

A video link copied from within a playlist (`watch?v=…&list=…`) counts as a single song. For the whole playlist, use the `playlist?list=…` link.

### From Spotify

Paste the link of a public playlist or an album. No account is needed: hum reads the names of the songs from Spotify, looks for each one on YouTube and shows how many it found before anything is downloaded. Songs that only exist as a live version, a cover or with a very different length are left out and listed.

Without an account Spotify only shows the first 100 songs of a playlist.

### m3u files

`E` saves the open playlist as an m3u file, which most other players can read. Songs whose file is missing are written as their YouTube link. To import such a file, enter its path in the `/` dialog. The songs are added in the same order, and YouTube links in it are downloaded.

## Following a YouTube playlist

A playlist in hum can follow one on YouTube. Press `u` to download the songs that were added there since the last time; under "All songs", `u` checks every followed playlist. They are marked with ↻.

- **New playlist:** paste the playlist link into the `/` dialog and choose "Download into a new playlist that follows this one".
- **Existing playlist:** press `Tab`, then `e`, and paste the link.

A song you remove from the playlist does not come back, and nothing is deleted when a song disappears from YouTube. New songs go to the download folder chosen in the settings.

## Shortcuts

| Key | Action |
| --- | --- |
| `/` | add songs |
| `f` | find in the open list by title or artist, `Esc` shows all songs again |
| `Enter` | play |
| `x` | play the song next (»), without changing the playlist. Again: take it back |
| `Space` | pause, resume |
| `n` `p` | next, previous |
| `←` `→` | seek 5 seconds |
| `+` `-` | volume |
| `w` | queue: see what plays next, play, pick (`x`) or move songs there |
| `s` | shuffle |
| `r` | repeat: off, all, one song |
| `z` | sleep timer: pause after a while or after this song |
| `v` | visualizer |
| `a` | add to a playlist |
| `e` | edit title and artist |
| `d` | remove from the playlist, keeps the file |
| `D` | delete from the library or from disk, asks first |
| `t` | retry a failed download |
| `u` | get the new songs of a followed YouTube playlist |
| `E` | save the playlist as an m3u file |
| `o` | sort |
| `Shift+↑` `Shift+↓` | move within the playlist |
| `Tab` | switch between playlists and songs |
| `,` | settings: download format (original or MP3) and folder, equal loudness, crossfade, album cover, keyboard shortcuts, theme |
| `?` | help |
| `q` | quit |

While the playlists on the left are focused, `e` renames the playlist or links it to YouTube, `d` deletes it (the songs stay) and `Shift+↑` `Shift+↓` move it.

These are the defaults. To change one, open the settings (`,`), choose "Keyboard shortcuts…", press Enter on an action and then the new key. If another action has that key, the two are swapped.

### Media keys

On Linux the play, pause, next and previous keys of the keyboard work while hum is in the background, and the current song appears in the media controls of desktops such as KDE and GNOME. This uses MPRIS, so tools like `playerctl` work too.

## Good to know

- hum opens with the last song, paused where you left off. Press `Space` to go on.
- Songs are played at a similar loudness. Each file is measured once in the background and is not modified. This can be turned off in the settings.
- Songs follow each other without a gap, as on live albums. If you prefer them to overlap, turn on the crossfade in the settings.
- The album cover of the current song is shown below the playlists if the terminal can show images (for example kitty, Ghostty, WezTerm, Konsole, foot, iTerm2 or Windows Terminal) and has at least 32 lines. It comes from the file, from a picture such as `cover.jpg` next to it or from YouTube. Other terminals show "Album cover: unsupported" there; turn the cover off in the settings to hide it.
- Listening to a search result with `p` pauses your music and lets it go on afterwards. Nothing is saved.
- A song can be in several playlists, but there is only one copy on disk.
- Downloads go to the `hum` folder inside your music folder. Files you add from your computer are not copied, they are played from where they are.
- Edits made with `e` are also written to the file's tags.
- If you quit during a download, it continues where it left off on the next start.

## Troubleshooting

**Downloads suddenly started to fail.** YouTube changes often, and updating yt-dlp is usually enough:

```sh
pipx runpip hum install -U "yt-dlp[default,deno]"
```

**Updating hum:** `pipx upgrade hum`

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e . --group dev
.venv/bin/pytest
```

| Module | Purpose |
| --- | --- |
| `db.py` | SQLite: tracks, playlists, settings |
| `player.py`, `playqueue.py` | playback with mpv, play queue |
| `downloader.py`, `youtube.py` | download queue, yt-dlp |
| `links.py`, `titles.py` | recognizing the input, cleaning titles |
| `library.py`, `m3u.py` | local files and tags, m3u files |
| `spotify.py` | reading Spotify playlists, finding the songs on YouTube |
| `covers.py` | album covers |
| `spectrum.py` | the numbers behind the visualizer |
| `loudness.py` | measuring loudness with ffmpeg |
| `mpris.py` | media keys and desktop controls on Linux |
| `ui/` | Textual interface |

The tests run on Linux, macOS and Windows for every change (`.github/workflows/tests.yml`), with the real mpv library but without a sound card. hum has not been used on a real macOS or Windows computer yet.
