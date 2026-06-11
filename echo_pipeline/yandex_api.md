# Yandex Music API Project Documentation

## Hardware

| Component | Details |
|-----------|---------|
| Board | Raspberry Pi 4 Model B Rev 1.2 |
| Arch | aarch64 (ARM Cortex-A72) |
| RAM | 3.7 GB (461 MB used) |
| Storage | 29 GB SD card (6.7 GB used, 25%) |
| OS | Debian 13 (trixie), kernel 6.12.75+rpt-rpi-v8 |
| Python | 3.13.5 |
| IP | 192.168.1.128 |
| User/Pass | pi / 1234 |
| SSH | paramiko from WSL (`/mnt/c/` = C:, `/mnt/d/` = D:), not sshpass |
| Audio sink | JBL TUNE125BT (C8:2B:6B:67:0A:E0), Bluetooth 5.82 |
| Audio stack | PipeWire 1.4.2 + WirePlumber 0.5.8 |
| Player | VLC 3.0.23 (cvlc for headless) |

## Dependencies Installed

```
pip install --break-system-packages yandex-music
```

Required by library: `requests`, `typing-extensions`, `PySocks` (for SOCKS proxy support).
Optional: `aiohttp`, `aiofiles` for async client (`pip install "yandex-music[async]"`).

Debian 13 enforces PEP 668 — must use `--break-system-packages` or venv.

## Library: yandex-music v3.0.0

**GitHub**: https://github.com/MarshalX/yandex-music-api
**Docs**: https://ym.marshal.dev
**License**: LGPLv3
**Community**: Telegram `t.me/yandex_music_api`
**Stars**: 1200+

### Key Classes

| Class | Purpose |
|-------|---------|
| `Client` | Sync HTTP client (requests-based) |
| `ClientAsync` | Async HTTP client (aiohttp-based) |
| `Track` | Track metadata + download methods |
| `Album` | Album metadata + track listing |
| `Artist` | Artist info, similar artists, discography |
| `Playlist` | Playlist metadata + tracks |
| `DownloadInfo` | Codec, bitrate, direct MP3 URL |
| `SearchResult` | Search results container |
| `OAuthToken` | Auth tokens (access_token, refresh_token, expires_in) |
| `Account` | User profile (uid, login, display_name, region) |
| `Dashboard` | Rotor/stations dashboard |
| `Feed` | Personalized feed |
| `Landing` | Landing page (new releases, charts) |
| `Queue` | Playback queue items |

### Authentication

#### Method 1: OAuth Device Flow (recommended — no browser on Pi)

```python
from yandex_music import Client

client = Client()
token = client.device_auth(on_code=lambda code: 
    print(f'Open {code.verification_url} and enter: {code.user_code}'))
# Blocks until user confirms on another device
# token.access_token  — str,  use for subsequent logins
# token.refresh_token — str,  not auto-used by library
# token.expires_in    — int,  seconds until expiry
# token.token_type    — str,  "bearer"

client.init()  # Ready to use
```

The `device_auth` call:
1. Prints a URL (e.g. `https://ya.ru/device`) and a short code (e.g. `ABC123`)
2. User opens URL on phone/PC and enters the code
3. User confirms on Yandex page
4. Library returns token immediately after confirmation

#### Method 2: Existing Token

```python
from yandex_music import Client
client = Client(token='your_access_token_here').init()
```

#### Storing Tokens

Library does NOT persist tokens. User code must save/load:

```python
import json, os

TOKEN_FILE = '/home/pi/.ym_token.json'

# Save
token = client.device_auth(on_code=...)
with open(TOKEN_FILE, 'w') as f:
    json.dump({'access_token': token.access_token, 
               'refresh_token': token.refresh_token,
               'expires_in': token.expires_in}, f)

# Load
if os.path.exists(TOKEN_FILE):
    with open(TOKEN_FILE) as f:
        data = json.load(f)
    client = Client(token=data['access_token']).init()
else:
    client = Client()
    token = client.device_auth(on_code=...)
    # save...
    client.init()
```

