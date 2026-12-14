#!/usr/bin/env python3
"""YouTube OBS Server: a local web server, phone remote and desktop controller for OBS browser sources."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import errno
import hashlib
import hmac
import html
import json
import os
import plistlib
import queue
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

APP_NAME = "YouTube OBS Server"
APP_VERSION = "2.1.10"
APP_KEY = "YouTubeOBSServer"            # settings folder, startup entry name
APP_USER_MODEL_ID = "BrahmaKumaris.YouTubeOBSServer"
WINDOWS_MUTEX = "YouTubeOBSServerMutex"  # the installer uses this to detect a running copy
DEFAULT_PORT = 8081
INSTANCE_PORT = 47831                    # private port used only to keep a single copy running
START_RETRY_SECONDS = 30                 # when the app opens and its port is still busy, keep trying this long
START_RETRY_INTERVAL_MS = 2000
INSTANCE_HELLO = b"YTOBS-SHOW\n"
INSTANCE_QUIT = b"YTOBS-QUIT\n"             # "Stop server and close" in the Windows taskbar menu
INSTANCE_REPLY = b"YTOBS-OK\n"
JUMP_LIST_QUIT = "Stop server and close"

DEFAULT_ROUTES = [
    {"path": "/peace", "name": "TV Peace of Mind", "type": "channel", "source": "UCmw4wZ3FRso2TsS36FQ6heA"},
    {"path": "/orc", "name": "Om Shanti Retreat Centre", "type": "channel", "source": "UC3tCAGZK-DLSEAYVm4GE_Tw"},
    {"path": "/music", "name": "Music Godlywood", "type": "channel", "source": "UCMlGqW0thjuApIp7DsYw3Ow"},
    {"path": "/awakening", "name": "Awakening TV", "type": "channel", "source": "UCQ8kxAu_on_YzVPMjB03rqA"},
    {"path": "/murlis", "name": "Madhuban Murlis", "type": "channel", "source": "UCBqhs3pAhj9d9D6QQq-8UUg"},
    {"path": "/shantisarovar", "name": "Shanti Sarovar", "type": "channel", "source": "UCE6BPK4rrmuIQ-D1_YcQCKQ"},
    {"path": "/telugumurli", "name": "Telugu Murli", "type": "channel", "source": "UCp5fEWIDereQ3rpW7kFdP4g"},
    {"path": "/Avyaktmurlis", "name": "Avyakt Murlis", "type": "channel", "source": "UCdSbY7EREZJW9J-NXLxbtnQ"},
    {"path": "/youtubelink", "name": "Selected YouTube video", "type": "video", "source": "lHh88UBFGik", "switchable": True},
]
DEFAULT_PLAYER = {"autoplay": True, "muted": False, "controls": True, "loop": False, "captions": False, "auto_update": True,
                  "quality": "auto"}
# Video quality. YouTube no longer lets an embedded player force a quality; it picks one for the player's size in
# pixels (and the internet speed). So a fixed quality gives the player exactly that size and scales it to fill the
# page. The old "vq" hint is sent as well, which some players still follow.
VIDEO_QUALITIES = {  # key: (label, player width, player height, vq hint)
    "auto": ("Automatic (fits the OBS source size)", 0, 0, ""),
    "2160": ("4K (2160p)", 3840, 2160, "hd2160"),
    "1440": ("1440p", 2560, 1440, "hd1440"),
    "1080": ("1080p Full HD", 1920, 1080, "hd1080"),
    "720": ("720p HD", 1280, 720, "hd720"),
    "480": ("480p", 854, 480, "large"),
    "360": ("360p (uses the least internet)", 640, 360, "medium"),
}
TYPE_LABELS = {"channel": "Live channel", "video": "Video", "playlist": "Playlist"}
RESERVED_PATHS = {"/", "/control", "/admin", "/api", "/set", "/health", "/favicon.ico", "/icon.png"}
MAX_RECENT = 12
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

VIDEO_RE = re.compile(r"[A-Za-z0-9_-]{11}")
CHANNEL_RE = re.compile(r"UC[A-Za-z0-9_-]{22}")
PLAYLIST_RE = re.compile(r"(?:PL|UU|OL|FL|LL|RD|UL|EL|PU)[A-Za-z0-9_-]{8,}")
HANDLE_RE = re.compile(r"@[A-Za-z0-9._-]{3,100}")
PATH_RE = re.compile(r"/[A-Za-z0-9_-]{1,60}")
PIN_RE = re.compile(r"[A-Za-z0-9]{4,12}")
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


class SourceError(ValueError):
    """A YouTube link, ID or route that can't be used. The message is shown to the user."""


# ----------------------------------------------------------------------------------------------
# Paths and small helpers
# ----------------------------------------------------------------------------------------------

def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = base / APP_KEY
    path.mkdir(parents=True, exist_ok=True)
    return path


def resource_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / name


