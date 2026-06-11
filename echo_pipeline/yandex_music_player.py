#!/usr/bin/env python3
"""Yandex Music player — search and play tracks via VLC.

Usage:
    python3 yandex_music_player.py "artist or track name"
    python3 yandex_music_player.py --top 5 "artist name"
    python3 yandex_music_player.py --auth                # re-authenticate
    python3 yandex_music_player.py --auth-device         # force device auth
    python3 yandex_music_player.py --status              # check auth status

Output (JSON on stdout):
    {"ok": true, "track": "...", "artist": "...", "action": "playing/played"}
    {"ok": false, "error": "..."}

Requirements:
    yandex-music (pip install yandex-music)
    cvlc (VLC headless)
    PipeWire (XDG_RUNTIME_DIR=/run/user/1000)
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
from datetime import datetime

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
TOKEN_FILE = os.path.expanduser("~/.ym_token.json")
ENV = os.environ.copy()
ENV.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def get_client(allow_anonymous=False):
    """Return a yandex_music.Client.

    Order: valid stored token → (if allow_anonymous) anonymous client for 30s
    previews → otherwise interactive device_auth. Anonymous mode never blocks
    on a login prompt, so playback works with no token (preview only).
    """
    from yandex_music import Client

    # Try existing token
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            data = json.load(f)
        token = data.get("access_token")
        if token:
            try:
                client = Client(token=token).init()
                # Quick check that token still works
                client.account_status()
                return client
            except Exception:
                print("[ym] stored token expired", file=sys.stderr)

    # No usable token: for playback, fall back to anonymous (30s previews)
    # instead of blocking on the interactive device-auth prompt.
    if allow_anonymous:
        print("[ym] no token — anonymous mode (30-second previews)", file=sys.stderr)
        return Client().init()

    # Device auth flow (only when explicitly requested, e.g. --auth)
    client = Client()
    print("\n" + "=" * 60, file=sys.stderr)
    print("  Yandex Music — Device Authentication", file=sys.stderr)
    print("=" * 60, file=sys.stderr)

    token_received = threading.Event()
    oauth_token = {}

    def on_code(code):
        print(f"\n  1. Open: {code.verification_url}", file=sys.stderr)
        print(f"  2. Enter code: {code.user_code}", file=sys.stderr)
        print(f"\n  Waiting for confirmation...", file=sys.stderr)

    try:
        token = client.device_auth(on_code=on_code)
        oauth_token["access_token"] = token.access_token
        oauth_token["refresh_token"] = token.refresh_token
        oauth_token["expires_in"] = token.expires_in
        oauth_token["created_at"] = datetime.now().isoformat()
        token_received.set()
    except Exception as e:
        print(f"\n[ym] Auth failed: {e}", file=sys.stderr)
        sys.exit(1)

    # Save token
    with open(TOKEN_FILE, "w") as f:
        json.dump(oauth_token, f, indent=2)
    os.chmod(TOKEN_FILE, 0o600)
    print(f"\n  Token saved to {TOKEN_FILE}", file=sys.stderr)

    client.init()
    return client


# ---------------------------------------------------------------------------
# Search & Play
# ---------------------------------------------------------------------------


def search_best_track(client, query, top_n=1):
    """Search Yandex Music for the query, return best match(es)."""
    result = client.search(query, type_="track")
    if not result.tracks or not result.tracks.results:
        return []
    return result.tracks.results[:top_n]


def get_best_download_info(client, track):
    """Return the best available DownloadInfo (prefer mp3, highest bitrate).

    Works for both authenticated (full track) and anonymous (30s preview)
    clients; inspect the returned object's .preview flag to tell them apart.
    """
    infos = client.tracks_download_info(track.id, get_direct_links=True)
    if not infos:
        return None
    usable = [i for i in infos if i.direct_link]
    if not usable:
        return None
    mp3 = [i for i in usable if i.codec == "mp3"] or usable
    return max(mp3, key=lambda i: i.bitrate_in_kbps or 0)


def stop_current_playback():
    """Kill any running VLC instances for clean playback.

    `cvlc` execs `vlc -I dummy ...`, so match the live `vlc` process.
    """
    try:
        subprocess.run(["pkill", "-f", "vlc.*play-and-exit"], capture_output=True)
    except Exception:
        pass


def play_track(url, timeout=600):
    """Play a track URL via cvlc (headless VLC). Blocks until done or timeout."""
    stop_current_playback()
    proc = subprocess.Popen(
        ["cvlc", "--play-and-exit", "--no-video", "--quiet", url],
        env=ENV,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait()
        return False
    return proc.returncode == 0


def report_playback(client, track):
    """Report playback to Yandex for recommendations."""
    try:
        duration_sec = track.duration_ms // 1000 if track.duration_ms else 30
        client.play_audio(
            track_id=track.id,
            from_="radio-mobile",
            album_id=track.album_id if hasattr(track, "album_id") else None,
            track_length_seconds=duration_sec,
            total_played_seconds=duration_sec,
            end_position_seconds=duration_sec,
        )
    except Exception as e:
        print(f"[ym] playback report failed (non-fatal): {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_play(args):
    """Search and play a track (full track if authenticated, else 30s preview)."""
    client = get_client(allow_anonymous=True)

    query = " ".join(args.query)
    print(f"[ym] Searching: {query}", file=sys.stderr)

    tracks = search_best_track(client, query, top_n=args.top)
    if not tracks:
        emit({"ok": False, "error": f"Ничего не найдено по запросу: {query}"})
        return

    if args.list:
        # Just list results, don't play
        results = []
        for t in tracks:
            results.append({
                "title": t.title,
                "artists": t.artists_name(),
                "duration_ms": t.duration_ms,
                "id": t.id,
                "track_id": t.track_id,
            })
        emit({"ok": True, "results": results})
        return

    # Play the best match
    track = tracks[0]
    artist_str = ", ".join(track.artists_name())
    duration = track.duration_ms // 1000 if track.duration_ms else 0
    print(f"[ym] Playing: {track.title} — {artist_str} ({duration}s)", file=sys.stderr)

    info = get_best_download_info(client, track)
    if not info:
        emit({"ok": False, "error": f"Не удалось получить ссылку для {track.title} — {artist_str}"})
        return
    url = info.direct_link
    is_preview = bool(getattr(info, "preview", False))

    emit({
        "ok": True,
        "track": track.title,
        "artist": artist_str,
        "duration_sec": duration,
        "preview": is_preview,
        "action": "playing",
    })

    # Play (blocking)
    ok = play_track(url)

    # Report only full-track plays (play_audio needs auth; previews are anonymous)
    if ok and not is_preview:
        report_playback(client, track)

    emit({
        "ok": True,
        "track": track.title,
        "artist": artist_str,
        "action": "played",
    })


def cmd_auth(args):
    """Force re-authentication."""
    if os.path.exists(TOKEN_FILE):
        os.unlink(TOKEN_FILE)
        print("[ym] Removed old token", file=sys.stderr)
    client = get_client()
    account = client.account_status()
    print(f"[ym] Authenticated as: {account.account.display_name}", file=sys.stderr)
    emit({"ok": True, "user": account.account.display_name or account.account.login})


def cmd_status(args):
    """Check auth status."""
    if not os.path.exists(TOKEN_FILE):
        emit({"ok": False, "error": "Не авторизован. Запустите: python3 yandex_music_player.py --auth"})
        return

    with open(TOKEN_FILE) as f:
        data = json.load(f)

    from yandex_music import Client
    try:
        client = Client(token=data["access_token"]).init()
        account = client.account_status()
        emit({
            "ok": True,
            "user": account.account.display_name or account.account.login,
            "token_created": data.get("created_at", "unknown"),
        })
    except Exception as e:
        emit({"ok": False, "error": f"Токен недействителен: {e}"})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def emit(obj):
    """Write JSON to stdout; ignore a closed pipe (caller may have moved on)."""
    try:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        pass


def main():
    ap = argparse.ArgumentParser(description="Yandex Music search & play")
    ap.add_argument("query", nargs="*", help="Search query (artist, track, album)")
    ap.add_argument("--top", type=int, default=1, help="Number of results to consider (default: 1)")
    ap.add_argument("--list", action="store_true", help="List results only, don't play")
    ap.add_argument("--auth", action="store_true", help="Force re-authentication")
    ap.add_argument("--status", action="store_true", help="Check authentication status")
    args = ap.parse_args()

    if args.auth:
        cmd_auth(args)
    elif args.status:
        cmd_status(args)
    elif args.query:
        cmd_play(args)
    else:
        ap.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