#### Access Tiers

| Level | Duration | Bitrate | Requires |
|-------|----------|---------|----------|
| No auth | 30 sec preview | 128 kbps | Nothing |
| Free auth | Full track | 192 kbps | Yandex account |
| Plus | Full track | 320 kbps | Yandex Plus subscription |
| Plus lossless | Full track | Lossless | Yandex Plus |

### DownloadInfo Object (populated)

```
Field              Type      Example
───────────────────────────────────────────────────
codec              str       "mp3"
bitrate_in_kbps    int       128, 192, 320
direct             bool      True (direct CDN link) / False (proxied)
direct_link        str       Signed HTTPS URL (expires ~1 hour)
download_info_url  str       API endpoint URL
gain               bool      Gain adjustment flag
preview            bool      True = 30s preview, False = full track
```

**IMPORTANT**: Call `client.tracks_download_info(track_id, get_direct_links=True)` to get populated URLs. Without `get_direct_links=True`, `direct_link` will be None. Direct links expire after ~1 hour.

### Track Object (key fields)

```
Field              Type      Description
───────────────────────────────────────────────────
id                 int       Track ID (e.g. 33311009)
track_id           str       "id:album_id" format
title              str       Track title
artists            list      List of artist dicts (name, id, cover)
artists_name()     method    Returns list of artist name strings
duration_ms        int       Duration in milliseconds
preview_duration_ms int      30,000 (30 sec)
available          bool      Can be played
explicit           bool      Explicit content flag
lyrics_available   bool      Has lyrics
cover_uri          str       Album art URI prefix
og_image           str       Full cover art URL path
album_id           int       Parent album ID (from albums list)
r128               dict      Loudness normalization (i: integrated LUFS, tp: true peak)
fade               dict      Fade in/out points (in_start, in_stop, out_start, out_stop)
file_size          int       Always 0 (set only after download)
```

### Client API

#### Search

```python
# Types: 'track', 'album', 'artist', 'playlist', 'video', 'podcast', 'user', 'all'
result = client.search('query', type_='track')
result.tracks.results    # [Track, ...]
result.albums.results    # [Album, ...]
result.artists.results   # [Artist, ...]
result.playlists.results # [Playlist, ...]

# Search suggestions (autocomplete)
suggestions = client.search_suggest('que')
```

#### Tracks

```python
# Get track(s) by ID
track = client.tracks('33311009')[0]   # single
tracks = client.tracks(['33311009', '47986552'])  # multiple

# Download info (streaming URLs)
infos = client.tracks_download_info(track.id, get_direct_links=True)
url = infos[0].direct_link  # Play this with VLC/mpv

# Similar tracks
similar = client.tracks_similar(track.id)

# Lyrics
lyrics = client.tracks_lyrics(track.id)

# Full info (includes credits, supplemental data)
full = client.tracks_full_info(track.id)

# Credits
credits = client.tracks_credits(track.id)

# Report playback (important for recommendations)
client.play_audio(
    track_id=track.id,
    from_='radio-mobile',       # source identifier
    album_id=track.album_id,
    track_length_seconds=track.duration_ms // 1000,
    total_played_seconds=30,    # how much was actually played
    end_position_seconds=30
)
```

#### Albums

```python
album = client.albums('36761966')[0]
albums_with_tracks = client.albums_with_tracks('36761966')  # includes Track objects
```

#### Artists

```python
artist = client.artists('7658783')[0]
brief = client.artists_brief_info('7658783')
tracks = client.artists_tracks('7658783')
albums = client.artists_direct_albums('7658783')
similar = client.artists_similar('7658783')
```

#### Playlists

