# Devlog

Added features, newest first.

## 2026-12-25

### 0.8.0

- The media controls of the desktop show the thumbnail or cover of the current song, also if the terminal cannot show images. Turning the thumbnail off in the settings hides it there too.

### 0.7.2

- Fixed: if the music folder was gone, for example on a USB stick, one press of `n` marked every downloaded song as failed. hum now stops after three missing files, and songs whose file is back can be played again without downloading them.
- Fixed: with hum open twice, both downloaded the same songs and showed them as failed.
- Fixed: a song that was deleted during its download and added again at once failed.
- Fixed: four columns at the right edge of the window stayed empty.
- Writing tags, exporting m3u files and deleting files no longer hold up the interface. Quitting waits until they are done.

### 0.7.1

- Fixed: older versions of kitty showed boxes instead of the thumbnail. The thumbnail is now drawn in a way that they know too.

### 0.7.0

- The thumbnail of the video is shown at the bottom left instead of a square album cover, and the whole picture is visible. Songs that are not from YouTube still show their cover. It needs 26 lines instead of 32.

### 0.6.0

- hum is made for Linux only for now. The parts for macOS and Windows are removed; 0.5.2 is the last version that has them.

### 0.5.2

- Fixed: terminals that support only a part of the kitty protocol, such as Warp, showed colored boxes instead of the album cover.
- Terminals that cannot show images now say "Album cover: unsupported" in its place. Turning the cover off in the settings hides this.

### 0.5.1

- Fixed: hum could crash at the moment one song changed to the next, because mpv briefly has no duration then.

### 0.5.0

- Gapless playback: the next song is handed to mpv before the current one ends. Each song keeps its own loudness.
- Crossfade between songs, 2 to 12 seconds, off by default (settings).
- Queue screen (`w`): what plays next, with the songs picked with `x` first. Songs can be played, picked and moved there.
- Listening to search results: the next result is prepared meanwhile, so `p` starts it almost at once.
- Search for YouTube playlists by name: `Ctrl+L` in the add dialog.
- Import of Spotify playlists and albums without an account, by finding the songs on YouTube. Spotify shows at most 100 songs this way.
- m3u files: export with `E`, import with their path in the add dialog.
- Album cover of the current song, in terminals that can show images (sixel or the kitty protocol).
- Visualizer (`v`).
- Fixed: on Windows, files dragged onto the terminal as `file:///C:/…` were not found.
- mpv no longer starts its Lua scripts, which hum does not use and which could crash on Windows.
- Fixed: a download, a cover and a search that started at the same moment could make each other fail.
- The tests run on Linux, macOS and Windows with GitHub Actions.
- Keyboard shortcuts can be changed in the settings. The help and all hints show the chosen keys.

### 0.4.1

- Fixed: listening to a search result (`p`) often failed with "broken or unsupported format". hum now waits until YouTube opens the address, usually less than a second.

### 0.4.0

- A search is no longer limited to 10 results: it starts with 20 and more load while scrolling down.

### 0.3.0

- Find (`f`): narrows the open list by title or artist while typing.
- Media keys and desktop media controls on Linux, through MPRIS.
- Equal loudness: every song is measured once in the background and played at a similar level. Can be turned off in the settings.
- Listening to a search result (`p`) before downloading it.
- Play next (`x`): puts a song next in the queue without changing the playlist.
- Following YouTube playlists: `u` downloads the songs added since the last time.
- hum opens with the last song, paused where it was left.
- Sleep timer (`z`): pauses after 15 to 90 minutes or after the current song.
- Themes: hum's own, Catppuccin and others, previewed while choosing.
- Databases of earlier versions are upgraded when hum starts.

### Earlier

- The dialogs fit a terminal with 24 lines.
- The whole project is in English now: interface, messages, comments and documentation.
- README: installation, adding songs, shortcuts, troubleshooting.
- Settings (`,`): download format (original or MP3) and download folder.
- Adding songs (`/`): one box for a YouTube link, a playlist, a search, or the path of a file or folder. A search shows 10 results and several can be selected. The target playlist and folder can be changed.
- Downloads: at most 3 at a time in the background, with their progress in the table. The same video is never downloaded twice, unfinished downloads continue on the next start, errors are explained and can be retried.
- Interface: playlists on the left, songs on the right, current track and shortcuts at the bottom.
- Playlists: create, rename, delete, sort and reorder by hand. Removing a song from a playlist does not touch the file; deleting is separate and asks first.
- The volume and the last open playlist are remembered.

## 2026-12-24

- Database: tracks, playlists and settings in SQLite. A track can be in several playlists but is stored once.
- Local files: finding audio files, reading and writing tags.
- Player: playback, seeking and volume through mpv; a play queue with shuffle and repeat.
- Title cleaning: strips noise such as "Official Video" or "4K" and splits artist and title.
- Install instructions for the current system if mpv or ffmpeg is missing.