def lan_addresses() -> list[str]:
    """Best-effort list of this computer's IPv4 addresses on the local network."""
    found: list[str] = []
    for probe_target in (("8.8.8.8", 80), ("10.255.255.255", 1)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(probe_target)  # no packet is sent; this only picks the outgoing interface
                found.append(probe.getsockname()[0])
                break
        except OSError:
            continue
    try:
        found.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    result = []
    for ip in found:
        if ip and not ip.startswith(("127.", "169.254.", "0.")) and ip not in result:
            result.append(ip)
    return result


_lan_cache: tuple[float, list[str]] = (-1e9, [])


def cached_lan_addresses(max_age: float = 60) -> list[str]:
    """lan_addresses(), looked up again at most once a minute (the remote and full control pages ask often)."""
    global _lan_cache
    stamp, found = _lan_cache
    if time.monotonic() - stamp > max_age:
        found = lan_addresses()
        _lan_cache = (time.monotonic(), found)
    return list(found)


# ----------------------------------------------------------------------------------------------
# YouTube links
# ----------------------------------------------------------------------------------------------

def parse_source(text: str) -> tuple[str, str]:
    """Turn a pasted link or ID into (type, value).

    type is "video", "playlist" or "channel", or "lookup" when value is a channel page URL
    (an @handle or custom name) that has to be resolved to a channel ID online.
    """
    value = (text or "").strip().strip("\"'<> ")
    if not value:
        raise SourceError("Paste a YouTube link or ID first.")
    if CHANNEL_RE.fullmatch(value):
        return "channel", value
    if VIDEO_RE.fullmatch(value):
        return "video", value
    if PLAYLIST_RE.fullmatch(value):
        return "playlist", value
    if HANDLE_RE.fullmatch(value):
        return "lookup", "https://www.youtube.com/" + value
    if "://" not in value and re.match(r"(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|youtube-nocookie\.com)(?:[/?#]|$)", value, re.I):
        value = "https://" + value
    parsed = urllib.parse.urlparse(value)
    host = (parsed.hostname or "").lower()
    query = urllib.parse.parse_qs(parsed.query)
    parts = [part for part in parsed.path.split("/") if part]
    first = lambda key: (query.get(key) or [""])[0]  # noqa: E731
    if host == "youtu.be" or host.endswith(".youtu.be"):
        if parts and VIDEO_RE.fullmatch(parts[0]):
            return "video", parts[0]
    elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        if VIDEO_RE.fullmatch(first("v")):
            return "video", first("v")
        if parts:
            head = parts[0].lower()
            if head in ("embed", "shorts", "live", "v", "e") and len(parts) >= 2:
                if parts[1] == "live_stream" and CHANNEL_RE.fullmatch(first("channel")):
                    return "channel", first("channel")
                if parts[1] == "videoseries" and PLAYLIST_RE.fullmatch(first("list")):
                    return "playlist", first("list")
                if VIDEO_RE.fullmatch(parts[1]):
                    return "video", parts[1]
            if head == "playlist" and PLAYLIST_RE.fullmatch(first("list")):
                return "playlist", first("list")
            if head == "channel" and len(parts) >= 2 and CHANNEL_RE.fullmatch(parts[1]):
                return "channel", parts[1]
            if parts[0].startswith("@"):
                return "lookup", "https://www.youtube.com/" + urllib.parse.quote(parts[0], safe="@._-")
            if head in ("c", "user") and len(parts) >= 2:
                return "lookup", f"https://www.youtube.com/{head}/{urllib.parse.quote(parts[1])}"
        if PLAYLIST_RE.fullmatch(first("list")):
            return "playlist", first("list")
        if len(parts) == 1 and re.fullmatch(r"[A-Za-z0-9._-]{3,100}", parts[0]) and parts[0].lower() not in (
                "watch", "results", "feed", "playlist", "embed", "shorts", "live", "channel"):
            return "lookup", "https://www.youtube.com/" + parts[0]
    raise SourceError("That doesn't look like a YouTube video, playlist or channel link.")


_SSL_CONTEXT = None


MACOS_CERTIFICATES = "/etc/ssl/cert.pem"  # the trusted certificates macOS itself ships


def _ssl_context():
    """Trusted certificates for https: certifi's when bundled, else the system's.

    On macOS also macOS's own list: a Python bundled inside an app (like the installed Mac app) has none of its own,
    and every https request (YouTube lookups, update checks) would fail with CERTIFICATE_VERIFY_FAILED.
    """
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        import ssl
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except Exception:  # noqa: BLE001
            context = ssl.create_default_context()
        if sys.platform == "darwin" and os.path.isfile(MACOS_CERTIFICATES):
            try:
                context.load_verify_locations(cafile=MACOS_CERTIFICATES)
            except (OSError, ssl.SSLError):
                pass
        _SSL_CONTEXT = context
    return _SSL_CONTEXT


def _fetch_text(url: str, timeout: float, limit: int = 3_000_000) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.8", "Cookie": "CONSENT=YES+1; SOCS=CAI"})
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        return response.read(limit).decode("utf-8", "replace")


def lookup_channel(url: str, timeout: float = 10) -> tuple[str, str]:
    """Resolve a channel page (for example https://www.youtube.com/@name) to (channel ID, channel name)."""
    try:
        page = _fetch_text(url, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise SourceError("YouTube couldn't find that channel. Check the @handle.") from exc
        raise SourceError(f"YouTube answered with error {exc.code}. Paste the channel ID (starts with UC) instead.") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise SourceError("Couldn't reach YouTube to look up the channel. Check the internet connection, "
                          "or paste the channel ID (starts with UC).") from exc
    for pattern in (r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"',
                    r'"externalId":"(UC[A-Za-z0-9_-]{22})"',
                    r'<meta itemprop="(?:identifier|channelId)" content="(UC[A-Za-z0-9_-]{22})"',
                    r'"channelUrl":"https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"'):
        match = re.search(pattern, page)
        if match:
            name = re.search(r'<meta property="og:title" content="([^"]*)"', page)
            return match.group(1), html.unescape(name.group(1)).strip() if name else ""
    raise SourceError("Couldn't find the channel ID on that page. Paste the channel ID (starts with UC) instead.")


def fetch_title(kind: str, value: str, timeout: float = 8) -> str:
    """A video's or playlist's title (from YouTube's public oEmbed endpoint), or a live channel's name (from its
    channel page). Returns "" when unavailable."""
    if kind == "channel":
        try:
            return lookup_channel(f"https://www.youtube.com/channel/{value}", timeout)[1][:200]
        except Exception:  # noqa: BLE001 - a missing name is never an error
            return ""
    if kind == "video":
        url = f"https://www.youtube.com/watch?v={value}"
    elif kind == "playlist":
        url = f"https://www.youtube.com/playlist?list={value}"
    else:
        return ""
    try:
        data = json.loads(_fetch_text("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe=""),
                                      timeout, 200_000))
        return str(data.get("title", "")).strip()[:200]
    except Exception:  # noqa: BLE001 - a missing title is never an error
        return ""


def channel_of_video(video_id: str, timeout: float = 10) -> tuple[str, str]:
    """The channel (ID, name) a video belongs to: from YouTube's public oEmbed data, else from the video's page."""
    try:
        data = json.loads(_fetch_text("https://www.youtube.com/oembed?format=json&url=" +
                                      urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe=""),
                                      timeout, 200_000))
        author = str(data.get("author_url") or "")
        if author.startswith("https://www.youtube.com/"):
            return lookup_channel(author, timeout)
    except Exception:  # noqa: BLE001 - try the video page instead
        pass
    try:
        page = _fetch_text(f"https://www.youtube.com/watch?v={video_id}", timeout)
    except (urllib.error.URLError, OSError) as exc:
        raise SourceError("Couldn't reach YouTube to find the video's channel. Check the internet connection.") from exc
    match = re.search(r'"channelId":"(UC[A-Za-z0-9_-]{22})"', page)
    if not match:
        raise SourceError("Couldn't find the channel of that video. Paste the channel's link or @handle instead.")
    name = re.search(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"', page)
    try:
        return match.group(1), json.loads(f'"{name.group(1)}"') if name else ""
    except ValueError:
        return match.group(1), ""


def resolve_channel_live(text: str) -> tuple[str, str]:
    """For "Channel live": the channel from an @handle, a channel link or ID, or any video of the channel (a copied
    live broadcast link included, so the route keeps working after that broadcast ends). Returns (channel ID,
    channel name). May block on the network."""
    kind, value = parse_source(text)
    if kind == "playlist":
        raise SourceError("A playlist has no live stream. Paste the channel's link or @handle, or choose "
                          "“A video or playlist”.")
    if kind == "video":
        return channel_of_video(value)
    if kind == "lookup":
        return lookup_channel(value)
    try:
        return lookup_channel(f"https://www.youtube.com/channel/{value}")  # only for its name
    except SourceError:
        return value, ""


def resolve_input(text: str) -> tuple[str, str, str]:
    """Parse a pasted link and look up channel handles. Returns (type, value, name). May block on the network."""
    kind, value = parse_source(text)
    if kind == "lookup":
        channel_id, name = lookup_channel(value)
        return "channel", channel_id, name
    return kind, value, ""


def watch_url(kind: str, value: str) -> str:
    if kind == "channel":
        return f"https://www.youtube.com/channel/{value}/live"
    if kind == "playlist":
        return f"https://www.youtube.com/playlist?list={value}"
    return f"https://www.youtube.com/watch?v={value}"


BLACK_EMBED = "about:blank"  # a route on black screen: the OBS page covers the player with black and stops it


def embed_url(route: dict, player: dict) -> str:
    if route.get("black"):
        return BLACK_EMBED
    kind, value = route["type"], route["source"]
    params = {
        "autoplay": "1" if player.get("autoplay", True) else "0",
        "mute": "1" if player.get("muted") else "0",
        "controls": "1" if player.get("controls", True) else "0",
        "rel": "0",
        "playsinline": "1",
    }
    if player.get("captions"):
        params["cc_load_policy"] = "1"
    hint = VIDEO_QUALITIES.get(player.get("quality", "auto"), VIDEO_QUALITIES["auto"])[3]
    if hint:
        params["vq"] = hint
    if kind == "channel":
        base, params = "https://www.youtube.com/embed/live_stream", {"channel": value, **params}
    elif kind == "playlist":
        base, params = "https://www.youtube.com/embed/videoseries", {"list": value, **params}
        if player.get("loop"):
            params["loop"] = "1"
    else:
        base = f"https://www.youtube.com/embed/{value}"
        if player.get("loop"):
            params.update(loop="1", playlist=value)
    return base + "?" + urllib.parse.urlencode(params)


# ----------------------------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------------------------

def checked_source(raw: dict, where: str) -> tuple[str, str]:
    kind = str(raw.get("type", "")).strip().lower()
    source = str(raw.get("source", "")).strip()
    checks = {"channel": CHANNEL_RE, "video": VIDEO_RE, "playlist": PLAYLIST_RE}
    if kind not in checks or not checks[kind].fullmatch(source):
        raise SourceError(f"The YouTube source for {where} isn't valid.")
    return kind, source


def normalize_entry(raw: dict) -> dict:
    """Validate one schedule item: at TIME on DAYS, play SOURCE on ROUTE."""
    if not isinstance(raw, dict):
        raise SourceError("A schedule item must be an object.")
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(raw.get("time", "")).strip())
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        raise SourceError("Use a time like 06:30 (24-hour clock).")
    days = set()
    for day in raw.get("days", []) if isinstance(raw.get("days"), list) else []:
        if isinstance(day, int) and not isinstance(day, bool) and 0 <= day <= 6:
            days.add(day)
    if not days:
        raise SourceError("Pick at least one day.")
    path = "/" + str(raw.get("path", "")).strip().strip("/")
    if not PATH_RE.fullmatch(path):
        raise SourceError("Choose the route this schedule item changes.")
    kind, source = checked_source(raw, "this schedule item")
    entry_id = re.sub(r"[^A-Za-z0-9]", "", str(raw.get("id", "")))[:16] or secrets.token_hex(4)
    return {"id": entry_id, "time": f"{int(match.group(1)):02d}:{match.group(2)}", "days": sorted(days),
            "path": path, "type": kind, "source": source, "title": str(raw.get("title", "")).strip()[:200],
            "enabled": bool(raw.get("enabled", True))}


def days_label(days: list[int]) -> str:
    if days == list(range(7)):
        return "Every day"
    if days == [0, 1, 2, 3, 4]:
        return "Mon–Fri"
    if days == [5, 6]:
        return "Sat–Sun"
    return ", ".join(DAY_NAMES[d] for d in days)


def when_label(when: dt.datetime, now: dt.datetime) -> str:
    if when.date() == now.date():
        day = "Today"
    elif when.date() == now.date() + dt.timedelta(days=1):
        day = "Tomorrow"
    else:
        day = DAY_NAMES[when.weekday()]
    return f"{day} {when:%H:%M}"


def normalize_route(raw: dict) -> dict:
    """Validate one route from the editor, an import file or settings.json."""
    if not isinstance(raw, dict):
        raise SourceError("A route must be an object with path, name, type and source.")
    path = "/" + str(raw.get("path", "")).strip().strip("/")
    if not PATH_RE.fullmatch(path):
        raise SourceError("The route path may use only letters, numbers, - and _ (for example /peace).")
    if path.lower() in RESERVED_PATHS:
        raise SourceError(f"{path} is used by the app itself. Pick another path.")
    kind, source = checked_source(raw, path)
    return {
        "path": path,
        "name": (str(raw.get("name", "")).strip() or path.strip("/"))[:80],
        "type": kind,
        "source": source,
        "switchable": bool(raw.get("switchable", False)),
        "title": str(raw.get("title", "")).strip()[:200],
        "black": bool(raw.get("black", False)),  # black screen: OBS shows black, nothing plays
        # a channel left out of the channel lists (phone remote, Now playing, schedule); its OBS address still works
        "hidden": bool(raw.get("hidden", False)),
    }


def normalize_routes(items: list) -> tuple[list[dict], list[str]]:
    routes, problems, seen = [], [], set()
    for index, raw in enumerate(items if isinstance(items, list) else []):
        try:
            route = normalize_route(raw)
        except SourceError as exc:
            problems.append(f"Route {index + 1}: {exc}")
            continue
        if route["path"].lower() in seen:
            problems.append(f"Route {index + 1}: {route['path']} is listed twice.")
            continue
        seen.add(route["path"].lower())
        routes.append(route)
    return routes, problems


def new_pin() -> str:
    return f"{secrets.randbelow(10000):04d}"


def default_settings() -> dict:
    routes, _ = normalize_routes(copy.deepcopy(DEFAULT_ROUTES))
    return {
        "version": 2,
        "port": DEFAULT_PORT,
        "allow_network": True,
        "pin": new_pin(),
        "admin_pin": "",  # opens the full control page (/admin) on other devices; empty = only on this computer
        "auto_start": True,
        "start_ftb": True,  # when the app starts, switchable routes start faded to black: nothing plays until chosen
        "start_minimized": True,
        "confirm_quit": True,
        "menu_bar_only": sys.platform == "darwin",  # macOS: menu bar icon, no Dock icon, closing hides the window
        "text_size": DEFAULT_TEXT_SIZE,             # percent; see TEXT_SIZES
        "update_check": True,                       # look for a new version on GitHub once a day
        "update_auto_install": False,               # install it by itself at 03:00
        "keep_old_mac_server": False,
        "player": dict(DEFAULT_PLAYER),
        "routes": routes,
        "recent": [],
        "schedule": [],
        "schedule_enabled": True,
        "schedule_catch_up": True,
    }


class Store:
    """Thread-safe settings, saved to settings.json. Listeners are told about every change."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.listeners: list[Callable[[str], None]] = []
        self.data = self._load()

    # loading -------------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = default_settings()
            self._write(data)
            return data
        except (OSError, ValueError):
            try:
                self.path.replace(self.path.with_name("settings.damaged.json"))
            except OSError:
                pass
            data = default_settings()
            self._write(data)
            return data
        data = self._migrate(raw)
        self._write(data)
        return data

    @staticmethod
    def _migrate(raw) -> dict:
        data = default_settings()
        if not isinstance(raw, dict):
            return data
        if raw.get("version") != 2:  # settings from version 1 only stored the selected video
            video = raw.get("video_id")
            if isinstance(video, str) and VIDEO_RE.fullmatch(video):
                for route in data["routes"]:
                    if route["path"] == "/youtubelink":
                        route["source"] = video
            return data
        port = raw.get("port")
        if isinstance(port, int) and 1024 <= port <= 65535:
            data["port"] = port
        size = raw.get("text_size")
        if isinstance(size, int) and not isinstance(size, bool) and TEXT_SIZES[0] <= size <= TEXT_SIZES[-1]:
            data["text_size"] = size
        for key in ("allow_network", "auto_start", "start_ftb", "start_minimized", "confirm_quit", "menu_bar_only",
                    "keep_old_mac_server", "schedule_enabled", "schedule_catch_up", "update_check",
                    "update_auto_install"):
            if isinstance(raw.get(key), bool):
                data[key] = raw[key]
        for key in ("pin", "admin_pin"):
            pin = raw.get(key)
            if isinstance(pin, str) and (pin == "" or PIN_RE.fullmatch(pin)):
                data[key] = pin
        if isinstance(raw.get("player"), dict):
            for key, default in DEFAULT_PLAYER.items():
                value = raw["player"].get(key)
                if isinstance(default, bool) and isinstance(value, bool):
                    data["player"][key] = value
                elif key == "quality" and value in VIDEO_QUALITIES:
                    data["player"][key] = value
        if isinstance(raw.get("routes"), list):
            data["routes"], _ = normalize_routes(raw["routes"])
        recent = []
        for item in raw.get("recent", []) if isinstance(raw.get("recent"), list) else []:
            try:
                route = normalize_route({"path": "/x", **item})
                recent.append({"type": route["type"], "source": route["source"], "title": route["title"]})
            except (SourceError, TypeError):
                continue
        data["recent"] = recent[:MAX_RECENT]
        schedule = []
        for item in raw.get("schedule", []) if isinstance(raw.get("schedule"), list) else []:
            try:
                schedule.append(normalize_entry(item))
            except SourceError:
                continue
        data["schedule"] = sorted(schedule, key=lambda e: e["time"])
        return data

    def _write(self, data: dict) -> None:
        payload = dict(data)
        link = next((r for r in data.get("routes", []) if r["path"] == "/youtubelink" and r["type"] == "video"), None)
        if link:
            payload["video_id"] = link["source"]  # lets version 1 keep working with the same file
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self.path)

    # access --------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.data)

    def get(self, key: str):
        with self.lock:
            return copy.deepcopy(self.data[key])

    def find_route(self, path: str) -> dict | None:
        wanted = "/" + (path or "").strip().strip("/").lower()
        with self.lock:
            for route in self.data["routes"]:
                if route["path"].lower() == wanted:
                    return dict(route)
        return None

    def _commit(self, reason: str) -> None:
        with self.lock:
            try:
                self._write(self.data)
            except OSError:
                pass  # settings stay in memory; the next change tries again
        for listener in list(self.listeners):
            try:
                listener(reason)
            except Exception:  # noqa: BLE001
                pass

    # changes -------------------------------------------------------------------------------
    def update(self, reason: str = "settings", **values) -> None:
        with self.lock:
            self.data.update(values)
        self._commit(reason)

    def update_player(self, reason: str = "player", **values) -> None:
        with self.lock:
            self.data["player"].update(values)
        self._commit(reason)

    def replace_routes(self, routes: list[dict]) -> None:
        clean, problems = normalize_routes(routes)
        if problems:
            raise SourceError(problems[0])
        with self.lock:
            self.data["routes"] = clean
        self._commit("routes")

    def save_route(self, original_path: str | None, route: dict) -> None:
        keep_hidden = isinstance(route, dict) and "hidden" not in route  # the route editors don't change Hide/Show
        route = normalize_route(route)
        with self.lock:
            routes = self.data["routes"]
            index = next((i for i, r in enumerate(routes) if original_path and r["path"].lower() == original_path.lower()), None)
            for i, other in enumerate(routes):
                if i != index and other["path"].lower() == route["path"].lower():
                    raise SourceError(f"{route['path']} is already used by \"{other['name']}\".")
            if index is None:
                routes.append(route)
            else:
                if (routes[index]["type"], routes[index]["source"]) == (route["type"], route["source"]) and not route["title"]:
                    route["title"] = routes[index].get("title", "")
                if keep_hidden:
                    route["hidden"] = routes[index].get("hidden", False)
                routes[index] = route
        self._commit("routes")

    def set_route_hidden(self, path: str, hidden: bool) -> dict:
        """Hide a channel from the channel lists (phone remote, Now playing, schedule), or show it again. Its OBS
        address, control links and schedule items that use it keep working."""
        with self.lock:
            route = next((r for r in self.data["routes"] if r["path"].lower() == path.lower()), None)
            if route is None:
                raise SourceError(f"There is no route called {path}.")
            route["hidden"] = bool(hidden)
            result = dict(route)
        self._commit("routes")
        return result

    def delete_route(self, path: str) -> None:
        with self.lock:
            self.data["routes"] = [r for r in self.data["routes"] if r["path"].lower() != path.lower()]
        self._commit("routes")

    def move_route(self, path: str, step: int) -> None:
        with self.lock:
            routes = self.data["routes"]
            index = next((i for i, r in enumerate(routes) if r["path"].lower() == path.lower()), None)
            if index is None or not 0 <= index + step < len(routes):
                return
            routes[index], routes[index + step] = routes[index + step], routes[index]
        self._commit("routes")

    def play(self, path: str, kind: str, source: str, title: str = "", reason: str = "play") -> dict:
        """Point a route at new content and remember it in the recent list."""
        with self.lock:
            route = next((r for r in self.data["routes"] if r["path"].lower() == path.lower()), None)
            if route is None:
                raise SourceError(f"There is no route called {path}.")
            if not title:
                title = next((r.get("title", "") for r in self.data["recent"] if (r["type"], r["source"]) == (kind, source)), "")
            if not title and kind == "channel":
                title = next((r["name"] for r in self.data["routes"] if r["type"] == "channel" and r["source"] == source and r is not route), "")
            route.update(type=kind, source=source, title=title, black=False)  # playing anything ends a black screen
            recent = [r for r in self.data["recent"] if (r["type"], r["source"]) != (kind, source)]
            self.data["recent"] = ([{"type": kind, "source": source, "title": title}] + recent)[:MAX_RECENT]
            result = dict(route)
        self._commit(reason)
        return result

    def set_black(self, path: str, on: bool) -> dict:
        """Black screen on a route: OBS shows black and nothing plays, until it's turned off or something is played.
        What the route played before is kept, so turning it off plays that again."""
        with self.lock:
            route = next((r for r in self.data["routes"] if r["path"].lower() == path.lower()), None)
            if route is None:
                raise SourceError(f"There is no route called {path}.")
            route["black"] = bool(on)
            result = dict(route)
        self._commit("play")
        return result

    def black_switchable(self) -> list[str]:
        """Fade every switchable route to black (Start in FTB). Returns their paths."""
        with self.lock:
            paths = []
            for route in self.data["routes"]:
                if route["switchable"]:
                    route["black"] = True
                    paths.append(route["path"])
        if paths:
            self._commit("play")
        return paths

    def set_title(self, kind: str, source: str, title: str) -> None:
        if not title:
            return
        with self.lock:
            for item in self.data["routes"] + self.data["recent"]:
                if (item["type"], item["source"]) == (kind, source):
                    item["title"] = title
            for entry in self.data["schedule"]:
                if (entry["type"], entry["source"]) == (kind, source) and not entry.get("title"):
                    entry["title"] = title
        self._commit("title")

    def save_entry(self, raw: dict) -> dict:
        entry = normalize_entry(raw)
        with self.lock:
            items = [e for e in self.data["schedule"] if e["id"] != entry["id"]]
            items.append(entry)
            self.data["schedule"] = sorted(items, key=lambda e: e["time"])
        self._commit("schedule")
        return entry

    def delete_entry(self, entry_id: str) -> None:
        with self.lock:
            self.data["schedule"] = [e for e in self.data["schedule"] if e["id"] != entry_id]
        self._commit("schedule")

    def set_entry_enabled(self, entry_id: str, enabled: bool) -> None:
        with self.lock:
            for entry in self.data["schedule"]:
                if entry["id"] == entry_id:
                    entry["enabled"] = enabled
        self._commit("schedule")

    def clear_recent(self) -> None:
        with self.lock:
            self.data["recent"] = []
        self._commit("recent")

    def reset(self) -> None:
        with self.lock:
            self.data = default_settings()
        self._commit("reset")


def fill_title_later(store: Store, kind: str, source: str) -> None:
    """Look up a missing title in the background: a video's or playlist's title, or a live channel's name (so a pasted
    https://www.youtube.com/channel/UC…/live shows as the channel's name, not its ID). Every route, recent item and
    untitled schedule item with that source gets it."""
    threading.Thread(target=lambda: store.set_title(kind, source, fetch_title(kind, source)), daemon=True).start()


def play_input(store: Store, path: str, text: str) -> dict:
    """Resolve pasted text and play it on a route; fetches the title (or the channel's name) in the background.

    A channel (its ID, a /channel/UC…/live or @handle/live link) is saved by its channel ID and plays whatever the
    channel streams live now, so it keeps working when one broadcast ends and the next gets a new link."""
    kind, source, name = resolve_input(text)
    route = store.play(path, kind, source, name)
    if not route.get("title"):
        fill_title_later(store, kind, source)
    return route


# ----------------------------------------------------------------------------------------------
# Automatic schedule
# ----------------------------------------------------------------------------------------------

class Scheduler:
    """Switches routes at the times in the schedule, using this computer's clock.

    Every few seconds it plays the items whose time passed since the last check. After the computer
    wakes from sleep it plays the latest missed item for each route. When the app starts it can also
    catch up to the latest item of the past 24 hours, so the right thing plays after a restart.
    """

    TICK_SECONDS = 5

    def __init__(self, store: Store, clock: Callable[[], dt.datetime] = dt.datetime.now):
        self.store = store
        self.clock = clock
        self.last: dt.datetime | None = None
        self.listeners: list[Callable[[str], None]] = []
        self.history: list[str] = []
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.skip_catch_up = False  # set when the app started in FTB: nothing plays until someone chooses

    @staticmethod
    def occurrences(entry: dict, start: dt.datetime, end: dt.datetime):
        """Times this item runs after start, up to and including end, in order."""
        hour, minute = map(int, entry["time"].split(":"))
        day = start.date()
        while day <= end.date():
            when = dt.datetime.combine(day, dt.time(hour, minute))
            if start < when <= end and day.weekday() in entry["days"]:
                yield when
            day += dt.timedelta(days=1)

    def due(self, start: dt.datetime, end: dt.datetime) -> list[tuple[dt.datetime, dict]]:
        """The latest item for each route between start and end."""
        data = self.store.snapshot()
        if not data["schedule_enabled"]:
            return []
        latest: dict[str, tuple[dt.datetime, dict]] = {}
        for entry in data["schedule"]:
            if not entry["enabled"]:
                continue
            for when in self.occurrences(entry, start, end):
                key = entry["path"].lower()
                if key not in latest or when >= latest[key][0]:
                    latest[key] = (when, entry)
        return sorted(latest.values(), key=lambda item: item[0])

    def tick(self) -> list[str]:
        with self.lock:
            now = self.clock().replace(microsecond=0)
            if self.last is None:
                catch_up = self.store.get("schedule_catch_up") and not self.skip_catch_up
                start = now - dt.timedelta(hours=24) if catch_up else now
            elif now < self.last:  # the clock was turned back
                self.last = now
                return []
            else:
                start = max(self.last, now - dt.timedelta(hours=24))
            self.last = now
            return [self.fire(entry) for _when, entry in self.due(start, now)]

    def fire(self, entry: dict) -> str:
        shown = entry.get("title") or entry["source"]
        route = self.store.find_route(entry["path"])
        if not route:
            message = f"Schedule {entry['time']}: skipped, the route {entry['path']} no longer exists."
        else:
            try:
                self.store.play(route["path"], entry["type"], entry["source"], entry.get("title", ""), reason="schedule")
                message = f"Schedule {entry['time']}: now playing {shown} on {route['path']}."
            except SourceError as exc:
                message = f"Schedule {entry['time']}: {exc}"
        stamp = self.clock().strftime("%a %H:%M")
        self.history = ([f"{stamp}  {message}"] + self.history)[:30]
        for listener in list(self.listeners):
            try:
                listener(message)
            except Exception:  # noqa: BLE001
                pass
        return message

    def next_change(self, now: dt.datetime | None = None) -> tuple[dt.datetime, dict] | None:
        now = (now or self.clock()).replace(microsecond=0)
        data = self.store.snapshot()
        if not data["schedule_enabled"]:
            return None
        best = None
        for entry in data["schedule"]:
            if entry["enabled"]:
                for when in self.occurrences(entry, now, now + dt.timedelta(days=8)):
                    if best is None or when < best[0]:
                        best = (when, entry)
                    break
        return best

    def next_label(self) -> str:
        found = self.next_change()
        if not found:
            return ""
        when, entry = found
        return f"{when_label(when, self.clock())} · {entry.get('title') or entry['source']} on {entry['path']}"

    def start(self) -> None:
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - the schedule must keep running
                    pass
                if self.stop_event.wait(self.TICK_SECONDS):
                    return
        threading.Thread(target=loop, name="schedule", daemon=True).start()

    def stop(self) -> None:
        self.stop_event.set()


# ----------------------------------------------------------------------------------------------
# Web server
# ----------------------------------------------------------------------------------------------

class PinGuard:
    """Checks the remote PIN and slows down guessing (5 wrong tries = 60 second wait)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.failures: dict[str, tuple[int, float]] = {}

    def check(self, client: str, given: str, expected: str) -> str | None:
        if not expected:
            return None
        now = time.monotonic()
        with self.lock:
            count, blocked_until = self.failures.get(client, (0, 0.0))
            if blocked_until > now:
                return f"Too many wrong PINs. Try again in {int(blocked_until - now) + 1} seconds."
            if hmac.compare_digest(str(given or "").strip().encode(), expected.encode()):
                self.failures.pop(client, None)
                return None
            count += 1
            self.failures[client] = (0, now + 60) if count >= 5 else (count, 0.0)
        return "That PIN is not correct."


def is_loopback(address: str) -> bool:
    return address.startswith("127.") or address in ("::1", "localhost")


def json_script(value) -> str:
    return json.dumps(value).replace("</", "<\\/")


def player_quality(player: dict) -> str:
    quality = player.get("quality", "auto")
    return quality if quality in VIDEO_QUALITIES else "auto"


# The script on every OBS page: sizes the player for the Video quality setting and, when the route changes,
# switches to the new video straight away. It checks for changes every second.
PLAYER_SCRIPT = r"""
(function (cfg) {
  var CHECK_EVERY = 1000;  // ms; the server is on this computer, so checking often costs nothing
  var frame = document.getElementById('player'), cover = document.getElementById('black'), current = cfg.embed;
  // Fade to black (FTB): a black panel fades in over everything (OBS can make the page background transparent),
  // then the player stops. Playing again starts the player and fades the black away.
  var FADE = 1000, fadeTimer = null;
  function show(embed) {
    clearTimeout(fadeTimer);
    if (embed === 'about:blank') {
      cover.style.display = 'block';
      void cover.offsetWidth;  // start the fade from where it is now
      cover.style.opacity = '1';
      fadeTimer = setTimeout(function () { frame.src = embed; }, FADE);
    } else {
      frame.src = embed;
      if (cover.style.display !== 'none') {
        cover.style.opacity = '0';
        fadeTimer = setTimeout(function () { cover.style.display = 'none'; }, FADE);
      }
    }
  }

  function fit() {
    if (!cfg.width) return;
    var s = Math.min(window.innerWidth / cfg.width, window.innerHeight / cfg.height);
    frame.style.transform = 'translate(' + (window.innerWidth - cfg.width * s) / 2 + 'px,' +
      (window.innerHeight - cfg.height * s) / 2 + 'px) scale(' + s + ')';
  }
  fit();
  window.addEventListener('resize', fit);

  if (!cfg.autoUpdate) return;
  setInterval(function () {
    fetch('/api/route?path=' + encodeURIComponent(cfg.path), {cache: 'no-store'})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.embed) return;
        if (d.quality && d.quality !== cfg.quality) { window.location.reload(); return; }  // new player size
        if (d.embed !== current) { current = d.embed; show(current); }  // switch straight away
      })
      .catch(function () {});
  }, CHECK_EVERY);
})(window.YTOBS_PAGE);
"""


def player_page(route: dict, player: dict) -> str:
    embed = embed_url(route, player)
    quality = player_quality(player)
    _label, width, height, _hint = VIDEO_QUALITIES[quality]
    if width:  # a fixed size, scaled to fill the page: YouTube picks its quality from this size
        frame_css = (f"iframe{{position:fixed;left:0;top:0;width:{width}px;height:{height}px;border:0;"
                     f"transform-origin:0 0}}")
    else:
        frame_css = "iframe{position:fixed;inset:0;width:100%;height:100%;border:0}"
    page = {"path": route["path"], "embed": embed, "quality": quality, "width": width, "height": height,
            "autoUpdate": bool(player.get("auto_update", True))}
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="strict-origin-when-cross-origin">
<title>{html.escape(route['name'])}</title>
<style>html,body{{margin:0;width:100%;height:100%;background:#000;overflow:hidden}}{frame_css}
#black{{position:fixed;inset:0;background:#000;z-index:1;transition:opacity 1s;{'display:block;opacity:1' if embed == BLACK_EMBED else 'display:none;opacity:0'}}}</style>
</head><body>
<iframe id="player" src="{html.escape(embed, quote=True)}" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
<div id="black"></div>
<script>window.YTOBS_PAGE = {json_script(page)};</script>
<script>{PLAYER_SCRIPT}</script></body></html>"""


def directory_page(routes: list[dict], port: int, missing: str = "") -> str:
    rows = "".join(
        f'<a class="route" href="{html.escape(r["path"])}"><b>{html.escape(r["name"])}</b>'
        f'<span>{html.escape(TYPE_LABELS[r["type"]])} · {html.escape(r["path"])}</span></a>' for r in routes) or "<p>No routes yet.</p>"
    notice = f'<p class="warn">There is no route called {html.escape(missing)}.</p>' if missing else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{APP_NAME}</title><link rel="icon" href="/icon.png"><style>
body{{font:16px system-ui,-apple-system,"Segoe UI",sans-serif;background:#101827;color:#eef3ff;max-width:720px;margin:0 auto;padding:28px 18px}}
h1{{font-size:26px;margin:6px 0 4px}}.k{{color:#59d2b0;font-size:12px;font-weight:700;letter-spacing:.12em}}p{{color:#9db0c9}}
.route{{display:flex;justify-content:space-between;gap:12px;color:#eef3ff;text-decoration:none;padding:15px;margin:8px 0;background:#1c293b;border-radius:12px}}
.route span{{color:#9db0c9;text-align:right}}.btn{{display:inline-block;background:#59d2b0;color:#09231c;font-weight:700;padding:11px 16px;border-radius:12px;text-decoration:none;margin:6px 0 14px}}
.warn{{color:#ffb4a2}}</style></head><body>
<div class="k">YOUTUBE / OBS</div><h1>{APP_NAME}</h1>{notice}
<p>Use any route below as an OBS Browser source, or open the remote to change what plays.</p>
<a class="btn" href="/control">Open the remote</a>{rows}
<p style="font-size:13px">Version {APP_VERSION} · port {port}</p></body></html>"""


CONTROL_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#101827"><title>YouTube OBS Remote</title><link rel="icon" href="/icon.png">
<style>
:root{--bg:#101827;--card:#1b293b;--line:#2b3c52;--text:#f2f6fc;--muted:#9badc4;--accent:#59d2b0;--sel:#24466e;--seltext:#d8e9ff;--live:#ff7a6e;--bad:#ffaaa0}
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.35 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-tap-highlight-color:transparent}
main{max-width:640px;height:100vh;height:100dvh;margin:0 auto;padding:10px 12px calc(10px + env(safe-area-inset-bottom));display:flex;flex-direction:column}
.label{display:block;flex:none;color:var(--muted);font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin:14px 0 6px}
.card{background:var(--card);border-radius:12px;padding:12px}.hidden{display:none!important}
select,input{width:100%;font:inherit;color:var(--text);background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
button{font:inherit;font-weight:700;border:0;border-radius:10px;padding:10px 16px;background:#29384c;color:var(--text);cursor:pointer}
button.primary{background:var(--accent);color:#09231c}button:disabled{opacity:.5;cursor:default}
.row{display:flex;gap:8px;flex:none}.row input{flex:1;min-width:0}.muted{color:var(--muted);font-size:13px}
.grow{flex:1;min-width:0}.one{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.now{display:flex;align-items:center;gap:10px;background:var(--card);border-radius:12px;padding:10px 12px;flex:none}
.dot{width:10px;height:10px;border-radius:50%;background:var(--accent);flex:none}.dot.off{background:var(--bad)}
.badge{flex:none;font-size:12px;font-weight:700;border-radius:6px;padding:2px 7px;background:#29384c;color:var(--muted)}.badge.live{background:#4a2026;color:var(--live)}
.top{flex:none;display:flex;align-items:center;flex-wrap:wrap;gap:6px;margin:0 0 8px}.k{color:var(--accent);font-size:12px;font-weight:700;letter-spacing:.12em}.ttl{font-weight:700}
.brand{display:flex;align-items:baseline;gap:6px}
.views{margin-left:auto;display:flex;flex-wrap:wrap;gap:6px}
.top.wrapped{justify-content:center}.top.wrapped .brand,.top.wrapped .views{width:100%;justify-content:center;margin-left:0}
.pill{font-size:12px;font-weight:700;padding:3px 10px;border-radius:999px;background:none;border:1px solid var(--line);color:var(--muted)}
.pill.on{border-color:var(--accent);color:var(--accent)}
.ftb{font-size:13px;font-weight:800;letter-spacing:.06em;padding:4px 14px;border-radius:8px;background:#d32f2f;color:#fff;border:1px solid #d32f2f}
.ftb:hover{background:#e53935}
.ftb.active{animation:ftbflash .8s steps(1) infinite}
@keyframes ftbflash{0%{background:#ff1744;border-color:#ffcdd2;box-shadow:0 0 12px 3px rgba(255,23,68,.75)}
 50%{background:#4a1015;border-color:#ff1744;box-shadow:none;color:#ff8a80}}
#modal{position:fixed;inset:0;z-index:5;background:rgba(0,0,0,.65);display:flex;align-items:center;justify-content:center;padding:16px}
.mbox{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;width:100%;max-width:340px}
.mtitle{font-weight:700;font-size:17px;margin-bottom:6px}.mrow{justify-content:flex-end;margin-top:14px}
button.danger{background:#d32f2f;color:#fff}
.sect{display:flex;align-items:center;gap:6px;width:100%;background:none;border-radius:0;padding:0;text-align:left;cursor:pointer}
.sect .arr{display:inline-block;width:12px;font-size:11px;transition:transform .15s}.sect.folded .arr{transform:rotate(-90deg)}
#localtip{flex:none;background:#2a3346;border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin-bottom:8px;font-size:13px}
#localtip code{color:var(--accent);font:inherit;font-weight:700;overflow-wrap:anywhere}
#offline{flex:none;background:#3a1d22;color:var(--bad);border-radius:10px;padding:8px 12px;font-size:14px;margin-bottom:8px}
#app{flex:1;min-height:0;display:flex;flex-direction:column}
.list{flex:0 1 auto;min-height:44px;overflow-y:auto;overscroll-behavior:contain;background:var(--card);border:1px solid var(--line);border-radius:12px;scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.list.more{-webkit-mask-image:linear-gradient(#000 calc(100% - 24px),transparent);mask-image:linear-gradient(#000 calc(100% - 24px),transparent)}
.item{display:flex;align-items:center;gap:10px;width:100%;text-align:left;background:none;border-radius:0;border-bottom:1px solid var(--line);padding:9px 12px;font-weight:600}
.item:last-child{border-bottom:0}.item:hover{background:#22344a}.item:focus-visible{outline:2px solid var(--seltext);outline-offset:-2px}
.ic{width:16px;flex:none;text-align:center;color:var(--muted)}.tag{flex:none;font-size:12px;font-weight:600;color:var(--muted)}
.item.on,.item.on .ic,.item.on .tag{color:var(--accent)}
.item.sel,.item.sel .ic,.item.sel .tag{background:var(--sel);color:var(--seltext)}
.playbar{flex:none;display:flex;align-items:center;gap:8px;margin-top:auto;padding-top:12px}
#pick{font-weight:600}#pick.armed{color:var(--seltext)}
#link.armed{border-color:var(--seltext);box-shadow:0 0 0 1px var(--seltext)}
#toast{position:fixed;left:50%;top:12px;transform:translateX(-50%);background:#0b1220;border:1px solid var(--line);padding:10px 16px;border-radius:12px;opacity:0;transition:opacity .2s;max-width:92%;pointer-events:none;z-index:2}
#toast.show{opacity:1}#toast.bad{color:var(--bad)}
@media (pointer:coarse){.item{padding:13px 14px}button{padding:12px 18px}.pill{padding:6px 12px}.ftb{padding:7px 16px}.sect{padding:4px 0}}
</style></head><body><main>
<div class="top" id="top"><span class="brand"><span class="k">YOUTUBE / OBS</span><span class="ttl">– Remote</span></span><span class="views hidden" id="views"><button type="button" class="ftb" id="ftb" title="Fade to black: OBS fades to black and the channel stops">FTB</button><button type="button" class="pill on" id="showlk" aria-pressed="true" title="Show or hide the link box">Link</button><button type="button" class="pill on" id="showch" aria-pressed="true" title="Show or hide the channel list">Channels</button><button type="button" class="pill on" id="showrc" aria-pressed="true" title="Show or hide the recent list">Recent</button></span></div>
<div id="localtip" class="hidden">This page uses the network address <code id="tiphost"></code>. If it changes, an OBS dock with this address stops working. On this computer use <code id="tipurl"></code> instead (OBS → Docks → Custom Browser Docks…).
 <div class="row" style="margin-top:6px"><button type="button" class="pill on" id="tipcopy">Copy address</button><button type="button" class="pill" id="tipclose">Hide</button></div></div>
<div id="offline" class="hidden">Can’t reach YouTube OBS Server. Retrying…</div>
<div id="pinbox" class="card hidden"><div style="font-weight:700">Enter the PIN</div>
<p class="muted">The PIN is shown in the YouTube OBS Server app on the Connect tab.</p>
<form id="pinform" class="row"><input id="pin" inputmode="numeric" autocomplete="off" placeholder="PIN"><button class="primary">OK</button></form></div>
<div id="nobox" class="card hidden">No route can be changed from the remote yet. In the app, open Routes, edit a route and tick “Switchable”.</div>
<div id="app" class="hidden">
 <div class="now" id="now"><span class="dot" id="dot"></span><div class="grow"><div class="one" style="font-weight:700" id="nowtitle"></div><div class="one muted" id="nowmeta"></div></div><span class="badge" id="nowbadge"></span></div>
 <div class="muted" id="next" style="margin-top:6px"></div>
 <div id="targetwrap"><span class="label">Route</span><select id="target"></select></div>
 <div id="linkwrap" style="flex:none"><span class="label">Play a YouTube link</span>
 <form id="form" class="row"><input id="link" placeholder="Paste YouTube link here" autocomplete="off" autocapitalize="off" spellcheck="false" enterkeyhint="done"></form></div>
 <button type="button" class="label sect" id="chanhead" aria-expanded="true" aria-controls="channels" title="Fold or unfold the list"><span class="arr">▾</span>Channels</button><div class="list" id="channels"></div>
 <button type="button" class="label sect" id="recenthead" aria-expanded="true" aria-controls="recent" title="Fold or unfold the list"><span class="arr">▾</span>Recent</button><div class="list" id="recent"></div>
 <div class="playbar"><div class="grow one muted" id="pick"></div><button type="button" id="clear">Clear</button><button type="button" class="primary" id="go">Play</button></div>
</div><div id="toast"></div>
<div id="modal" class="hidden" role="dialog" aria-modal="true" aria-labelledby="mtitle"><div class="mbox">
 <div class="mtitle" id="mtitle"></div><div class="muted" id="mtext" style="font-size:14px"></div>
 <div class="row mrow"><button type="button" id="mno">Cancel</button><button type="button" id="myes"></button></div></div></div></main>
<script>
(function () {
  // Tap a channel or recent item to select it; it plays only when Play in the bottom bar is pressed.
  var $ = function (id) { return document.getElementById(id); };
  var KEY = 'ytobs_pin', state = null, busy = false, pin = '', lastSig = '', sel = null, items = [];
  // per device (each phone or OBS dock keeps its own): lists hidden with the top buttons or folded with the arrows
  var VIEW_KEY = 'ytobs_remote_view', view = {lkHide: false, chHide: false, chFold: false, rcHide: false, rcFold: false, tipHide: false};
  var counts = {ch: 0, rc: 0};
  try { pin = localStorage.getItem(KEY) || ''; } catch (e) {}
  try {
    var saved = JSON.parse(localStorage.getItem(VIEW_KEY) || '{}');
    Object.keys(view).forEach(function (k) { if (typeof saved[k] === 'boolean') view[k] = saved[k]; });
  } catch (e) {}
  function saveView() { try { localStorage.setItem(VIEW_KEY, JSON.stringify(view)); } catch (e) {} }
  function shown(kind) { return counts[kind] > 0 && !view[kind + 'Hide'] && !view[kind + 'Fold']; }
  function applyView() {
    $('linkwrap').classList.toggle('hidden', view.lkHide);
    $('showlk').classList.toggle('on', !view.lkHide);
    $('showlk').setAttribute('aria-pressed', view.lkHide ? 'false' : 'true');
    [['ch', 'chanhead', 'channels', 'showch'], ['rc', 'recenthead', 'recent', 'showrc']].forEach(function (s) {
      var k = s[0], hide = view[k + 'Hide'], fold = view[k + 'Fold'], head = $(s[1]);
      head.classList.toggle('hidden', !counts[k] || hide);
      head.classList.toggle('folded', fold);
      head.setAttribute('aria-expanded', fold ? 'false' : 'true');
      $(s[2]).classList.toggle('hidden', !shown(k));
      $(s[3]).classList.toggle('on', !hide);
      $(s[3]).setAttribute('aria-pressed', hide ? 'false' : 'true');
      if (shown(k)) fade($(s[2]));
    });
  }
  function localAddress() { return 'http://127.0.0.1:' + (location.port || '80') + '/control'; }
  function copyText(text) {  // works in an OBS dock too, where the clipboard API isn't available over http
    var box = document.createElement('textarea'); box.value = text; box.style.position = 'fixed'; box.style.opacity = '0';
    document.body.appendChild(box); box.select();
    var ok = false; try { ok = document.execCommand('copy'); } catch (e) {}
    document.body.removeChild(box);
    toast(ok ? 'Copied: ' + text : 'Select the address and copy it: ' + text, !ok);
  }
  function savePin(v) { pin = v; try { v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY); } catch (e) {} }
  function toast(msg, bad) {
    var t = $('toast'); t.textContent = msg; t.className = 'show' + (bad ? ' bad' : '');
    clearTimeout(toast.timer); toast.timer = setTimeout(function () { t.className = bad ? 'bad' : ''; }, 3800);
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function target() { return $('target').value; }
  function current() { var p = target(); return state.routes.filter(function (x) { return x.path === p; })[0]; }
  function isOn(it) { var r = current(); return !!r && !r.black && r.type === it.type && r.source === it.source; }
  // a small pop-up drawn in the page (an OBS dock may not show the browser's own confirm box)
  var modalYes = null;
  function ask(title, text, yesText, danger, onYes) {
    $('mtitle').textContent = title; $('mtext').textContent = text;
    $('myes').textContent = yesText; $('myes').className = danger ? 'danger' : 'primary';
    modalYes = onYes; $('modal').classList.remove('hidden'); $('mno').focus();
  }
  function closeModal() { modalYes = null; $('modal').classList.add('hidden'); }
  // FTB (fade to black): OBS fades to black and the channel stops; pressed again, it plays again
  function ftb() {
    var r = state && current();
    if (!r || busy) return;
    var what = (r.title || r.source) + ' on ' + r.path;
    if (!r.black) {
      ask('Fade to black?', 'OBS fades to a black screen and ' + what + ' stops: no picture and no sound. ' +
          'Press FTB again to bring it back.', 'Fade to black', true, function () { send({black: true}); });
    } else {
      ask('End fade to black?', what + ' plays again in OBS.', 'Play again', false, function () { send({black: false}); });
    }
  }
  function fitTop() {  // when the title and the buttons need two lines, center both
    var top = $('top'); top.classList.remove('wrapped');
    if (!$('views').classList.contains('hidden') && $('views').offsetTop > top.querySelector('.brand').offsetTop + 4) top.classList.add('wrapped');
  }
  function fade(box) { box.classList.toggle('more', box.scrollTop + box.clientHeight < box.scrollHeight - 2); }
  function fill(box, list) {
    var top = box.scrollTop, focused = document.activeElement && document.activeElement.getAttribute('data-key');
    box.innerHTML = '';
    list.forEach(function (it) {
      var on = isOn(it), picked = !!sel && sel.key === it.key;
      var b = el('button', 'item' + (on ? ' on' : '') + (picked ? ' sel' : ''));
      b.type = 'button'; b.setAttribute('data-key', it.key); b.setAttribute('aria-pressed', picked ? 'true' : 'false');
      b.appendChild(el('span', 'ic', picked ? '✓' : on ? '●' : '▷'));
      var name = el('span', 'grow one', it.name); name.title = it.name; b.appendChild(name);
      if (on) b.appendChild(el('span', 'tag', 'On air')); else if (it.sub) b.appendChild(el('span', 'tag', it.sub));
      b.onclick = function () { choose(it); };
      box.appendChild(b);
      if (focused === it.key) { try { b.focus({preventScroll: true}); } catch (e) { b.focus(); } }
    });
    box.scrollTop = top; fade(box);
  }
  function updateBar() {
    var pick = $('pick'), go = $('go');
    $('clear').classList.toggle('hidden', !sel);
    if (!sel) { pick.textContent = 'Select, then press Play'; pick.className = 'grow one muted'; go.disabled = true; go.textContent = 'Play'; return; }
    var on = isOn(sel);
    pick.textContent = (on ? 'Already playing: ' : 'Next: ') + sel.name; pick.title = sel.name;
    pick.className = 'grow one' + (on ? ' muted' : ' armed');
    go.disabled = busy || on; go.textContent = busy ? 'Playing…' : 'Play';
  }
  function render() {
    var routes = state.routes, sw = routes.filter(function (r) { return r.switchable; });
    var locked = state.pinRequired && !pin;
    $('pinbox').classList.toggle('hidden', !locked);
    $('nobox').classList.toggle('hidden', locked || sw.length > 0);
    $('app').classList.toggle('hidden', locked || sw.length === 0);
    $('views').classList.toggle('hidden', locked || sw.length === 0);
    fitTop();
    var viaNetwork = !!state.sameComputer && ['127.0.0.1', 'localhost'].indexOf(location.hostname) < 0;
    $('localtip').classList.toggle('hidden', !viaNetwork || view.tipHide);
    if (viaNetwork) { $('tiphost').textContent = location.host; $('tipurl').textContent = localAddress(); }
    if (locked || !sw.length) return;
    var box = $('target'), chosen = box.value, opts = JSON.stringify(sw.map(function (r) { return [r.path, r.name]; }));
    if (box.getAttribute('data-sig') !== opts) {
      box.innerHTML = '';
      sw.forEach(function (r) { var o = el('option', '', r.name + '  (' + r.path + ')'); o.value = r.path; box.appendChild(o); });
      box.setAttribute('data-sig', opts);
    }
    if (!sw.some(function (r) { return r.path === chosen; })) {
      chosen = sw.some(function (r) { return r.path === '/youtubelink'; }) ? '/youtubelink' : sw[0].path;
    }
    box.value = chosen;
    $('targetwrap').classList.toggle('hidden', sw.length < 2);
    var r = current();
    $('nowtitle').textContent = r.black ? 'Faded to black' : r.title || r.source;
    $('nowmeta').textContent = (r.black ? 'Stopped: ' + (r.title || r.source) : r.typeLabel) + ' · ' + r.path;
    $('now').title = 'OBS browser source for this route: ' + location.protocol + '//' + location.host + r.path;
    $('nowbadge').textContent = r.black ? 'FTB' : r.type === 'channel' ? 'Live' : r.typeLabel;
    $('nowbadge').className = 'badge' + (r.black || r.type === 'channel' ? ' live' : '');
    $('ftb').classList.toggle('active', !!r.black);
    $('ftb').setAttribute('aria-pressed', r.black ? 'true' : 'false');
    $('ftb').title = r.black ? 'Faded to black. Press to play again.' : 'Fade to black: OBS fades to black and the channel stops';
    $('next').textContent = state.next ? 'Next scheduled change: ' + state.next : '';
    $('next').classList.toggle('hidden', !state.next);
    var chans = routes.filter(function (x) { return x.type === 'channel' && !x.switchable && !x.hidden; }).map(function (c) {
      return {key: 'ch:' + c.path, name: c.name, type: 'channel', source: c.source, sub: '', body: {channel: c.path}};
    });
    var recent = state.recent.map(function (i) {
      return {key: 'rc:' + i.type + ':' + i.source, name: i.title || i.source, type: i.type, source: i.source,
              sub: i.typeLabel, body: {link: i.source}};
    });
    items = chans.concat(recent);
    if (sel && sel.key !== 'link' && !items.some(function (it) { return it.key === sel.key; })) sel = null;  // gone
    $('link').classList.toggle('armed', !!sel && sel.key === 'link');
    var sig = JSON.stringify([chans, recent, r.type, r.source, !!r.black, sel && sel.key]);
    if (sig !== lastSig) { lastSig = sig; fill($('channels'), chans); fill($('recent'), recent); }
    counts = {ch: chans.length, rc: recent.length};
    applyView();
    updateBar();
  }
  function choose(it) { sel = sel && sel.key === it.key ? null : it; render(); }
  function clearSel() { if (sel) { sel = null; render(); } }
  function setOnline(ok) { $('offline').classList.toggle('hidden', ok); $('dot').classList.toggle('off', !ok); }
  function load() {
    fetch('/api/state', {cache: 'no-store'}).then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
      .then(function (d) { state = d; setOnline(true); render(); })
      .catch(function () { setOnline(false); });
  }
  function post(url, body) {
    body.pin = pin;
    return fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})
      .then(function (r) { return r.json().then(function (d) { return {status: r.status, ok: r.ok, data: d}; }); });
  }
  function send(body, done) {
    if (busy) return; busy = true; updateBar();
    body.path = target();
    if (body.link) toast('Working…');
    post('/api/play', body).then(function (x) {
      if (x.status === 403 && x.data.pinRequired) { savePin(''); lastSig = ''; toast(x.data.error, true); return; }
      if (!x.ok) { toast(x.data.error || 'Something went wrong.', true); return; }
      state = x.data.state; if (done) done(); toast(x.data.message);
    }).catch(function () { toast('Can’t reach the server. Is it running?', true); })
      .then(function () { busy = false; if (state) render(); });
  }
  function playSelected() {
    if (!sel || busy || isOn(sel)) return;
    var it = sel;
    send(JSON.parse(JSON.stringify(it.body)), function () {
      if (sel && sel.key === it.key) sel = null;
      if (it.key === 'link') $('link').value = '';
    });
  }
  $('go').onclick = playSelected;
  $('clear').onclick = clearSel;
  $('chanhead').onclick = function () { view.chFold = !view.chFold; saveView(); applyView(); };
  $('recenthead').onclick = function () { view.rcFold = !view.rcFold; saveView(); applyView(); };
  $('ftb').onclick = ftb;
  $('mno').onclick = closeModal;
  $('myes').onclick = function () { var go = modalYes; closeModal(); if (go) go(); };
  $('modal').onclick = function (e) { if (e.target === $('modal')) closeModal(); };  // a tap outside the box cancels
  $('showlk').onclick = function () { view.lkHide = !view.lkHide; saveView(); applyView(); };
  $('showch').onclick = function () { view.chHide = !view.chHide; if (!view.chHide) view.chFold = false; saveView(); applyView(); };
  $('showrc').onclick = function () { view.rcHide = !view.rcHide; if (!view.rcHide) view.rcFold = false; saveView(); applyView(); };
  $('tipcopy').onclick = function () { copyText(localAddress()); };
  $('tipclose').onclick = function () { view.tipHide = true; saveView(); $('localtip').classList.add('hidden'); };
  ['channels', 'recent'].forEach(function (id) { $(id).addEventListener('scroll', function () { fade($(id)); }); });
  window.addEventListener('resize', function () { fade($('channels')); fade($('recent')); fitTop(); });
  document.addEventListener('keydown', function (e) {
    if (!$('modal').classList.contains('hidden')) {  // the pop-up takes the keys: Esc cancels, Enter on a button presses it
      if (e.key === 'Escape') { e.preventDefault(); closeModal(); }
      return;
    }
    var t = e.target, tag = (t.tagName || '').toLowerCase(), row = t.getAttribute && t.getAttribute('data-key');
    if (!state || tag === 'input' || tag === 'select' || tag === 'textarea' || $('app').classList.contains('hidden')) return;
    if (tag === 'button' && !row) return;  // Clear, Play and the link button keep their own Enter
    if (e.key === 'Escape') { clearSel(); return; }
    if (e.key === 'Enter' && sel && (!row || row === sel.key)) { e.preventDefault(); playSelected(); return; }
    var visible = items.filter(function (it) { return shown(it.key.indexOf('ch:') === 0 ? 'ch' : 'rc'); });
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && visible.length) {
      e.preventDefault();
      var i = -1;
      visible.forEach(function (it, n) { if (sel && it.key === sel.key) i = n; });
      i = e.key === 'ArrowDown' ? Math.min(i + 1, visible.length - 1) : Math.max(i - 1, 0);
      sel = visible[i]; render();
      [].forEach.call(document.querySelectorAll('.item'), function (b) {
        if (b.getAttribute('data-key') === sel.key) { b.focus(); b.scrollIntoView({block: 'nearest'}); }
      });
    }
  });
  // the link box has no Play of its own: a pasted link becomes the selection, and the one Play in the bar plays it
  function pickLink() {
    var v = $('link').value.trim();
    if (v) sel = {key: 'link', name: 'YouTube link: ' + v, type: 'link', source: v, body: {link: v}};
    else if (sel && sel.key === 'link') sel = null;
    render();
  }
  $('link').addEventListener('input', pickLink);
  ['focus', 'click'].forEach(function (ev) {  // back to the link after picking a channel
    $('link').addEventListener(ev, function () { if ($('link').value.trim() && !(sel && sel.key === 'link')) pickLink(); });
  });
  $('form').onsubmit = function (e) {  // Enter in the box only selects the link
    e.preventDefault();
    if ($('link').value.trim()) pickLink(); else toast('Paste a YouTube link first.', true);
  };
  $('target').onchange = function () { lastSig = ''; render(); };
  $('pinform').onsubmit = function (e) {
    e.preventDefault(); var v = $('pin').value.trim(); if (!v) return;
    pin = v;
    post('/api/pin', {}).then(function (x) {
      if (x.ok) { savePin(v); $('pin').value = ''; lastSig = ''; render(); toast('Unlocked'); }
      else { pin = ''; toast(x.data.error || 'That PIN is not correct.', true); }
    }).catch(function () { pin = ''; toast('Can’t reach the server.', true); });
  };
  load();
  setInterval(function () { if (!busy && document.visibilityState !== 'hidden') load(); }, 5000);
})();
</script></body></html>"""


# The full control page (/admin): everything the app window can change except the port and network access (which
# would cut the page off) and things that only concern the app window itself. On other devices it needs the admin PIN.
ADMIN_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#101827"><title>YouTube OBS Full control</title><link rel="icon" href="/icon.png">
<style>
:root{--bg:#101827;--card:#1b293b;--card2:#22344a;--line:#2b3c52;--text:#f2f6fc;--muted:#9badc4;--accent:#59d2b0;--live:#ff7a6e;--bad:#ffaaa0}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-tap-highlight-color:transparent}
main{max-width:860px;margin:0 auto;padding:12px 14px 48px}
.top{display:flex;align-items:baseline;gap:6px;flex-wrap:wrap}.k{color:var(--accent);font-size:12px;font-weight:700;letter-spacing:.12em}.ttl{font-weight:700}
.who{margin-left:auto;display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--accent);flex:none;align-self:center}.dot.off{background:var(--bad)}
.tabs{position:sticky;top:0;z-index:2;background:var(--bg);display:flex;gap:6px;padding:10px 0;overflow-x:auto;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tabs button{flex:1 1 auto;padding:9px 8px;background:var(--card);color:var(--muted);white-space:nowrap}.tabs button.on{background:var(--accent);color:#09231c}
.label{display:block;color:var(--muted);font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin:18px 0 6px}
.card{background:var(--card);border-radius:12px;padding:12px}
input,select{width:100%;font:inherit;color:var(--text);background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 11px}
.editor input,.editor select{background:var(--bg)}
button{font:inherit;font-weight:700;border:0;border-radius:10px;padding:9px 14px;background:#29384c;color:var(--text);cursor:pointer}
button.primary{background:var(--accent);color:#09231c}button.danger{color:var(--bad)}button.small{padding:6px 10px;font-size:13px}
button:disabled{opacity:.45;cursor:default}
.row{display:flex;gap:8px;align-items:center}.row>.grow{flex:1;min-width:0}.wrap{flex-wrap:wrap}
.muted{color:var(--muted);font-size:13px}.one{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.hidden{display:none!important}
.badge{flex:none;font-size:12px;font-weight:700;border-radius:6px;padding:2px 7px;background:#29384c;color:var(--muted)}
.badge.live{background:#4a2026;color:var(--live)}.badge.ok{color:var(--accent)}
.list{background:var(--card);border-radius:12px;border:1px solid var(--line)}
.li{display:flex;align-items:center;gap:10px;padding:10px 12px;border-bottom:1px solid var(--line);flex-wrap:wrap}.li:last-child{border-bottom:0}
.li .main{flex:1;min-width:170px}.li .acts{display:flex;gap:6px;flex-wrap:wrap}.li.off .main,.li.off .time{opacity:.5}
.time{font-weight:700;font-size:18px;min-width:58px}
.editor{background:var(--card2);border:1px solid var(--line);border-radius:12px;padding:12px;margin:10px 0}
.f{display:block;margin:10px 0 4px;color:var(--muted);font-size:13px;font-weight:600}
.check{display:flex;align-items:center;gap:8px;margin:7px 0}.check input{width:18px;height:18px;margin:0;accent-color:var(--accent);flex:none}
.days{display:flex;gap:6px;flex-wrap:wrap}.days label{display:flex;align-items:center;gap:5px;background:var(--bg);border-radius:8px;padding:5px 9px;font-size:14px}
.days input{width:16px;height:16px;margin:0;accent-color:var(--accent)}
.err{color:var(--bad);font-size:14px;margin-top:8px;min-height:1.2em}
#offline{background:#3a1d22;color:var(--bad);border-radius:10px;padding:8px 12px;margin-top:10px}
#toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);background:#0b1220;border:1px solid var(--line);padding:10px 16px;border-radius:12px;opacity:0;transition:opacity .2s;max-width:92%;pointer-events:none;z-index:3}
#toast.show{opacity:1}#toast.bad{color:var(--bad)}
.links div{margin:4px 0;overflow-wrap:anywhere}
.ftb{font-weight:800;letter-spacing:.06em;padding:8px 18px;border-radius:8px;background:#d32f2f;color:#fff;border:1px solid #d32f2f}
.ftb.active{animation:ftbflash .8s steps(1) infinite}
@keyframes ftbflash{0%{background:#ff1744;border-color:#ffcdd2;box-shadow:0 0 12px 3px rgba(255,23,68,.75)}
 50%{background:#4a1015;border-color:#ff1744;box-shadow:none;color:#ff8a80}}
@media (pointer:coarse){button{padding:11px 16px}button.small{padding:9px 12px}}
</style></head><body><main>
<div class="top"><span class="k">YOUTUBE / OBS</span><span class="ttl">– Full control</span>
 <span class="who"><span class="dot" id="dot"></span><span id="who"></span></span></div>
<div id="offline" class="hidden">Can’t reach YouTube OBS Server. Retrying…</div>
<div id="pinbox" class="card hidden" style="margin-top:14px"><div style="font-weight:700">Enter the admin PIN</div>
 <p class="muted">The admin PIN is set in the YouTube OBS Server app (Settings → Server → Admin PIN). It is not the remote PIN.</p>
 <form id="pinform" class="row"><input id="pin" class="grow" autocomplete="off" placeholder="Admin PIN"><button class="primary">OK</button></form></div>
<div id="blocked" class="card hidden" style="margin-top:14px"></div>
<div id="app" class="hidden">
 <nav class="tabs" id="tabs"><button type="button" data-tab="now">Play</button><button type="button" data-tab="routes">Routes</button><button type="button" data-tab="schedule">Schedule</button><button type="button" data-tab="settings">Settings</button></nav>

 <section id="tab-now">
  <div id="targetwrap"><span class="label" style="margin-top:4px">Route</span><select id="target"></select></div>
  <span class="label">Now playing</span>
  <div class="card row"><div class="grow"><div class="one" style="font-weight:700" id="nowtitle"></div><div class="one muted" id="nowmeta"></div></div><span class="badge" id="nowbadge"></span></div>
  <div class="muted" id="nownext" style="margin-top:6px"></div>
  <div style="margin-top:8px"><button class="ftb" type="button" id="blackadmin" title="Fade to black: OBS fades to black and the channel stops">FTB</button></div>
  <span class="label">Play a YouTube link</span>
  <form id="linkform" class="row"><input id="link" class="grow" placeholder="Paste YouTube link here" autocomplete="off" autocapitalize="off" spellcheck="false"><button class="primary">Play</button></form>
  <span class="label">Play a channel live</span>
  <div class="row"><select id="chanpick" class="grow"></select><button class="primary" type="button" id="chanplay">Play</button></div>
  <span class="label">Recent</span>
  <div class="row"><select id="recentpick" class="grow"></select><button class="primary" type="button" id="recentplay">Play</button></div>
  <div style="margin-top:8px"><button class="small" type="button" id="recentclear">Clear recent list</button></div>
 </section>

 <section id="tab-routes" class="hidden">
  <div class="row" style="margin-top:4px"><div class="grow muted">Each route is a web address OBS can show. Switchable routes can be changed from the remote and the schedule.</div><button class="primary" type="button" id="routeadd">Add route</button></div>
  <div class="editor hidden" id="routeedit">
   <div style="font-weight:700" id="routeedittitle"></div>
   <label class="f" for="r_name">Name</label><input id="r_name" placeholder="TV Peace of Mind">
   <label class="f" for="r_path">Path (the end of the OBS address)</label><input id="r_path" placeholder="/peace" autocapitalize="off" spellcheck="false">
   <label class="f">Plays</label>
   <label class="check"><input type="radio" name="r_mode" id="r_live"> Channel live</label>
   <label class="check"><input type="radio" name="r_mode" id="r_linkmode"> A video or playlist</label>
   <label class="f" for="r_link" id="r_linklabel">Channel</label><input id="r_link" autocapitalize="off" spellcheck="false">
   <label class="check"><input type="checkbox" id="r_switch"> Switchable (change it from the remote, the app and the schedule)</label>
   <div class="err" id="r_err"></div>
   <div class="row"><button class="primary" type="button" id="r_save">Save</button><button type="button" id="r_cancel">Cancel</button></div>
  </div>
  <div class="list" id="routelist" style="margin-top:10px"></div>
 </section>

 <section id="tab-schedule" class="hidden">
  <label class="check" style="margin-top:4px"><input type="checkbox" id="s_on"> Use the schedule</label>
  <label class="check"><input type="checkbox" id="s_catch"> When the app starts, switch to what is scheduled for now</label>
  <div class="row" style="margin-top:8px"><div class="grow muted" id="s_next"></div><button class="primary" type="button" id="entryadd">Add item</button></div>
  <div class="editor hidden" id="entryedit">
   <div style="font-weight:700" id="entryedittitle"></div>
   <label class="f" for="e_time">Time (24-hour clock)</label><input type="time" id="e_time" style="max-width:170px">
   <label class="f">Days</label><div class="days" id="e_days"></div>
   <div class="row wrap" style="margin-top:6px"><button class="small" type="button" data-days="0123456">Every day</button><button class="small" type="button" data-days="01234">Mon–Fri</button><button class="small" type="button" data-days="56">Sat–Sun</button></div>
   <label class="f" for="e_route">Route to switch</label><select id="e_route"></select>
   <label class="f">Play</label>
   <label class="check"><input type="radio" name="e_mode" id="e_modech"> A channel live</label>
   <select id="e_chan"></select>
   <label class="check" style="margin-top:10px"><input type="radio" name="e_mode" id="e_modelink"> A YouTube link</label>
   <input id="e_link" placeholder="Paste YouTube link here" autocapitalize="off" spellcheck="false">
   <label class="check" style="margin-top:10px"><input type="checkbox" id="e_on"> On</label>
   <div class="err" id="e_err"></div>
   <div class="row"><button class="primary" type="button" id="e_save">Save</button><button type="button" id="e_cancel">Cancel</button></div>
  </div>
  <div class="list" id="entrylist" style="margin-top:10px"></div>
  <div id="historywrap"><span class="label">Recent schedule changes</span><div class="muted" id="history"></div></div>
 </section>

 <section id="tab-settings" class="hidden">
  <span class="label" style="margin-top:4px">Player</span>
  <div class="card"><div id="playeropts"></div>
   <label class="f" for="quality">Video quality</label><select id="quality"></select>
   <div class="muted" style="margin-top:6px">OBS reloads its sources a few seconds after the quality changes.</div></div>
  <span class="label">When the app starts</span>
  <div class="card"><label class="check"><input type="checkbox" id="s_ftb"> Start in FTB (fade to black): nothing plays until you choose</label>
   <div class="muted">Switchable routes start faded to black, and the schedule doesn't catch up at that start. Not after an update.</div></div>
  <span class="label">Remote PIN</span>
  <div class="card"><div class="row"><input id="remotepin" class="grow" autocomplete="off" placeholder="No PIN"><button type="button" id="remotepinnew">New</button><button class="primary" type="button" id="remotepinsave">Save</button></div>
   <div class="muted" style="margin-top:6px">4–12 letters or numbers, asked by the remote on phones and other devices. Empty = no PIN.</div></div>
  <span class="label">Admin PIN (this page)</span>
  <div class="card"><div class="row"><input id="adminpin" class="grow" autocomplete="off"><button class="primary" type="button" id="adminpinsave">Save</button></div>
   <div class="muted" id="adminpinnote" style="margin-top:6px"></div>
   <div style="margin-top:8px"><button class="small danger" type="button" id="adminpinclear">Remove admin PIN</button></div></div>
  <span class="label">Updates</span>
  <div class="card"><label class="check"><input type="checkbox" id="u_check"> Check for a new version once a day</label>
   <label class="check"><input type="checkbox" id="u_auto"> Install new versions automatically at 03:00</label></div>
  <span class="label">Server</span>
  <div class="card"><div id="serverinfo"></div><div class="links muted" id="links"></div>
   <div class="muted" style="margin-top:6px">The port and network access are changed in the app on the computer that runs it.</div></div>
 </section>
</div><div id="toast"></div></main>
<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var KEY = 'ytobs_admin_pin', pin = '', state = null, busy = false, tab = 'now', sigs = {};
  var editingRoute = null, editingEntry = null;  // what the open editor changes ('' = new); null = closed
  var DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  var PLAYER = [['autoplay', 'Play automatically'], ['muted', 'Start muted'], ['controls', 'Show player controls'],
                ['loop', 'Loop videos and playlists'], ['captions', 'Show captions when available'],
                ['auto_update', 'Update OBS automatically when a route changes']];
  try { pin = localStorage.getItem(KEY) || ''; tab = localStorage.getItem('ytobs_admin_tab') || 'now'; } catch (e) {}
  function savePin(v) { pin = v; try { v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY); } catch (e) {} }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(text, cls, fn, disabled) { var b = el('button', cls, text); b.type = 'button'; b.onclick = fn; b.disabled = !!disabled; return b; }
  function toast(msg, bad) {
    var t = $('toast'); t.textContent = msg; t.className = 'show' + (bad ? ' bad' : '');
    clearTimeout(toast.timer); toast.timer = setTimeout(function () { t.className = bad ? 'bad' : ''; }, 4000);
  }
  function changed(name, value) { var s = JSON.stringify(value); if (sigs[name] === s) return false; sigs[name] = s; return true; }
  function fillSelect(sel, options, keep) {  // options: [[value, label]]; keeps the chosen value when it still exists
    var want = keep != null ? keep : sel.value, sig = JSON.stringify(options);
    if (sel.getAttribute('data-sig') !== sig) {
      sel.innerHTML = '';
      options.forEach(function (o) { var e = el('option', '', o[1]); e.value = o[0]; sel.appendChild(e); });
      sel.setAttribute('data-sig', sig);
    }
    if (options.some(function (o) { return o[0] === want; })) sel.value = want;
  }
  function api(path, body) {
    var opts = {cache: 'no-store', headers: {'X-YTOBS': '1', 'X-Admin-Pin': pin}};
    if (body) { opts.method = 'POST'; opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(path, opts).then(function (r) { return r.json().then(function (d) { return {status: r.status, ok: r.ok, data: d}; }); });
  }
  function setOnline(ok) { $('offline').classList.toggle('hidden', ok); $('dot').classList.toggle('off', !ok); }
  function gate(x) {  // a refusal (PIN needed, or not allowed from here): show why; true when handled
    if (x.status !== 403 || !('adminPinRequired' in x.data)) return false;
    state = null; sigs = {}; $('app').classList.add('hidden');
    if (x.data.adminPinRequired) {
      $('blocked').classList.add('hidden'); $('pinbox').classList.remove('hidden');
      if (pin) { savePin(''); toast(x.data.error, true); }
    } else {
      $('pinbox').classList.add('hidden'); $('blocked').textContent = x.data.error; $('blocked').classList.remove('hidden');
    }
    return true;
  }
  function load() {
    api('/api/admin/state').then(function (x) {
      setOnline(true);
      if (gate(x)) return;
      if (!x.ok) { toast(x.data.error || 'Something went wrong.', true); return; }
      state = x.data; render();
    }).catch(function () { setOnline(false); });
  }
  function act(action, body, done) {
    if (busy) { toast('One moment…'); return; }
    busy = true;
    api('/api/admin/' + action, body || {}).then(function (x) {
      if (gate(x)) return;
      if (!x.ok) { var problem = x.data.error || 'Something went wrong.'; if (done) done(problem); else toast(problem, true); return; }
      if (x.data.state) state = x.data.state;
      if (done) done(null);
      toast(x.data.message || 'Saved'); render();
    }).catch(function () { toast('Can’t reach the server. Is it running?', true); })
      .then(function () { busy = false; });
  }
  function switchable() { return state.routes.filter(function (r) { return r.switchable; }); }
  // the channel lists leave out hidden channels, except the one a schedule item being edited uses (also)
  function channels(also) { return state.routes.filter(function (r) { return r.type === 'channel' && !r.switchable && (!r.hidden || r.source === also); }); }
  function canHide(r) { return r.hidden || (r.type === 'channel' && !r.switchable); }
  function defaultRoute() { var sw = switchable(); return sw.some(function (r) { return r.path === '/youtubelink'; }) ? '/youtubelink' : (sw[0] || {}).path; }
  function obsUrl(path) { return location.protocol + '//' + location.host + path; }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast('Copied: ' + text); }, function () { window.prompt('Copy this address:', text); });
    } else window.prompt('Copy this address:', text);
  }

  function render() {
    if (!state) return;
    $('pinbox').classList.add('hidden'); $('blocked').classList.add('hidden'); $('app').classList.remove('hidden');
    $('who').textContent = (state.local ? 'This computer' : 'Admin') + ' · v' + state.version;
    renderTabs(); renderNow(); renderRoutes(); renderSchedule(); renderSettings();
  }
  function renderTabs() {
    [].forEach.call($('tabs').children, function (b) { b.classList.toggle('on', b.getAttribute('data-tab') === tab); });
    ['now', 'routes', 'schedule', 'settings'].forEach(function (t) { $('tab-' + t).classList.toggle('hidden', t !== tab); });
  }
  function target() { return $('target').value; }
  function renderNow() {
    var sw = switchable();
    fillSelect($('target'), sw.map(function (r) { return [r.path, r.name + '  (' + r.path + ')']; }), target() || defaultRoute());
    $('targetwrap').classList.toggle('hidden', sw.length < 2);
    var r = sw.filter(function (x) { return x.path === target(); })[0];
    ['link', 'chanplay', 'recentplay', 'blackadmin'].forEach(function (id) { $(id).disabled = !r; });
    if (!r) { $('nowtitle').textContent = 'No switchable route yet'; $('nowmeta').textContent = 'In Routes, edit a route and tick Switchable.'; $('nowbadge').textContent = ''; }
    else {
      $('nowtitle').textContent = r.black ? 'Faded to black' : r.title || r.source;
      $('nowmeta').textContent = (r.black ? 'Stopped: ' + (r.title || r.source) : r.typeLabel) + ' · ' + r.path;
      $('nowbadge').textContent = r.black ? 'FTB' : r.type === 'channel' ? 'Live' : r.typeLabel;
      $('nowbadge').className = 'badge' + (r.black || r.type === 'channel' ? ' live' : '');
    }
    $('blackadmin').classList.toggle('active', !!(r && r.black));  // flashes while faded to black
    $('nownext').textContent = state.scheduleEnabled && state.next ? 'Next scheduled change: ' + state.next : '';
    fillSelect($('chanpick'), channels().map(function (c) {
      return [c.path, c.name + (r && r.type === 'channel' && r.source === c.source ? '  · on air' : '')];
    }));
    fillSelect($('recentpick'), state.recent.map(function (i) { return [i.source, (i.title || i.source) + '  · ' + i.typeLabel]; }));
    $('recentclear').disabled = !state.recent.length;
  }
  function renderRoutes() {
    if (!changed('routes', state.routes)) return;
    var list = $('routelist'); list.innerHTML = '';
    state.routes.forEach(function (r, i) {
      var li = el('div', 'li'), main = el('div', 'main'), name = el('div', 'one', r.name);
      name.style.fontWeight = '700'; main.appendChild(name);
      main.appendChild(el('div', 'muted one', r.path + ' · ' + r.typeLabel + (r.title && r.title !== r.name ? ' · ' + r.title : '')));
      li.appendChild(main);
      if (r.switchable) li.appendChild(el('span', 'badge ok', 'Switchable'));
      if (r.hidden) li.appendChild(el('span', 'badge', 'Hidden'));
      var acts = el('div', 'acts');
      if (canHide(r)) {
        var hide = button(r.hidden ? 'Show' : 'Hide', 'small', function () { act('route-hide', {path: r.path, hidden: !r.hidden}); });
        hide.title = r.hidden ? 'Show this channel in the channel lists again (phone remote, Play, schedule)'
                              : 'Leave this channel out of the channel lists (phone remote, Play, schedule). Its OBS address keeps working.';
        acts.appendChild(hide);
      }
      acts.appendChild(button('↑', 'small', function () { act('route-move', {path: r.path, step: -1}); }, i === 0));
      acts.appendChild(button('↓', 'small', function () { act('route-move', {path: r.path, step: 1}); }, i === state.routes.length - 1));
      acts.appendChild(button('Copy OBS URL', 'small', function () { copy(obsUrl(r.path)); }));
      acts.appendChild(button('Edit', 'small', function () { openRoute(r); }));
      acts.appendChild(button('Delete', 'small danger', function () {
        if (confirm('Delete the route ' + r.path + '? OBS sources that use it will stop working.')) act('route-delete', {path: r.path});
      }));
      li.appendChild(acts); list.appendChild(li);
    });
    if (!state.routes.length) list.appendChild(el('div', 'li muted', 'No routes yet. Press Add route.'));
  }
  function openRoute(r) {
    editingRoute = r ? r.path : '';
    $('routeedittitle').textContent = r ? 'Edit ' + r.path : 'Add a route';
    $('r_name').value = r ? r.name : ''; $('r_path').value = r ? r.path : ''; $('r_link').value = r ? r.source : '';
    $('r_switch').checked = !!(r && r.switchable); $('r_err').textContent = '';
    var live = !r || r.type === 'channel';
    $('r_live').checked = live; $('r_linkmode').checked = !live; routeMode();
    $('routeedit').classList.remove('hidden'); $('r_name').focus();
  }
  function routeMode() {
    var live = $('r_live').checked;
    $('r_linklabel').textContent = live ? 'Channel: @handle, channel link or ID, or any video of the channel (it plays what the channel has live)'
                                        : 'Video or playlist link, or its ID';
    $('r_link').placeholder = live ? '@channelname or a link' : 'Paste YouTube link here';
  }
  function closeRoute() { editingRoute = null; $('routeedit').classList.add('hidden'); }
  function renderSchedule() {
    $('s_on').checked = state.scheduleEnabled; $('s_catch').checked = state.scheduleCatchUp;
    $('s_next').textContent = !state.scheduleEnabled ? 'The schedule is off.' : state.next ? 'Next: ' + state.next : 'Nothing scheduled yet.';
    $('entryadd').disabled = !switchable().length;
    if (changed('schedule', [state.schedule, state.routes])) {
      var list = $('entrylist'); list.innerHTML = '';
      state.schedule.forEach(function (e) {
        var li = el('div', 'li' + (e.enabled ? '' : ' off')), main = el('div', 'main'), what = el('div', 'one', e.title || e.source);
        li.appendChild(el('div', 'time', e.time));
        what.style.fontWeight = '700'; main.appendChild(what);
        main.appendChild(el('div', 'muted one', e.daysLabel + ' · ' + e.typeLabel + ' on ' + e.path));
        li.appendChild(main);
        var acts = el('div', 'acts');
        acts.appendChild(button(e.enabled ? 'On' : 'Off', 'small' + (e.enabled ? ' primary' : ''), function () { act('schedule-enable', {id: e.id, enabled: !e.enabled}); }));
        acts.appendChild(button('Play now', 'small', function () {
          if (confirm('Play ' + (e.title || e.source) + ' on ' + e.path + ' now?')) act('schedule-play', {id: e.id});
        }));
        acts.appendChild(button('Edit', 'small', function () { openEntry(e); }));
        acts.appendChild(button('Delete', 'small danger', function () { if (confirm('Delete the ' + e.time + ' schedule item?')) act('schedule-delete', {id: e.id}); }));
        li.appendChild(acts); list.appendChild(li);
      });
      if (!state.schedule.length) list.appendChild(el('div', 'li muted', 'No schedule items yet. Press Add item.'));
    }
    if (changed('history', state.history)) {
      $('history').innerHTML = '';
      state.history.forEach(function (h) { $('history').appendChild(el('div', '', h)); });
      $('historywrap').classList.toggle('hidden', !state.history.length);
    }
  }
  function dayBoxes() { return [].slice.call($('e_days').querySelectorAll('input')); }
  function openEntry(e) {
    var chans = channels(e && e.type === 'channel' ? e.source : null),
        match = e && e.type === 'channel' ? chans.filter(function (c) { return c.source === e.source; })[0] : null;
    editingEntry = e ? e.id : '';
    $('entryedittitle').textContent = e ? 'Edit the ' + e.time + ' item' : 'Add a schedule item';
    $('e_time').value = e ? e.time : '06:30';
    dayBoxes().forEach(function (c, i) { c.checked = e ? e.days.indexOf(i) >= 0 : true; });
    fillSelect($('e_route'), switchable().map(function (r) { return [r.path, r.name + '  (' + r.path + ')']; }), e ? e.path : defaultRoute());
    fillSelect($('e_chan'), chans.map(function (c) { return [c.path, c.name]; }), match ? match.path : null);
    var useChannel = e ? !!match : chans.length > 0;
    $('e_modech').checked = useChannel; $('e_modelink').checked = !useChannel;
    $('e_link').value = e && !match ? e.source : '';
    $('e_on').checked = e ? e.enabled : true; $('e_err').textContent = '';
    $('entryedit').classList.remove('hidden');
  }
  function closeEntry() { editingEntry = null; $('entryedit').classList.add('hidden'); }
  function renderSettings() {
    var box = $('playeropts');
    if (!box.children.length) {
      PLAYER.forEach(function (p) {
        var label = el('label', 'check'), c = el('input');
        c.type = 'checkbox'; c.id = 'p_' + p[0];
        c.onchange = function () { var player = {}; player[p[0]] = c.checked; act('settings', {player: player}); };
        label.appendChild(c); label.appendChild(document.createTextNode(' ' + p[1])); box.appendChild(label);
      });
    }
    PLAYER.forEach(function (p) { $('p_' + p[0]).checked = !!state.player[p[0]]; });
    fillSelect($('quality'), state.qualities, state.player.quality);
    if (document.activeElement !== $('remotepin') && !$('remotepin').getAttribute('data-dirty')) $('remotepin').value = state.remotePin;
    $('adminpin').placeholder = state.adminPinSet ? 'Set – type a new one to change it' : 'Not set';
    $('adminpinclear').classList.toggle('hidden', !state.adminPinSet);
    $('adminpinnote').textContent = 'Needed to open this page on phones and other computers. Use a different PIN from the remote PIN.' +
      (state.adminPinSet ? '' : ' Not set now, so only the computer running the app can use this page.');
    $('u_check').checked = state.updateCheck; $('u_auto').checked = state.updateAutoInstall; $('s_ftb').checked = state.startFtb;
    $('serverinfo').textContent = 'Version ' + state.version + ' · port ' + state.port + ' · network access ' + (state.allowNetwork ? 'on' : 'off (only this computer)');
    if (changed('links', [state.lan, state.port, state.adminPinSet])) {
      var links = $('links'), local = 'http://127.0.0.1:' + state.port;
      links.innerHTML = '';
      links.appendChild(el('div', '', 'On the computer running the app (also for an OBS dock; keeps working when the network address changes): ' +
                                      local + '/control and ' + local + '/admin'));
      state.lan.forEach(function (ip) {
        var base = 'http://' + ip + ':' + state.port;
        links.appendChild(el('div', '', 'Remote: ' + base + '/control'));
        links.appendChild(el('div', '', 'Full control: ' + base + '/admin' + (state.adminPinSet ? '' : ' (needs an admin PIN)')));
      });
    }
  }

  $('tabs').onclick = function (e) {
    var t = e.target.getAttribute && e.target.getAttribute('data-tab'); if (!t) return;
    tab = t; try { localStorage.setItem('ytobs_admin_tab', t); } catch (x) {} renderTabs();
  };
  $('target').onchange = function () { renderNow(); };
  $('linkform').onsubmit = function (e) {
    e.preventDefault(); var v = $('link').value.trim();
    if (!v) { toast('Paste a YouTube link first.', true); return; }
    toast('Working…');
    act('play', {path: target(), link: v}, function (problem) { if (problem) toast(problem, true); else $('link').value = ''; });
  };
  $('chanplay').onclick = function () { if ($('chanpick').value) act('play', {path: target(), channel: $('chanpick').value}); };
  $('recentplay').onclick = function () { if ($('recentpick').value) act('play', {path: target(), link: $('recentpick').value}); };
  $('recentclear').onclick = function () { if (confirm('Clear the recent list?')) act('recent-clear'); };
  $('blackadmin').onclick = function () {
    var r = switchable().filter(function (x) { return x.path === target(); })[0];
    if (!r) return;
    var what = (r.title || r.source) + ' on ' + r.path;
    if (r.black) { if (confirm('End fade to black?\n\n' + what + ' plays again in OBS.')) act('play', {path: r.path, black: false}); }
    else if (confirm('Fade to black?\n\nOBS fades to a black screen and ' + what + ' stops: no picture and no sound. Press FTB again to bring it back.')) act('play', {path: r.path, black: true});
  };
  $('routeadd').onclick = function () { openRoute(null); };
  $('r_live').onchange = routeMode; $('r_linkmode').onchange = routeMode;
  $('r_cancel').onclick = closeRoute;
  $('r_save').onclick = function () {
    var body = {original: editingRoute, name: $('r_name').value, path: $('r_path').value, link: $('r_link').value.trim(),
                switchable: $('r_switch').checked, mode: $('r_live').checked ? 'live' : 'link'};
    if (!body.link) { $('r_err').textContent = body.mode === 'live' ? 'Paste the channel’s @handle or link, or a video of it.' : 'Paste a video or playlist link.'; return; }
    $('r_err').textContent = 'Saving…';
    act('route-save', body, function (problem) { if (problem) $('r_err').textContent = problem; else closeRoute(); });
  };
  DAYS.forEach(function (d, i) {
    var label = el('label'), c = el('input'); c.type = 'checkbox'; c.value = i;
    label.appendChild(c); label.appendChild(document.createTextNode(d)); $('e_days').appendChild(label);
  });
  [].forEach.call(document.querySelectorAll('[data-days]'), function (b) {
    b.onclick = function () { var s = b.getAttribute('data-days'); dayBoxes().forEach(function (c, i) { c.checked = s.indexOf(String(i)) >= 0; }); };
  });
  $('e_chan').onchange = function () { $('e_modech').checked = true; };
  $('e_link').oninput = function () { $('e_modelink').checked = true; };
  $('entryadd').onclick = function () { openEntry(null); };
  $('e_cancel').onclick = closeEntry;
  $('e_save').onclick = function () {
    var body = {id: editingEntry, time: $('e_time').value, path: $('e_route').value, enabled: $('e_on').checked,
                days: dayBoxes().filter(function (c) { return c.checked; }).map(function (c) { return +c.value; })};
    if ($('e_modech').checked) body.channel = $('e_chan').value; else body.link = $('e_link').value.trim();
    $('e_err').textContent = 'Saving…';
    act('schedule-save', body, function (problem) { if (problem) $('e_err').textContent = problem; else closeEntry(); });
  };
  $('s_on').onchange = function () { act('settings', {scheduleEnabled: $('s_on').checked}); };
  $('s_catch').onchange = function () { act('settings', {scheduleCatchUp: $('s_catch').checked}); };
  $('quality').onchange = function () { act('settings', {player: {quality: $('quality').value}}); };
  $('remotepin').oninput = function () { $('remotepin').setAttribute('data-dirty', '1'); };
  $('remotepinnew').onclick = function () { $('remotepin').value = ('000' + Math.floor(Math.random() * 10000)).slice(-4); $('remotepin').setAttribute('data-dirty', '1'); };
  $('remotepinsave').onclick = function () {
    act('settings', {remotePin: $('remotepin').value.trim()}, function (problem) {
      if (problem) toast(problem, true); else $('remotepin').removeAttribute('data-dirty');
    });
  };
  $('adminpinsave').onclick = function () {
    var v = $('adminpin').value.trim();
    if (!v) { toast('Type the new admin PIN first.', true); return; }
    act('settings', {adminPin: v}, function (problem) {
      if (problem) { toast(problem, true); return; }
      if (!state.local) savePin(v);  // this device keeps access with the new PIN
      $('adminpin').value = '';
    });
  };
  $('adminpinclear').onclick = function () {
    var text = state.local ? 'Remove the admin PIN? Then only this computer can use this page.'
                           : 'Remove the admin PIN? This device will lose access to this page.';
    if (confirm(text)) act('settings', {adminPin: ''});
  };
  $('u_check').onchange = function () { act('settings', {updateCheck: $('u_check').checked}); };
  $('s_ftb').onchange = function () { act('settings', {startFtb: $('s_ftb').checked}); };
  $('u_auto').onchange = function () { act('settings', {updateAutoInstall: $('u_auto').checked}); };
  $('pinform').onsubmit = function (e) {
    e.preventDefault(); var v = $('pin').value.trim(); if (!v) return;
    savePin(v); $('pin').value = ''; load();
  };
  load();
  setInterval(function () { if (!busy && document.visibilityState !== 'hidden') load(); }, 5000);
})();
</script></body></html>"""


def port_has_listener(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def bind_exclusive(sock: socket.socket, address: tuple) -> socket.socket:
    """Bind so no other program can share the port.

    Windows: SO_REUSEADDR would let two programs share a port, so SO_EXCLUSIVEADDRUSE is used. That can
    refuse a port that only has old connections waiting to close; then a normal bind is used instead.
    macOS/Linux: SO_REUSEADDR is needed to skip those old connections, but on macOS it also lets one program
    listen on 0.0.0.0 while another listens on 127.0.0.1 with the same port, and the 127.0.0.1 one gets
    OBS's connections. So the port is refused when anything already answers on it.
    Returns the socket that ended up bound (it can be a new one).
    """
    if sys.platform != "win32":
        if port_has_listener(address[1]):
            raise OSError(errno.EADDRINUSE, f"Port {address[1]} is already used by another program")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(address)
        return sock
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(address)
        return sock
    except OSError:
        if port_has_listener(address[1]):
            raise
        fresh = socket.socket(sock.family, sock.type)
        sock.close()
        try:
            fresh.bind(address)
        except OSError:
            fresh.close()
            raise
        return fresh


class ExclusiveHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # handled by bind_exclusive

    def server_bind(self) -> None:
        self.socket = bind_exclusive(self.socket, self.server_address)  # also skips HTTPServer's slow DNS lookup
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), port


class RequestHandler(BaseHTTPRequestHandler):
    server_version = f"{APP_KEY}/{APP_VERSION}"

    def log_message(self, *_args) -> None:
        pass

    @property
    def store(self) -> Store:
        return self.server.store  # type: ignore[attr-defined]

    @property
    def client(self) -> str:
        return self.client_address[0]

    # responses ---------------------------------------------------------------------------
    def send_body(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_html(self, page: str, status: int = 200) -> None:
        self.send_body(page.encode("utf-8"), "text/html; charset=utf-8", status)

    def send_json(self, data, status: int = 200) -> None:
        self.send_body(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def send_text(self, text: str, status: int = 200) -> None:
        self.send_body(text.encode("utf-8"), "text/plain; charset=utf-8", status)

    # state --------------------------------------------------------------------------------
    def pin_required(self) -> bool:
        return bool(self.store.get("pin")) and not is_loopback(self.client)

    def check_pin(self, given) -> str | None:
        if not self.pin_required():
            return None
        return self.server.guard.check(self.client, str(given or ""), self.store.get("pin"))  # type: ignore[attr-defined]

    def public_state(self) -> dict:
        data = self.store.snapshot()
        player = data["player"]
        routes = [{**r, "typeLabel": TYPE_LABELS[r["type"]], "embed": embed_url(r, player)} for r in data["routes"]]
        recent = [{**r, "typeLabel": TYPE_LABELS[r["type"]]} for r in data["recent"]]
        scheduler = getattr(self.server, "scheduler", None)
        upcoming = scheduler.next_label() if scheduler else ""
        # this computer, but reached through its network address (e.g. an OBS dock set to 192.168.x.x), which breaks
        # when the address changes: the page then suggests http://127.0.0.1:<port>/control instead
        same_computer = self.client in cached_lan_addresses()
        return {"app": APP_NAME, "version": APP_VERSION, "pinRequired": self.pin_required(), "routes": routes,
                "recent": recent, "next": upcoming, "sameComputer": same_computer}

    def play_request(self, params: dict) -> tuple[int, dict]:
        """Shared by POST /api/play and GET /set. Returns (status, response)."""
        problem = self.check_pin(params.get("pin"))
        if problem:
            return 403, {"error": problem, "pinRequired": True}
        return self.do_play(params)

    def do_play(self, params: dict) -> tuple[int, dict]:
        """Play a channel route or a pasted link on a switchable route (the PIN is already checked)."""
        target = self.store.find_route(params.get("path") or params.get("route") or "/youtubelink")
        if not target:
            return 404, {"error": "That route doesn't exist."}
        if not target["switchable"]:
            return 400, {"error": f"{target['path']} can't be changed from the remote. Tick “Switchable” for it in the app."}
        wants_link = params.get("channel") or params.get("link") or params.get("v") or params.get("video")
        if "black" in params and not wants_link:  # black screen on (black=1) or off again (black=0)
            on = str(params["black"]).strip().lower() in ("1", "true", "yes", "on")
            route = self.store.set_black(target["path"], on)
            shown = route.get("title") or route["source"]
            return 200, {"ok": True, "route": route,
                         "message": f"Faded to black on {route['path']}." if on else f"Playing again on {route['path']}: {shown}"}
        try:
            if params.get("channel"):
                channel = self.store.find_route(params["channel"])
                if not channel or channel["type"] != "channel":
                    return 400, {"error": "That channel route doesn't exist."}
                route = self.store.play(target["path"], "channel", channel["source"], channel["name"])
            else:
                text = params.get("link") or params.get("v") or params.get("video") or ""
                route = play_input(self.store, target["path"], text)
        except SourceError as exc:
            return 400, {"error": str(exc)}
        shown = route.get("title") or route["source"]
        return 200, {"ok": True, "message": f"Now playing on {route['path']}: {shown}", "route": route}

    # full control page (/admin) -------------------------------------------------------------
    def admin_problem(self) -> tuple[str, bool] | None:
        """Why this request may not use the full control page: (message, whether an admin PIN would help). None = ok.

        On this computer no PIN is needed. Other devices need the admin PIN (a different one from the remote PIN);
        without one set, only this computer can use the page. Every request must carry the page's own header, and
        an Origin or a Host that isn't this server is refused, so other websites open in a browser can't use it.
        """
        if self.headers.get("X-YTOBS") != "1":
            return "This request didn't come from the full control page.", False
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).netloc.lower() != host:
            return "Requests from other websites aren't allowed.", False
        if is_loopback(self.client):
            if host.rsplit(":", 1)[0] in ("127.0.0.1", "localhost"):
                return None
            return f"On this computer, open http://127.0.0.1:{self.server.server_port}/admin.", False
        expected = self.store.get("admin_pin")
        if not expected:
            return ("The full control page works only on the computer running YouTube OBS Server until an admin PIN "
                    "is set there (Settings → Server → Admin PIN)."), False
        problem = self.server.admin_guard.check(self.client, self.headers.get("X-Admin-Pin", ""), expected)  # type: ignore[attr-defined]
        return (problem, True) if problem else None

    def admin_state(self) -> dict:
        data = self.store.snapshot()
        scheduler = getattr(self.server, "scheduler", None)
        state = self.public_state()
        state.update({
            "local": is_loopback(self.client),
            "port": data["port"], "allowNetwork": data["allow_network"],
            "lan": cached_lan_addresses() if data["allow_network"] else [],
            "remotePin": data["pin"], "adminPinSet": bool(data["admin_pin"]),
            "player": data["player"], "qualities": [[key, value[0]] for key, value in VIDEO_QUALITIES.items()],
            "schedule": [{**e, "daysLabel": days_label(e["days"]), "typeLabel": TYPE_LABELS[e["type"]]}
                         for e in data["schedule"]],
            "scheduleEnabled": data["schedule_enabled"], "scheduleCatchUp": data["schedule_catch_up"],
            "history": list(scheduler.history[:8]) if scheduler else [],
            "updateCheck": data["update_check"], "updateAutoInstall": data["update_auto_install"],
            "startFtb": data["start_ftb"],
        })
        return state

    def admin_reply(self, work: Callable[[], tuple[int, dict]], with_state: bool = False) -> None:
        refused = self.admin_problem()
        if refused:
            return self.send_json({"error": refused[0], "adminPinRequired": refused[1]}, 403)
        status, result = work()
        if with_state and status == 200:
            result["state"] = self.admin_state()
        self.send_json(result, status)

    def admin_action(self, action: str, body: dict) -> tuple[int, dict]:
        """One change from the full control page. Uses the same checks as the app window."""
        store = self.store
        try:
            if action == "play":
                return self.do_play(body)
            if action == "recent-clear":
                store.clear_recent()
                return 200, {"message": "Recent list cleared."}
            if action == "route-save":
                if body.get("mode") == "live":  # Channel live: from an @handle, channel link or ID, or any video
                    source, found = resolve_channel_live(str(body.get("link", "")))
                    kind = "channel"
                else:
                    kind, source, found = resolve_input(str(body.get("link", "")))
                path = "/" + str(body.get("path", "")).strip().strip("/")
                route = {"path": path, "name": str(body.get("name", "")).strip() or found, "type": kind,
                         "source": source, "switchable": bool(body.get("switchable")),
                         "title": found if kind == "channel" else ""}
                store.save_route(str(body.get("original") or "") or None, route)
                if not route["title"]:
                    fill_title_later(store, kind, source)
                return 200, {"message": f"Route {path} saved."}
            if action == "route-delete":
                path = str(body.get("path", ""))
                if not store.find_route(path):
                    return 404, {"error": "That route doesn't exist."}
                store.delete_route(path)
                return 200, {"message": f"Route {path} deleted."}
            if action == "route-hide":
                route = store.find_route(str(body.get("path", "")))
                if not route:
                    return 404, {"error": "That route doesn't exist."}
                hidden = bool(body.get("hidden"))
                store.set_route_hidden(route["path"], hidden)
                return 200, {"message": f"{route['name']} is hidden from the channel lists. Its OBS address still works."
                             if hidden else f"{route['name']} is shown in the channel lists again."}
            if action == "route-move":
                store.move_route(str(body.get("path", "")), -1 if int(body.get("step", 0)) < 0 else 1)
                return 200, {"message": "Route moved."}
            if action == "schedule-save":
                return self.admin_save_entry(body)
            entry = next((e for e in store.get("schedule") if e["id"] == str(body.get("id", ""))), None)
            if action in ("schedule-delete", "schedule-enable", "schedule-play") and not entry:
                return 404, {"error": "That schedule item doesn't exist any more."}
            if action == "schedule-delete":
                store.delete_entry(entry["id"])
                return 200, {"message": f"Schedule item {entry['time']} deleted."}
            if action == "schedule-enable":
                store.set_entry_enabled(entry["id"], bool(body.get("enabled")))
                return 200, {"message": f"Schedule item {entry['time']} turned {'on' if body.get('enabled') else 'off'}."}
            if action == "schedule-play":
                scheduler = getattr(self.server, "scheduler", None)
                if not scheduler:
                    return 503, {"error": "The schedule isn't running."}
                return 200, {"message": scheduler.fire(entry)}
            if action == "settings":
                return self.admin_settings(body)
        except SourceError as exc:
            return 400, {"error": str(exc)}
        except (TypeError, ValueError):
            return 400, {"error": "The request couldn't be read."}
        return 404, {"error": "Not found."}

    def admin_save_entry(self, body: dict) -> tuple[int, dict]:
        store = self.store
        route = store.find_route(str(body.get("path", "")))
        if not route or not route["switchable"]:
            return 400, {"error": "Choose the route to switch (only switchable routes)."}
        old = next((e for e in store.get("schedule") if e["id"] == str(body.get("id", ""))), None)
        if body.get("channel"):
            channel = store.find_route(str(body["channel"]))
            if not channel or channel["type"] != "channel":
                return 400, {"error": "Choose a channel, or paste a YouTube link."}
            kind, source, title = "channel", channel["source"], channel["name"]
        else:
            kind, source, title = resolve_input(str(body.get("link", "")))
            if old and (old["type"], old["source"]) == (kind, source) and not title:
                title = old.get("title", "")
        entry = store.save_entry({"id": old["id"] if old else "", "time": body.get("time"), "days": body.get("days"),
                                  "path": route["path"], "type": kind, "source": source, "title": title,
                                  "enabled": bool(body.get("enabled", True))})
        if not title:
            fill_title_later(store, kind, source)
        return 200, {"message": f"Schedule item saved: {entry['time']}, {days_label(entry['days'])}."}

    def admin_settings(self, body: dict) -> tuple[int, dict]:
        data = self.store.snapshot()
        values: dict = {}
        for key, field in (("schedule_enabled", "scheduleEnabled"), ("schedule_catch_up", "scheduleCatchUp"),
                           ("update_check", "updateCheck"), ("update_auto_install", "updateAutoInstall"),
                           ("start_ftb", "startFtb")):
            if isinstance(body.get(field), bool):
                values[key] = body[field]
        pins = {"pin": data["pin"], "admin_pin": data["admin_pin"]}
        for key, field in (("pin", "remotePin"), ("admin_pin", "adminPin")):
            if field in body:
                pin = str(body[field] or "").strip()
                if pin and not PIN_RE.fullmatch(pin):
                    return 400, {"error": "A PIN uses 4 to 12 letters or numbers (or leave it empty)."}
                values[key] = pins[key] = pin
        if pins["admin_pin"] and pins["admin_pin"].lower() == pins["pin"].lower():
            return 400, {"error": "Use a different admin PIN from the remote PIN."}
        player: dict = {}
        raw = body.get("player")
        for key, default in DEFAULT_PLAYER.items() if isinstance(raw, dict) else ():
            value = raw.get(key)
            if isinstance(default, bool) and isinstance(value, bool):
                player[key] = value
            elif key == "quality" and value in VIDEO_QUALITIES:
                player[key] = value
        if values:
            self.store.update(reason="web-settings", **values)
        if player:
            self.store.update_player(reason="web-settings", **player)
        return 200, {"message": "Settings saved."}

    # requests -----------------------------------------------------------------------------
    def do_HEAD(self) -> None:
        if urllib.parse.urlsplit(self.path).path.rstrip("/").lower() in ("/set", "/api/set"):
            return self.send_text("", 405)  # only GET changes what plays
        self.do_GET()

    def do_GET(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        path = url.path.rstrip("/") or "/"
        low = path.lower()
        params = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if low == "/":
            return self.send_html(directory_page(self.store.get("routes"), self.server.server_port))
        if low == "/control":
            return self.send_html(CONTROL_PAGE)
        if low == "/admin":
            return self.send_html(ADMIN_PAGE)
        if low == "/api/admin/state":
            return self.admin_reply(lambda: (200, self.admin_state()))
        if low == "/api/state":
            return self.send_json(self.public_state())
        if low == "/api/route":
            route = self.store.find_route(params.get("path", ""))
            if not route:
                return self.send_json({"error": "No such route."}, 404)
            player = self.store.get("player")
            return self.send_json({"path": route["path"], "embed": embed_url(route, player),
                                   "quality": player_quality(player)})
        if low in ("/set", "/api/set"):
            status, result = self.play_request(params)
            return self.send_text(result.get("message") or result.get("error", ""), status)
        if low == "/health":
            return self.send_json({"ok": True, "version": APP_VERSION})
        if low in ("/icon.png", "/favicon.ico"):
            try:
                return self.send_body(resource_path("icon.png").read_bytes(), "image/png")
            except OSError:
                return self.send_body(b"", "image/png", 404)
        route = self.store.find_route(path)
        if route:
            return self.send_html(player_page(route, self.store.get("player")))
        return self.send_html(directory_page(self.store.get("routes"), self.server.server_port, path), 404)

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path.rstrip("/").lower()
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 64_000)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, OSError):
            return self.send_json({"error": "The request couldn't be read."}, 400)
        if path == "/api/pin":
            problem = self.check_pin(body.get("pin"))
            return self.send_json({"error": problem, "pinRequired": True} if problem else {"ok": True}, 403 if problem else 200)
        if path == "/api/play":
            status, result = self.play_request(body)
            if status == 200:
                result["state"] = self.public_state()
            return self.send_json(result, status)
        if path.startswith("/api/admin/"):
            action = path[len("/api/admin/"):]
            return self.admin_reply(lambda: self.admin_action(action, body), with_state=True)
        return self.send_json({"error": "Not found."}, 404)


class ServerController:
    """Starts and stops the HTTP server with the current port and network settings."""

    def __init__(self, store: Store, scheduler: "Scheduler | None" = None):
        self.store = store
        self.scheduler = scheduler
        self.guard = PinGuard()
        self.admin_guard = PinGuard()  # the admin PIN has its own wrong-try count
        self.httpd: ExclusiveHTTPServer | None = None
        self.lock = threading.Lock()
        self.host = "127.0.0.1"
        self.port = DEFAULT_PORT

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self) -> None:
        with self.lock:
            if self.httpd:
                return
            settings = self.store.snapshot()
            host = "0.0.0.0" if settings["allow_network"] else "127.0.0.1"
            httpd = ExclusiveHTTPServer((host, settings["port"]), RequestHandler)
            httpd.store = self.store  # type: ignore[attr-defined]
            httpd.guard = self.guard  # type: ignore[attr-defined]
            httpd.admin_guard = self.admin_guard  # type: ignore[attr-defined]
            httpd.scheduler = self.scheduler  # type: ignore[attr-defined]
            self.httpd, self.host, self.port = httpd, host, settings["port"]
            threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, name="youtube-obs-http", daemon=True).start()

    def stop(self) -> None:
        with self.lock:
            httpd, self.httpd = self.httpd, None
        if httpd:
            httpd.shutdown()
            httpd.server_close()

    def restart(self) -> None:
        self.stop()
        self.start()


# ----------------------------------------------------------------------------------------------
# Single copy of the app, and launch at sign-in
# ----------------------------------------------------------------------------------------------

class SingleInstance:
    """Keeps one copy running. A second launch asks the first one to show its window (or, with --quit, to stop the
    server and close), then exits."""

    def __init__(self):
        self.sock: socket.socket | None = None
        self.mutex = None

    def acquire(self) -> bool:
        if sys.platform == "win32":
            try:
                import ctypes
                self.mutex = ctypes.windll.kernel32.CreateMutexW(None, False, WINDOWS_MUTEX)
            except Exception:  # noqa: BLE001
                self.mutex = None
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock = bind_exclusive(sock, ("127.0.0.1", INSTANCE_PORT))
            sock.listen(5)
        except OSError:
            sock.close()
            return False
        self.sock = sock
        return True

    def listen(self, on_show: Callable[[], None], on_quit: Callable[[], None] | None = None) -> None:
        def loop():
            while self.sock:
                try:
                    conn, _ = self.sock.accept()
                except OSError:
                    return
                with conn:
                    conn.settimeout(1)
                    try:
                        message = conn.recv(64)
                        if message.startswith(INSTANCE_HELLO.strip()):
                            action = on_show
                        elif message.startswith(INSTANCE_QUIT.strip()) and on_quit:
                            action = on_quit
                        else:
                            continue
                        conn.sendall(INSTANCE_REPLY)
                        action()
                        conn.recv(16)  # let the other side close first, so this port stays free to reuse
                    except OSError:
                        pass
        threading.Thread(target=loop, name="single-instance", daemon=True).start()

    @staticmethod
    def notify_running_copy(message: bytes = INSTANCE_HELLO) -> bool:
        """True when another copy of this app answered (it will bring its window forward, or quit)."""
        try:
            with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1.5) as conn:
                conn.sendall(message)
                return conn.recv(64).startswith(INSTANCE_REPLY.strip())
        except OSError:
            return False


def startup_command() -> list[str]:
    launcher = os.environ.get("YTOBS_APP_EXECUTABLE", "")  # set by the macOS app's launcher
    if launcher and Path(launcher).is_file():
        return [launcher, "--startup"]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--startup"]
    python = Path(sys.executable)
    if sys.platform == "win32" and python.with_name("pythonw.exe").exists():
        python = python.with_name("pythonw.exe")  # no console window at sign-in
    return [str(python), str(Path(__file__).resolve()), "--startup"]


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MAC_AGENTS_DIR = Path.home() / "Library/LaunchAgents"
MAC_AGENT = MAC_AGENTS_DIR / "com.youtubeobs.server.plist"
LEGACY_MAC_LABEL = "com.youtube.obs.server"  # the hand-made server.py setup used before this app
LINUX_AUTOSTART = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart/youtube-obs-server.desktop"


def set_launch_at_login(enabled: bool) -> None:
    command = startup_command()
    if sys.platform == "win32":
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, APP_KEY, 0, winreg.REG_SZ, subprocess.list2cmdline(command))
            else:
                try:
                    winreg.DeleteValue(key, APP_KEY)
                except FileNotFoundError:
                    pass
    elif sys.platform == "darwin":
        if enabled:
            MAC_AGENT.parent.mkdir(parents=True, exist_ok=True)
            MAC_AGENT.write_bytes(plistlib.dumps({"Label": "com.youtubeobs.server", "ProgramArguments": command,
                                                  "RunAtLoad": True, "KeepAlive": False}))
        else:
            MAC_AGENT.unlink(missing_ok=True)
    else:
        if enabled:
            LINUX_AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
            exec_line = " ".join('"' + part.replace("\\", "\\\\").replace('"', '\\"') + '"' for part in command)
            LINUX_AUTOSTART.write_text(f"[Desktop Entry]\nType=Application\nName={APP_NAME}\nExec={exec_line}\n"
                                       f"Icon=youtube-obs-server\nX-GNOME-Autostart-enabled=true\n", encoding="utf-8")
        else:
            LINUX_AUTOSTART.unlink(missing_ok=True)


def launch_at_login_enabled() -> bool:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, APP_KEY)
            return True
        except OSError:
            return False
    if sys.platform == "darwin":
        return MAC_AGENT.exists()
    return LINUX_AUTOSTART.exists()


def legacy_mac_agents() -> list[dict]:
    """Sign-in entries of the older hand-made server.py setup on a Mac.

    That setup also serves port 8081 and restarts itself when stopped. On macOS it can keep answering
    OBS on 127.0.0.1 even while this app's server is running, so OBS shows the old server.
    """
    if sys.platform != "darwin":
        return []
    found = []
    for plist in sorted(MAC_AGENTS_DIR.glob("*.plist")):
        if plist.name == MAC_AGENT.name:
            continue
        try:
            info = plistlib.loads(plist.read_bytes())
        except Exception:  # noqa: BLE001 - an unreadable file isn't one of ours
            continue
        if not isinstance(info, dict):
            continue
        label = str(info.get("Label", ""))
        args = info.get("ProgramArguments")
        args = [str(a) for a in args] if isinstance(args, list) else []
        script = next((a for a in args if Path(a).name == "server.py" and "youtube" in Path(a).parent.name.lower()), "")
        if label == LEGACY_MAC_LABEL or script:
            found.append({"path": plist, "label": label or plist.stem, "script": script})
    return found


def disable_legacy_mac_agent(agent: dict) -> Path:
    """Stop the old server and move its sign-in file into this app's settings folder. Returns the new location."""
    domain = f"gui/{os.getuid()}"  # type: ignore[attr-defined]  # macOS only
    stopped = subprocess.run(["launchctl", "bootout", f"{domain}/{agent['label']}"], capture_output=True, timeout=20)
    if stopped.returncode != 0:
        subprocess.run(["launchctl", "unload", str(agent["path"])], capture_output=True, timeout=20)  # older macOS
    backup = data_dir() / "old-server-backup"
    backup.mkdir(parents=True, exist_ok=True)
    target = backup / agent["path"].name
    shutil.move(str(agent["path"]), str(target))
    return target


def wait_for_free_port(port: int, seconds: float = 6.0) -> bool:
    deadline = time.monotonic() + seconds
    while port_has_listener(port):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.25)
    return True


def open_folder(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# ----------------------------------------------------------------------------------------------
# macOS menu bar icon
# ----------------------------------------------------------------------------------------------

class MacMenuBar:
    """An icon with a menu in the macOS menu bar, made with ctypes and the Objective-C runtime (no extra packages).

    Call it only from the window thread. A menu click calls on_click(action name); the app queues it and handles it
    in its own event loop, so no app code runs inside Cocoa's menu handling.
    """

    MENU_TARGET_CLASS = b"YTOBSMenuTarget"
    _instance: "MacMenuBar | None" = None  # the one object that receives clicks
    _imp = None                            # the click callback, kept alive for the life of the process
    _power_imp = None                      # the log-out / power-off callback, kept alive the same way
    _quit_imp = None                       # the Quit request callback, kept alive the same way

    def __init__(self, on_click: Callable[[str], None]):
        import ctypes
        self.ct = ctypes
        self.on_click = on_click
        self.actions: list[str] = []
        self.shown: list = []
        self.powering_off_at = 0.0
        self.last_quit: dict = {}  # who sent the latest Quit request and why (see _quit_request)
        self.reads_quit_requests = False
        objc = self.objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")  # loads NSStatusBar, NSMenu and friends
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_allocateClassPair.restype = ctypes.c_void_p
        objc.objc_allocateClassPair.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        objc.objc_registerClassPair.argtypes = [ctypes.c_void_p]
        objc.class_addMethod.restype = ctypes.c_bool
        objc.class_addMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p]
        objc.objc_autoreleasePoolPush.restype = ctypes.c_void_p
        objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
        self._send_address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        self._prototypes: dict = {}
        MacMenuBar._instance = self
        pool = objc.objc_autoreleasePoolPush()
        try:
            self.target = self._make_target()
            self.menu = self.send(self.send(self.cls("NSMenu"), "alloc"), "initWithTitle:", self.text(APP_NAME),
                                  argtypes=(ctypes.c_void_p,))
            self.send(self.menu, "setAutoenablesItems:", False, restype=None, argtypes=(ctypes.c_bool,))
            self.app = self.send(self.cls("NSApplication"), "sharedApplication")
            self._keep_running()
            self._watch_power_off()
            try:
                self._take_quit_requests()
            except Exception:  # noqa: BLE001 - Tk keeps handling Quit requests, as in 2.1.8 and older
                self.reads_quit_requests = False
            bar = self.send(self.cls("NSStatusBar"), "systemStatusBar")
            item = self.send(bar, "statusItemWithLength:", -1.0, argtypes=(ctypes.c_double,))  # -1 = fit the icon
            if not item:
                raise OSError("macOS didn't create the menu bar item")
            self.item = self.send(item, "retain")  # the status bar doesn't keep it alive by itself
            self.button = self.send(self.item, "button")
            self.icon_running: bool | None = None
            self.show_icon(True)
            self.send(self.item, "setMenu:", self.menu, restype=None, argtypes=(ctypes.c_void_p,))
        finally:
            objc.objc_autoreleasePoolPop(pool)

    # Objective-C plumbing -------------------------------------------------------------------
    def cls(self, name: str):
        found = self.objc.objc_getClass(name.encode())
        if not found:
            raise OSError(f"macOS class {name} is missing")
        return found

    def sel(self, name: str):
        return self.objc.sel_registerName(name.encode())

    def send(self, receiver, selector: str, *args, restype="object", argtypes=()):
        """objc_msgSend with an exact prototype (required on Apple silicon). restype None means no result."""
        if len(args) != len(argtypes) or selector.count(":") != len(args):
            # ctypes would pass extra arguments the wrong way, and macOS then ends the whole app.
            raise TypeError(f"{selector} called with {len(args)} arguments and {len(argtypes)} argument types")
        if restype == "object":
            restype = self.ct.c_void_p
        key = (restype, tuple(argtypes))
        prototype = self._prototypes.get(key)
        if prototype is None:
            prototype = self.ct.CFUNCTYPE(restype, self.ct.c_void_p, self.ct.c_void_p, *argtypes)(self._send_address)
            self._prototypes[key] = prototype
        return prototype(receiver, self.sel(selector), *args)

    def responds(self, receiver, selector: str) -> bool:
        return bool(self.send(receiver, "respondsToSelector:", self.sel(selector),
                              restype=self.ct.c_bool, argtypes=(self.ct.c_void_p,)))

    def text(self, value: str):
        return self.send(self.cls("NSString"), "stringWithUTF8String:", value.encode("utf-8"),
                         argtypes=(self.ct.c_char_p,))

    # NSActivityUserInitiatedAllowingIdleSystemSleep: no App Nap, no automatic termination, the Mac may still sleep
    KEEP_RUNNING_OPTIONS = 0x00FFFFFF & ~(1 << 20)

    def _keep_running(self) -> None:
        """Stop macOS from quitting or napping the app while it only lives in the menu bar.

        With no window open, macOS's Automatic Termination may quietly quit an app to save memory, and App Nap
        slows it down; either would hurt the server OBS uses. A real Quit (the menu, logging out) still works.
        """
        ct = self.ct
        info = self.send(self.cls("NSProcessInfo"), "processInfo")
        reason = self.text("Serving YouTube routes to OBS")
        self.send(info, "disableAutomaticTermination:", reason, restype=None, argtypes=(ct.c_void_p,))
        activity = self.send(info, "beginActivityWithOptions:reason:", self.KEEP_RUNNING_OPTIONS, reason,
                             argtypes=(ct.c_uint64, ct.c_void_p))
        self.activity = self.send(activity, "retain") if activity else None  # kept for the life of the app

    def _watch_power_off(self) -> None:
        """Hear macOS announce a log out, restart or shut down (so a Quit then is always obeyed)."""
        ct = self.ct
        center = self.send(self.send(self.cls("NSWorkspace"), "sharedWorkspace"), "notificationCenter")
        self.send(center, "addObserver:selector:name:object:", self.target, self.sel("willPowerOff:"),
                  self.text("NSWorkspaceWillPowerOffNotification"), None, restype=None,
                  argtypes=(ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p))

    @property
    def powering_off(self) -> bool:
        return bool(self.powering_off_at) and time.monotonic() - self.powering_off_at < 300

    def _take_quit_requests(self) -> None:
        """Receive Quit requests (the "quit" Apple event) here instead of in Tk, to see who sent them and why.

        Tk 8.6 answers them itself and only runs ::tk::mac::Quit, so a restart looked like Vorssaint's Auto Quit and
        AppKit never announced it (NSWorkspaceWillPowerOffNotification): a Mac couldn't restart while the app was
        hidden in the menu bar (Srinivas's Mac, 2026-12-01). If this fails, Tk keeps handling them as before.
        """
        ct = self.ct
        manager = self.send(self.cls("NSAppleEventManager"), "sharedAppleEventManager")
        self.send(manager, "setEventHandler:andSelector:forEventClass:andEventID:", self.target,
                  self.sel("quitRequest:withReplyEvent:"), four_cc("aevt"), four_cc("quit"), restype=None,
                  argtypes=(ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.c_uint32))
        self.reads_quit_requests = True

    def read_quit_request(self, event) -> dict:
        """The reason ("why?": rest = restart, shut = shut down, rlgo = log out…) and the sender of a Quit request."""
        ct = self.ct
        reason = ""
        for getter in ("attributeDescriptorForKeyword:", "paramDescriptorForKeyword:"):
            found = self.send(event, getter, four_cc("why?"), argtypes=(ct.c_uint32,))
            if found:
                code = (self.send(found, "enumCodeValue", restype=ct.c_uint32)
                        or self.send(found, "typeCodeValue", restype=ct.c_uint32))
                if code:
                    reason = four_cc_text(code)
                    break
        found = self.send(event, "attributeDescriptorForKeyword:", four_cc("spid"), argtypes=(ct.c_uint32,))
        pid = self.send(found, "int32Value", restype=ct.c_int32) if found else 0
        return {"reason": reason, "pid": pid, "sender": self.process_name(pid) if pid > 0 else ""}

    def process_name(self, pid: int) -> str:
        """An app's bundle ID (com.vorssaint.utils, com.apple.loginwindow), or the process name."""
        ct = self.ct
        running = self.send(self.cls("NSRunningApplication"), "runningApplicationWithProcessIdentifier:", pid,
                            argtypes=(ct.c_int32,))
        ident = self.send(running, "bundleIdentifier") if running else None
        value = self.send(ident, "UTF8String", restype=ct.c_char_p) if ident else None
        if value:
            return value.decode("utf-8", "replace")
        try:
            buffer = ct.create_string_buffer(256)
            if ct.CDLL("/usr/lib/libSystem.B.dylib").proc_name(pid, buffer, 256) > 0:
                return buffer.value.decode("utf-8", "replace")
        except (OSError, AttributeError):
            pass
        return f"process {pid}"

    def _make_target(self):
        """An Objective-C object whose menuClicked:, willPowerOff: and quitRequest:withReplyEvent: methods call
        back into Python."""
        ct = self.ct
        if MacMenuBar._imp is None:
            MacMenuBar._imp = ct.CFUNCTYPE(None, ct.c_void_p, ct.c_void_p, ct.c_void_p)(MacMenuBar._dispatch)
            MacMenuBar._power_imp = ct.CFUNCTYPE(None, ct.c_void_p, ct.c_void_p, ct.c_void_p)(MacMenuBar._power_off)
            MacMenuBar._quit_imp = ct.CFUNCTYPE(None, ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p)(
                MacMenuBar._quit_request)
        klass = self.objc.objc_getClass(self.MENU_TARGET_CLASS)
        if not klass:
            klass = self.objc.objc_allocateClassPair(self.cls("NSObject"), self.MENU_TARGET_CLASS, 0)
            self.objc.class_addMethod(klass, self.sel("menuClicked:"), ct.cast(MacMenuBar._imp, ct.c_void_p), b"v@:@")
            self.objc.class_addMethod(klass, self.sel("willPowerOff:"), ct.cast(MacMenuBar._power_imp, ct.c_void_p),
                                      b"v@:@")
            self.objc.class_addMethod(klass, self.sel("quitRequest:withReplyEvent:"),
                                      ct.cast(MacMenuBar._quit_imp, ct.c_void_p), b"v@:@@")
            self.objc.objc_registerClassPair(klass)
        return self.send(self.send(klass, "alloc"), "init")

    @staticmethod
    def _power_off(_self, _cmd, _notification) -> None:
        bar = MacMenuBar._instance
        if bar is not None:
            bar.powering_off_at = time.monotonic()
            bar.on_click("power_off")

    @staticmethod
    def _quit_request(_self, _cmd, event, _reply) -> None:
        """A Quit request from macOS (restart, log out…), the Dock or another app. The app decides in its own loop."""
        bar = MacMenuBar._instance
        if bar is None:
            return
        request = {"reason": "", "pid": 0, "sender": ""}
        try:
            if event:
                request = bar.read_quit_request(event)
        except Exception:  # noqa: BLE001 - still pass the Quit on, without the details
            pass
        bar.last_quit = request
        bar.on_click("outside_quit")

    @staticmethod
    def _dispatch(_self, _cmd, sender) -> None:
        bar = MacMenuBar._instance
        if bar is None or not sender:
            return
        tag = bar.send(sender, "tag", restype=bar.ct.c_long)
        if 0 <= tag < len(bar.actions):
            bar.on_click(bar.actions[tag])

    # what the app calls -----------------------------------------------------------------------
    def set_menu(self, entries: list) -> None:
        """entries: (title, action or None, checked) tuples, or None for a line. Rebuilt only when it changes."""
        if entries == self.shown:
            return
        ct = self.ct
        pool = self.objc.objc_autoreleasePoolPush()
        try:
            self.send(self.menu, "removeAllItems", restype=None)
            self.actions = []
            for entry in entries:
                if entry is None:
                    line = self.send(self.cls("NSMenuItem"), "separatorItem")
                    self.send(self.menu, "addItem:", line, restype=None, argtypes=(ct.c_void_p,))
                    continue
                title, action, checked = entry
                item = self.send(self.send(self.cls("NSMenuItem"), "alloc"), "initWithTitle:action:keyEquivalent:",
                                 self.text(title), self.sel("menuClicked:") if action else None, self.text(""),
                                 argtypes=(ct.c_void_p, ct.c_void_p, ct.c_void_p))
                if action:
                    self.send(item, "setTarget:", self.target, restype=None, argtypes=(ct.c_void_p,))
                    self.send(item, "setTag:", len(self.actions), restype=None, argtypes=(ct.c_long,))
                    self.actions.append(action)
                self.send(item, "setEnabled:", bool(action), restype=None, argtypes=(ct.c_bool,))
                if checked:
                    self.send(item, "setState:", 1, restype=None, argtypes=(ct.c_long,))  # a check mark
                self.send(self.menu, "addItem:", item, restype=None, argtypes=(ct.c_void_p,))
                self.send(item, "release", restype=None)  # the menu keeps it
            self.shown = list(entries)
        finally:
            self.objc.objc_autoreleasePoolPop(pool)

    def set_status(self, running: bool, tooltip: str) -> None:
        ct = self.ct
        pool = self.objc.objc_autoreleasePoolPush()
        try:
            if running != self.icon_running:
                self.show_icon(running)
            self.send(self.button, "setToolTip:", self.text(tooltip), restype=None, argtypes=(ct.c_void_p,))
        finally:
            self.objc.objc_autoreleasePoolPop(pool)

    # SF Symbols, the first one this macOS has: a TV with a play sign while serving, crossed out while stopped
    ICON_RUNNING = ("play.tv",)
    ICON_STOPPED = ("tv.slash", "play.slash")

    def show_icon(self, running: bool) -> None:
        """Always a full-strength icon. A dimmed one (2.1.7 and older) was easy to miss in a full menu bar."""
        ct = self.ct
        image = None
        if self.responds(self.cls("NSImage"), "imageWithSystemSymbolName:accessibilityDescription:"):
            description = self.text(f"{APP_NAME}: " + ("running" if running else "server stopped"))
            for name in self.ICON_RUNNING if running else self.ICON_STOPPED:
                image = self.send(self.cls("NSImage"), "imageWithSystemSymbolName:accessibilityDescription:",
                                  self.text(name), description, argtypes=(ct.c_void_p, ct.c_void_p))
                if image:
                    break
        if image:
            self.send(image, "setTemplate:", True, restype=None, argtypes=(ct.c_bool,))  # follows light/dark
            self.send(self.button, "setImage:", image, restype=None, argtypes=(ct.c_void_p,))
            self.send(self.button, "setTitle:", self.text(""), restype=None, argtypes=(ct.c_void_p,))
        else:  # macOS 10.x has no symbols: a word instead
            self.send(self.button, "setImage:", None, restype=None, argtypes=(ct.c_void_p,))
            self.send(self.button, "setTitle:", self.text("OBS" if running else "OBS off"), restype=None,
                      argtypes=(ct.c_void_p,))
        self.icon_running = running

    def set_dock_icon(self, visible: bool) -> None:
        """Show the app in the Dock (regular app) or only in the menu bar (accessory app)."""
        self.send(self.app, "setActivationPolicy:", 0 if visible else 1, restype=self.ct.c_bool,
                  argtypes=(self.ct.c_long,))

    def activate(self) -> None:
        """Bring the app to the front, which an app without a Dock icon has to ask for."""
        self.send(self.app, "activateIgnoringOtherApps:", True, restype=None, argtypes=(self.ct.c_bool,))


def menu_bar_log() -> Path:
    return data_dir() / "menubar.log"


def log_event(message: str) -> None:
    """Add a line to app.log in the settings folder (starts, quits and why), keeping it small."""
    try:
        path = data_dir() / "app.log"
        if path.exists() and path.stat().st_size > 200_000:
            path.write_text("".join(path.read_text(encoding="utf-8").splitlines(True)[-500:]), encoding="utf-8")
        with path.open("a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def four_cc(text: str) -> int:
    """A four-letter Apple event code ("quit", "why?") as the number macOS uses."""
    return int.from_bytes(text.encode("mac_roman"), "big")


def four_cc_text(code: int) -> str:
    return int(code).to_bytes(4, "big").decode("mac_roman", "replace")


# The reason macOS gives in a Quit request ("why?") when it logs out, restarts or shuts down.
QUIT_REASONS = {"rest": "restarting", "rrst": "restarting", "shut": "shutting down", "rsdn": "shutting down",
                "rlgo": "logging out", "logo": "logging out"}
SYSTEM_QUIT_SENDERS = ("com.apple.loginwindow", "loginwindow")  # what sends them


def system_quit_reason(request: dict | None) -> str:
    """'restarting', 'shutting down' or 'logging out' when a Quit request comes from macOS doing that; '' for a Quit
    from the Dock or another app (such as Vorssaint's Auto Quit)."""
    if not request:
        return ""
    reason = QUIT_REASONS.get(str(request.get("reason") or ""), "")
    if reason:
        return reason
    if str(request.get("sender") or "") in SYSTEM_QUIT_SENDERS:
        return "logging out, restarting or shutting down"
    return ""


def start_menu_bar(on_click: Callable[[str], None]) -> "MacMenuBar | None":
    """Create the macOS menu bar icon. Never fails the app: problems are written to menubar.log."""
    import traceback
    try:
        bar = MacMenuBar(on_click)
        message = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} menu bar icon ready (version {APP_VERSION}); Quit requests "
                   f"{'read by the app' if bar.reads_quit_requests else 'left to Tk'}\n")
    except Exception:  # noqa: BLE001 - the app works without the icon
        bar = None
        message = f"{time.strftime('%Y-%m-%d %H:%M:%S')} menu bar icon failed:\n{traceback.format_exc()}"
    try:
        menu_bar_log().write_text(message, encoding="utf-8")
    except OSError:
        pass
    return bar


def shorten(text: str, limit: int = 50) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


# ----------------------------------------------------------------------------------------------
# Updates from GitHub Releases
# ----------------------------------------------------------------------------------------------
# A release carries: app.py (Mac app and Linux install update themselves by replacing it),
# YouTubeOBSServer-Setup-<version>.exe (Windows), YouTubeOBSServer-<version>.dmg (new Mac installs), and
# SHA256SUMS.txt with a checksum for each. The check sends nothing but the app's name and version.

UPDATE_REPO = "bksrinivasvizag/youtube-obs-server"
UPDATE_API = os.environ.get("YTOBS_UPDATE_API") or f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{UPDATE_REPO}/releases/latest"
CHECKSUMS_ASSET = "SHA256SUMS.txt"


def version_tuple(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", str(text))[:3])


def http_get(url: str, timeout: float, limit: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"{APP_KEY}/{APP_VERSION}",
                                                   "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise OSError("The download is bigger than expected.")
    return data


class Release:
    def __init__(self, version: str, page: str, assets: dict, notes: str = ""):
        self.version, self.page, self.assets, self.notes = version, page, assets, notes

    @property
    def newer(self) -> bool:
        return version_tuple(self.version) > version_tuple(APP_VERSION)


def latest_release(timeout: float = 10) -> Release:
    """The newest published release on GitHub."""
    data = json.loads(http_get(UPDATE_API, timeout, 2_000_000))
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])
              if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")}
    version = str(data.get("tag_name", "")).strip().lstrip("vV")
    if not version_tuple(version):
        raise OSError("The latest release has no version number.")
    return Release(version, str(data.get("html_url") or RELEASES_PAGE), assets, str(data.get("body") or "")[:3000])


def update_method() -> str:
    """How this copy updates itself: "installer" (Windows), "app.py" (the Mac app, a Linux install) or "page"."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        return "installer"
    if getattr(sys, "frozen", False):
        return "page"  # a PyInstaller build on macOS/Linux: download the new disk image instead
    here = Path(__file__).resolve()
    if sys.platform == "darwin" and ".app/Contents/Resources" in here.as_posix():
        return "app.py"
    if sys.platform.startswith("linux") and here.parent == Path.home() / ".local/share/youtube-obs-server":
        return "app.py"
    return "page"  # running from a source checkout: update it with git


def update_asset(release: Release, method: str) -> str | None:
    if method == "installer":
        return next((n for n in release.assets if n.startswith("YouTubeOBSServer-Setup-") and n.endswith(".exe")), None)
    if method == "app.py" and "app.py" in release.assets:
        return "app.py"
    return None


def parse_checksums(text: str) -> dict:
    sums = {}
    for line in text.splitlines():
        match = re.match(r"\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if match:
            sums[match.group(2)] = match.group(1).lower()
    return sums


def download_update(release: Release, method: str, folder: Path) -> Path:
    """Download the update for this computer and check it against SHA256SUMS.txt. Raises OSError with a reason."""
    name = update_asset(release, method)
    if not name or CHECKSUMS_ASSET not in release.assets:
        raise OSError(f"Version {release.version} has no update file for this computer.")
    expected = parse_checksums(http_get(release.assets[CHECKSUMS_ASSET], 30, 100_000).decode("utf-8", "replace")).get(name)
    if not expected:
        raise OSError(f"{CHECKSUMS_ASSET} has no checksum for {name}.")
    data = http_get(release.assets[name], 300, 300_000_000)
    if hashlib.sha256(data).hexdigest() != expected:
        raise OSError("The download is damaged: its checksum doesn't match.")
    if method == "app.py":
        text = data.decode("utf-8")
        compile(text, "app.py", "exec")
        if f'APP_VERSION = "{release.version}"' not in text:
            raise OSError(f"The downloaded app.py isn't version {release.version}.")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return path


# Runs on its own after the app quits for an update (macOS/Linux): starts the new version, and if it doesn't
# answer as that version within a minute (or stops), puts the previous app.py back and starts that instead.
UPDATE_HELPER = r'''
import json, os, shutil, subprocess, sys, time, urllib.request
pid, target, backup, version, port, log = sys.argv[1:7]
command = json.loads(sys.argv[7])
def note(message):
    with open(log, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
def alive(p):
    try:
        os.kill(p, 0)
        return True
    except OSError:
        return False
def answers():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            return json.loads(r.read()).get("version")
    except Exception:
        return None
def start():
    return subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(60):
    if not alive(int(pid)):
        break
    time.sleep(0.5)
proc = start()
ok = False
for _ in range(60):
    if proc.poll() is not None:
        break
    if answers() == version:
        time.sleep(15)
        ok = proc.poll() is None and answers() == version
        break
    time.sleep(1)
if ok:
    note(f"update: now running version {version}")
    sys.exit(0)
note(f"update: version {version} didn't start properly; putting the previous version back")
if proc.poll() is None:
    proc.terminate()
    try:
        proc.wait(10)
    except Exception:
        proc.kill()
mode = os.stat(target).st_mode
os.chmod(target, mode | 0o200)
shutil.copyfile(backup, target)
os.chmod(target, mode)
start()
for _ in range(40):
    if answers():
        note(f"update: previous version {answers()} is running again")
        break
    time.sleep(1)
else:
    note("update: the previous version didn't answer either; open the app by hand")
'''


def start_update(path: Path, method: str, version: str, port: int, target: Path | None = None) -> None:
    """Start installing a downloaded update. The caller quits the app right after."""
    if method == "installer":
        args = [str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RESTARTAPP"]
        programs = str(Path(os.environ.get("LOCALAPPDATA", "~")) / "Programs").lower()
        args.append("/CURRENTUSER" if str(Path(sys.executable).resolve()).lower().startswith(programs) else "/ALLUSERS")
        # Wait 3 seconds first, so this app has quit before the installer looks for it.
        command = "ping -n 4 127.0.0.1 >nul & " + subprocess.list2cmdline(args)
        subprocess.Popen(["cmd", "/c", command], creationflags=0x08000000 | 0x00000008)  # no window, detached
        return
    target = target or Path(__file__).resolve()
    backup = data_dir() / "app-before-update.py"
    # The Mac app's app.py is read-only and copy2 keeps that, so the backup from the last update couldn't be
    # replaced and every later update failed with "Permission denied". Replace it, and keep the new one writable.
    if backup.exists():
        os.chmod(backup, backup.stat().st_mode | 0o200)
        backup.unlink()
    shutil.copy2(target, backup)
    os.chmod(backup, backup.stat().st_mode | 0o200)
    mode = target.stat().st_mode
    os.chmod(target, mode | 0o200)
    target.write_bytes(path.read_bytes())
    os.chmod(target, mode)
    command = list(getattr(sys, "orig_argv", [])) or [sys.executable, str(target)]
    if "--startup" not in command:
        command.append("--startup")  # starts the server, hidden, like at sign-in
    helper = data_dir() / "update_helper.py"
    helper.write_text(UPDATE_HELPER, encoding="utf-8")
    subprocess.Popen([sys.executable, "-I", str(helper), str(os.getpid()), str(target), str(backup), version, str(port),
                      str(data_dir() / "app.log"), json.dumps(command)],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


# ----------------------------------------------------------------------------------------------
# Desktop window
# ----------------------------------------------------------------------------------------------
if sys.platform == "darwin":
    # The macOS app ships its own Tcl/Tk; tell Tk where its script folders are.
    for _variable, _folder, _marker in (("TCL_LIBRARY", "tcl8.6", "init.tcl"), ("TK_LIBRARY", "tk8.6", "tk.tcl")):
        _path = Path(sys.prefix) / "lib" / _folder
        if _variable not in os.environ and (_path / _marker).is_file():
            os.environ[_variable] = str(_path)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # the web server still runs with --headless
    tk = None  # type: ignore[assignment]

if sys.platform == "win32":
    FONT = "Segoe UI"
elif sys.platform == "darwin":
    FONT = "Helvetica Neue"
else:
    FONT = "DejaVu Sans"

BG, CARD, LINE, TEXT, MUTED = "#101827", "#1b293b", "#2b3c52", "#f2f6fc", "#9badc4"
ACCENT, ACCENT_TEXT, BUTTON, BUTTON_HOVER, BAD = "#59d2b0", "#09231c", "#29384c", "#34465e", "#ff9c8f"
SELECT = "#2c4a5e"

# Text size. Tk on macOS draws 1 pixel per point, so the 9-10 pt text that suits Windows looks tiny on a Mac.
TEXT_SIZES = (100, 115, 130, 150, 175, 200)  # percent, as offered in Settings
DEFAULT_TEXT_SIZE = 130 if sys.platform == "darwin" else 100
TEXT_SCALE = 1.0
_FONTS: dict = {}  # (points at 100%, bold) -> named Tk font; resizing one resizes every widget using it


def px(value: float) -> int:
    """A size in pixels at the current text size."""
    return max(1, round(value * TEXT_SCALE))


def ui_font(size: int, bold: bool = False):
    """The app's font at `size` points (at 100%). It grows and shrinks with the Text size setting."""
    key = (size, bold)
    if key not in _FONTS:
        import tkinter.font as tkfont
        _FONTS[key] = tkfont.Font(family=FONT, size=px(size), weight="bold" if bold else "normal")
    return _FONTS[key]


def set_text_scale(percent: int) -> None:
    global TEXT_SCALE
    TEXT_SCALE = percent / 100
    for (size, _bold), font in _FONTS.items():
        font.configure(size=px(size))


def setup_style(root, text_size: int = 100) -> None:
    global TEXT_SCALE
    TEXT_SCALE = text_size / 100
    _FONTS.clear()  # named fonts belong to one Tk window
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT, fieldbackground=CARD, bordercolor=LINE, lightcolor=CARD,
                    darkcolor=CARD, troughcolor=BG, focuscolor=ACCENT, selectbackground=SELECT,
                    selectforeground=TEXT, insertcolor=TEXT, font=ui_font(10))
    for widget_class in ("TEntry", "TCombobox", "TSpinbox"):  # text boxes take their font from here, not the style
        root.option_add(f"*{widget_class}.font", str(ui_font(10)))
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Muted.TLabel", foreground=MUTED, font=ui_font(9))
    style.configure("Bad.TLabel", foreground=BAD, font=ui_font(9))
    style.configure("Good.TLabel", foreground=ACCENT, font=ui_font(9))
    style.configure("Title.TLabel", font=ui_font(18, True))
    style.configure("Heading.TLabel", font=ui_font(14, True))
    style.configure("Kicker.TLabel", foreground=ACCENT, font=ui_font(9, True))
    style.configure("Section.TLabel", foreground=MUTED, font=ui_font(9, True))
    style.configure("Card.TLabel", background=CARD)
    style.configure("CardBold.TLabel", background=CARD, font=ui_font(10, True))
    style.configure("CardBig.TLabel", background=CARD, font=ui_font(13, True))
    style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED, font=ui_font(9))
    style.configure("CardSection.TLabel", background=CARD, foreground=MUTED, font=ui_font(8, True))
    style.configure("CardAccent.TLabel", background=CARD, foreground=ACCENT, font=ui_font(10, True))
    style.configure("TButton", background=BUTTON, foreground=TEXT, borderwidth=0, padding=(12, 6), font=ui_font(9, True))
    style.map("TButton", background=[("disabled", CARD), ("active", BUTTON_HOVER)], foreground=[("disabled", "#5d6b7e")])
    style.configure("Accent.TButton", background=ACCENT, foreground=ACCENT_TEXT)
    style.map("Accent.TButton", background=[("disabled", CARD), ("active", "#7fe3c6")], foreground=[("disabled", "#5d6b7e")])
    # FTB (fade to black): solid red; while active it flashes between the bright and the dim style
    style.configure("FTB.TButton", background="#d32f2f", foreground="#ffffff", font=ui_font(10, True))
    style.map("FTB.TButton", background=[("disabled", CARD), ("active", "#e53935")], foreground=[("disabled", "#5d6b7e")])
    style.configure("FTBFlash.TButton", background="#ff1744", foreground="#ffffff", font=ui_font(10, True))
    style.map("FTBFlash.TButton", background=[("active", "#ff5252")])
    style.configure("FTBDim.TButton", background="#4a1015", foreground="#ff8a80", font=ui_font(10, True))
    style.map("FTBDim.TButton", background=[("active", "#5c1a1f")])
    style.configure("Link.TButton", background=CARD, foreground=ACCENT, padding=(6, 2))
    style.configure("LinkBg.TButton", background=BG, foreground=ACCENT, padding=(4, 2))
    style.map("LinkBg.TButton", background=[("active", BG)], foreground=[("active", "#8ff0d3")])
    style.configure("CardNext.TLabel", background=CARD, foreground=ACCENT, font=ui_font(9))
    style.configure("TRadiobutton", background=BG, foreground=TEXT, indicatorbackground=CARD, indicatorforeground=ACCENT_TEXT,
                    indicatormargin=(0, 0, 8, 0), padding=(0, 3))
    style.map("TRadiobutton", background=[("active", BG)], indicatorbackground=[("selected", ACCENT), ("active", BUTTON)])
    style.map("Link.TButton", background=[("active", CARD)], foreground=[("active", "#8ff0d3")])
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(18, 8), borderwidth=0, font=ui_font(10, True))
    style.map("TNotebook.Tab", background=[("selected", CARD), ("active", "#16223a")], foreground=[("selected", TEXT)],
              lightcolor=[("selected", CARD)], bordercolor=[("selected", LINE)])
    style.configure("TEntry", fieldbackground=CARD, foreground=TEXT, padding=7, insertcolor=TEXT)
    style.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", CARD)])
    style.configure("TSpinbox", fieldbackground=CARD, foreground=TEXT, arrowcolor=TEXT, background=BUTTON, padding=6)
    style.configure("TCombobox", fieldbackground=CARD, foreground=TEXT, background=BUTTON, arrowcolor=TEXT, padding=6)
    style.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", TEXT)],
              selectbackground=[("readonly", CARD)], selectforeground=[("readonly", TEXT)], bordercolor=[("focus", ACCENT)])
    style.configure("Url.TCombobox", foreground=ACCENT, padding=4)  # a choice of links (Connect tab)
    style.map("Url.TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", ACCENT)],
              selectbackground=[("readonly", CARD)], selectforeground=[("readonly", ACCENT)], bordercolor=[("focus", ACCENT)])
    style.configure("TCheckbutton", background=BG, foreground=TEXT, indicatorbackground=CARD, indicatorforeground=ACCENT_TEXT,
                    indicatormargin=(0, 0, 8, 0), padding=(0, 3))
    style.map("TCheckbutton", background=[("active", BG)], indicatorbackground=[("selected", ACCENT), ("active", BUTTON)])
    style.configure("Card.TCheckbutton", background=CARD)
    style.map("Card.TCheckbutton", background=[("active", CARD)])
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, rowheight=px(30), borderwidth=0)
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=BG, foreground=MUTED, font=ui_font(9, True), borderwidth=0, padding=(6, 6))
    style.map("Treeview.Heading", background=[("active", BG)])
    for name in ("TScrollbar", "Vertical.TScrollbar"):
        style.configure(name, background=BUTTON, troughcolor=CARD, arrowcolor=TEXT, bordercolor=CARD,
                        lightcolor=BUTTON, darkcolor=BUTTON, gripcount=0, borderwidth=0)
        style.map(name, background=[("active", BUTTON_HOVER)])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECT)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", str(ui_font(10)))