```python
# Public playlists
playlist = client.playlists_list('owner_uid', 'playlist_kind')

# User's playlists
my_playlists = client.users_playlists_list()

# Create playlist
new = client.users_playlists_create(title='My Playlist')

# Add track
client.users_playlists_insert_track(kind=new.kind, track_id=track.id, 
                                     album_id=track.album_id)

# Remove track
client.users_playlists_delete_track(kind=new.kind, from_=0, to=1, 
                                     track_id=track.id, album_id=track.album_id)

# Get playlist recommendations
recs = client.users_playlists_recommendations(kind=playlist.kind)
```

#### Likes/Dislikes

```python
# Tracks
client.users_likes_tracks_add(track.id)        # Like
client.users_likes_tracks_remove(track.id)     # Unlike
liked = client.users_likes_tracks()            # List liked tracks (returns track IDs)

# Albums
client.users_likes_albums_add(album.id)
client.users_likes_albums_remove(album.id)

# Artists  
client.users_likes_artists_add(artist.id)
client.users_likes_artists_remove(artist.id)

# Playlists
client.users_likes_playlists_add('owner_uid', playlist.kind)
client.users_likes_playlists_remove('owner_uid', playlist.kind)

# Dislikes (hides from recommendations)
client.users_dislikes_tracks_add(track.id)
client.users_dislikes_tracks_remove(track.id)
```

#### Queue

```python
# Get current queue
queue = client.queue('queue_id')

# Create queue with tracks
new_queue = client.queue_create(queue=json.dumps([
    {'type': 'track', 'id': '33311009', 'album_id': '36761966'}
]))

# Update position
client.queue_update_position(queue_id='...', current_index=3)
```

#### Rotor (Radio / "My Vibe")

```python
# List available stations
stations = client.rotor_stations_list()

# Get dashboard (personalized stations)
dashboard = client.rotor_stations_dashboard()

# Get tracks from station
station_tracks = client.rotor_station_tracks(
    station='user:oneteam',    # or 'genre:rock', 'genre:pop', etc.
    settings2={'language': 'ru', 'diversity': 'default'}
)
# station_tracks.sequence  — list of Track objects

# Feedback (improves recommendations)
client.rotor_station_feedback_track_started(
    station='user:oneteam', track_id=track.id
)
client.rotor_station_feedback_track_finished(
    station='user:oneteam', track_id=track.id,
    total_played_seconds=30
)
client.rotor_station_feedback_skip(
    station='user:oneteam', track_id=track.id
)

# Station info
info = client.rotor_station_info(station='user:oneteam')
```

#### Feed / Landing / Charts

```python
# Personalized feed (Like/Dislike to tune)
feed = client.feed()

# Landing page
landing = client.landing(blocks=['new-releases', 'chart', 'promotions'])

# Chart
chart = client.chart('world')  # or 'russia'
```

#### Account

```python
account = client.account_status()
# account.account.uid, .login, .display_name, .region

settings = client.account_settings()
client.account_settings_set({'theme': 'dark'})
```

### Album Cover URL

```python
# Cover URL pattern
base = 'https://'
cover_uri = track.cover_uri  # e.g. "avatars.yandex.net/get-music-content/..."
size = '400x400'  # or '200x200', '600x600', '1000x1000'
url = f'{base}{cover_uri.replace("%%", size)}'
```

### Error Handling

```python
from yandex_music.exceptions import (
    YandexMusicError,       # Base
    UnauthorizedError,       # 401 — bad/expired token
    NetworkError,            # Connection failed
    BadRequestError,         # 400 — bad parameters
    NotFoundError,           # 404 — resource not found
)

try:
    client.tracks('nonexistent_id')
except UnauthorizedError:
    # Re-authenticate
    pass
except NetworkError:
    # Retry with backoff
    pass
```

## Audio Playback on RPi

### Bluetooth Setup (one-time)

```bash
# Pair JBL (if not already)
bluetoothctl
  scan on
  pair C8:2B:6B:67:0A:E0
  trust C8:2B:6B:67:0A:E0
  connect C8:2B:6B:67:0A:E0
  exit
```

### Verify Audio Routing

```bash
# Check current routing
XDG_RUNTIME_DIR=/run/user/1000 wpctl status

# Set JBL as default
XDG_RUNTIME_DIR=/run/user/1000 wpctl set-default 83
# (83 = sink ID from wpctl status, use the actual JBL sink number)
```

### Playback via VLC

```bash
# Headless playback (no GUI)
XDG_RUNTIME_DIR=/run/user/1000 cvlc --play-and-exit --no-video "<direct_link>" &

# Check what's playing
XDG_RUNTIME_DIR=/run/user/1000 wpctl status | grep -A5 Streams
```

### Volume Control

```bash
# Set volume (0.0 to 1.5, where 1.0 = 100%)
XDG_RUNTIME_DIR=/run/user/1000 wpctl set-volume 83 0.8

# Mute/unmute
XDG_RUNTIME_DIR=/run/user/1000 wpctl set-mute 83 toggle
```

## WSL → Pi SSH Pattern

From WSL, use paramiko (NOT sshpass — broken on WSL):

```python
import paramiko

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect('192.168.1.128', username='pi', password='1234', timeout=8)

# Run command
stdin, stdout, stderr = client.exec_command('command', timeout=30)
output = stdout.read().decode()

# Write file via SFTP
with client.open_sftp() as sftp:
    with sftp.file('/home/pi/script.py', 'w') as f:
        f.write(script_content)

client.close()
```

## Complete Example: Search & Play

```python
import subprocess, json, os
from yandex_music import Client

TOKEN_FILE = '/home/pi/.ym_token.json'

# Auth
client = Client()
if os.path.exists(TOKEN_FILE):
    with open(TOKEN_FILE) as f:
        data = json.load(f)
    client = Client(token=data['access_token'])
else:
    token = client.device_auth(on_code=lambda c:
        print(f'Open {c.verification_url} and enter: {c.user_code}'))
    with open(TOKEN_FILE, 'w') as f:
        json.dump({'access_token': token.access_token,
                    'refresh_token': token.refresh_token}, f)
client.init()

# Search and play
result = client.search('Imagine Dragons Believer', type_='track')
track = result.tracks.results[0]
print(f'Playing: {track.title} — {track.artists_name()}')

infos = client.tracks_download_info(track.id, get_direct_links=True)
url = infos[0].direct_link

env = os.environ.copy()
env['XDG_RUNTIME_DIR'] = '/run/user/1000'
subprocess.run(['cvlc', '--play-and-exit', '--no-video', url], env=env)

# Report playback
client.play_audio(
    track_id=track.id,
    from_='radio-mobile',
    album_id=track.album_id,
    track_length_seconds=track.duration_ms // 1000,
    total_played_seconds=track.duration_ms // 1000,
    end_position_seconds=track.duration_ms // 1000
)
```

## Known Limitations

1. **No official API** — reverse-engineered, Yandex can break it. Has been stable for years.
2. **Direct links expire** — signed URLs last ~1 hour. Re-fetch before playing.
3. **No WebSocket push** — Ynison real-time push client (mentioned in docs) not in stable release. Poll or use HTTP.
4. **30s previews without auth** — must authenticate for full tracks.
5. **Token refresh** — library does NOT auto-refresh. Manual re-auth needed when token expires.
6. **Rate limiting** — unknown limits, be respectful with request frequency.
7. **Region-locked** — some tracks restricted to Russia/Russia Premium regions.

## Resources

- Library: https://github.com/MarshalX/yandex-music-api
- Documentation: https://ym.marshal.dev
- Swagger/OpenAPI: https://github.com/acherkashin/yandex-music-open-api
- Community chat: https://t.me/yandex_music_api
- Pi IP: 192.168.1.128 (pi / 1234)
- Project dir on Pi: `/home/pi/` (scripts go here)
- Token file: `/home/pi/.ym_token.json`