def route_label(route: dict) -> str:
    return f"{route['name']}  ({route['path']})"


# ----------------------------------------------------------------------------------------------
# QR codes (for the phone remote and the full control page), made here: no internet, no extra package
# ----------------------------------------------------------------------------------------------
# Byte mode, error correction level M, versions 1-10 (up to 213 bytes: plenty for a web address).
QR_ECC_PER_BLOCK = (0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26)  # level M, by version
QR_BLOCKS = (0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5)


def _qr_multiply(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _qr_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _qr_multiply(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _qr_multiply(root, 0x02)
    return result


def _qr_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _qr_multiply(coef, factor)
    return result


def _qr_raw_modules(ver: int) -> int:
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        count = ver // 7 + 2
        result -= (25 * count - 10) * count - 55
        if ver >= 7:
            result -= 36
    return result


def _qr_alignment(ver: int) -> list[int]:
    if ver == 1:
        return []
    count, size = ver // 7 + 2, ver * 4 + 17
    step = (ver * 8 + count * 3 + 5) // (count * 4 - 4) * 2
    return list(reversed([size - 7 - i * step for i in range(count - 1)] + [6]))


def _qr_format_bits(mask: int, level: int = 0) -> int:
    data = (level << 3) | mask  # level M is 00 (L 01, Q 11, H 10)
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return (data << 10 | rem) ^ 0x5412


def _qr_version_bits(ver: int) -> int:
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return ver << 12 | rem


QR_MASKS = (lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
            lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
            lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
            lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0)


def _qr_penalty(grid: list[list[bool]]) -> int:
    size, score = len(grid), 0
    lines = [row for row in grid] + [[grid[y][x] for y in range(size)] for x in range(size)]
    finder = (True, False, True, True, True, False, True)
    for line in lines:
        run = 1
        for i in range(1, size + 1):
            if i < size and line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + run - 5
                run = 1
        for i in range(size - 6):  # a finder-like 1:1:3:1:1 with 4 light modules on one side
            if tuple(line[i:i + 7]) == finder:
                before = line[max(0, i - 4):i]
                after = line[i + 7:i + 11]
                if (len(before) == 4 and not any(before)) or (len(after) == 4 and not any(after)):
                    score += 40
    for y in range(size - 1):
        for x in range(size - 1):
            if grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]:
                score += 3
    dark = sum(sum(row) for row in grid)
    score += abs(dark * 20 - size * size * 10) // (size * size) * 10
    return score


def qr_matrix(text: str) -> list[list[bool]]:
    """The QR code for text: rows of modules, True = dark (without the quiet zone)."""
    data = text.encode("utf-8")
    ver = next((v for v in range(1, 11) if _qr_raw_modules(v) // 8 - QR_ECC_PER_BLOCK[v] * QR_BLOCKS[v]
                >= (4 + (8 if v < 10 else 16) + 8 * len(data) + 7) // 8), None)
    if ver is None:
        raise ValueError("Too long for a QR code here.")
    capacity = _qr_raw_modules(ver) // 8 - QR_ECC_PER_BLOCK[ver] * QR_BLOCKS[ver]
    bits = [0, 1, 0, 0] + [(len(data) >> i) & 1 for i in reversed(range(8 if ver < 10 else 16))]
    for byte in data:
        bits += [(byte >> i) & 1 for i in reversed(range(8))]
    bits += [0] * min(4, capacity * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(codewords) < capacity:
        codewords.append(pad)
        pad ^= 0xEC ^ 0x11
    # error correction, in blocks, then interleaved
    blocks_n, ecc_len = QR_BLOCKS[ver], QR_ECC_PER_BLOCK[ver]
    raw = _qr_raw_modules(ver) // 8
    short_n, short_len = blocks_n - raw % blocks_n, raw // blocks_n
    divisor, blocks, k = _qr_divisor(ecc_len), [], 0
    for i in range(blocks_n):
        part = codewords[k:k + short_len - ecc_len + (0 if i < short_n else 1)]
        k += len(part)
        ecc = _qr_remainder(part, divisor)
        blocks.append(part + ([0] if i < short_n else []) + ecc)
    final = [blk[i] for i in range(len(blocks[0])) for j, blk in enumerate(blocks)
             if i != short_len - ecc_len or j >= short_n]
    # function patterns
    size = ver * 4 + 17
    grid = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def put(x, y, dark):
        grid[y][x], fixed[y][x] = dark, True
    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                if 0 <= cx + dx < size and 0 <= cy + dy < size:
                    put(cx + dx, cy + dy, max(abs(dx), abs(dy)) not in (2, 4))
    align = _qr_alignment(ver)
    last = len(align) - 1
    for i, ax in enumerate(align):
        for j, ay in enumerate(align):
            if (i, j) not in ((0, 0), (0, last), (last, 0)):
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        put(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(mask):
        f = _qr_format_bits(mask)
        bit = lambda i: (f >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            put(8, i, bit(i))
        put(8, 7, bit(6))
        put(8, 8, bit(7))
        put(7, 8, bit(8))
        for i in range(9, 15):
            put(14 - i, 8, bit(i))
        for i in range(8):
            put(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            put(8, size - 15 + i, bit(i))
        put(8, size - 8, True)
    draw_format(0)  # reserves the format areas
    if ver >= 7:
        v = _qr_version_bits(ver)
        for i in range(18):
            a, b, dark = size - 11 + i % 3, i // 3, (v >> i) & 1 == 1
            put(a, b, dark)
            put(b, a, dark)
    # the data, in the zigzag
    i, total = 0, len(final) * 8
    for right in range(size - 1, 0, -2):
        if right <= 6:
            right -= 1
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if (right + 1) & 2 == 0 else vert
                if not fixed[y][x] and i < total:
                    grid[y][x] = (final[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
    # the mask with the lowest penalty
    best = None
    for mask, rule in enumerate(QR_MASKS):
        trial = [[grid[y][x] != (not fixed[y][x] and rule(x, y)) for x in range(size)] for y in range(size)]
        saved = grid
        grid = trial
        draw_format(mask)
        score = _qr_penalty(grid)
        if best is None or score < best[0]:
            best = (score, grid)
        grid = saved
    return best[1]


class QRDialog:
    """A large QR code for an address, to scan with a phone camera."""

    def __init__(self, app: "App", title: str, url: str, note: str):
        top = self.top = tk.Toplevel(app.root)
        top.title(title)
        top.configure(bg=BG)
        top.transient(app.root)
        top.resizable(False, False)
        frame = ttk.Frame(top, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=title, style="Heading.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Scan with the phone's camera to open it.", style="Muted.TLabel").pack(anchor="w", pady=(2, 10))
        matrix = qr_matrix(url)
        quiet = 4
        cells = len(matrix) + quiet * 2
        cell = max(4, px(300) // cells)
        canvas = tk.Canvas(frame, width=cells * cell, height=cells * cell, bg="#ffffff", highlightthickness=0)
        canvas.pack()
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    x0, y0 = (x + quiet) * cell, (y + quiet) * cell
                    canvas.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill="#000000", width=0)
        self.canvas, self.matrix = canvas, matrix
        ttk.Label(frame, text=url, style="Good.TLabel").pack(anchor="w", pady=(10, 0))
        if note:
            ttk.Label(frame, text=note, style="Muted.TLabel", wraplength=px(320), justify="left").pack(anchor="w", pady=(4, 0))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Close", command=top.destroy).pack(side="right")
        ttk.Button(buttons, text="Copy address", command=lambda: app.copy(url, title)).pack(side="right", padx=(0, 8))
        top.bind("<Escape>", lambda _e: top.destroy())
        app.center(top)
        top.focus_set()


class RouteDialog:
    """Add or edit one route."""

    def __init__(self, app: "App", route: dict | None):
        self.app = app
        self.original = route["path"] if route else None
        self.path_touched = route is not None
        top = self.top = tk.Toplevel(app.root)
        top.title("Edit route" if route else "Add route")
        top.configure(bg=BG)
        top.transient(app.root)
        top.resizable(False, False)
        frame = ttk.Frame(top, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Edit route" if route else "Add a route", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(frame, text="A route is a web address on this server that OBS can show, like /peace.",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 10))

        self.name_var = tk.StringVar(value=route["name"] if route else "")
        self.path_var = tk.StringVar(value=route["path"] if route else "")
        self.source_var = tk.StringVar(value=route["source"] if route else "")
        self.switch_var = tk.BooleanVar(value=route["switchable"] if route else False)
        # "live": a channel's live stream (from an @handle, channel link or ID, or any video of the channel);
        # "link": one video or playlist
        self.mode_var = tk.StringVar(value="link" if route and route["type"] != "channel" else "live")
        self.resolved: tuple[str, str, str] | None = None  # (text, channel ID, channel name) found for "live"
        self.lookup_job = None
        self.lookup_seq = 0

        name_entry = self.field(frame, "NAME", self.name_var, "Shown in the app and on the remote, for example “Madhuban Murlis”.")
        path_entry = self.field(frame, "PATH", self.path_var, "Letters, numbers, - and _ only. OBS will use "
                                f"http://127.0.0.1:{app.store.get('port')}/<path>.")
        path_entry.bind("<Key>", lambda _e: setattr(self, "path_touched", True))
        ttk.Label(frame, text="PLAYS", style="Section.TLabel").pack(anchor="w", pady=(10, 4))
        modes = ttk.Frame(frame)
        modes.pack(anchor="w")
        for value, text in (("live", "Channel live"), ("link", "A video or playlist")):
            ttk.Radiobutton(modes, text=text, value=value, variable=self.mode_var,
                            command=self.mode_changed).pack(side="left", padx=(0, 18))
        self.source_title = ttk.Label(frame, text="", style="Section.TLabel")
        self.source_title.pack(anchor="w", pady=(10, 4))
        self.source_entry = ttk.Entry(frame, textvariable=self.source_var, width=60)
        self.source_entry.pack(fill="x")
        self.detect_label = ttk.Label(frame, text="", style="Muted.TLabel", wraplength=px(470), justify="left")
        self.detect_label.pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(frame, text="Switchable: can be changed from Now playing and the phone remote",
                        variable=self.switch_var).pack(anchor="w", pady=(14, 0))
        self.error_label = ttk.Label(frame, text="", style="Bad.TLabel", wraplength=px(470), justify="left")
        self.error_label.pack(anchor="w", pady=(10, 0))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(12, 0))
        self.save_btn = ttk.Button(buttons, text="Save route", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=top.destroy).pack(side="right", padx=(0, 8))

        self.name_var.trace_add("write", self.suggest_path)
        self.source_var.trace_add("write", self.detect)
        self.mode_changed()
        top.bind("<Return>", lambda _e: self.save())
        top.bind("<Escape>", lambda _e: top.destroy())
        app.center(top)
        top.grab_set()
        (self.source_entry if route else name_entry).focus_set()

    def field(self, parent, label: str, var, hint: str | None):
        ttk.Label(parent, text=label, style="Section.TLabel").pack(anchor="w", pady=(10, 4))
        entry = ttk.Entry(parent, textvariable=var, width=60)
        entry.pack(fill="x")
        if hint:
            ttk.Label(parent, text=hint, style="Muted.TLabel", wraplength=px(470), justify="left").pack(anchor="w", pady=(3, 0))
        return entry

    def suggest_path(self, *_args) -> None:
        if not self.path_touched:
            slug = re.sub(r"[^a-z0-9]+", "", self.name_var.get().lower())[:40]
            self.path_var.set("/" + slug if slug else "")

    def mode_changed(self) -> None:
        live = self.mode_var.get() == "live"
        self.source_title.configure(text="CHANNEL" if live else "YOUTUBE LINK")
        self.error_label.configure(text="")
        self.detect()

    def detect(self, *_args) -> None:
        text = self.source_var.get().strip()
        live = self.mode_var.get() == "live"
        if self.lookup_job:
            self.top.after_cancel(self.lookup_job)
            self.lookup_job = None
        if not text:
            self.detect_label.configure(style="Muted.TLabel", text=(
                "Paste the channel's @handle or link, its ID, or any video from the channel. The route always shows "
                "what the channel has live." if live else "Paste a video or playlist link, or its ID."))
            return
        try:
            kind, value = parse_source(text)
        except SourceError as exc:
            self.detect_label.configure(text=str(exc), style="Bad.TLabel")
            return
        if not live:
            if kind == "lookup":
                self.detect_label.configure(text="Live channel. The app will look up the channel ID when you save.", style="Good.TLabel")
            else:
                self.detect_label.configure(text=f"{TYPE_LABELS[kind]} · {value}", style="Good.TLabel")
            return
        if kind == "playlist":
            self.detect_label.configure(text="A playlist has no live stream. Paste the channel's link or @handle, "
                                             "or choose “A video or playlist”.", style="Bad.TLabel")
            return
        if self.resolved and self.resolved[0] == text:
            return self.show_channel(*self.resolved[1:])
        self.detect_label.configure(text="Finding the channel on YouTube…", style="Muted.TLabel")
        self.lookup_job = self.top.after(700, lambda: self.look_up(text))  # wait until typing or pasting stops

    def look_up(self, text: str, then=None) -> None:
        """Find the channel in the background; then show it (and save, when called from Save)."""
        self.lookup_job = None
        self.lookup_seq += 1
        seq = self.lookup_seq

        def work():
            try:
                channel_id, name = resolve_channel_live(text)
                self.app.post(lambda: self.found(seq, text, channel_id, name, then))
            except SourceError as exc:
                message = str(exc)
                self.app.post(lambda: self.not_found(seq, message, then))
        threading.Thread(target=work, daemon=True).start()

    def found(self, seq: int, text: str, channel_id: str, name: str, then) -> None:
        if not self.top.winfo_exists() or seq != self.lookup_seq:
            return
        self.resolved = (text, channel_id, name)
        if name and not self.name_var.get().strip():
            self.name_var.set(name)  # also suggests the path
        if self.source_var.get().strip() == text:
            self.show_channel(channel_id, name)
        if then:
            then()

    def not_found(self, seq: int, message: str, then) -> None:
        if not self.top.winfo_exists() or seq != self.lookup_seq:
            return
        self.detect_label.configure(text=message, style="Bad.TLabel")
        if then:
            self.fail(message)

    def show_channel(self, channel_id: str, name: str) -> None:
        self.detect_label.configure(style="Good.TLabel", text=(
            f"✓ Channel: {name or channel_id}\nLive link: {watch_url('channel', channel_id)}"))

    def save(self) -> None:
        if str(self.save_btn.cget("state")) == "disabled":
            return
        text = self.source_var.get().strip()
        if self.mode_var.get() == "live":
            try:
                parse_source(text)
            except SourceError as exc:
                self.error_label.configure(text=str(exc), style="Bad.TLabel")
                return
            if self.resolved and self.resolved[0] == text:
                return self.finish("channel", self.resolved[1], self.resolved[2])
            self.save_btn.configure(state="disabled")
            self.error_label.configure(text="Finding the channel on YouTube…", style="Muted.TLabel")
            if self.lookup_job:
                self.top.after_cancel(self.lookup_job)
            self.look_up(text, then=lambda: self.finish("channel", self.resolved[1], self.resolved[2]))
            return
        try:
            kind, value = parse_source(text)
        except SourceError as exc:
            self.error_label.configure(text=str(exc), style="Bad.TLabel")
            return
        if kind != "lookup":
            self.finish(kind, value, "")
            return
        self.save_btn.configure(state="disabled")
        self.error_label.configure(text="Looking up the channel on YouTube…", style="Muted.TLabel")

        def work():
            try:
                channel_id, name = lookup_channel(value)
                self.app.post(lambda: self.finish("channel", channel_id, name))
            except SourceError as exc:
                message = str(exc)
                self.app.post(lambda: self.fail(message))
        threading.Thread(target=work, daemon=True).start()

    def fail(self, message: str) -> None:
        if self.top.winfo_exists():
            self.save_btn.configure(state="normal")
            self.error_label.configure(text=message, style="Bad.TLabel")

    def finish(self, kind: str, value: str, found_name: str) -> None:
        if not self.top.winfo_exists():
            return
        path = self.path_var.get().strip()
        name = self.name_var.get().strip() or found_name
        route = {"path": path, "name": name, "type": kind, "source": value, "switchable": self.switch_var.get(),
                 "title": found_name if kind == "channel" else ""}
        try:
            self.app.store.save_route(self.original, route)
        except SourceError as exc:
            self.fail(str(exc))
            return
        if not route["title"]:
            fill_title_later(self.app.store, kind, value)
        self.top.destroy()
        self.app.flash(f"Route {'/' + path.strip('/')} saved.")


class ScheduleDialog:
    """Add or edit one schedule item."""

    def __init__(self, app: "App", entry: dict | None):
        self.app = app
        self.entry = entry
        top = self.top = tk.Toplevel(app.root)
        top.title("Edit schedule item" if entry else "Add schedule item")
        top.configure(bg=BG)
        top.transient(app.root)
        top.resizable(False, False)
        frame = ttk.Frame(top, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Edit schedule item" if entry else "Add a schedule item", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(frame, text="At this time, the route switches to what you choose below.",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 4))

        app.section(frame, "TIME (24-HOUR CLOCK)", 10)
        row = ttk.Frame(frame)
        row.pack(anchor="w")
        hour, minute = (entry["time"].split(":") if entry else ("06", "30"))
        self.hour_var, self.minute_var = tk.StringVar(value=hour), tk.StringVar(value=minute)
        ttk.Spinbox(row, from_=0, to=23, textvariable=self.hour_var, width=4, format="%02.0f", wrap=True).pack(side="left")
        ttk.Label(row, text=" : ", font=ui_font(12, True)).pack(side="left")
        ttk.Spinbox(row, from_=0, to=59, textvariable=self.minute_var, width=4, format="%02.0f", wrap=True).pack(side="left")

        app.section(frame, "DAYS", 14)
        row = ttk.Frame(frame)
        row.pack(anchor="w")
        chosen = entry["days"] if entry else list(range(7))
        self.day_vars = [tk.BooleanVar(value=i in chosen) for i in range(7)]
        for i, name in enumerate(DAY_NAMES):
            ttk.Checkbutton(row, text=name, variable=self.day_vars[i]).pack(side="left", padx=(0, 10))
        quick = ttk.Frame(frame)
        quick.pack(anchor="w", pady=(4, 0))
        for text, days in (("Every day", range(7)), ("Mon–Fri", range(5)), ("Sat–Sun", (5, 6))):
            ttk.Button(quick, text=text, style="LinkBg.TButton",
                       command=lambda d=tuple(days): [v.set(i in d) for i, v in enumerate(self.day_vars)]).pack(side="left", padx=(0, 6))

        app.section(frame, "ROUTE TO SWITCH", 14)
        routes = [r for r in app.store.get("routes") if r["switchable"]]
        self.route_paths = [r["path"] for r in routes]
        self.route_box = ttk.Combobox(frame, state="readonly", values=[route_label(r) for r in routes], width=56)
        self.route_box.pack(fill="x")
        if routes:
            wanted = (entry["path"] if entry else "/youtubelink").lower()
            lowered = [p.lower() for p in self.route_paths]
            self.route_box.current(lowered.index(wanted) if wanted in lowered else 0)
        else:
            ttk.Label(frame, text="No switchable routes. In Routes, edit a route and tick “Switchable” first.",
                      style="Bad.TLabel").pack(anchor="w", pady=(4, 0))

        app.section(frame, "PLAY", 14)
        # hidden channels are left out, except the one this item already plays
        channels = [r for r in app.store.get("routes") if r["type"] == "channel" and not r["switchable"]
                    and (not r.get("hidden") or (entry and entry["type"] == "channel" and r["source"] == entry["source"]))]
        self.channels = channels
        match = next((i for i, c in enumerate(channels) if entry and entry["type"] == "channel" and c["source"] == entry["source"]), None)
        self.mode = tk.StringVar(value="channel" if (entry is None and channels) or match is not None else "link")
        ttk.Radiobutton(frame, text="A channel live", variable=self.mode, value="channel").pack(anchor="w")
        self.channel_box = ttk.Combobox(frame, state="readonly", values=[route_label(c) for c in channels], width=56)
        self.channel_box.pack(fill="x", padx=(26, 0), pady=(2, 8))
        if channels:
            self.channel_box.current(match or 0)
        self.channel_box.bind("<<ComboboxSelected>>", lambda _e: self.mode.set("channel"))
        ttk.Radiobutton(frame, text="A YouTube link or ID (video, playlist or channel)", variable=self.mode, value="link").pack(anchor="w")
        self.link_var = tk.StringVar(value=entry["source"] if entry and match is None else "")
        link_entry = ttk.Entry(frame, textvariable=self.link_var, width=58)
        link_entry.pack(fill="x", padx=(26, 0), pady=(2, 0))
        link_entry.bind("<FocusIn>", lambda _e: self.mode.set("link"))
        self.detect_label = ttk.Label(frame, text="", style="Muted.TLabel", wraplength=px(470), justify="left")
        self.detect_label.pack(anchor="w", padx=(26, 0), pady=(3, 0))
        self.link_var.trace_add("write", self.detect)
        self.detect()

        self.enabled_var = tk.BooleanVar(value=entry["enabled"] if entry else True)
        ttk.Checkbutton(frame, text="On (untick to pause this item without deleting it)", variable=self.enabled_var).pack(anchor="w", pady=(14, 0))
        self.error_label = ttk.Label(frame, text="", style="Bad.TLabel", wraplength=px(470), justify="left")
        self.error_label.pack(anchor="w", pady=(8, 0))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(10, 0))
        self.save_btn = ttk.Button(buttons, text="Save", style="Accent.TButton", command=self.save, width=10)
        self.save_btn.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=top.destroy).pack(side="right", padx=(0, 8))
        if not routes:
            self.save_btn.configure(state="disabled")
        top.bind("<Return>", lambda _e: self.save())
        top.bind("<Escape>", lambda _e: top.destroy())
        app.center(top)
        top.grab_set()

    def detect(self, *_args) -> None:
        text = self.link_var.get().strip()
        if not text:
            self.detect_label.configure(text="", style="Muted.TLabel")
            return
        try:
            kind, value = parse_source(text)
            label = "Live channel (looked up when you save)" if kind == "lookup" else f"{TYPE_LABELS[kind]} · {value}"
            self.detect_label.configure(text=label, style="Good.TLabel")
        except SourceError as exc:
            self.detect_label.configure(text=str(exc), style="Bad.TLabel")

    def fail(self, message: str) -> None:
        if self.top.winfo_exists():
            self.save_btn.configure(state="normal")
            self.error_label.configure(text=message, style="Bad.TLabel")

    def save(self) -> None:
        if str(self.save_btn.cget("state")) == "disabled":
            return
        try:
            hour, minute = int(self.hour_var.get()), int(self.minute_var.get())
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError
        except ValueError:
            return self.fail("Use a time like 06:30: hours 0–23 and minutes 0–59.")
        self.time_text = f"{hour:02d}:{minute:02d}"
        self.days = [i for i, var in enumerate(self.day_vars) if var.get()]
        if not self.days:
            return self.fail("Pick at least one day.")
        index = self.route_box.current()
        if not 0 <= index < len(self.route_paths):
            return self.fail("Choose the route to switch.")
        self.path = self.route_paths[index]
        if self.mode.get() == "channel":
            chosen = self.channel_box.current()
            if not 0 <= chosen < len(self.channels):
                return self.fail("Choose a channel, or pick “A YouTube link”.")
            channel = self.channels[chosen]
            return self.finish("channel", channel["source"], channel["name"])
        try:
            kind, value = parse_source(self.link_var.get())
        except SourceError as exc:
            return self.fail(str(exc))
        if kind != "lookup":
            keep = self.entry.get("title", "") if self.entry and (self.entry["type"], self.entry["source"]) == (kind, value) else ""
            return self.finish(kind, value, keep)
        self.save_btn.configure(state="disabled")
        self.error_label.configure(text="Looking up the channel on YouTube…", style="Muted.TLabel")

        def work():
            try:
                channel_id, name = lookup_channel(value)
                self.app.post(lambda: self.finish("channel", channel_id, name))
            except SourceError as exc:
                message = str(exc)
                self.app.post(lambda: self.fail(message))
        threading.Thread(target=work, daemon=True).start()

    def finish(self, kind: str, value: str, title: str) -> None:
        if not self.top.winfo_exists():
            return
        raw = {"id": self.entry["id"] if self.entry else "", "time": self.time_text, "days": self.days,
               "path": self.path, "type": kind, "source": value, "title": title, "enabled": self.enabled_var.get()}
        try:
            entry = self.app.store.save_entry(raw)
        except SourceError as exc:
            return self.fail(str(exc))
        if not title:
            fill_title_later(self.app.store, kind, value)
        self.top.destroy()
        self.app.flash(f"Schedule item saved: {entry['time']}, {days_label(entry['days'])}.")


def add_edit_menu(root) -> None:
    """Right-click Cut / Copy / Paste / Select all on every text box in the window."""
    menu = tk.Menu(root, tearoff=0)
    state = {"w": None}

    def fire(event_name: str) -> None:
        w = state["w"]
        if w is not None:
            w.focus_set()
            w.event_generate(event_name)

    menu.add_command(label="Cut", command=lambda: fire("<<Cut>>"))
    menu.add_command(label="Copy", command=lambda: fire("<<Copy>>"))
    menu.add_command(label="Paste", command=lambda: fire("<<Paste>>"))
    menu.add_separator()
    menu.add_command(label="Select all", command=lambda: fire("<<SelectAll>>"))

    def show(event) -> None:
        w = event.widget
        if not isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            return
        state["w"] = w
        editable = str(w.cget("state")) not in ("disabled", "readonly")
        has_sel = bool(w.selection_present()) if hasattr(w, "selection_present") else bool(w.tag_ranges("sel"))
        menu.entryconfigure("Cut", state="normal" if editable and has_sel else "disabled")
        menu.entryconfigure("Copy", state="normal" if has_sel else "disabled")
        menu.entryconfigure("Paste", state="normal" if editable else "disabled")
        w.focus_set()
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    for button in ("<Button-3>", "<Button-2>") if sys.platform == "darwin" else ("<Button-3>",):
        root.bind_all(button, show)


class App:
    def __init__(self, root, store: Store, server: ServerController, scheduler: Scheduler,
                 instance: SingleInstance, at_login: bool):
        self.root, self.store, self.server, self.scheduler = root, store, server, scheduler
        self.window_hidden = False  # see hide_window
        self.closing = False
        self.option_vars: dict = {}  # Settings checkboxes saved as top-level settings (filled in build_settings)
        self.hidden_geometry, self.hidden_minsize = "", (1, 1)
        self.minute = ""
        self.events: queue.Queue = queue.Queue()
        self.lan: list[str] = []
        self.server_error = ""
        self.start_retry_job = None  # see start_server
        self.flash_job = None
        self.ftb_job = None  # the FTB button's flashing while faded to black
        self.ftb_bright = False
        self.picked_urls: dict[str, str] = {}  # the address chosen in each address list (Connect tab)
        self.target_paths: list[str] = []
        self.channel_paths: list[str] = []
        self.obs_paths: list[str] = []
        self.recent_items: list[dict] = []

        root.title(APP_NAME)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self.icon = tk.PhotoImage(file=str(resource_path("icon.png")))
            root.iconphoto(True, self.icon)
        except (tk.TclError, OSError):
            pass
        setup_style(root, store.get("text_size"))
        self.fit_window(initial=True)
        shortcut = "Command" if sys.platform == "darwin" else "Control"
        for keys, action in ((("plus", "equal", "KP_Add"), lambda _e: self.step_text_size(1)),
                             (("minus", "KP_Subtract"), lambda _e: self.step_text_size(-1)),
                             (("0",), lambda _e: self.apply_text_size(DEFAULT_TEXT_SIZE))):
            for key in keys:
                try:
                    root.bind(f"<{shortcut}-{key}>", action)
                except tk.TclError:
                    pass  # a key this Tk doesn't know
        self.menubar = start_menu_bar(lambda action: self.events.put(("menu", action))) if sys.platform == "darwin" else None
        if self.menubar:
            self.menubar.set_dock_icon(not store.get("menu_bar_only"))
            root.createcommand("::tk::mac::ReopenApplication", self.show_window)  # app opened again from Finder
        if sys.platform == "darwin":
            root.createcommand("::tk::mac::Quit", self.on_outside_quit)  # Quit from the Dock, macOS or another app
        self.quit_ignored_at = 0.0
        self.update_release: Release | None = None
        self.update_busy = False
        root.after(60_000, self.daily_update_check)  # first check a minute after starting
        self.build()

        store.listeners.append(lambda reason: self.events.put(("changed", reason)))
        scheduler.listeners.append(lambda message: self.events.put(("flash", message)))
        if instance.sock:
            instance.listen(lambda: self.events.put(("show", None)), lambda: self.events.put(("quit", None)))
        threading.Thread(target=self.load_lan, daemon=True).start()
        self.refresh_all({"reset"})
        start = at_login or store.get("auto_start")
        old_servers = [] if store.get("keep_old_mac_server") else legacy_mac_agents()
        if old_servers:
            # Ask before starting: the old server would otherwise keep answering OBS on this port.
            root.after(300, lambda: self.offer_old_server_shutdown(old_servers, start))
        else:
            if start:
                self.start_server(quiet=True, why="at sign-in" if at_login else "app opened",
                                  retry_until=time.monotonic() + START_RETRY_SECONDS)
            if at_login and store.get("start_minimized"):
                root.after(200, self.hide_window)
        scheduler.start()
        root.after(150, self.pump)

    # plumbing ------------------------------------------------------------------------------
    def post(self, callback: Callable[[], None]) -> None:
        """Run callback on the window thread (safe to call from any thread)."""
        self.events.put(("call", callback))

    def pump(self) -> None:
        reasons: set[str] = set()
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "changed":
                    reasons.add(payload)
                elif kind == "show":
                    self.show_window()
                elif kind == "quit":  # `app --quit`: the Windows taskbar menu, or a script
                    self.shutdown_now(f"quit: {JUMP_LIST_QUIT} (taskbar menu)" if sys.platform == "win32"
                                      else "quit: asked to stop and close (--quit)")
                elif kind == "call":
                    payload()
                elif kind == "flash":
                    self.flash(payload)
                elif kind == "menu":
                    self.menu_action(payload)
                if self.closing:
                    return  # the window is gone; nothing more to refresh
        except queue.Empty:
            pass
        if self.closing:
            return
        if reasons:
            self.refresh_all(reasons)
        minute = time.strftime("%H:%M")
        if minute != self.minute:  # "Today/Tomorrow" labels change with the clock
            self.minute = minute
            self.refresh_schedule()
            if minute == "03:00" and self.store.get("update_auto_install"):
                self.check_updates(install=True)  # the quiet time for automatic updates
        self.root.after(150, self.pump)

    # updates -------------------------------------------------------------------------------
    def daily_update_check(self) -> None:
        if self.store.get("update_check"):
            self.check_updates()
        self.root.after(24 * 3600 * 1000, self.daily_update_check)

    def check_updates(self, manual: bool = False, install: bool = False) -> None:
        """Ask GitHub for the newest release in the background; install it too when `install` is set."""
        if self.update_busy:
            return
        self.update_busy = True
        if manual:
            self.update_status.configure(text="Checking…", style="Muted.TLabel")

        def work():
            try:
                release, problem = latest_release(), ""
            except Exception as exc:  # noqa: BLE001 - no internet, GitHub down, not published yet
                release, problem = None, str(exc) or exc.__class__.__name__
            self.post(lambda: self.update_checked(release, problem, manual, install))
        threading.Thread(target=work, daemon=True).start()

    def update_checked(self, release: "Release | None", problem: str, manual: bool, install: bool) -> None:
        self.update_busy = False
        if release is None:
            self.update_status.configure(text=f"Couldn't check for updates: {shorten(problem, 80)}", style="Bad.TLabel")
            if manual:
                log_event(f"update check failed: {problem}")
            return
        if release.newer:
            first = self.update_release is None or self.update_release.version != release.version
            self.update_release = release
            if first:
                log_event(f"update: version {release.version} is available")
                self.flash(f"Version {release.version} is available. Settings → Updates, or the button below.")
            if install:
                self.install_update(auto=True)
        else:
            self.update_release = None
            self.update_status.configure(text=f"You have the newest version ({APP_VERSION}).", style="Good.TLabel")
        self.refresh_update_ui()

    def refresh_update_ui(self) -> None:
        release = self.update_release
        if release:
            self.update_status.configure(text=f"Version {release.version} is available (you have {APP_VERSION}).",
                                         style="Good.TLabel")
            self.update_btn.configure(text=f"Install {release.version}", state="normal")
            self.footer_update_btn.configure(text=f"Update to {release.version}")
            self.footer_update_btn.pack(side="right", padx=(0, 12), before=self.message)  # keeps its space
        else:
            self.update_btn.configure(text="Install update", state="disabled")
            self.footer_update_btn.pack_forget()
        self.refresh_menu_bar()

    def install_update(self, auto: bool = False) -> None:
        release = self.update_release
        if not release or self.update_busy:
            return
        method = update_method()
        if method == "page":
            if not auto:
                webbrowser.open(release.page)
                self.flash("The release page is open: download the new version there.")
            return
        if not auto:
            if self.window_hidden or self.root.state() == "withdrawn":
                self.show_window()
            if not messagebox.askyesno(
                    f"Update to {release.version}?",
                    f"Install version {release.version} now? (You have {APP_VERSION}.)\n\n"
                    "The app restarts by itself. Video already playing in OBS keeps playing; the server pauses "
                    "for a few seconds." + ("" if method == "installer" else
                                            "\n\nIf the new version doesn't start, the current one is put back."),
                    parent=self.root):
                return
        self.update_busy = True
        self.update_status.configure(text=f"Downloading version {release.version}…", style="Muted.TLabel")
        self.flash(f"Downloading version {release.version}…")
        log_event(f"update: installing version {release.version} ({'automatic' if auto else 'chosen in the app'})")
        port = self.server.port if self.server.running else self.store.get("port")

        def work():
            try:
                path = download_update(release, method, data_dir() / "updates")
                self.post(lambda: self.update_downloaded(path, method, release.version, port))
            except Exception as exc:  # noqa: BLE001
                message = str(exc) or exc.__class__.__name__
                self.post(lambda: self.update_failed(release.version, message))
        threading.Thread(target=work, daemon=True).start()

    def update_downloaded(self, path: Path, method: str, version: str, port: int) -> None:
        try:
            start_update(path, method, version, port)
        except Exception as exc:  # noqa: BLE001
            self.update_failed(version, str(exc) or exc.__class__.__name__)
            return
        self.shutdown_now(f"quit: updating to version {version}")

    def update_failed(self, version: str, message: str) -> None:
        self.update_busy = False
        log_event(f"update to {version} failed: {message}")
        self.update_status.configure(text=f"Update failed: {shorten(message, 80)}", style="Bad.TLabel")
        self.flash(f"Couldn't update to {version}: {message}", bad=True)

    def load_lan(self) -> None:
        addresses = lan_addresses()
        self.post(lambda: (setattr(self, "lan", addresses), self.refresh_connect()))

    def show_window(self) -> None:
        if self.window_hidden:  # undo hide_window's invisible 1-pixel window
            self.window_hidden = False
            self.root.minsize(*self.hidden_minsize)
            self.root.geometry(self.hidden_geometry)
            self.root.attributes("-alpha", 1.0)
        self.root.deiconify()
        if self.menubar:
            self.menubar.activate()  # without a Dock icon the window doesn't come forward by itself
        self.root.lift()
        self.root.focus_force()
        if sys.platform == "win32":
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))

    # text size -------------------------------------------------------------------------------
    def fit_window(self, initial: bool = False) -> None:
        """Size the window for the text size, never bigger than the screen."""
        most_w, most_h = self.root.winfo_screenwidth() - 40, self.root.winfo_screenheight() - 90
        width, height = min(px(920), most_w), min(px(750), most_h)
        minsize = (min(px(860), most_w), min(px(680), most_h))
        if self.window_hidden:  # keep the invisible window tiny; the new minimum applies when it's shown
            self.hidden_minsize = minsize
            return
        self.root.minsize(*minsize)
        if initial:
            self.root.geometry(f"{width}x{height}")
            return
        self.root.update_idletasks()
        now_w, now_h = self.root.winfo_width(), self.root.winfo_height()
        if now_w < width or now_h < height:  # grow for bigger text; never shrink what the user sized
            self.root.geometry(f"{max(now_w, width)}x{max(now_h, height)}")

    def apply_text_size(self, percent: int, save: bool = True) -> None:
        percent = min(max(int(percent), TEXT_SIZES[0]), TEXT_SIZES[-1])
        old = TEXT_SCALE
        set_text_scale(percent)
        if TEXT_SCALE != old:
            self.scale_widgets(self.root, TEXT_SCALE / old)
            ttk.Style(self.root).configure("Treeview", rowheight=px(30))
            self.fit_window()
        self.text_size_var.set(f"{percent}%")
        if save and self.store.get("text_size") != percent:
            self.store.update(text_size=percent)

    def set_quality(self) -> None:
        index = self.quality_box.current()
        if 0 <= index < len(self.quality_keys):
            quality = self.quality_keys[index]
            if player_quality(self.store.get("player")) != quality:
                self.store.update_player(quality=quality)
                self.flash(f"Video quality: {VIDEO_QUALITIES[quality][0]}. OBS sources reload in a few seconds.")

    def step_text_size(self, step: int) -> None:
        current = round(TEXT_SCALE * 100)
        if step > 0:
            bigger = [p for p in TEXT_SIZES if p > current]
            self.apply_text_size(bigger[0] if bigger else TEXT_SIZES[-1])
        else:
            smaller = [p for p in TEXT_SIZES if p < current]
            self.apply_text_size(smaller[-1] if smaller else TEXT_SIZES[0])

    def scale_widgets(self, widget, ratio: float) -> None:
        """Resize the pixel sizes that fonts don't cover: text wrapping widths and table columns."""
        for child in widget.winfo_children():
            try:
                wrap = int(float(str(child.cget("wraplength"))))
                if wrap > 0:
                    child.configure(wraplength=max(1, round(wrap * ratio)))
            except (tk.TclError, ValueError):
                pass
            if isinstance(child, ttk.Treeview):
                for column in child["columns"]:
                    child.column(column, width=max(1, round(int(child.column(column, "width")) * ratio)),
                                 minwidth=max(1, round(int(child.column(column, "minwidth")) * ratio)))
            self.scale_widgets(child, ratio)

    def menu_bar_only(self) -> bool:
        return bool(self.menubar) and bool(self.store.get("menu_bar_only"))

    def hide_window(self) -> None:
        """Out of sight but still running: into the menu bar icon, or minimized to the Dock or taskbar.

        With the menu bar icon the window stays open but invisible (fully transparent, 1 pixel). Closing or
        withdrawing it would leave the app with no open window, and tools like Vorssaint's "Auto Quit" then quit
        the app (seen on the Shantisarovar and Kachiguda Macs), which stops the server OBS uses.
        """
        if not self.menu_bar_only():
            self.root.iconify()
            return
        if self.window_hidden:
            return
        self.root.update_idletasks()
        self.hidden_geometry = self.root.geometry()
        self.hidden_minsize = self.root.minsize()
        self.window_hidden = True
        self.root.attributes("-alpha", 0.0)
        self.root.minsize(1, 1)
        self.root.geometry("1x1+0+0")

    def center(self, window) -> None:
        window.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - window.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - window.winfo_reqheight()) // 3
        window.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def flash(self, message: str, bad: bool = False) -> None:
        self.message.configure(text=message, style="Bad.TLabel" if bad else "Good.TLabel")
        if self.flash_job:
            self.root.after_cancel(self.flash_job)
        self.flash_job = self.root.after(5000, self.show_close_hint)

    def show_close_hint(self) -> None:
        """Put the how-to-close line back at the bottom (after a message, or when the menu bar setting changes)."""
        self.flash_job = None
        self.message.configure(text=close_hint(self.menu_bar_only()), style="Muted.TLabel")

    def copy(self, text: str, what: str = "Link") -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.flash(f"{what} copied: {text}")

    def local_url(self, path: str = "") -> str:
        return f"http://127.0.0.1:{self.store.get('port')}{path}"

    def section(self, parent, text: str, top: int = 16):
        label = ttk.Label(parent, text=text, style="Section.TLabel")
        label.pack(anchor="w", pady=(top, 6))
        return label

    def url_row(self, parent, url: str, open_button: bool = True, what: str = "Link",
                qr: tuple[str, str] | None = None) -> None:
        """A link with Copy and Open, and with qr=(title, note) a QR button that shows it as a code for a phone."""
        row = ttk.Frame(parent, style="Card.TFrame", padding=(12, 4))
        row.pack(fill="x", pady=(0, 5))
        ttk.Label(row, text=url, style="CardAccent.TLabel").pack(side="left")
        if qr:
            ttk.Button(row, text="QR", width=4, command=lambda: QRDialog(self, qr[0], url, qr[1])).pack(side="right", padx=(6, 0))
        if open_button:
            ttk.Button(row, text="Open", command=lambda: webbrowser.open(url)).pack(side="right")
        ttk.Button(row, text="Copy", command=lambda: self.copy(url, what)).pack(side="right", padx=(0, 6))

    def url_picker_row(self, parent, urls: list[str], what: str = "Link", qr: tuple[str, str] | None = None) -> None:
        """One row for several addresses: pick one in the list, then Copy, Open or show its QR code. The choice is
        kept when the tab is refreshed."""
        if len(urls) == 1:
            return self.url_row(parent, urls[0], what=what, qr=qr)
        row = ttk.Frame(parent, style="Card.TFrame", padding=(12, 4))
        row.pack(fill="x", pady=(0, 5))
        box = ttk.Combobox(row, state="readonly", values=urls, style="Url.TCombobox")
        keep = self.picked_urls.get(what)
        box.current(urls.index(keep) if keep in urls else 0)
        box.bind("<<ComboboxSelected>>", lambda _e: self.picked_urls.__setitem__(what, box.get()))
        if qr:
            ttk.Button(row, text="QR", width=4, command=lambda: QRDialog(self, qr[0], box.get(), qr[1])).pack(side="right", padx=(6, 0))
        ttk.Button(row, text="Open", command=lambda: webbrowser.open(box.get())).pack(side="right")
        ttk.Button(row, text="Copy", command=lambda: self.copy(box.get(), what)).pack(side="right", padx=(0, 6))
        box.pack(side="left", fill="x", expand=True, padx=(0, 10))

    # layout --------------------------------------------------------------------------------
    def build(self) -> None:
        outer = ttk.Frame(self.root, padding=(24, 16, 24, 8))
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer)
        header.pack(fill="x")
        titles = ttk.Frame(header)
        titles.pack(side="left")
        ttk.Label(titles, text="YOUTUBE  /  OBS", style="Kicker.TLabel").pack(anchor="w")
        ttk.Label(titles, text="Your local stream server", style="Title.TLabel").pack(anchor="w")
        status = ttk.Frame(header, style="Card.TFrame", padding=(14, 9))
        status.pack(side="right", anchor="s")
        self.status_dot = tk.Label(status, text="●", bg=CARD, fg=MUTED, font=ui_font(13))
        self.status_dot.pack(side="left")
        self.quit_btn = None
        if sys.platform == "darwin":  # on a Mac the window has no other Quit (✕ only hides it into the menu bar)
            self.quit_btn = ttk.Button(status, text="Quit", command=self.quit_app, width=6)
            self.quit_btn.pack(side="right", padx=(8, 0))
        self.power_btn = ttk.Button(status, text="Start server", style="Accent.TButton", command=self.toggle_server, width=12)
        self.power_btn.pack(side="right")
        self.ftb_btn = ttk.Button(status, text="FTB", style="FTB.TButton", command=self.toggle_black, width=5)
        self.ftb_btn.pack(side="right", padx=(0, 8))
        self.status_text = ttk.Label(status, text="Stopped", style="CardBold.TLabel")
        self.status_text.pack(side="left", padx=(6, 0))
        self.status_sub = ttk.Label(status, text="", style="CardMuted.TLabel")
        self.status_sub.pack(side="left", padx=(8, 16))

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill="both", expand=True, pady=(14, 0))
        self.tab_now = ttk.Frame(self.notebook, padding=(18, 4, 18, 14))
        self.tab_routes = ttk.Frame(self.notebook, padding=(18, 14, 18, 14))
        self.tab_schedule = ttk.Frame(self.notebook, padding=(18, 14, 18, 14))
        self.tab_connect = ttk.Frame(self.notebook, padding=(18, 4, 18, 14))
        self.tab_settings = ttk.Frame(self.notebook, padding=(18, 4, 18, 14))
        for tab, text in ((self.tab_now, "Now playing"), (self.tab_routes, "Routes"), (self.tab_schedule, "Schedule"),
                          (self.tab_connect, "Connect"), (self.tab_settings, "Settings")):
            self.notebook.add(tab, text=text)
        self.build_now()
        self.build_routes()
        self.build_schedule()
        self.build_connect()
        self.build_settings()

        footer = ttk.Frame(outer)
        footer.pack(side="bottom", fill="x", pady=(6, 0), before=self.notebook)  # packed first, so never cut off
        self.message = ttk.Label(footer, text=close_hint(self.menu_bar_only()), style="Muted.TLabel")  # messages: 5 s
        self.message.pack(side="left")
        ttk.Label(footer, text=f"Version {APP_VERSION}", style="Muted.TLabel").pack(side="right")
        self.footer_update_btn = ttk.Button(footer, text="Update", style="Accent.TButton", command=self.install_update)
        # shown by refresh_update_ui when a new version is available

    def build_now(self) -> None:
        tab = self.tab_now
        self.section(tab, "ROUTE TO CHANGE")
        self.target_box = ttk.Combobox(tab, state="readonly")
        self.target_box.pack(fill="x")
        self.target_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh_now())
        self.target_hint = ttk.Label(tab, text="", style="Muted.TLabel")
        self.target_hint.pack(anchor="w")

        card = ttk.Frame(tab, style="Card.TFrame", padding=(14, 10))
        card.pack(fill="x", pady=(6, 0))
        ttk.Label(card, text="NOW PLAYING", style="CardSection.TLabel").pack(anchor="w")
        self.now_title = ttk.Label(card, text="", style="CardBig.TLabel", wraplength=px(760), justify="left")
        self.now_title.pack(anchor="w", pady=(2, 0))
        line = ttk.Frame(card, style="Card.TFrame")
        line.pack(fill="x")
        self.now_meta = ttk.Label(line, text="", style="CardMuted.TLabel")
        self.now_meta.pack(side="left")
        self.watch_btn = ttk.Button(line, text="Watch on YouTube", style="Link.TButton", command=self.watch_current)
        self.watch_btn.pack(side="right")
        self.copy_now_btn = ttk.Button(line, text="Copy OBS URL", style="Link.TButton", command=self.copy_current)
        self.copy_now_btn.pack(side="right")
        self.now_next = ttk.Label(card, text="", style="CardNext.TLabel")
        self.now_next.pack(anchor="w")

        self.section(tab, "PLAY A YOUTUBE LINK")
        row = ttk.Frame(tab)
        row.pack(fill="x")
        self.link_var = tk.StringVar()
        self.link_entry = ttk.Entry(row, textvariable=self.link_var)
        self.link_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.link_entry.bind("<Return>", lambda _e: self.play_link())
        self.play_btn = ttk.Button(row, text="Play", style="Accent.TButton", command=self.play_link, width=10)
        self.play_btn.pack(side="right")
        ttk.Label(tab, text="A video, Shorts or playlist link, a channel link or @handle, or an ID.\n"
                            "A channel's live link (…/channel/UC…/live) always plays what it streams now.",
                  style="Muted.TLabel", justify="left").pack(anchor="w", pady=(4, 0))

        self.section(tab, "OR PLAY A CHANNEL LIVE")
        row = ttk.Frame(tab)
        row.pack(fill="x")
        self.channel_box = ttk.Combobox(row, state="readonly")
        self.channel_box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.channel_btn = ttk.Button(row, text="Play channel", command=self.play_channel, width=14)
        self.channel_btn.pack(side="right")

        self.section(tab, "RECENT")
        row = ttk.Frame(tab)
        row.pack(fill="both", expand=True)
        self.recent_list = tk.Listbox(row, height=5, bg=CARD, fg=TEXT, selectbackground=SELECT, selectforeground=TEXT,
                                      highlightthickness=0, borderwidth=0, activestyle="none", font=ui_font(10))
        self.recent_list.pack(side="left", fill="both", expand=True)
        self.recent_list.bind("<Double-Button-1>", lambda _e: self.play_recent())
        self.recent_list.bind("<Return>", lambda _e: self.play_recent())
        side = ttk.Frame(row)
        side.pack(side="right", fill="y", padx=(8, 0))
        ttk.Button(side, text="Play again", command=self.play_recent, width=14).pack(fill="x")
        ttk.Button(side, text="Clear list", command=self.clear_recent, width=14).pack(fill="x", pady=(6, 0))

    def build_routes(self) -> None:
        tab = self.tab_routes
        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)
        columns = ("name", "path", "type", "source", "switch")
        tree = self.tree = ttk.Treeview(body, columns=columns, show="headings", selectmode="browse")
        for column, text, width in (("name", "Name", 170), ("path", "Path", 110), ("type", "Type", 105),
                                    ("source", "Playing / source", 130), ("switch", "Switchable", 85)):
            tree.heading(column, text=text, anchor="w")
            tree.column(column, width=px(width), minwidth=px(60), anchor="w", stretch=column in ("name", "source"))
        scroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.bind("<Double-Button-1>", lambda _e: self.edit_route())
        tree.bind("<Return>", lambda _e: self.edit_route())
        tree.bind("<Delete>", lambda _e: self.delete_route())
        tree.bind("<<TreeviewSelect>>", lambda _e: self.update_hide_button())

        side = ttk.Frame(body)
        side.pack(side="right", fill="y", padx=(12, 0))
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        buttons = [("Add route", self.add_route, "Accent.TButton"), ("Edit", self.edit_route, None),
                   ("Delete", self.delete_route, None), ("Hide channel", self.toggle_route_hidden, None), None,
                   ("Move up", lambda: self.move_route(-1), None),
                   ("Move down", lambda: self.move_route(1), None), None,
                   ("Copy OBS URL", self.copy_route_url, None), ("Open in browser", self.open_route, None), None,
                   ("Import…", self.import_routes, None), ("Export…", self.export_routes, None),
                   ("Reset to defaults", self.reset_routes, None)]
        for item in buttons:
            if item is None:
                ttk.Frame(side, height=12).pack()
                continue
            text, command, style = item
            button = ttk.Button(side, text=text, command=command, style=style or "TButton", width=16)
            button.pack(fill="x", pady=(0, 6))
            if command == self.toggle_route_hidden:
                self.hide_btn = button
        ttk.Label(tab, text="Double-click a route to edit it. Routes are not case-sensitive: /Peace and /peace are the same.\n"
                            "Hide channel leaves a channel out of the phone remote, Now playing and the schedule; "
                            "its OBS address still works.",
                  style="Muted.TLabel", justify="left").pack(anchor="w", pady=(10, 0))

    def build_schedule(self) -> None:
        tab = self.tab_schedule
        top = ttk.Frame(tab)
        top.pack(fill="x")
        self.schedule_on_var = tk.BooleanVar()
        ttk.Checkbutton(top, text="Use the schedule", variable=self.schedule_on_var,
                        command=lambda: self.store.update(schedule_enabled=self.schedule_on_var.get())).pack(side="left")
        self.catch_up_var = tk.BooleanVar()
        ttk.Checkbutton(top, text="When the app starts, switch to what is scheduled for now", variable=self.catch_up_var,
                        command=lambda: self.store.update(schedule_catch_up=self.catch_up_var.get())).pack(side="left", padx=(24, 0))
        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True, pady=(10, 0))
        side = ttk.Frame(body)
        side.pack(side="right", fill="y", padx=(12, 0))
        for item in (("Add item", self.add_entry, "Accent.TButton"), ("Edit", self.edit_entry, None),
                     ("Delete", self.delete_entry, None), None, ("Turn on / off", self.toggle_entry, None),
                     ("Play now", self.play_entry, None)):
            if item is None:
                ttk.Frame(side, height=12).pack()
                continue
            text, command, style = item
            ttk.Button(side, text=text, command=command, style=style or "TButton", width=16).pack(fill="x", pady=(0, 6))
        tree = self.schedule_tree = ttk.Treeview(body, columns=("on", "time", "days", "route", "plays"), show="headings",
                                                 selectmode="browse")
        for column, text, width in (("on", "On", 50), ("time", "Time", 70), ("days", "Days", 120),
                                    ("route", "Route", 120), ("plays", "Plays", 220)):
            tree.heading(column, text=text, anchor="w")
            tree.column(column, width=px(width), minwidth=px(40), anchor="w", stretch=column == "plays")
        scroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<Double-Button-1>", lambda _e: self.edit_entry())
        tree.bind("<Return>", lambda _e: self.edit_entry())
        tree.bind("<Delete>", lambda _e: self.delete_entry())
        self.schedule_next = ttk.Label(tab, text="", style="Good.TLabel")
        self.schedule_next.pack(anchor="w", pady=(10, 0))
        self.schedule_last = ttk.Label(tab, text="", style="Muted.TLabel")
        self.schedule_last.pack(anchor="w")
        ttk.Label(tab, text="Times use this computer's clock. The app must be running: turn on “Launch when I sign in” "
                            "in Settings. If the computer was asleep, the latest missed change plays when it wakes up.",
                  style="Muted.TLabel", wraplength=px(820), justify="left").pack(anchor="w", pady=(4, 0))

    def build_connect(self) -> None:
        tab = self.tab_connect
        self.section(tab, "OBS BROWSER SOURCE ON THIS COMPUTER")
        self.obs_box = ttk.Combobox(tab, state="readonly")
        self.obs_box.pack(fill="x", pady=(0, 6))
        self.obs_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh_connect())
        self.obs_frame = ttk.Frame(tab)
        self.obs_frame.pack(fill="x")
        ttk.Label(tab, text="In OBS: Sources → + → Browser. Paste the URL and set the size to 1920 × 1080. "
                            "Tick “Control audio via OBS” to mix the sound in OBS.",
                  style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
        self.dock_frame = ttk.Frame(tab)
        self.dock_frame.pack(fill="x", pady=(8, 0))
        ttk.Label(tab, text="OBS dock on this computer (Docks → Custom Browser Docks…). 127.0.0.1 keeps working when "
                            "the network address changes.",
                  style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
        self.section(tab, "PHONE REMOTE AND OTHER DEVICES")
        self.remote_frame = ttk.Frame(tab)
        self.remote_frame.pack(fill="x")
        self.section(tab, "FULL CONTROL PAGE (ROUTES, SCHEDULE, SETTINGS)")
        self.admin_frame = ttk.Frame(tab)
        self.admin_frame.pack(fill="x")
        self.section(tab, "STREAM DECK OR CONTROL LINK")
        self.control_frame = ttk.Frame(tab)
        self.control_frame.pack(fill="x")
        ttk.Label(tab, text="Opening this link plays a video on the route. On a Stream Deck use the “Website” action with "
                            "“GET request in background”. Replace VIDEO_ID with a video ID or youtu.be link, or use "
                            "channel=/peace to play a channel live.",
                  style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")

    def build_settings(self) -> None:
        tab = self.tab_settings
        columns = ttk.Frame(tab)
        columns.pack(fill="both", expand=True)
        left = ttk.Frame(columns)
        left.pack(side="left", fill="both", expand=True, padx=(0, 18))
        right = ttk.Frame(columns)
        right.pack(side="left", fill="both", expand=True)

        self.section(left, "SERVER")
        row = ttk.Frame(left)
        row.pack(fill="x")
        ttk.Label(row, text="Port").pack(side="left")
        self.port_var = tk.StringVar()
        ttk.Spinbox(row, from_=1024, to=65535, textvariable=self.port_var, width=8).pack(side="left", padx=(10, 0))
        self.network_var = tk.BooleanVar()
        ttk.Checkbutton(left, text="Allow phones and other computers on my network", variable=self.network_var).pack(anchor="w", pady=(8, 0))
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Remote PIN").pack(side="left")
        self.pin_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.pin_var, width=12).pack(side="left", padx=(10, 8))
        ttk.Button(row, text="New PIN", command=lambda: self.pin_var.set(new_pin())).pack(side="left")
        ttk.Label(left, text="4–12 letters or numbers, asked on phones and other devices. Leave empty for no PIN.",
                  style="Muted.TLabel", wraplength=px(360), justify="left").pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Admin PIN").pack(side="left")
        self.admin_pin_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.admin_pin_var, width=12).pack(side="left", padx=(10, 8))
        ttk.Button(row, text="New PIN", command=lambda: self.admin_pin_var.set(new_pin())).pack(side="left")
        ttk.Label(left, text="For the full control page on other devices. Empty: only on this computer.",
                  style="Muted.TLabel", wraplength=px(360), justify="left").pack(anchor="w", pady=(4, 0))
        ttk.Button(left, text="Apply server settings", style="Accent.TButton", command=self.apply_server_settings).pack(anchor="w", pady=(10, 0))

        self.section(left, "TEXT SIZE")
        row = ttk.Frame(left)
        row.pack(fill="x")
        self.text_size_var = tk.StringVar()
        size_box = ttk.Combobox(row, state="readonly", width=6, textvariable=self.text_size_var,
                                values=[f"{p}%" for p in TEXT_SIZES])
        size_box.pack(side="left")
        size_box.bind("<<ComboboxSelected>>", lambda _e: self.apply_text_size(int(self.text_size_var.get().rstrip("%"))))
        ttk.Button(row, text="Smaller", command=lambda: self.step_text_size(-1)).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Larger", command=lambda: self.step_text_size(1)).pack(side="left", padx=(6, 0))
        key = "⌘" if sys.platform == "darwin" else "Ctrl"
        ttk.Label(left, text=f"Shortcuts: {key} + bigger, {key} − smaller, {key} 0 back to {DEFAULT_TEXT_SIZE}%.",
                  style="Muted.TLabel", wraplength=px(360), justify="left").pack(anchor="w", pady=(4, 0))

        self.section(left, "DATA")
        ttk.Label(left, text=f"Settings and routes are saved in\n{self.store.path.parent}", style="Muted.TLabel",
                  wraplength=px(360), justify="left").pack(anchor="w")
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Open folder", command=lambda: open_folder(self.store.path.parent)).pack(side="left")
        ttk.Button(row, text="Reset all settings…", command=self.reset_all).pack(side="left", padx=(8, 0))

        self.section(right, "PLAYER")
        self.player_vars: dict[str, tk.BooleanVar] = {}
        for key, text in (("autoplay", "Play automatically"), ("muted", "Start muted"),
                          ("controls", "Show player controls"), ("loop", "Loop videos and playlists"),
                          ("captions", "Show captions when available"),
                          ("auto_update", "Update OBS automatically when a route changes")):
            var = self.player_vars[key] = tk.BooleanVar()
            ttk.Checkbutton(right, text=text, variable=var,
                            command=lambda k=key: self.store.update_player(**{k: self.player_vars[k].get()})).pack(anchor="w")
        row = ttk.Frame(right)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Video quality").pack(side="left")
        self.quality_keys = list(VIDEO_QUALITIES)
        self.quality_box = ttk.Combobox(row, state="readonly", width=34,
                                        values=[VIDEO_QUALITIES[k][0] for k in self.quality_keys])
        self.quality_box.pack(side="left", padx=(10, 0))
        self.quality_box.bind("<<ComboboxSelected>>", lambda _e: self.set_quality())
        ttk.Label(right, text="OBS reloads after a change; slow internet can lower it.",
                  style="Muted.TLabel", wraplength=px(360), justify="left").pack(anchor="w", pady=(4, 0))

        self.section(right, "AUTO RUN")
        self.login_var = tk.BooleanVar()
        ttk.Checkbutton(right, text="Launch when I sign in to this computer", variable=self.login_var,
                        command=self.toggle_login).pack(anchor="w")
        for key, text in (("auto_start", "Start the server when the app opens"),
                          ("start_ftb", "Start in FTB (fade to black): nothing plays until you choose"),
                          ("start_minimized", "Start minimized when launched at sign-in"),
                          ("confirm_quit", "Ask before quitting while the server is running")):
            var = self.option_vars[key] = tk.BooleanVar()
            ttk.Checkbutton(right, text=text, variable=var,
                            command=lambda k=key: self.store.update(**{k: self.option_vars[k].get()})).pack(anchor="w")
        if sys.platform == "darwin":
            var = self.option_vars["menu_bar_only"] = tk.BooleanVar()
            box = ttk.Checkbutton(right, text="Show only in the menu bar (no Dock icon; closing the window keeps "
                                              "the server running)", variable=var,
                                  command=lambda: self.set_menu_bar_only(self.option_vars["menu_bar_only"].get()))
            box.pack(anchor="w")
            if not self.menubar:
                box.configure(state="disabled")
                ttk.Label(right, text=f"The menu bar icon couldn't be created. See {menu_bar_log()}.",
                          style="Muted.TLabel", wraplength=px(360), justify="left").pack(anchor="w")

        # in the right column, so the left one (server, PINs, text size, data) fits the window
        self.section(right, "UPDATES")
        self.option_vars["update_check"] = tk.BooleanVar()
        ttk.Checkbutton(right, text="Check for a new version once a day", variable=self.option_vars["update_check"],
                        command=lambda: self.store.update(update_check=self.option_vars["update_check"].get())
                        ).pack(anchor="w")
        self.option_vars["update_auto_install"] = tk.BooleanVar()
        ttk.Checkbutton(right, text="Install new versions automatically at 03:00",
                        variable=self.option_vars["update_auto_install"],
                        command=lambda: self.store.update(update_auto_install=self.option_vars["update_auto_install"].get())
                        ).pack(anchor="w")
        row = ttk.Frame(right)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Check now", command=lambda: self.check_updates(manual=True)).pack(side="left")
        self.update_btn = ttk.Button(row, text="Install update", style="Accent.TButton", command=self.install_update,
                                     state="disabled")
        self.update_btn.pack(side="left", padx=(8, 0))
        self.update_status = ttk.Label(right, text=f"Version {APP_VERSION}, from github.com/{UPDATE_REPO}",
                                       style="Muted.TLabel", wraplength=px(360), justify="left")
        self.update_status.pack(anchor="w", pady=(4, 0))

    # refresh -------------------------------------------------------------------------------
    def refresh_all(self, reasons: set[str]) -> None:
        self.refresh_status()
        self.refresh_now()
        self.refresh_routes()
        self.refresh_schedule()
        self.refresh_connect()
        if "web-settings" in reasons:
            self.refresh_settings()  # changed on the full control page
        if "reset" in reasons:
            self.refresh_settings()
            self.apply_text_size(self.store.get("text_size"), save=False)
            if self.menubar:
                self.menubar.set_dock_icon(not self.store.get("menu_bar_only"))
        self.refresh_menu_bar()

    def refresh_menu_bar(self) -> None:
        if not self.menubar:
            return
        running = self.server.running
        if running:
            status = f"Running on port {self.server.port}"
        else:
            status = self.server_error or "Server stopped"
        target = self.current_target()
        path = target["path"] if target else "/youtubelink"
        entries = [(f"{APP_NAME} {APP_VERSION}", None, False), (("● " if running else "○ ") + status, None, False)]
        if target:
            entries.append((f"Now playing on {path}: {shorten(target.get('title') or target['source'])}", None, False))
        if self.update_release:
            entries.append((f"Install Update {self.update_release.version}…", "update", False))
        entries += [None,
                    ("Open Window", "window", False),
                    ("Open Phone Remote", "remote", False),
                    (f"Copy OBS URL for {path}", "copy", False),
                    None,
                    ("Stop Server" if running else "Start Server", "stop" if running else "start", False),
                    None,
                    ("Show Only in Menu Bar", "menu_bar_only", bool(self.store.get("menu_bar_only"))),
                    (f"Quit {APP_NAME}", "quit", False)]
        try:
            self.menubar.set_menu(entries)
            self.menubar.set_status(running, f"{APP_NAME}: {status}")
        except Exception:  # noqa: BLE001 - never let the icon break the window
            pass

    def menu_action(self, action: str) -> None:
        """A click in the menu bar menu (queued by MacMenuBar, run here on the window thread)."""
        target = self.current_target() or {"path": "/youtubelink"}
        if action == "window":
            self.show_window()
        elif action == "remote":
            webbrowser.open(self.local_url("/control"))
        elif action == "copy":
            self.copy(self.local_url(target["path"]), "OBS URL")
        elif action == "start":
            self.start_server(quiet=True, why="menu bar menu")
            if not self.server.running:
                self.show_window()  # the reason is shown in the window
        elif action == "stop":
            self.stop_server("menu bar menu")
        elif action == "menu_bar_only":
            self.set_menu_bar_only(not self.store.get("menu_bar_only"))
        elif action == "quit":
            self.quit_app()
        elif action == "update":
            self.install_update()
        elif action == "outside_quit":  # a Quit request, read by MacMenuBar._quit_request
            self.on_outside_quit(getattr(self.menubar, "last_quit", None))
        elif action == "power_off":
            log_event("macOS is logging out, restarting or shutting down")
            if self.quit_ignored_at and time.monotonic() - self.quit_ignored_at < 120:
                self.shutdown_now("quit: logging out or shutting down")  # obey the Quit that came just before

    def set_menu_bar_only(self, enabled: bool) -> None:
        self.store.update(menu_bar_only=enabled)
        if "menu_bar_only" in self.option_vars:
            self.option_vars["menu_bar_only"].set(enabled)
        if self.menubar:
            self.menubar.set_dock_icon(not enabled)
            if not self.window_hidden or not enabled:
                self.show_window()  # changing the Dock setting can send the window behind other apps
        if not self.flash_job:
            self.show_close_hint()  # ✕ hides or quits now
        self.refresh_menu_bar()

    def refresh_status(self) -> None:
        if self.server.running:
            self.status_dot.configure(fg=ACCENT)
            where = "network on" if self.server.host == "0.0.0.0" else "this computer only"
            self.status_text.configure(text="Running")
            self.status_sub.configure(text=f"port {self.server.port} · {where}")
            self.power_btn.configure(text="Stop server", style="TButton")
        else:
            self.status_dot.configure(fg=BAD if self.server_error else MUTED)
            self.status_text.configure(text=self.server_error or "Stopped")
            self.status_sub.configure(text="")
            self.power_btn.configure(text="Start server", style="Accent.TButton")
        self.refresh_menu_bar()

    def current_target(self) -> dict | None:
        index = self.target_box.current()
        if 0 <= index < len(self.target_paths):
            return self.store.find_route(self.target_paths[index])
        return None

    def refresh_now(self) -> None:
        routes = self.store.get("routes")
        switchable = [r for r in routes if r["switchable"]]
        previous = self.target_paths[self.target_box.current()] if 0 <= self.target_box.current() < len(self.target_paths) else "/youtubelink"
        self.target_paths = [r["path"] for r in switchable]
        self.target_box.configure(values=[route_label(r) for r in switchable])
        if switchable:
            lowered = [p.lower() for p in self.target_paths]
            self.target_box.current(lowered.index(previous.lower()) if previous.lower() in lowered else 0)
            self.target_hint.configure(text="")
        else:
            self.target_box.set("")
            self.target_hint.configure(text="No switchable routes. In Routes, edit a route and tick “Switchable”.")
        target = self.current_target()
        state = "normal" if target else "disabled"
        for widget in (self.play_btn, self.channel_btn, self.watch_btn, self.copy_now_btn, self.ftb_btn):
            widget.configure(state=state)
        self.update_ftb(bool(target and target.get("black")))
        if target and target.get("black"):
            self.now_title.configure(text="Faded to black")
            self.now_meta.configure(text=f"Stopped: {target.get('title') or target['source']} · {self.local_url(target['path'])}")
        elif target:
            self.now_title.configure(text=target.get("title") or target["source"])
            self.now_meta.configure(text=f"{TYPE_LABELS[target['type']]} · {target['source']} · {self.local_url(target['path'])}")
        else:
            self.now_title.configure(text="Nothing to show")
            self.now_meta.configure(text="")

        channels = [r for r in routes if r["type"] == "channel" and not r["switchable"] and not r.get("hidden")]
        chosen = self.channel_box.current()
        old = self.channel_paths[chosen] if 0 <= chosen < len(self.channel_paths) else None
        self.channel_paths = [r["path"] for r in channels]
        self.channel_box.configure(values=[route_label(r) for r in channels])
        if channels:
            self.channel_box.current(self.channel_paths.index(old) if old in self.channel_paths else 0)
        else:
            self.channel_box.set("")

        self.recent_items = self.store.get("recent")
        self.recent_list.delete(0, "end")
        for item in self.recent_items:
            self.recent_list.insert("end", f"  {item.get('title') or item['source']}   ·   {TYPE_LABELS[item['type']]}")
        if not self.recent_items:
            self.recent_list.insert("end", "  Videos you play will appear here.")
            self.recent_list.itemconfigure(0, fg=MUTED)

    def refresh_routes(self) -> None:
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for route in self.store.get("routes"):
            shown = route.get("title") or route["source"]
            kind = TYPE_LABELS[route["type"]] + (" · hidden" if route.get("hidden") else "")
            self.tree.insert("", "end", iid=route["path"], values=(
                route["name"], route["path"], kind, shown, "Yes" if route["switchable"] else ""))
        for iid in selected:
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)
        self.update_hide_button()

    def update_hide_button(self) -> None:
        """Routes tab: "Hide channel" for a channel in the channel lists, "Show channel" for a hidden one."""
        route = self.selected_route()
        if route and route.get("hidden"):
            self.hide_btn.configure(text="Show channel", state="normal")
        else:
            usable = bool(route and route["type"] == "channel" and not route["switchable"])
            self.hide_btn.configure(text="Hide channel", state="normal" if usable else "disabled")

    def toggle_route_hidden(self) -> None:
        """Leave the selected channel out of the channel lists (phone remote, Now playing, schedule), or show it
        again. Its OBS address keeps working."""
        route = self.need_selection()
        if not route or not (route.get("hidden") or (route["type"] == "channel" and not route["switchable"])):
            return
        hidden = not route.get("hidden")
        self.store.set_route_hidden(route["path"], hidden)
        self.flash(f"{route['name']} is hidden from the channel lists. Its OBS address still works." if hidden
                   else f"{route['name']} is shown in the channel lists again.")

    def refresh_schedule(self) -> None:
        data = self.store.snapshot()
        self.schedule_on_var.set(data["schedule_enabled"])
        self.catch_up_var.set(data["schedule_catch_up"])
        tree = self.schedule_tree
        selected = tree.selection()
        tree.delete(*tree.get_children())
        for entry in data["schedule"]:
            plays = f"{TYPE_LABELS[entry['type']]}: {entry.get('title') or entry['source']}"
            tree.insert("", "end", iid=entry["id"], values=("On" if entry["enabled"] else "Off", entry["time"],
                                                             days_label(entry["days"]), entry["path"], plays))
        for iid in selected:
            if tree.exists(iid):
                tree.selection_set(iid)
        upcoming = self.scheduler.next_label()
        if not data["schedule_enabled"]:
            status = "The schedule is off."
        elif upcoming:
            status = f"Next change: {upcoming}"
        elif data["schedule"]:
            status = "No upcoming changes: every item is turned off."
        else:
            status = "No schedule yet. Press “Add item” to switch a route automatically at a set time."
        self.schedule_next.configure(text=status)
        self.schedule_last.configure(text=f"Last change: {self.scheduler.history[0]}" if self.scheduler.history else "")
        self.now_next.configure(text=f"Next scheduled change: {upcoming}" if upcoming and data["schedule_enabled"] else "")

    def selected_entry(self) -> dict | None:
        selection = self.schedule_tree.selection()
        entry = next((e for e in self.store.get("schedule") if selection and e["id"] == selection[0]), None)
        if not entry:
            self.flash("Select a schedule item first.", bad=True)
        return entry

    def add_entry(self) -> None:
        ScheduleDialog(self, None)

    def edit_entry(self) -> None:
        entry = self.selected_entry()
        if entry:
            ScheduleDialog(self, entry)

    def delete_entry(self) -> None:
        entry = self.selected_entry()
        if entry and messagebox.askyesno("Delete schedule item", f"Delete the {entry['time']} item "
                                         f"({days_label(entry['days'])})?", parent=self.root):
            self.store.delete_entry(entry["id"])

    def toggle_entry(self) -> None:
        entry = self.selected_entry()
        if entry:
            self.store.set_entry_enabled(entry["id"], not entry["enabled"])

    def play_entry(self) -> None:
        entry = self.selected_entry()
        if entry:
            self.scheduler.fire(entry)

    def refresh_connect(self) -> None:
        routes = self.store.get("routes")
        port = self.store.get("port")
        chosen = self.obs_box.current()
        old = self.obs_paths[chosen] if 0 <= chosen < len(self.obs_paths) else "/youtubelink"
        self.obs_paths = [r["path"] for r in routes]
        self.obs_box.configure(values=[route_label(r) for r in routes])
        if routes:
            self.obs_box.current(self.obs_paths.index(old) if old in self.obs_paths else 0)
        for frame in (self.obs_frame, self.dock_frame, self.remote_frame, self.admin_frame, self.control_frame):
            for child in frame.winfo_children():
                child.destroy()
        obs_path = self.obs_paths[self.obs_box.current()] if routes else "/youtubelink"
        if routes:
            self.url_row(self.obs_frame, self.local_url(obs_path), what="OBS URL")
        self.url_row(self.dock_frame, self.local_url("/control"), what="OBS dock address")

        allow = self.store.get("allow_network")
        pin = self.store.get("pin")
        if not allow:
            ttk.Label(self.remote_frame, text="Network access is off, so only this computer can use the remote (the "
                                              "127.0.0.1 address above). Turn on “Allow phones and other computers” "
                                              "in Settings.",
                      style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
        elif not self.lan:
            ttk.Label(self.remote_frame, text="No network connection found. Connect this computer to Wi-Fi or a network "
                                              "cable. On this computer the 127.0.0.1 address above works.",
                      style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
        else:
            self.url_picker_row(self.remote_frame, [f"http://{ip}:{port}/control" for ip in self.lan], what="Remote link",
                                qr=("Phone remote", f"The phone asks for the remote PIN: {pin}" if pin else
                                    "No PIN is set: anyone on this network can change what plays."))
            note = (f"PIN: {pin}   ·   " if pin else "No PIN: anyone on your network can change what plays.   ·   ")
            if len(self.lan) > 1:
                note += f"{len(self.lan)} addresses on this computer: pick the one for the phone's network   ·   "
            note += f"OBS on another computer can use http://{self.lan[0]}:{port}{obs_path}"
            ttk.Label(self.remote_frame, text=note, style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
            if sys.platform == "win32":
                ttk.Label(self.remote_frame, text="If a phone can't connect: in Windows, set this Wi-Fi or network to "
                                                  "Private, and allow YouTube OBS Server in Windows Firewall.",
                          style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
        admin_pin = self.store.get("admin_pin")
        if allow and self.lan and admin_pin:
            self.url_row(self.admin_frame, f"http://{self.lan[0]}:{port}/admin", what="Full control link",
                         qr=("Full control page", f"The phone asks for the admin PIN: {admin_pin}"))
            note = f"Admin PIN: {admin_pin}  ·  on this computer no PIN is needed."
        else:
            self.url_row(self.admin_frame, self.local_url("/admin"), what="Full control link")
            note = ("Only this computer can open it. To use it on phones and other computers, set an admin PIN in "
                    "Settings → Server." if allow else "Only this computer can open it (network access is off).")
        ttk.Label(self.admin_frame, text=note, style="Muted.TLabel", wraplength=px(780), justify="left").pack(anchor="w")
        target = self.current_target() or {"path": "/youtubelink"}
        query = f"route={target['path']}" + (f"&pin={pin}" if pin else "") + "&link=VIDEO_ID"
        self.url_row(self.control_frame, self.local_url(f"/set?{query}"), open_button=False, what="Control link")

    def refresh_settings(self) -> None:
        settings = self.store.snapshot()
        self.port_var.set(str(settings["port"]))
        self.network_var.set(settings["allow_network"])
        self.pin_var.set(settings["pin"])
        self.admin_pin_var.set(settings["admin_pin"])
        for key, var in self.player_vars.items():
            var.set(settings["player"][key])
        self.quality_box.current(self.quality_keys.index(player_quality(settings["player"])))
        for key, var in self.option_vars.items():
            var.set(settings[key])
        self.text_size_var.set(f"{settings['text_size']}%")
        self.login_var.set(launch_at_login_enabled())

    # server --------------------------------------------------------------------------------
    def toggle_server(self) -> None:
        if self.server.running:
            self.stop_server("Stop server in the window")
        else:
            self.start_server(why="Start server in the window")

    def start_server(self, quiet: bool = False, why: str = "", retry_until: float = 0.0) -> None:
        """Start the web server; starts and failures go to app.log. retry_until (a time.monotonic() deadline): while
        the port is busy, try again every couple of seconds until then (used when the app opens, in case the copy
        that just quit hasn't let go of the port yet)."""
        if self.start_retry_job:
            self.root.after_cancel(self.start_retry_job)
            self.start_retry_job = None
        if self.server.running:
            self.refresh_status()
            return
        port = self.store.get("port")
        try:
            self.server.start()
            self.server_error = ""
            log_event(f"server started on port {self.server.port}" + (f" ({why})" if why else ""))
        except OSError as exc:
            old_servers = legacy_mac_agents()
            if retry_until and time.monotonic() < retry_until and not old_servers:
                if not self.server_error:
                    log_event(f"server: port {port} is in use ({exc}); trying again for up to {START_RETRY_SECONDS} s")
                self.server_error = f"Port {port} busy, retrying…"
                self.refresh_status()
                self.start_retry_job = self.root.after(START_RETRY_INTERVAL_MS,
                                                       lambda: self.start_server(quiet, why, retry_until))
                return
            log_event(f"server couldn't start on port {port}: {exc}")
            self.server_error = f"Port {port} is in use"
            if old_servers and not quiet:
                self.refresh_status()
                self.offer_old_server_shutdown(old_servers, True)
                return
            text = (f"Port {port} is already used by another program.\n\nClose that program, or choose another "
                    f"port in Settings.\n\n({exc})")
            if quiet:
                hint = ("The old server.py setup on this Mac is probably using it. Press Start server to turn it off."
                        if old_servers else "Choose another port in Settings.")
                self.flash(f"Couldn't start the server: port {port} is in use. {hint}", bad=True)
            else:
                messagebox.showerror("Couldn't start the server", text, parent=self.root)
        self.refresh_status()

    def offer_old_server_shutdown(self, agents: list[dict], start_after: bool) -> None:
        """Offer to turn off the hand-made server.py setup on a Mac, then start this app's server."""
        self.show_window()
        where = agents[0]["script"] or str(agents[0]["path"])
        if not messagebox.askyesno(
                "Turn off the old YouTube OBS server?",
                "This Mac still has the older YouTube OBS server that was set up by hand:\n"
                f"{where}\n\n"
                "It starts at every sign-in and uses port 8081 too, so OBS can keep showing the old server "
                "even while this app is running.\n\n"
                "Turn the old server off now? Its sign-in file is moved into this app's settings folder, so it "
                "can be put back later.\n\n"
                "Choose No to keep the old server. This app won't ask again when it opens.", parent=self.root):
            self.store.update(keep_old_mac_server=True)
            if start_after:
                self.start_server(quiet=True, why="old server kept")
            return
        self.power_btn.configure(state="disabled")
        self.flash("Turning off the old server…")
        port = self.store.get("port")

        def work():
            problems = []
            for agent in agents:
                try:
                    disable_legacy_mac_agent(agent)
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"{agent['path'].name}: {exc}")
            wait_for_free_port(port)
            self.post(lambda: self.old_server_shutdown_done(problems, start_after))
        threading.Thread(target=work, daemon=True).start()

    def old_server_shutdown_done(self, problems: list[str], start_after: bool) -> None:
        self.power_btn.configure(state="normal")
        if problems:
            messagebox.showerror("Couldn't turn off the old server",
                                 "\n".join(problems) + "\n\nTo turn it off by hand, run in Terminal:\n"
                                 "launchctl bootout gui/$(id -u)/com.youtube.obs.server\n"
                                 "mv ~/Library/LaunchAgents/com.youtube.obs.server.plist ~/Desktop/", parent=self.root)
        else:
            self.flash("The old server is turned off. Its sign-in file is in this app's settings folder.")
        if start_after:
            self.start_server(quiet=True, why="old server turned off")

    def stop_server(self, why: str = "") -> None:
        if self.start_retry_job:
            self.root.after_cancel(self.start_retry_job)
            self.start_retry_job = None
        if self.server.running:
            log_event("server stopped" + (f" ({why})" if why else ""))
        self.server.stop()
        self.server_error = ""
        self.refresh_status()
        self.flash("Server stopped. OBS sources and the remote won't load until you start it again.")

    def restart_server(self, why: str) -> None:
        log_event(f"server restarting ({why})")
        self.server.stop()
        self.start_server(why=why)

    def apply_server_settings(self) -> None:
        try:
            port = int(self.port_var.get().strip())
            if not 1024 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror("Check the port", "Choose a port number from 1024 to 65535.", parent=self.root)
            return
        if port == INSTANCE_PORT:
            messagebox.showerror("Check the port", f"Port {INSTANCE_PORT} is used by the app itself. Choose another port.", parent=self.root)
            return
        pin = self.pin_var.get().strip()
        admin_pin = self.admin_pin_var.get().strip()
        for value, name in ((pin, "remote PIN"), (admin_pin, "admin PIN")):
            if value and not PIN_RE.fullmatch(value):
                messagebox.showerror("Check the PIN", f"For the {name}, use 4 to 12 letters or numbers, or leave it empty.",
                                     parent=self.root)
                return
        if admin_pin and admin_pin.lower() == pin.lower():
            messagebox.showerror("Check the PIN", "Use a different admin PIN from the remote PIN.", parent=self.root)
            return
        old = self.store.snapshot()
        self.store.update(port=port, allow_network=self.network_var.get(), pin=pin, admin_pin=admin_pin)
        if self.server.running and (old["port"], old["allow_network"]) != (port, self.network_var.get()):
            self.restart_server("new port or network setting")
            if self.server.running:
                self.flash("Server restarted with the new settings. Update the URL in OBS if the port changed.")
        else:
            self.flash("Server settings saved.")

    def toggle_login(self) -> None:
        try:
            set_launch_at_login(self.login_var.get())
            self.flash("The app will open when you sign in." if self.login_var.get() else "The app won't open at sign-in.")
        except Exception as exc:  # noqa: BLE001
            self.login_var.set(not self.login_var.get())
            messagebox.showerror("Couldn't change the startup setting", str(exc), parent=self.root)

    # now playing ---------------------------------------------------------------------------
    def after_play(self, route: dict) -> None:
        self.play_btn.configure(state="normal")
        shown = route.get("title") or route["source"]
        if not self.server.running:
            note = "Start the server so OBS can load it."
        elif self.store.get("player").get("auto_update"):
            note = "OBS will switch in a few seconds."
        else:
            note = "Refresh the browser source in OBS to load it."
        self.flash(f"Now playing on {route['path']}: {shown}. {note}")

    def play_link(self) -> None:
        target = self.current_target()
        text = self.link_var.get()
        if not target or str(self.play_btn.cget("state")) == "disabled":
            return
        try:
            parse_source(text)
        except SourceError as exc:
            self.flash(str(exc), bad=True)
            return
        self.play_btn.configure(state="disabled")
        self.flash("Working…")

        def work():
            try:
                route = play_input(self.store, target["path"], text)
                self.post(lambda: (self.link_var.set(""), self.after_play(route)))
            except SourceError as exc:
                message = str(exc)
                self.post(lambda: (self.play_btn.configure(state="normal"), self.flash(message, bad=True)))
        threading.Thread(target=work, daemon=True).start()

    def play_channel(self) -> None:
        target = self.current_target()
        index = self.channel_box.current()
        if not target or not 0 <= index < len(self.channel_paths):
            return
        channel = self.store.find_route(self.channel_paths[index])
        if channel:
            self.after_play(self.store.play(target["path"], "channel", channel["source"], channel["name"]))

    def play_recent(self) -> None:
        target = self.current_target()
        selection = self.recent_list.curselection()
        if not target or not selection or selection[0] >= len(self.recent_items):
            return
        item = self.recent_items[selection[0]]
        route = self.store.play(target["path"], item["type"], item["source"], item.get("title", ""))
        if not route.get("title"):  # e.g. a channel saved by an older version, shown by its ID
            fill_title_later(self.store, item["type"], item["source"])
        self.after_play(route)

    def clear_recent(self) -> None:
        if self.recent_items and messagebox.askyesno("Clear recent", "Clear the list of recent videos?", parent=self.root):
            self.store.clear_recent()

    def toggle_black(self) -> None:
        """FTB (fade to black) on the route in Now playing: OBS fades to black and the channel stops. Pressed again,
        what it played before plays again. Both ask first."""
        target = self.current_target()
        if not target:
            return
        on = not target.get("black")
        what = f"{target.get('title') or target['source']} on {target['path']}"
        if on:
            asked = messagebox.askyesno("Fade to black?", f"OBS fades to a black screen and {what} stops: no picture "
                                        "and no sound.\n\nPress FTB again to bring it back.", icon="warning",
                                        default="no", parent=self.root)
        else:
            asked = messagebox.askyesno("End fade to black?", f"{what} plays again in OBS.", parent=self.root)
        if not asked:
            return
        route = self.store.set_black(target["path"], on)
        self.flash(f"Faded to black on {route['path']}." if on
                   else f"Playing again on {route['path']}: {route.get('title') or route['source']}")

    def update_ftb(self, active: bool) -> None:
        """While faded to black, the FTB button flashes."""
        if active and not self.ftb_job:
            self.flash_ftb()
        elif not active and self.ftb_job:
            self.root.after_cancel(self.ftb_job)
            self.ftb_job = None
            self.ftb_btn.configure(style="FTB.TButton")

    def flash_ftb(self) -> None:
        if self.closing:
            return
        self.ftb_bright = not self.ftb_bright
        self.ftb_btn.configure(style="FTBFlash.TButton" if self.ftb_bright else "FTBDim.TButton")
        self.ftb_job = self.root.after(400, self.flash_ftb)

    def watch_current(self) -> None:
        target = self.current_target()
        if target:
            webbrowser.open(watch_url(target["type"], target["source"]))

    def copy_current(self) -> None:
        target = self.current_target()
        if target:
            self.copy(self.local_url(target["path"]), "OBS URL")

    # routes --------------------------------------------------------------------------------
    def selected_route(self) -> dict | None:
        selection = self.tree.selection()
        return self.store.find_route(selection[0]) if selection else None

    def need_selection(self) -> dict | None:
        route = self.selected_route()
        if not route:
            self.flash("Select a route in the list first.", bad=True)
        return route

    def add_route(self) -> None:
        RouteDialog(self, None)

    def edit_route(self) -> None:
        route = self.need_selection()
        if route:
            RouteDialog(self, route)

    def delete_route(self) -> None:
        route = self.need_selection()
        if route and messagebox.askyesno("Delete route", f"Delete “{route['name']}” ({route['path']})?\n\n"
                                         "OBS sources that use this route will stop working.", parent=self.root):
            self.store.delete_route(route["path"])
            self.flash(f"Deleted {route['path']}.")

    def move_route(self, step: int) -> None:
        route = self.need_selection()
        if route:
            self.store.move_route(route["path"], step)

    def copy_route_url(self) -> None:
        route = self.need_selection()
        if route:
            self.copy(self.local_url(route["path"]), "OBS URL")

    def open_route(self) -> None:
        route = self.need_selection()
        if route:
            webbrowser.open(self.local_url(route["path"]))

    def import_routes(self) -> None:
        filename = filedialog.askopenfilename(parent=self.root, title="Import routes",
                                              filetypes=[("Route files", "*.json"), ("All files", "*.*")])
        if not filename:
            return
        try:
            raw = json.loads(Path(filename).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            messagebox.showerror("Couldn't read the file", str(exc), parent=self.root)
            return
        routes, problems = normalize_routes(raw.get("routes") if isinstance(raw, dict) else raw)
        if not routes:
            messagebox.showerror("No routes found", problems[0] if problems else "The file has no routes.", parent=self.root)
            return
        question = f"Replace your current routes with the {len(routes)} routes in this file?"
        if problems:
            question += f"\n\n{len(problems)} route(s) in the file aren't valid and will be skipped."
        if messagebox.askyesno("Import routes", question, parent=self.root):
            self.store.replace_routes(routes)
            self.flash(f"Imported {len(routes)} routes.")

    def export_routes(self) -> None:
        filename = filedialog.asksaveasfilename(parent=self.root, title="Export routes", defaultextension=".json",
                                                initialfile="youtube-obs-routes.json",
                                                filetypes=[("Route files", "*.json")])
        if not filename:
            return
        routes = [{k: r[k] for k in ("path", "name", "type", "source", "switchable", "hidden")} for r in self.store.get("routes")]
        try:
            Path(filename).write_text(json.dumps({"app": APP_NAME, "version": APP_VERSION, "routes": routes},
                                                 indent=2, ensure_ascii=False), encoding="utf-8")
            self.flash(f"Exported {len(routes)} routes.")
        except OSError as exc:
            messagebox.showerror("Couldn't save the file", str(exc), parent=self.root)

    def reset_routes(self) -> None:
        if messagebox.askyesno("Reset routes", "Replace all routes with the original nine routes?", parent=self.root):
            self.store.replace_routes(copy.deepcopy(DEFAULT_ROUTES))
            self.flash("Routes reset to the defaults.")

    def reset_all(self) -> None:
        if not messagebox.askyesno("Reset all settings", "Reset routes, player options, port, PIN and recent videos "
                                   "to the defaults?", parent=self.root):
            return
        self.store.reset()
        if self.server.running:
            self.restart_server("all settings reset")
        self.flash("All settings reset.")

    # closing -------------------------------------------------------------------------------
    def on_close(self) -> None:
        """The window's close button.

        With the Mac menu bar icon it only hides the window. On Windows and Linux, while the server is running, it
        minimizes to the taskbar without asking, so OBS and the phone remote keep working; with the server stopped
        it quits. A Mac with a Dock icon quits, as before.
        """
        if self.menu_bar_only() or (sys.platform != "darwin" and self.server.running):
            self.hide_window()
            return
        self.quit_app()

    def quit_app(self) -> None:
        if self.server.running and self.store.get("confirm_quit"):
            if self.window_hidden or self.root.state() == "withdrawn":
                self.show_window()  # so the question isn't asked from a hidden window
            if not messagebox.askyesno("Quit YouTube OBS Server?",
                                       "The server is running. If you quit, OBS sources and the phone remote stop "
                                       "working until you open the app again.\n\nQuit anyway?", parent=self.root):
                return
        self.shutdown_now("quit: Quit in the app")

    def on_outside_quit(self, request: dict | None = None) -> None:
        """A Quit from macOS or another app (the Dock, logging out, a tool like Vorssaint's "Auto Quit").

        request: who sent it and why, when MacMenuBar read the Quit request (::tk::mac::Quit, ⌘Q, has none).
        While the app is hidden in the menu bar it keeps serving OBS and ignores such requests: Vorssaint sends
        one whenever someone closes the window with the red button. A Quit from macOS logging out, restarting or
        shutting down always quits it (otherwise the Mac won't restart), and so does the app's own Quit.
        """
        sender = str((request or {}).get("sender") or "another app")
        system = system_quit_reason(request)
        if not system and self.menubar and self.menubar.powering_off:
            system = "logging out, restarting or shutting down"
        if self.menu_bar_only() and self.window_hidden and not system:
            self.quit_ignored_at = time.monotonic()
            log_event(f"ignored a Quit from {sender} while hidden in the menu bar (for example Vorssaint's Auto "
                      "Quit); use Quit in the window or the menu bar menu to quit")
            return
        if system:
            self.shutdown_now(f"quit: macOS is {system} (Quit from {sender})")
        else:
            self.shutdown_now(f"quit: requested by {sender}")

    def shutdown_now(self, reason: str) -> None:
        log_event(reason)
        self.closing = True
        if self.start_retry_job:
            self.root.after_cancel(self.start_retry_job)
            self.start_retry_job = None
        self.scheduler.stop()
        self.server.stop()
        self.root.destroy()


# ----------------------------------------------------------------------------------------------
# Start
# ----------------------------------------------------------------------------------------------

def prepare_windows() -> None:
    if sys.platform != "win32":
        return
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on high-DPI screens
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def set_windows_jump_list(exe: str, app_id: str = APP_USER_MODEL_ID) -> None:
    """Adds "Stop server and close" to the menu that opens when the app's taskbar button is right-clicked.

    The item starts `exe --quit`, which asks the running copy to stop its server and close. Windows keeps the menu
    for the app's AppUserModelID (also on its Start menu and pinned taskbar shortcuts), so setting it once per start is
    enough. Uses the shell's COM interfaces through ctypes. Raises OSError if Windows refuses.
    """
    import ctypes
    from ctypes import POINTER, byref, c_int, c_uint, c_ushort, c_void_p, c_wchar_p

    ole32 = ctypes.OleDLL("ole32")

    class GUID(ctypes.Structure):
        _fields_ = [("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16), ("data3", ctypes.c_uint16),
                    ("data4", ctypes.c_ubyte * 8)]

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]

    class PROPVARIANT(ctypes.Structure):  # only the string (VT_LPWSTR) form is used
        _fields_ = [("vt", c_ushort), ("reserved1", c_ushort), ("reserved2", c_ushort), ("reserved3", c_ushort),
                    ("text", c_wchar_p), ("padding", c_void_p)]

    def guid(text: str) -> GUID:
        value = GUID()
        ole32.CLSIDFromString(c_wchar_p("{" + text + "}"), byref(value))
        return value

    def call(obj: c_void_p, index: int, *types):
        """Method `index` of the COM object's interface (0-2 are QueryInterface, AddRef, Release)."""
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        function = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *types)(table[index])
        return lambda *args: function(obj, *args)

    def create(clsid: str, iid: str) -> c_void_p:
        obj = c_void_p()
        ole32.CoCreateInstance(byref(guid(clsid)), None, 1, byref(guid(iid)), byref(obj))  # 1 = in-process
        return obj

    def query(obj: c_void_p, iid: str) -> c_void_p:
        other = c_void_p()
        call(obj, 0, POINTER(GUID), POINTER(c_void_p))(byref(guid(iid)), byref(other))
        return other

    try:
        ole32.CoInitialize(None)
    except OSError:
        pass  # COM is already set up on this thread in another mode; that's fine for these objects
    made: list[c_void_p] = []
    try:
        # IShellLinkW: the item that starts "<exe> --quit"
        link = create("00021401-0000-0000-C000-000000000046", "000214F9-0000-0000-C000-000000000046")
        made.append(link)
        call(link, 20, c_wchar_p)(exe)                       # SetPath
        call(link, 11, c_wchar_p)("--quit")                  # SetArguments
        call(link, 7, c_wchar_p)("Stop the server and close the app. OBS sources and the phone remote stop "
                                 "working until it is opened again.")  # SetDescription (the tooltip)
        call(link, 17, c_wchar_p, c_int)(exe, 0)             # SetIconLocation
        properties = query(link, "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")  # IPropertyStore
        made.append(properties)
        title_key = PROPERTYKEY(guid("F29F85E0-4FF9-1068-AB91-08002B27B3D9"), 2)  # PKEY_Title
        title = PROPVARIANT(vt=31, text=JUMP_LIST_QUIT)      # 31 = VT_LPWSTR
        call(properties, 6, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))(byref(title_key), byref(title))  # SetValue
        call(properties, 7)()                                # Commit

        # IObjectCollection holding the one task, passed on as an IObjectArray
        tasks = create("2D3468C1-36A7-43B6-AC24-D3F02FD9607A", "5632B1A4-E38A-400A-928A-D4CD63230295")
        made.append(tasks)
        call(tasks, 5, c_void_p)(link)                       # AddObject
        task_array = query(tasks, "92CA9DCD-5622-4BBA-A805-5E9F541BD8C9")
        made.append(task_array)

        # ICustomDestinationList: replace the app's menu with these tasks
        menu = create("77F10CF0-3DB5-4966-B520-B7C54FD35ED6", "6332DEBF-87B5-4670-90C0-5E57B408A49E")
        made.append(menu)
        call(menu, 3, c_wchar_p)(app_id)                     # SetAppID
        slots, removed = c_uint(), c_void_p()
        call(menu, 4, POINTER(c_uint), POINTER(GUID), POINTER(c_void_p))(
            byref(slots), byref(guid("92CA9DCD-5622-4BBA-A805-5E9F541BD8C9")), byref(removed))  # BeginList
        if removed:
            made.append(removed)
        call(menu, 7, c_void_p)(task_array)                  # AddUserTasks
        call(menu, 8)()                                      # CommitList
    finally:
        for obj in reversed(made):
            if obj:
                call(obj, 2)()                               # Release


def close_hint(menu_bar_only: bool = False) -> str:
    """The line at the bottom of the window between messages: how to close the app. menu_bar_only: the Mac app lives
    in the menu bar, so ✕ only hides the window."""
    if sys.platform == "darwin":
        if menu_bar_only:
            return "✕ hides the window; the server keeps running.   To quit: Quit, or the menu bar icon → Quit"
        return "To quit: Quit or ✕"
    hint = "To close the app:   1. Stop server, then ✕"
    if sys.platform == "win32":
        hint += f"     2. Right-click the taskbar icon → {JUMP_LIST_QUIT}"
    return hint


def started_after_update(minutes: float = 15) -> bool:
    """True when the app quit for an update just before this start (app.log says so). Call before logging this start."""
    try:
        lines = (data_dir() / "app.log").read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
    except OSError:
        return False
    for line in reversed(lines):
        message = line[20:]
        if message.startswith("start,") or message.startswith("quit:"):  # the last start or quit decides
            if not message.startswith("quit: updating to version"):
                return False
            try:
                when = dt.datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return False
            return dt.timedelta(0) <= dt.datetime.now() - when <= dt.timedelta(minutes=minutes)
    return False


def apply_start_ftb(store: Store, scheduler: "Scheduler", after_update: bool) -> bool:
    """Start in FTB: when the app starts, switchable routes start faded to black, so nothing plays until someone
    chooses (and the schedule doesn't catch up at this start). Not after an update restart, which keeps OBS playing."""
    if not store.get("start_ftb"):
        return False
    if after_update:
        log_event("start in FTB skipped: restarted after an update, so OBS keeps playing")
        return False
    paths = store.black_switchable()
    scheduler.skip_catch_up = True
    if paths:
        log_event(f"start in FTB: {', '.join(paths)} faded to black until something is played")
    return True


def stop_and_quit_running_copy() -> int:
    """`--quit`: ask the copy that is running to stop its server and close. Never opens a window; if nothing is
    running (or an old version that doesn't know --quit is), there is nothing to do."""
    SingleInstance.notify_running_copy(INSTANCE_QUIT)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION}")
    parser.add_argument("--startup", action="store_true", help="started automatically at sign-in")
    parser.add_argument("--headless", action="store_true", help="run only the web server, without a window")
    parser.add_argument("--quit", action="store_true", help="stop the server and close the copy that is running")
    args, _unknown = parser.parse_known_args()  # macOS can add its own arguments
    if args.quit:
        return stop_and_quit_running_copy()

    instance = SingleInstance()
    if not instance.acquire() and SingleInstance.notify_running_copy():
        return 0  # the copy that is already running brings its window forward
    after_update = started_after_update()  # read before this start is logged
    store = Store(data_dir() / "settings.json")
    scheduler = Scheduler(store)
    server = ServerController(store, scheduler)

    if args.headless or tk is None:
        if apply_start_ftb(store, scheduler, after_update):
            print("Start in FTB: switchable routes are faded to black until something is played.")
        if tk is None and not args.headless:
            print("Tkinter isn't installed, so the window can't open. Running the web server only.")
        for agent in legacy_mac_agents():
            print(f"Warning: the old hand-made server ({agent['script'] or agent['path']}) still starts at sign-in "
                  f"and uses port 8081 too. To turn it off, run:\n"
                  f"  launchctl bootout gui/$(id -u)/{agent['label']}\n"
                  f"  mv \"{agent['path']}\" ~/Desktop/")
        try:
            server.start()
        except OSError as exc:
            print(f"Couldn't start on port {store.get('port')}: {exc}")
            return 1
        scheduler.listeners.append(lambda message: print(time.strftime("%H:%M"), message))
        scheduler.start()
        print(f"{APP_NAME} {APP_VERSION} is running on port {server.port}.")
        print(f"  Routes:  http://127.0.0.1:{server.port}/")
        print(f"  Remote:  http://127.0.0.1:{server.port}/control")
        for ip in lan_addresses() if server.host == "0.0.0.0" else []:
            print(f"  Network: http://{ip}:{server.port}/control")
        print("Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            server.stop()
        return 0

    prepare_windows()
    log_event(f"start, version {APP_VERSION}, {'at sign-in' if args.startup else 'opened'}, pid {os.getpid()}")
    apply_start_ftb(store, scheduler, after_update)  # before the server starts, so OBS never shows a channel first
    if sys.platform == "win32" and getattr(sys, "frozen", False):  # the installed app, not a source checkout
        try:
            set_windows_jump_list(sys.executable)
        except Exception as exc:  # noqa: BLE001
            log_event(f"couldn't add \"{JUMP_LIST_QUIT}\" to the taskbar menu: {exc}")
    root = tk.Tk()
    add_edit_menu(root)
    App(root, store, server, scheduler, instance, args.startup)
    root.mainloop()
    scheduler.stop()
    server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
