#!/usr/bin/env python3
"""
Thor Mirror - home-made screen mirroring for Android handhelds.

Shows the screen of an Android device on a Windows (or Linux/macOS) PC,
over USB or Wi-Fi, and switches between the two by itself:
USB when the cable is plugged in (best picture), Wi-Fi when it is not.

How it works:
  * On the device, Android's own "screenrecord" tool encodes the screen
    to H.264 with the hardware encoder, and adb sends the stream to the PC.
  * On the PC, PyAV decodes the stream in a background thread per screen,
    and pygame shows the newest picture.

Made for the AYN Thor (dual screen): main screen, bottom screen, or both.
Opens on a menu (screen, quality, Start); buttons appear over the picture
when the mouse moves.

License: MIT. Written with the help of an AI assistant.
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

APP = "Thor Mirror"
VERSION = "0.9.0"

# Folder of the program: next to ThorMirror.exe, or next to this script.
FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
IP_FILE = os.path.join(HERE, "device_ip.txt")
LOG_FILE = os.path.join(HERE, "thor_mirror.log")
SETTINGS_FILE = os.path.join(HERE, "settings.json")
# Files bundled inside the .exe (the window icon) live in PyInstaller's folder.
BUNDLE = getattr(sys, "_MEIPASS", HERE)


def message(text, error=False):
    """Shows a message: in a Windows dialog for the .exe, else in the console."""
    print(text, flush=True)
    if os.name == "nt" and (FROZEN or sys.stdout is None):
        try:
            import ctypes
            flags = 0x10 if error else 0x40   # MB_ICONERROR / MB_ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(None, text, APP, flags)
        except Exception:
            pass
    elif error and sys.stdin and sys.stdin.isatty():
        input("Press Enter to close...")


try:
    import av
    import numpy as np
    import pygame
except ImportError as exc:
    message(f"A Python package is missing ({exc.name}).\n"
            "Install them with:  python -m pip install -r requirements.txt", error=True)
    sys.exit(1)

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
WIFI_PORT = 5555
# screenrecord stops by itself after this many seconds (Android's limit);
# the stream is started again right away.
TIME_LIMIT = 180
# The next recording starts this many seconds before the limit, so the
# picture goes on without a break when the old one stops.
HANDOVER = 3
# No picture at all after this many seconds: the capture is started again.
FIRST_PICTURE_WAIT = 2.5

# Quality presets: (label, picture scale, Mbit/s over USB, Mbit/s over Wi-Fi)
# The picture is always recorded at the screen's own size: asking Android's
# recorder for a smaller size shrinks the picture inside black borders on
# some devices (seen on the AYN Thor). The presets change the bitrate.
QUALITIES = {
    "smooth":   ("Smooth",   1.0,  6,  3),
    "balanced": ("Balanced", 1.0, 16,  8),
    "quality":  ("Quality",  1.0, 30, 14),
    "max":      ("Max",      1.0, 50, 24),
}
QUALITY_ORDER = ["smooth", "balanced", "quality", "max"]

SCREEN_MODES = ("main", "bottom", "both")
SOUND_MODES = ("console", "pc", "both")
LAYOUTS = ("stacked", "side", "thor")
LAYOUT_NAMES = {"stacked": "Stacked", "side": "Side by side", "thor": "Thor view"}
SOUND_NAMES = {"console": "console", "pc": "PC", "both": "console + PC"}
# The console's screens while mirroring -> byte sent to the console program
SCREEN_CODES = {"off": 0, "dark": 1, "on": 2}
CONSOLE_SCREEN_NAMES = {"on": "on", "dark": "dark", "off": "off"}
CONSOLE_SCREEN_HINTS = {
    "on": "The console's screen stays as it is while mirroring.",
    "dark": "Backlight at its lowest: less heat and battery. The console's buttons "
            "and touch keep working.",
    "off": "Screens fully off: the most savings, but on the AYN Thor the console's "
           "own buttons and touch stop. Control it from the PC.",
}
SCREEN_NAMES = {"main": "main screen", "bottom": "bottom screen", "both": "both screens"}


# ---------------------------------------------------------------- adb ---

def find_adb():
    """adb.exe: ADB env var, next to this program, PATH, then usual folders."""
    exe = "adb.exe" if os.name == "nt" else "adb"
    env = os.environ.get("ADB")
    if env and os.path.isfile(env):
        return env
    local = os.path.join(HERE, exe)
    if os.path.isfile(local):
        return local
    found = shutil.which("adb")
    if found:
        return found
    home = os.path.expanduser("~")
    patterns = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", exe),
        os.path.join(home, "Downloads", "platform-tools*", exe),
        os.path.join(home, "Downloads", "platform-tools*", "platform-tools", exe),
        os.path.join(home, "Desktop", "platform-tools*", exe),
        os.path.join("C:\\", "platform-tools*", exe),
        os.path.join("C:\\", "adb*", exe),
        os.path.join(home, "Downloads", "scrcpy*", exe),
        os.path.join(home, "Downloads", "scrcpy*", "scrcpy*", exe),
    ]
    for pattern in patterns:
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    return None


ADB = None


def adb(*args, timeout=10):
    """Runs adb and returns its output (stdout + stderr), or '' on error."""
    try:
        res = subprocess.run([ADB, *args], capture_output=True, text=True,
                             timeout=timeout, creationflags=NO_WINDOW,
                             encoding="utf-8", errors="replace")
        return (res.stdout or "") + (res.stderr or "")
    except (subprocess.TimeoutExpired, OSError):
        return ""


def adb_host(request, timeout=3):
    """Asks the adb server directly (its local socket), without starting a
    new adb.exe each time: the device list is checked every 2 s, and a
    program that keeps starting hidden processes looks suspicious to
    antivirus behaviour checks (and wastes the PC's time). None on failure."""
    import socket
    port = int(os.environ.get("ANDROID_ADB_SERVER_PORT", "5037") or 5037)

    def exactly(sock, count):
        data = b""
        while len(data) < count:
            chunk = sock.recv(count - len(data))
            if not chunk:
                raise OSError("closed")
            data += chunk
        return data
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.sendall(f"{len(request):04x}{request}".encode("ascii"))
            if exactly(sock, 4) != b"OKAY":
                return None
            length = int(exactly(sock, 4), 16)
            return exactly(sock, length).decode("utf-8", "replace")
    except (OSError, ValueError):
        return None


def list_devices():
    """[(serial, state)] from the adb server, or from 'adb devices'."""
    out = adb_host("host:devices")
    if out is not None:
        return [tuple(line.split("\t")[:2]) for line in out.splitlines()
                if len(line.split("\t")) >= 2]
    out = adb("devices", timeout=5)
    devices = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))
    return devices


def is_network_serial(serial):
    return ":" in serial or "_adb-tls" in serial


def find_usb(wanted=None):
    """Serial of a device connected by USB and ready, or None."""
    for serial, state in list_devices():
        if state != "device" or is_network_serial(serial):
            continue
        if wanted and serial != wanted:
            continue
        return serial
    return None


def read_wifi_ip(serial):
    out = adb("-s", serial, "shell", "ip -f inet addr show wlan0")
    match = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", out)
    return match.group(1) if match else None


def load_ip():
    try:
        with open(IP_FILE, encoding="ascii") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def save_ip(ip):
    try:
        with open(IP_FILE, "w", encoding="ascii") as fh:
            fh.write(ip)
    except OSError:
        pass


def prepare_usb(serial, fixed_ip=None):
    """Saves the Wi-Fi IP and turns on adb over Wi-Fi, for the later switch."""
    ip = fixed_ip or read_wifi_ip(serial)
    if ip:
        save_ip(ip)
    port = adb("-s", serial, "shell", "getprop service.adb.tcp.port").strip()
    if port != str(WIFI_PORT):
        log(f"Turning on adb over Wi-Fi (port {WIFI_PORT})...")
        adb("-s", serial, "tcpip", str(WIFI_PORT))
        time.sleep(2)
        adb("-s", serial, "wait-for-device", timeout=15)
    return ip


def connect_wifi(fixed_ip=None):
    """Connects over Wi-Fi. Returns the adb serial (ip:port), or None."""
    ip = fixed_ip or load_ip()
    if ip:
        target = f"{ip}:{WIFI_PORT}"
        adb("disconnect", target, timeout=5)
        if "connected to" in adb("connect", target, timeout=8):
            if adb("-s", target, "get-state", timeout=5).strip() == "device":
                return target
    # Fallback: Android 11+ wireless debugging, device paired before
    for line in adb("mdns", "services", timeout=8).splitlines():
        if "_adb-tls-connect" in line:
            target = line.split()[-1]
            if "connected to" in adb("connect", target, timeout=8):
                return target
    return None


REFRESH_KEYS = ("peak_refresh_rate", "min_refresh_rate")


def read_refresh(serial):
    """The console's refresh rate settings: {key: value or None}."""
    values = {}
    for key in REFRESH_KEYS:
        out = adb("-s", serial, "shell", f"settings get system {key}").strip()
        values[key] = None if (not out or out == "null" or " " in out) else out
    return values


def write_refresh(serial, values):
    """Sets (or removes, for None) the refresh rate settings."""
    for key in REFRESH_KEYS:
        value = values.get(key)
        if value is None:
            adb("-s", serial, "shell", f"settings delete system {key}")
        else:
            adb("-s", serial, "shell", f"settings put system {key} {value}")


def list_screens(serial):
    """Physical screens: [(id, description)], main screen first."""
    out = adb("-s", serial, "shell", "dumpsys SurfaceFlinger --display-id")
    screens = []
    for line in out.splitlines():
        match = re.match(r"Display (\d+) (.*)", line.strip())
        if match:
            screens.append((match.group(1), match.group(2)))
    return screens


def screen_sizes(serial):
    """{physical id: (width, height)} read from 'dumpsys display'."""
    out = adb("-s", serial, "shell", "dumpsys display")
    sizes = {}
    for match in re.finditer(r'uniqueId="local:(\d+)", (\d+) x (\d+)', out):
        sizes.setdefault(match.group(1), (int(match.group(2)), int(match.group(3))))
    return sizes


def screen_plan(serial, choice):
    """What to record for a choice: [(name, id for screenrecord, (w, h) or None)].
    The main screen is recorded without an id (Android's default screen)."""
    screens = list_screens(serial)
    sizes = screen_sizes(serial)
    main_id = screens[0][0] if screens else None
    bottom_id = screens[1][0] if len(screens) >= 2 else None

    def entry(name, record_id, physical_id):
        return (name, record_id, sizes.get(physical_id) if physical_id else None)

    if choice == "both":
        if bottom_id is None:
            log("No second screen found: showing the main screen.")
            return [entry("main", None, main_id)]
        return [entry("main", None, main_id), entry("bottom", bottom_id, bottom_id)]
    if choice == "bottom":
        if bottom_id is None:
            log("No second screen found: showing the main screen.")
            return [entry("main", None, main_id)]
        return [entry("bottom", bottom_id, bottom_id)]
    if choice == "main":
        return [entry("main", None, main_id)]
    return [entry(choice, choice, choice)]   # a screen id given by the user


def encode_size(native, scale):
    """Size to ask the encoder for: the screen's size times 'scale',
    rounded to multiples of 8 (what video encoders like).
    None = the screen's own size."""
    if not native or scale >= 0.999:
        return None
    w = max(160, round(native[0] * scale / 8) * 8)
    h = max(160, round(native[1] * scale / 8) * 8)
    return f"{w}x{h}"


# ------------------------------------------------------------- stream ---

def new_decoder():
    codec = av.CodecContext.create("h264", "r")
    # Lower latency: no frame threading, frames out as soon as decoded.
    for attr, value in (("thread_type", "SLICE"), ("thread_count", 2)):
        try:
            setattr(codec, attr, value)
        except Exception:
            pass
    try:
        codec.flags |= av.codec.context.Flags.low_delay
    except Exception:
        try:
            codec.options = {"flags": "low_delay"}
        except Exception:
            pass
    return codec


def to_rgb(frame, w, h):
    """Frame -> RGB array of size w x h (fast scaling when possible)."""
    try:
        rgb = frame.to_ndarray(format="rgb24", width=w, height=h,
                               interpolation="FAST_BILINEAR")
    except Exception:
        rgb = frame.to_ndarray(format="rgb24", width=w, height=h)
    return np.ascontiguousarray(rgb)


class Stream:
    """One screenrecord run for one screen. A background thread reads the
    H.264 bytes, decodes them and prepares the newest picture at the size
    the window asks for; the main thread only has to show it."""

    def __init__(self, serial, bitrate, size, screen_id, name):
        cmd = [ADB, "-s", serial, "exec-out", "screenrecord",
               "--output-format=h264", f"--bit-rate={bitrate}",
               f"--time-limit={TIME_LIMIT}"]
        if size:
            cmd.append(f"--size={size}")
        if screen_id:
            cmd += ["--display-id", screen_id]
        cmd.append("-")
        self.name = name
        self.started = time.monotonic()
        self.errors = []
        self.alive = True
        self.target = None          # (w, h) wanted by the window
        self.latest = None          # (number, rgb array, (w, h), frame)
        self.received = 0           # bytes received
        self.first_frame_at = None  # when the first picture was decoded
        self.decoded = 0            # frames decoded, for the FPS counter
        self.broken = False
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0,
                                     creationflags=NO_WINDOW)
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._read_errors, daemon=True).start()

    def _run(self):
        decoder = new_decoder()
        number = 0
        try:
            while True:
                data = self.proc.stdout.read(65536)
                if not data:
                    break
                self.received += len(data)
                newest = None
                try:
                    for packet in decoder.parse(data):
                        for frame in decoder.decode(packet):
                            newest = frame
                            self.decoded += 1
                except av.error.InvalidDataError:
                    continue
                if newest is None:
                    continue
                if self.first_frame_at is None:
                    self.first_frame_at = time.monotonic()
                w, h = self.target or (newest.width, newest.height)
                number += 1
                self.latest = (number, to_rgb(newest, w, h), (w, h), newest)
        except (OSError, ValueError):
            pass
        except Exception as exc:
            log(f"Decoder error ({self.name}): {exc}")
            self.broken = True
        finally:
            self.alive = False

    def _read_errors(self):
        try:
            for raw in self.proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self.errors.append(line)
        except (OSError, ValueError):
            pass

    def lifetime(self):
        return time.monotonic() - self.started

    def stop(self):
        self.alive = False
        try:
            self.proc.kill()
        except OSError:
            pass


class View:
    """One screen on the PC side: its stream and the picture shown.

    The last picture, its decoded frame and the screen's size are kept when
    the stream ends (3-minute limit, USB <-> Wi-Fi, new quality...), so the
    picture stays on screen and can be resized at once, even when the
    console sends nothing new because nothing moves."""

    def __init__(self, name):
        self.name = name
        self.stream = None
        self.next_stream = None     # takes over when it has its first picture
        self.params = None          # (serial, bitrate, size, screen id)
        self.shown = 0              # number of the picture shown
        self.surface = None
        self.rgb = None             # keeps the array alive for the surface
        self.frame = None           # newest decoded frame, for resizes
        self.source_size = None     # size of the console's picture
        self.retries = 0            # captures started again for lack of picture

    def start(self, serial, bitrate, size, screen_id):
        """Starts a capture. A running one keeps going until the new one has
        its first picture, so the window never goes black meanwhile."""
        self.params = (serial, bitrate, size, screen_id)
        new = Stream(serial, bitrate, size, screen_id, self.name)
        if self.next_stream:
            self.next_stream.stop()
        if self.stream and self.stream.alive:
            self.next_stream = new
        else:
            if self.stream:
                self.stream.stop()
            self.stream, self.next_stream, self.shown = new, None, 0

    def again(self):
        """The same capture once more (3-minute limit, no picture...)."""
        if self.params:
            self.start(*self.params)

    def close(self):
        for stream in (self.stream, self.next_stream):
            if stream:
                stream.stop()
        self.stream = self.next_stream = None

    def has_picture(self):
        return self.surface is not None

    def _swap(self):
        nxt = self.next_stream
        if nxt is None:
            return
        old = self.stream
        if nxt.latest is not None or not nxt.alive or old is None or not old.alive \
                or nxt.lifetime() > 3:
            if old:
                old.stop()
            self.stream, self.next_stream, self.shown = nxt, None, 0

    def update(self, box_size):
        """Takes the newest picture from the stream and makes sure the picture
        has the size of its place in the window. True when it changed."""
        self._swap()
        stream = self.stream
        changed = False
        if stream:
            stream.target = box_size
            if self.next_stream:
                self.next_stream.target = box_size
            latest = stream.latest
            if latest and latest[0] != self.shown:
                number, rgb, size, frame = latest
                self.frame = frame
                self.source_size = (frame.width, frame.height)
                self.rgb = rgb
                self.surface = pygame.image.frombuffer(rgb, size, "RGB")
                self.shown = number
                changed = True
        # A new place in the window (mode, window or full screen changed) and
        # no new picture since: convert the last frame again, right now.
        if self.surface is not None and self.frame is not None \
                and self.surface.get_size() != tuple(box_size):
            self.rgb = to_rgb(self.frame, *box_size)
            self.surface = pygame.image.frombuffer(self.rgb, tuple(box_size), "RGB")
            changed = True
        return changed


# ------------------------------------------------------------- helpers ---

def log(text):
    line = f"{time.strftime('[%Y-%m-%d %H:%M:%S]')} {text}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def parse_rate(text):
    """'40M' -> 40000000, '800K' -> 800000, '20000000' -> 20000000."""
    text = str(text).strip().upper()
    factor = 1
    if text.endswith("M"):
        factor, text = 1_000_000, text[:-1]
    elif text.endswith("K"):
        factor, text = 1_000, text[:-1]
    return int(float(text) * factor)


def fit(src_w, src_h, win_w, win_h):
    """Size and position of the picture in the window, keeping its shape."""
    scale = min(win_w / src_w, win_h / src_h)
    w = max(2, int(src_w * scale) // 2 * 2)
    h = max(2, int(src_h * scale) // 2 * 2)
    return w, h, (win_w - w) // 2, (win_h - h) // 2


# Two screens drawn like the AYN Thor: the bottom screen has more pixels per
# inch than the top one, so it is drawn a little smaller (0.88), centered
# under the top screen, with a thin gap like the hinge.
BOTTOM_SCALE = 0.88
GAP = 0.025          # of the top screen's height


def layout_boxes(sizes, win_w, win_h, layout):
    """Places one or two pictures in the window: stacked like on the device
    (top screen above bottom screen) or side by side."""
    if len(sizes) == 1:
        return [fit(sizes[0][0], sizes[0][1], win_w, win_h)]
    if layout == "thor":
        g, scale, ox, oy = thor_frame(sizes, win_w, win_h)
        boxes = []
        for key in ("screen1", "screen2"):
            x, y, w, h = g[key]
            boxes.append((max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2),
                          int(ox + x * scale), int(oy + y * scale)))
        return boxes
    (w1, h1), (w2, h2) = sizes[0], sizes[1]
    w2, h2 = w2 * BOTTOM_SCALE, h2 * BOTTOM_SCALE
    gap = h1 * GAP
    if layout == "side":
        canvas_w, canvas_h = w1 + gap + w2, max(h1, h2)
    else:
        canvas_w, canvas_h = max(w1, w2), h1 + gap + h2
    cw, ch, cx, cy = fit(canvas_w, canvas_h, win_w, win_h)
    scale = cw / canvas_w
    a_w, a_h = max(2, int(w1 * scale) // 2 * 2), max(2, int(h1 * scale) // 2 * 2)
    b_w, b_h = max(2, int(w2 * scale) // 2 * 2), max(2, int(h2 * scale) // 2 * 2)
    g = int(gap * scale)
    if layout == "side":
        return [(a_w, a_h, cx, cy + (ch - a_h) // 2),
                (b_w, b_h, cx + a_w + g, cy + (ch - b_h) // 2)]
    return [(a_w, a_h, cx + (cw - a_w) // 2, cy),
            (b_w, b_h, cx + (cw - b_w) // 2, cy + a_h + g)]


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except OSError:
        pass


def make_dpi_aware():
    """Windows display scaling (125 %, 150 %...): without this, Windows
    enlarges the window and blurs it, and it can be bigger than the screen."""
    if os.name != "nt":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def initial_window_size(saved, content_ratio):
    """A window that fits the PC's screen: the saved size if it still fits,
    else about 80 % of the screen with the shape of the picture."""
    try:
        desk_w, desk_h = pygame.display.get_desktop_sizes()[0]
    except Exception:
        info = pygame.display.Info()
        desk_w, desk_h = info.current_w, info.current_h
    max_w, max_h = int(desk_w * 0.9), int(desk_h * 0.85)
    if saved and len(saved) == 2:
        w, h = int(saved[0]), int(saved[1])
        if 320 <= w <= max_w and 240 <= h <= max_h:
            return w, h
    w, h, _, _ = fit(content_ratio, 1.0, int(desk_w * 0.8), int(desk_h * 0.8))
    return max(480, w), max(300, h)


# ------------------------------------------------------ console buttons ---
#
# The "Thor view" shows the console's own buttons lighting up as you press
# them. Android's built-in "getevent" tool prints every button and stick
# event of the console's input devices; Thor Mirror runs it through adb, so
# nothing is installed on the console.

# Linux input names (as "getevent -l" prints them) -> button in the view.
# Face buttons are named by their POSITION on the console. On the AYN Thor the
# letters are B (bottom), A (right), X (top), Y (left). Like many gamepads,
# the Thor reports its left button (Y) with the code of BTN_X / BTN_NORTH and
# its top button (X) with BTN_Y / BTN_WEST, so those two are crossed here.
PAD_KEYS = {
    "BTN_A": "south", "BTN_SOUTH": "south", "BTN_GAMEPAD": "south",
    "BTN_B": "east", "BTN_EAST": "east",
    "BTN_X": "west", "BTN_NORTH": "west",
    "BTN_Y": "north", "BTN_WEST": "north",
    "BTN_TL": "l1", "BTN_TR": "r1", "BTN_TL2": "l2", "BTN_TR2": "r2",
    "BTN_SELECT": "select", "BTN_START": "start", "BTN_MODE": "menu",
    "BTN_THUMBL": "l3", "BTN_THUMBR": "r3",
    "BTN_DPAD_UP": "up", "BTN_DPAD_DOWN": "down",
    "BTN_DPAD_LEFT": "left", "BTN_DPAD_RIGHT": "right",
    "KEY_UP": "up", "KEY_DOWN": "down", "KEY_LEFT": "left", "KEY_RIGHT": "right",
    # the Android buttons at the bottom corners of the bottom screen, and the
    # AYN button in the middle (it sends F24)
    "KEY_BACK": "back", "KEY_HOMEPAGE": "home", "KEY_HOME": "home",
    "KEY_F24": "menu",
}
# The same buttons by number, for when getevent prints no names.
PAD_CODES = {
    0x130: "south", 0x131: "east", 0x133: "west", 0x134: "north",
    0x136: "l1", 0x137: "r1", 0x138: "l2", 0x139: "r2",
    0x13a: "select", 0x13b: "start", 0x13c: "menu",
    0x13d: "l3", 0x13e: "r3",
    0x220: "up", 0x221: "down", 0x222: "left", 0x223: "right",
    0x9e: "back", 0xac: "home", 0x66: "home", 0xc2: "menu",
}
PAD_EVENT = re.compile(r"(/dev/input/event\d+):\s+(\w+)\s+(\w+)\s+(\w+)")
PAD_RANGE = re.compile(r"(ABS_\w+|00[0-9a-f]{2})\s*:\s*value (-?\d+), min (-?\d+), max (-?\d+)")


def parse_pad_devices(text):
    """'getevent -lp' -> {device path: {"gamepad": bool, "ranges": {axis: (min, max)}}}"""
    devices = {}
    current = None
    for line in text.splitlines():
        match = re.search(r"add device \d+: (/dev/input/event\d+)", line)
        if match:
            current = {"gamepad": False, "ranges": {}, "text": ""}
            devices[match.group(1)] = current
            continue
        if current is None:
            continue
        current["text"] += line + "\n"
        for axis, _value, low, high in PAD_RANGE.findall(line):
            current["ranges"][axis] = (int(low), int(high))
    for device in devices.values():
        text = device.pop("text")
        device["gamepad"] = any(name in text for name in (
            "BTN_GAMEPAD", "BTN_SOUTH", "BTN_A ", "BTN_TL", "ABS_HAT0X", "0130"))
        device["right_rx"] = "ABS_RX" in device["ranges"]
    return devices


def signed32(text):
    value = int(text, 16)
    return value - (1 << 32) if value >= (1 << 31) else value


class PadWatcher:
    """Reads the console's buttons and sticks with getevent (background thread).
    The main thread reads .pressed, .sticks, .triggers and .ripples."""

    def __init__(self, serial, custom=None):
        self.serial = serial
        self.custom = dict(custom or {})    # codes taught with "Set up buttons"
        self.learner = None                 # set while teaching: gets (device, code)
        self.proc = None
        self.alive = True
        self.lock = threading.Lock()
        self.pressed = {}           # button -> True while held
        self.changed = {}           # button -> time of the last change
        self.sticks = {"l": [0.0, 0.0], "r": [0.0, 0.0]}
        self.triggers = {"l2": 0.0, "r2": 0.0}
        self.ripples = []           # (button, start time)
        self.devices = {}
        self.unknown = set()
        self.last_event = 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self.devices = parse_pad_devices(
                adb("-s", self.serial, "shell", "getevent -lp", timeout=10))
            pads = [path for path, d in self.devices.items() if d["gamepad"]]
            log(f"Buttons: gamepad devices {pads or 'not found'}")
            # -tt: a terminal on the console side, so each event comes at once
            # instead of waiting in a buffer.
            self.proc = subprocess.Popen(
                [ADB, "-s", self.serial, "shell", "-tt", "getevent", "-lq"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            for raw in self.proc.stdout:
                if not self.alive:
                    break
                line = raw.decode("utf-8", "replace").strip()
                match = PAD_EVENT.match(line)
                if match:
                    self.handle(*match.groups())
        except Exception as exc:
            log(f"Buttons: {exc}")
        finally:
            self.alive = False

    def handle(self, device, kind, code, value):
        """One getevent line: EV_KEY / EV_ABS events of the gamepad."""
        info = self.devices.get(device, {})
        if kind in ("EV_KEY", "0001"):
            if value == "REPEAT" or value == "00000002":
                return
            down = value in ("DOWN", "00000001")
            learner = self.learner
            if learner is not None:
                if down:
                    learner(device, code)
                return
            name = self.custom.get(f"{device} {code}") or self.custom.get(code)
            if name is None:
                name = PAD_KEYS.get(code)
            if name is None and re.fullmatch(r"[0-9a-f]{4}", code):
                name = PAD_CODES.get(int(code, 16))
            if name is None:
                if code not in self.unknown:
                    self.unknown.add(code)
                    log(f"Buttons: no place in the view for {code} ({device})")
                return
            if down:
                log_once = (device, code)
                if log_once not in self.unknown:
                    self.unknown.add(log_once)
                    log(f"Buttons: {code} ({device}) -> {name}")
            self.set_button(name, down)
        elif kind in ("EV_ABS", "0003") and info.get("gamepad"):
            self.handle_axis(info, code, signed32(value))

    def set_button(self, name, down):
        now = time.monotonic()
        with self.lock:
            if self.pressed.get(name, False) == down:
                return
            self.pressed[name] = down
            self.changed[name] = now
            if down:
                self.ripples.append((name, now))
            self.last_event = now

    def handle_axis(self, info, code, value):
        low, high = info["ranges"].get(code, (-32768, 32767))
        span = max(1, high - low)
        centered = max(-1.0, min(1.0, (value - (low + high) / 2) / (span / 2)))
        if abs(centered) < 0.08:
            centered = 0.0
        amount = max(0.0, min(1.0, (value - low) / span))
        now = time.monotonic()
        if code == "ABS_HAT0X":
            self.set_button("left", value < 0)
            self.set_button("right", value > 0)
            return
        if code == "ABS_HAT0Y":
            self.set_button("up", value < 0)
            self.set_button("down", value > 0)
            return
        right_rx = info.get("right_rx", False)
        with self.lock:
            if code == "ABS_X":
                self.sticks["l"][0] = centered
            elif code == "ABS_Y":
                self.sticks["l"][1] = centered
            elif code == "ABS_RX" or (code == "ABS_Z" and not right_rx):
                self.sticks["r"][0] = centered
            elif code == "ABS_RY" or (code == "ABS_RZ" and not right_rx):
                self.sticks["r"][1] = centered
            elif code in ("ABS_BRAKE",) or (code == "ABS_Z" and right_rx):
                self.triggers["l2"] = amount
            elif code in ("ABS_GAS",) or (code == "ABS_RZ" and right_rx):
                self.triggers["r2"] = amount
            else:
                return
            self.last_event = now

    def snapshot(self):
        """A copy for drawing; old ripples are dropped."""
        now = time.monotonic()
        with self.lock:
            self.ripples = [(n, t) for n, t in self.ripples if now - t < 0.6]
            return (dict(self.pressed), dict(self.changed),
                    {k: tuple(v) for k, v in self.sticks.items()},
                    dict(self.triggers), list(self.ripples), self.last_event)

    def stop(self):
        self.alive = False
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass


# --------------------------------------------------------- the Thor view ---

def thor_geometry(sizes):
    """The whole console in 'top screen pixels': body, screens, controls."""
    (w1, h1), (w2, h2) = sizes
    w2, h2 = w2 * BOTTOM_SCALE, h2 * BOTTOM_SCALE
    pad = 0.04 * h1
    side = max(0.24 * h1, (w1 + 2 * pad - w2) / 2)    # room for the controls
    width = max(w1 + 2 * pad, w2 + 2 * side)
    side = (width - w2) / 2
    top_h = h1 + 2 * pad
    hinge = 0.035 * h1
    bottom_y = top_h + hinge
    row_h = 0.12 * h1                                 # the main button's row
    bottom_h = h2 + 2 * pad + row_h
    return {
        "W": width, "H": bottom_y + bottom_h, "pad": pad, "side": side,
        "top": (0, 0, width, top_h), "bottom": (0, bottom_y, width, bottom_h),
        "screen1": ((width - w1) / 2, pad, w1, h1),
        "screen2": (side, bottom_y + pad, w2, h2),
        "h1": h1, "bottom_y": bottom_y, "w2": w2, "h2": h2, "row_h": row_h,
    }


# Face buttons: position -> (letter on the AYN Thor, colour)
FACE_BUTTONS = {
    "north": ("X", (70, 120, 230)),
    "west": ("Y", (60, 175, 95)),
    "east": ("A", (220, 65, 65)),
    "south": ("B", (235, 185, 45)),
}

# "Set up buttons": the buttons whose codes differ from one console to another.
TEACH_STEPS = [
    ("home", "HOME (small button, bottom left)"),
    ("back", "BACK (small button, bottom right)"),
    ("menu", "the AYN button (bottom middle)"),
    ("select", "SELECT (small button, top left)"),
    ("start", "START (small button, top right)"),
]


def thor_controls(g):
    """Where each control is drawn, like on the AYN Thor:
    name -> (kind, x, y, size, label)."""
    side, h1 = g["side"], g["h1"]
    y0 = g["bottom_y"] + g["pad"]
    upper, lower = y0 + g["h2"] * 0.27, y0 + g["h2"] * 0.72
    left_x, right_x = side / 2, g["W"] - side / 2
    r = min(side * 0.30, 0.13 * h1)              # size of a stick / cluster
    face = r * 0.34                               # one face button's radius
    spread = r * 0.64
    controls = {
        # left: stick above the D-pad; right: A/B/X/Y above the stick
        "lstick": ("stick", left_x, upper, r, "L3"),
        "dpad": ("dpad", left_x, lower, r * 0.95, ""),
        "rstick": ("stick", right_x, lower, r, "R3"),
        "north": ("face", right_x, upper - spread, face, "north"),
        "south": ("face", right_x, upper + spread, face, "south"),
        "west": ("face", right_x - spread, upper, face, "west"),
        "east": ("face", right_x + spread, upper, face, "east"),
    }
    # Shoulders: L1/R1 on the front edge, L2/R2 behind them
    tab_w, tab_h = side * 0.62, g["pad"] * 0.95
    edge = g["bottom_y"]
    controls["l2"] = ("trigger", g["pad"] * 0.7 + tab_w * 0.55, edge - tab_h * 0.15, (tab_w * 0.9, tab_h * 1.1), "L2")
    controls["r2"] = ("trigger", g["W"] - g["pad"] * 0.7 - tab_w * 0.55, edge - tab_h * 0.15, (tab_w * 0.9, tab_h * 1.1), "R2")
    controls["l1"] = ("shoulder", g["pad"] * 0.7 + tab_w / 2, edge + tab_h * 0.55, (tab_w, tab_h), "L1")
    controls["r1"] = ("shoulder", g["W"] - g["pad"] * 0.7 - tab_w / 2, edge + tab_h * 0.55, (tab_w, tab_h), "R1")
    # Small buttons beside the bottom screen: Select / Start at its top
    # corners, Home (left) / Back (right) at its bottom corners
    small = 0.026 * h1
    screen_l, screen_r = side, side + g["w2"]
    bottom_of_screen = y0 + g["h2"]
    controls["select"] = ("small", screen_l - small * 2.2, y0 + small * 1.2, small, "")
    controls["start"] = ("small", screen_r + small * 2.2, y0 + small * 1.2, small, "")
    controls["home"] = ("small", screen_l - small * 2.2, bottom_of_screen - small * 1.2, small, "")
    controls["back"] = ("small", screen_r + small * 2.2, bottom_of_screen - small * 1.2, small, "")
    # The AYN button, at the bottom in the middle (opens the console's menu)
    controls["menu"] = ("menu", g["W"] / 2, bottom_of_screen + g["row_h"] * 0.55,
                        (0.13 * g["W"], g["row_h"] * 0.46), "MENU")
    return controls


def thor_frame(sizes, win_w, win_h):
    """Geometry, scale and offset of the Thor view in the window."""
    g = thor_geometry(sizes)
    cw, ch, cx, cy = fit(g["W"], g["H"], win_w, win_h)
    return g, cw / g["W"], cx, cy


# ------------------------------------------------------- PC clipboard ---

def _win_clipboard():
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    return ctypes, user32, kernel32


def _open_clipboard(user32):
    for _ in range(10):              # another program may be using it
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def get_pc_clipboard():
    """Text in the PC's clipboard, or None."""
    if os.name != "nt":
        return None
    try:
        ctypes, user32, kernel32 = _win_clipboard()
        if not _open_clipboard(user32):
            return None
        try:
            handle = user32.GetClipboardData(13)          # CF_UNICODETEXT
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception as exc:
        log(f"PC clipboard not read: {exc}")
        return None


def set_pc_clipboard(text):
    """Puts text in the PC's clipboard. Returns False when it failed."""
    if os.name != "nt":
        return False
    try:
        ctypes, user32, kernel32 = _win_clipboard()
        data = text.encode("utf-16-le") + b"\0\0"
        if not _open_clipboard(user32):
            return False
        try:
            user32.EmptyClipboard()
            handle = kernel32.GlobalAlloc(0x0002, len(data))   # GMEM_MOVEABLE
            pointer = kernel32.GlobalLock(handle)
            ctypes.memmove(pointer, data, len(data))
            kernel32.GlobalUnlock(handle)
            return bool(user32.SetClipboardData(13, handle))
        finally:
            user32.CloseClipboard()
    except Exception as exc:
        log(f"PC clipboard not set: {exc}")
        return False


# ---------------------------------------------------- device companion ---
#
# Sound and control need a small program on the device
# (thor-mirror-server.jar, built from the "server" folder). The PC sends it
# with adb, starts it with app_process, and talks to it through
# "adb forward" sockets.

SERVER_JAR = "thor-mirror-server.jar"
SERVER_REMOTE = "/data/local/tmp/thor-mirror-server.jar"
SERVER_CLASS = "com.thormirror.Server"
SOCKET_NAME = "thormirror"

# pygame key -> Android keycode
ANDROID_KEYS = {}


def build_key_map():
    keys = ANDROID_KEYS
    for index, letter in enumerate("abcdefghijklmnopqrstuvwxyz"):
        keys[getattr(pygame, f"K_{letter}")] = 29 + index          # KEYCODE_A..Z
    for digit in range(10):
        keys[getattr(pygame, f"K_{digit}")] = 7 + digit            # KEYCODE_0..9
        keys[getattr(pygame, f"K_KP{digit}")] = 144 + digit        # KEYCODE_NUMPAD_0..9
    keys.update({
        pygame.K_SPACE: 62, pygame.K_RETURN: 66, pygame.K_KP_ENTER: 66,
        pygame.K_BACKSPACE: 67, pygame.K_TAB: 61, pygame.K_DELETE: 112,
        pygame.K_UP: 19, pygame.K_DOWN: 20, pygame.K_LEFT: 21, pygame.K_RIGHT: 22,
        pygame.K_HOME: 122, pygame.K_END: 123,
        pygame.K_PAGEUP: 24, pygame.K_PAGEDOWN: 25,          # volume up / down
        pygame.K_COMMA: 55, pygame.K_PERIOD: 56, pygame.K_MINUS: 69,
        pygame.K_EQUALS: 70, pygame.K_SLASH: 76, pygame.K_SEMICOLON: 74,
        pygame.K_QUOTE: 75, pygame.K_LEFTBRACKET: 71, pygame.K_RIGHTBRACKET: 72,
        pygame.K_BACKSLASH: 73, pygame.K_BACKQUOTE: 68,
        pygame.K_LSHIFT: 59, pygame.K_RSHIFT: 60, pygame.K_LCTRL: 113,
        pygame.K_RCTRL: 114, pygame.K_LALT: 57, pygame.K_RALT: 58,
    })


def android_meta(mods):
    meta = 0
    if mods & pygame.KMOD_SHIFT:
        meta |= 0x1        # META_SHIFT_ON
    if mods & pygame.KMOD_ALT:
        meta |= 0x2        # META_ALT_ON
    if mods & pygame.KMOD_CTRL:
        meta |= 0x1000     # META_CTRL_ON
    return meta


class AudioPlayer:
    """Plays raw PCM (48 kHz, stereo, 16-bit) with a small buffer, so the
    sound stays close to the picture."""

    START = 0.05        # seconds buffered before playing
    MAX = 0.20          # above this, old sound is dropped to catch up

    def __init__(self, rate, channels):
        import sounddevice
        self.bytes_per_second = rate * channels * 2
        self.buffer = bytearray()
        self.lock = threading.Lock()
        self.playing = False
        self.stream = sounddevice.RawOutputStream(
            samplerate=rate, channels=channels, dtype="int16",
            latency="low", callback=self._callback)
        self.stream.start()

    def feed(self, data):
        with self.lock:
            self.buffer += data
            limit = int(self.MAX * self.bytes_per_second)
            if len(self.buffer) > limit:
                keep = int(self.START * self.bytes_per_second) // 4 * 4
                del self.buffer[:len(self.buffer) - keep]
            if not self.playing and len(self.buffer) >= self.START * self.bytes_per_second:
                self.playing = True

    def _callback(self, outdata, frames, _time, _status):
        wanted = len(outdata)
        with self.lock:
            if not self.playing:
                outdata[:] = b"\x00" * wanted
                return
            chunk = bytes(self.buffer[:wanted])
            del self.buffer[:wanted]
            if len(chunk) < wanted:          # ran dry: wait to buffer again
                self.playing = False
        outdata[:len(chunk)] = chunk
        if len(chunk) < wanted:
            outdata[len(chunk):] = b"\x00" * (wanted - len(chunk))

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


class Companion:
    """The program on the device, for sound and control."""

    def __init__(self, serial, sound, control, screen="on"):
        self.serial = serial
        self.sound = sound              # "console", "pc" or "both"
        self.want_control = control
        self.screen = "on"              # the console's screens now: on, dark, off
        self.want_screen = screen
        self.power_socket = None
        self.power_lock = threading.Lock()
        self.proc = None
        self.port = None
        self.sockets = []
        self.control_socket = None
        self.player = None
        self.screens = 1
        self.alive = True
        self.notes = []                 # messages for the user
        self.copied_at = 0.0            # when the console's copy reached the PC
        self.failed = False
        self.lock = threading.Lock()

    def start(self):
        """Blocking (run it in a background thread). Returns self."""
        if self.sound == "console" and not self.want_control and self.want_screen == "on":
            return self
        jar = os.path.join(HERE, SERVER_JAR)
        if not os.path.isfile(jar):
            self.notes.append("Sound, control and screen off need thor-mirror-server.jar "
                              "next to the program.")
            log(f"Missing {jar}")
            return self
        try:
            self._launch(jar)
        except Exception as exc:
            self.notes.append(f"Sound and control are not available: {exc}")
            self.failed = True
            log(f"Companion: {exc}")
            self.stop()
            return self
        if self.sound in ("pc", "both"):
            self._open_audio()
        if self.want_control:
            self._open_control()
        if self.want_screen != "on":
            self.set_screen(self.want_screen)
        return self

    def _launch(self, jar):
        adb("-s", self.serial, "shell", f"pkill -f {SERVER_CLASS}")
        out = adb("-s", self.serial, "push", jar, SERVER_REMOTE, timeout=30)
        if "error" in out.lower() and "pushed" not in out.lower():
            raise RuntimeError(f"cannot send the program to the device ({out.strip()})")
        cmd = [ADB, "-s", self.serial, "shell",
               f"CLASSPATH={SERVER_REMOTE} app_process / {SERVER_CLASS}"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     creationflags=NO_WINDOW)
        ready = threading.Event()

        def read_output():
            for raw in self.proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                log(f"  device: {line}")
                if line.startswith("READY"):
                    ready.set()
            self.alive = False
            ready.set()

        threading.Thread(target=read_output, daemon=True).start()
        if not ready.wait(8) or not self.alive:
            raise RuntimeError("the program did not start on the device")
        out = adb("-s", self.serial, "forward", "tcp:0", f"localabstract:{SOCKET_NAME}")
        match = re.search(r"(\d+)", out)
        if not match:
            raise RuntimeError(f"adb forward failed ({out.strip()})")
        self.port = int(match.group(1))

    def _connect(self, request):
        import socket
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(request.encode("ascii") + b"\n")
        header = b""
        while not header.endswith(b"\n") and len(header) < 300:
            byte = sock.recv(1)
            if not byte:
                break
            header += byte
        header = header.decode("ascii", "replace").strip()
        sock.settimeout(None)
        with self.lock:
            self.sockets.append(sock)
        return sock, header

    def _open_audio(self):
        try:
            sock, header = self._connect(f"AUDIO {self.sound}")
        except OSError as exc:
            self.notes.append(f"Sound: no connection ({exc})")
            return
        if not header.startswith("OK"):
            log(f"Sound: {header}")
            reason = header.replace("ERR ", "", 1).split(":")[0]
            self.notes.append(f"Sound: {reason}. Details in thor_mirror.log")
            return
        parts = header.split()
        rate, channels = int(parts[1]), int(parts[2])
        try:
            self.player = AudioPlayer(rate, channels)
        except Exception as exc:
            self.notes.append(f"Sound: the PC cannot play it ({exc})")
            log(f"Sound player: {exc}")
            return
        log(f"Sound on the {'PC and the device' if self.sound == 'both' else 'PC'} "
            f"({parts[3] if len(parts) > 3 else ''})")

        def receive():
            try:
                while self.alive:
                    data = sock.recv(16384)
                    if not data:
                        break
                    self.player.feed(data)
            except OSError:
                pass
        threading.Thread(target=receive, daemon=True).start()

    def _open_control(self):
        try:
            sock, header = self._connect("CONTROL")
        except OSError as exc:
            self.notes.append(f"Control: no connection ({exc})")
            return
        if not header.startswith("OK"):
            self.notes.append("Control: " + header.replace("ERR ", "", 1))
            return
        parts = header.split()
        self.screens = int(parts[1]) if len(parts) > 1 else 1
        self.control_socket = sock
        log("Control from the PC is on.")
        threading.Thread(target=self._read_from_console, args=(sock,), daemon=True).start()

    def _read_from_console(self, sock):
        """Messages from the console: what was copied there goes to the PC."""
        def exactly(count):
            data = b""
            while len(data) < count:
                chunk = sock.recv(count - len(data))
                if not chunk:
                    raise OSError("closed")
                data += chunk
            return data
        try:
            while self.alive:
                kind = exactly(1)[0]
                if kind != 1:
                    log(f"Control: unknown message {kind} from the console")
                    return
                length = int.from_bytes(exactly(4), "big")
                if length > (1 << 20):
                    return
                text = exactly(length).decode("utf-8", "replace")
                if set_pc_clipboard(text):
                    self.copied_at = time.monotonic()
                    log(f"Copied from the console to the PC ({len(text)} characters)")
        except OSError:
            pass

    # -- the console's screen ------------------------------------------------

    def set_screen(self, mode):
        """The console's screens while mirroring (the picture still comes to
        the PC): "dark" = backlight at its lowest, the console's own buttons
        and touch keep working; "off" = panels off (on the AYN Thor this also
        stops the console's own buttons and touch); "on" = back to normal.
        Waits for the console's answer (2 s at most)."""
        with self.power_lock:
            return self._set_screen(mode)

    def _set_screen(self, mode):
        self.want_screen = mode
        if mode == self.screen:
            return True
        sock = self.power_socket
        if sock is None:
            if mode == "on" or self.port is None:
                return mode == "on"
            try:
                sock, header = self._connect("POWER")
            except OSError as exc:
                self.notes.append(f"Console screen: no connection ({exc})")
                return False
            if not header.startswith("OK"):
                log(f"Console screen: {header}")
                self.notes.append("The console's screen cannot be changed on this device. "
                                  "Details in thor_mirror.log")
                return False
            self.power_socket = sock
        try:
            sock.settimeout(2.0)
            sock.sendall(bytes([SCREEN_CODES[mode]]))
            answer = sock.recv(1)
            sock.settimeout(None)
        except OSError as exc:
            log(f"Console screen: {exc}")
            self.power_socket = None
            return False
        if answer != b"\x01":
            log(f"Console screen: the console could not switch to '{mode}'")
            if mode != "on":
                self.notes.append("This did not work on this device. Details in thor_mirror.log")
            return False
        self.screen = mode
        log(f"Console screen: {mode}")
        return True

    # -- events (main thread) ------------------------------------------------

    def _send(self, data):
        sock = self.control_socket
        if sock is None:
            return
        try:
            sock.sendall(data)
        except OSError:
            self.control_socket = None

    def touch(self, action, screen, fx, fy):
        """action 0 down, 1 up, 2 move; fx, fy from 0 to 1 across the screen."""
        x = max(0, min(65535, int(fx * 65535)))
        y = max(0, min(65535, int(fy * 65535)))
        self._send(bytes([1, action, screen]) + x.to_bytes(2, "big") + y.to_bytes(2, "big"))

    def key(self, action, screen, keycode, meta=0):
        self._send(bytes([2, action, screen]) + keycode.to_bytes(4, "big", signed=True)
                   + meta.to_bytes(4, "big", signed=True))

    def paste(self, screen, text):
        """Puts text in the console's clipboard and pastes it there."""
        data = text.encode("utf-8")[:1 << 20]
        self._send(bytes([3, screen]) + len(data).to_bytes(4, "big") + data)

    def has_control(self):
        return self.control_socket is not None

    def stop(self):
        if self.screen != "on":
            self.set_screen("on")           # light the console up again first
        self.alive = False
        with self.lock:
            sockets, self.sockets = self.sockets, []
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass
        self.control_socket = None
        if self.player:
            self.player.close()
            self.player = None
        if self.port:
            adb("-s", self.serial, "forward", "--remove", f"tcp:{self.port}", timeout=5)
            self.port = None
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None


# ------------------------------------------------------------------ ui ---

BG = (16, 16, 20)
PANEL = (30, 30, 38)
BUTTON = (50, 50, 62)
HOVER = (70, 70, 88)
ACCENT = (236, 176, 52)          # peanut gold
ACCENT_TEXT = (30, 22, 8)
GO = (52, 150, 86)
GO_HOVER = (64, 176, 102)
TEXT = (235, 235, 240)
MUTED = (150, 150, 165)
WARN = (240, 120, 90)

QUALITY_HINTS = {
    "smooth": "Most fluid, lighter picture. Good for weak Wi-Fi.",
    "balanced": "A good mix of fluidity and sharpness.",
    "quality": "Sharp picture at full size.",
    "max": "Sharpest. Best over USB, with a fast PC.",
}


def mix(a, b, t):
    """Colour between a (t = 0) and b (t = 1)."""
    t = max(0.0, min(1.0, t))
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def ease(t):
    """Smooth start and end, for 0 <= t <= 1."""
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


class Anim:
    """Values that glide toward their target (hover, press, positions...).
    go() returns the value for this frame; .moving tells the main loop that
    something still moves, so it keeps drawing."""

    def __init__(self):
        self.values = {}
        self.last = time.monotonic()
        self.dt = 0.0
        self.moving = False

    def tick(self):
        now = time.monotonic()
        self.dt = min(0.1, now - self.last)
        self.last = now
        self.moving = False

    def go(self, key, target, speed=14.0, start=None):
        value = self.values.get(key)
        if value is None:
            value = target if start is None else start
        if abs(target - value) < 0.002 * max(1.0, abs(target)):
            value = target
        else:
            value += (target - value) * (1 - pow(2.718281828, -speed * self.dt))
            self.moving = True
        self.values[key] = value
        return value

    def set(self, key, value):
        self.values[key] = value

    def forget(self, prefix):
        """Drops the values whose key starts with this tuple."""
        size = len(prefix)
        for key in [k for k in self.values if isinstance(k, tuple) and k[:size] == prefix]:
            del self.values[key]


class Button:
    def __init__(self, rect, text, action, selected=False, kind="normal", enabled=True):
        self.rect = pygame.Rect(rect)
        self.text = text
        self.action = action
        self.selected = selected
        self.kind = kind            # "normal", "go" or "small"
        self.enabled = enabled
        # The same button from one frame to the next (its text can change:
        # "Quality: Smooth" -> "Quality: Balanced"), for its animations.
        self.key = text.split(":")[0]

    def draw(self, surface, font, mouse, anim=None, ripples=(), held=False):
        hover = self.enabled and self.rect.collidepoint(mouse)
        if anim is None:
            anim = Anim()
        h = anim.go(("hover", self.key), 1.0 if hover else 0.0, 18)
        sel = anim.go(("sel", self.key), 1.0 if self.selected else 0.0, 12)
        press = anim.go(("press", self.key), 1.0 if (hover and held) else 0.0, 30)
        if self.kind == "go":
            color, text_color = mix(GO, GO_HOVER, h), (255, 255, 255)
        else:
            color, text_color = mix(BUTTON, HOVER, h), TEXT
        color = mix(color, mix(ACCENT, (248, 196, 84), h), sel)
        text_color = mix(text_color, ACCENT_TEXT, sel)
        color = mix(color, (0, 0, 0), press * 0.18)
        if not self.enabled:
            color, text_color = (40, 40, 48), (95, 95, 105)
        # Pressed in: a little smaller; hovered: a soft shadow under it
        shrink = press * 0.035
        rect = self.rect.inflate(-int(self.rect.w * shrink), -int(self.rect.h * shrink * 1.6))
        if h > 0.02 and self.enabled:
            shadow = pygame.Surface((rect.w + 8, rect.h + 8), pygame.SRCALPHA)
            pygame.draw.rect(shadow, (0, 0, 0, int(70 * h * (1 - press))),
                             shadow.get_rect(), border_radius=14)
            surface.blit(shadow, (rect.x - 4, rect.y - 1))
        pygame.draw.rect(surface, color, rect, border_radius=10)
        if sel > 0.02 or h > 0.02:
            edge = mix(color, (255, 255, 255), 0.25)
            pygame.draw.rect(surface, edge, rect, width=1, border_radius=10)
        # Click ripple: a light circle that grows from where it was clicked
        now = time.monotonic()
        for key, pos, start in ripples:
            if key != self.key:
                continue
            progress = (now - start) / 0.45
            if not 0 <= progress < 1:
                continue
            layer = pygame.Surface(rect.size, pygame.SRCALPHA)
            radius = int(max(rect.w, rect.h) * (0.2 + 1.1 * ease(progress)))
            pygame.draw.circle(layer, (255, 255, 255, int(70 * (1 - progress))),
                               (pos[0] - rect.x, pos[1] - rect.y), radius)
            mask = pygame.Surface(rect.size, pygame.SRCALPHA)
            pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=10)
            layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
            surface.blit(layer, rect.topleft)
            anim.moving = True
        text = self.text
        if font.size(text)[0] > rect.w - 12:
            while len(text) > 1 and font.size(text + "...")[0] > rect.w - 12:
                text = text[:-1]
            text = text.rstrip() + "..."
        label = font.render(text, True, text_color)
        surface.blit(label, label.get_rect(center=rect.center))


def row_of_buttons(x, y, width, height, items, gap=10):
    """[(text, action, selected)] -> Buttons sharing a row evenly."""
    count = len(items)
    each = (width - gap * (count - 1)) // count
    buttons = []
    for index, (text, action, selected) in enumerate(items):
        rect = (x + index * (each + gap), y, each, height)
        buttons.append(Button(rect, text, action, selected))
    return buttons


# ----------------------------------------------------------------- app ---

class Mirror:
    def __init__(self, args):
        self.args = args
        self.settings = load_settings()
        self.screen_choice = args.screen or self.settings.get("screen", "main")
        self.layout = args.layout or self.settings.get("layout", "stacked")
        if self.layout not in LAYOUTS:
            self.layout = "stacked"
        self.pad = None                 # console buttons, for the Thor view
        self.pad_retry = 0.0
        self.pad_seen = 0.0
        self.pad_fonts = {}
        self.teach = None               # "Set up buttons" in progress
        self.teach_lock = threading.Lock()
        self.last_anim = 0.0
        self.quality = args.quality or self.settings.get("quality", "balanced")
        if self.quality not in QUALITIES:
            self.quality = "balanced"
        # The small corner indicator (link, quality, pictures per second)
        self.show_info = bool(self.settings.get("show_info", True))
        # The console's screens while mirroring: on, dark or off
        self.console_screen = self.settings.get("console_screen")
        if self.console_screen not in SCREEN_CODES:
            self.console_screen = "dark" if self.settings.get("screen_off") else "on"
        self.sound = args.sound or self.settings.get("sound", "console")
        if self.sound not in SOUND_MODES:
            self.sound = "console"
        self.control = bool(self.settings.get("control", False)) if args.control is None \
            else args.control == "on"
        # "Cooler console": refresh rate capped at 60 Hz while mirroring
        self.cool = bool(self.settings.get("cool", True))
        self.cool_on = None             # serial where the cap is set now
        self.cool_busy = False
        self.companion = None
        self.companion_busy = False     # a companion is starting
        self.companion_retry = 0.0
        self.companion_ready = None     # started in the background
        self.pressed = None             # (screen index, box) while the mouse is held
        self.copy_seen = 0.0
        # Start on the home screen, unless the screen was given on the
        # command line (shortcuts such as "ThorMirror - bottom screen.bat").
        self.state = "mirror" if (args.screen or args.start) else "home"
        self.mode = None                # "usb" or "wifi"
        self.serial = None
        self.views = []
        self.status = ""
        self.stage = "connect"          # loading bar: connect, prepare, picture
        self.stage_since = time.monotonic()
        self.need_connect = True
        self.plans = {}                 # (serial, choice) -> screens to record
        sizes = self.settings.get("sizes") or {}
        self.known_sizes = {"main": (1920, 1080), "bottom": (1240, 1080)}
        for name, size in sizes.items():
            if isinstance(size, list) and len(size) == 2:
                self.known_sizes[name] = (int(size[0]), int(size[1]))
        self.quick_fails = 0
        self.next_try = 0.0
        self.fullscreen = False
        self.usb = None                 # serial seen over USB by the watcher
        self.usb_checked = False
        self.connecting = False
        self.pending = None
        self.started_at = 0.0
        self.toast_text = ""
        self.toast_until = 0.0
        self.toast_since = 0.0
        self.anim = Anim()              # hover, press, layout transitions
        self.ripples = []               # (button key, position, time) of clicks
        self.snap_until = 0.0           # window resized by hand: no glide
        self.ignore_resize_until = 0.0
        self.animating = False
        self.home_since = time.monotonic()  # the menu slides in
        self.home_map = (1.0, 0, 0)     # menu page: scale and position
        self.home_height = 900
        self.fade_since = time.monotonic()  # fade from black between pages
        self.show_help = False
        self.dirty = True
        self.fps_count = 0
        self.fps_value = 0.0
        self.fps_since = time.monotonic()
        self.last_click = 0.0
        self.last_motion = 0.0
        self.toolbar_shown = False
        self.buttons = []
        self.info_lines = []            # results shown on the home screen
        self.busy = ""                  # long task running (build, list)

        make_dpi_aware()
        os.environ.setdefault("SDL_VIDEO_CENTERED", "1")
        pygame.init()
        pygame.display.set_caption(APP)
        icon = os.path.join(BUNDLE, "docs", "icon-64.png")
        if os.path.isfile(icon):
            try:
                pygame.display.set_icon(pygame.image.load(icon))
            except Exception:
                pass
        ratio = 16 / 9
        if self.state == "mirror" and self.screen_choice == "both":
            if self.layout == "thor":
                g = thor_geometry([(1920, 1080), (1240, 1080)])
                ratio = g["W"] / g["H"]
            else:
                ratio = 1920 / 2075 if self.layout == "stacked" else 3118 / 1080
        self.window_size = initial_window_size(self.settings.get("window"), ratio)
        self.window = pygame.display.set_mode(self.window_size, pygame.RESIZABLE)
        self.title_font = pygame.font.SysFont("segoeui,arial", 34, bold=True)
        self.font = pygame.font.SysFont("segoeui,arial", 22)
        self.small = pygame.font.SysFont("segoeui,arial", 17)
        threading.Thread(target=self._watch_usb, daemon=True).start()
        if self.state == "mirror":
            self.toast(f"Quality: {self.quality_text()}   (move the mouse for the buttons)")

    # -- settings ---------------------------------------------------------

    def quality_text(self):
        label, scale, usb, wifi = QUALITIES[self.quality]
        rate = usb if self.mode != "wifi" else wifi
        return f"{label} - {rate} Mbit/s"

    def rates(self):
        """Bitrates (USB, Wi-Fi) in bit/s: the preset, or the command line."""
        _, _, usb, wifi = QUALITIES[self.quality]
        usb = parse_rate(self.args.usb_bitrate) if self.args.usb_bitrate else usb * 1_000_000
        wifi = parse_rate(self.args.wifi_bitrate) if self.args.wifi_bitrate else wifi * 1_000_000
        return usb, wifi

    def save(self):
        data = dict(self.settings)
        data.update(screen=self.screen_choice, layout=self.layout,
                    quality=self.quality, show_info=self.show_info,
                    sound=self.sound, control=self.control,
                    console_screen=self.console_screen, cool=self.cool,
                    sizes={k: list(v) for k, v in self.known_sizes.items()})
        data.pop("show_fps", None)
        data.pop("screen_off", None)
        if not self.fullscreen:
            data["window"] = list(self.window.get_size())
        self.settings = data
        save_settings(data)

    def toast(self, text, seconds=2.5):
        """A short message in the corner indicator: it never covers the picture
        for long and never blocks anything."""
        if text != self.toast_text or time.monotonic() > self.toast_until:
            self.toast_since = time.monotonic()
        self.toast_text = text
        self.toast_until = time.monotonic() + seconds
        self.dirty = True

    def set_stage(self, stage):
        if stage != self.stage:
            self.stage = stage
            self.stage_since = time.monotonic()
            self.dirty = True

    # -- connection ------------------------------------------------------

    def _watch_usb(self):
        """Background thread: checks every 2 s whether the device is on USB."""
        adb("start-server", timeout=15)
        while True:
            usb = find_usb(self.args.serial)
            if usb != self.usb or not self.usb_checked:
                self.usb = usb
                self.usb_checked = True
                if self.state == "home":
                    self.dirty = True
            time.sleep(2)

    def plan_for(self, serial, choice):
        """The screens to record: read once per device, then remembered,
        so the capture starts again without asking the console each time."""
        key = (serial, choice)
        if key not in self.plans:
            self.plans[key] = screen_plan(serial, choice)
        return self.plans[key]

    def _connect(self, choice):
        """Background thread: USB first, else Wi-Fi. Sets self.pending."""
        args = self.args
        try:
            usb = find_usb(args.serial)
            if usb:
                self.set_stage("prepare")
                prepare_usb(usb, args.ip)
                usb = find_usb(args.serial) or usb
                self.pending = (usb, "usb", self.plan_for(usb, choice), choice)
                return
            target = connect_wifi(args.ip)
            if target:
                self.set_stage("prepare")
                self.pending = (target, "wifi", self.plan_for(target, choice), choice)
                return
            self.status = ("Device not found. Plug it in by USB "
                           "(once after each restart of the device, for Wi-Fi).")
            self.need_connect = True
            self.dirty = True
            self.next_try = time.monotonic() + 3
        except Exception as exc:
            log(f"Connection: {exc}")
            self.need_connect = True
            self.next_try = time.monotonic() + 3
        finally:
            self.connecting = False

    def open_pending(self):
        """Main thread: starts the streams the connecting thread prepared.
        The pictures already shown stay until the new ones arrive."""
        if self.pending is None:
            return
        serial, mode, plan, choice = self.pending
        self.pending = None
        if self.state != "mirror" or choice != self.screen_choice:
            self.need_connect = True
            self.next_try = 0           # went home or switched screens meanwhile
            return
        self.need_connect = False
        if self.mode != mode or self.serial != serial:
            log(f"Mirroring over {'USB' if mode == 'usb' else 'Wi-Fi'}: {serial}")
            if self.mode and self.mode != mode:
                self.toast("Now over USB" if mode == "usb" else "Now over Wi-Fi")
        self.serial, self.mode = serial, mode
        self.status = ""
        usb_rate, wifi_rate = self.rates()
        rate = usb_rate if mode == "usb" else wifi_rate
        _, scale, _, _ = QUALITIES[self.quality]
        # Two screens share the bitrate: 60 % main, 40 % bottom.
        shares = [1.0] if len(plan) == 1 else [0.6, 0.4]
        old = {view.name: view for view in self.views}
        views = []
        for (name, record_id, native), share in zip(plan, shares):
            size = self.args.size if (self.args.size and name == "main") \
                else encode_size(native, scale)
            view = old.pop(name, None) or View(name)   # keeps the last picture
            view.retries = 0
            view.start(serial, int(rate * share), size, record_id)
            views.append(view)
            log(f"  {name}: {size or 'full size'}, {rate * share / 1e6:.1f} Mbit/s")
        for view in old.values():
            view.close()
        self.views = views
        self.started_at = time.monotonic()
        self.set_stage("picture")
        self.dirty = True
        self.update_caption()

    def update_caption(self):
        if self.state == "home":
            pygame.display.set_caption(APP)
            return
        label = {"usb": "USB", "wifi": "Wi-Fi"}.get(self.mode, "connecting")
        which = SCREEN_NAMES.get(self.screen_choice, f"screen {self.screen_choice}")
        pygame.display.set_caption(f"{APP} - {label} - {which} - "
                                   f"{QUALITIES[self.quality][0]}")

    def close_streams(self):
        for view in self.views:
            view.close()

    def stop_companion(self):
        if self.companion:
            self.companion.stop()
            self.companion = None
        self.pressed = None

    def streaming(self):
        return any(view.stream for view in self.views)

    def restart(self):
        """Connects again and starts new captures. The pictures stay on screen
        and the old captures go on until the new ones have a picture."""
        self.need_connect = True
        self.next_try = 0

    def set_cool(self, on):
        if on == self.cool:
            return
        self.cool = on
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.toast("Cooler console: 60 Hz while mirroring" if on
                       else "Cooler console: off")

    def _cool_work(self, serial, cap):
        """Background: caps the refresh rate at 60 Hz, or puts it back. The
        console's own values are kept in settings.json first, so they come
        back even after a crash (at the next connection)."""
        try:
            saved = self.settings.get("refresh_restore")
            if cap:
                if not saved:
                    saved = read_refresh(serial)
                    self.settings["refresh_restore"] = saved
                    save_settings(self.settings)
                write_refresh(serial, {key: "60.0" for key in REFRESH_KEYS})
                self.cool_on = serial
                log(f"Cooler console: 60 Hz (was {saved})")
            else:
                if saved:
                    write_refresh(serial, saved)
                    log(f"Cooler console: refresh rate back to {saved}")
                self.settings.pop("refresh_restore", None)
                save_settings(self.settings)
                self.cool_on = None
        except Exception as exc:
            log(f"Cooler console: {exc}")
        finally:
            self.cool_busy = False

    def sync_cool(self):
        """Main loop: the 60 Hz cap follows the option while mirroring."""
        if self.cool_busy or not self.serial or self.state != "mirror" \
                or self.need_connect or self.connecting:
            return
        want = self.cool
        pending_restore = bool(self.settings.get("refresh_restore"))
        if want and self.cool_on != self.serial:
            pass
        elif not want and (self.cool_on or pending_restore):
            pass
        else:
            return
        self.cool_busy = True
        threading.Thread(target=self._cool_work, args=(self.serial, want), daemon=True).start()

    def uncool_now(self, wait=False):
        """End of mirroring: the console's own refresh rate comes back."""
        if not self.cool_on and not self.settings.get("refresh_restore"):
            return
        serial = self.serial or self.cool_on
        if not serial:
            return
        if wait:
            self._cool_work(serial, False)
        else:
            self.cool_busy = True
            threading.Thread(target=self._cool_work, args=(serial, False), daemon=True).start()

    def companion_wanted(self):
        return self.sound != "console" or self.control or self.console_screen != "on"

    def ensure_companion(self):
        """Starts, changes or stops the console program (sound, control,
        screen off) in the background: the picture never waits for it."""
        ready = self.companion_ready
        if ready is not None:
            self.companion_ready = None
            if ready.serial == self.serial and self.state == "mirror":
                self.stop_companion()
                self.companion = ready
                if ready.notes:
                    self.toast(ready.notes[0], 6)
            else:
                threading.Thread(target=ready.stop, daemon=True).start()
        if self.companion_busy:
            return
        current = self.companion
        if self.state != "mirror" or not self.serial or not self.companion_wanted():
            if current:
                self.stop_companion()
            return
        if current and current.serial == self.serial and current.alive \
                and current.sound == self.sound and current.want_control == self.control:
            if current.want_screen != self.console_screen and not current.failed:
                self.companion_busy = True

                def change(companion=current, mode=self.console_screen):
                    try:
                        done = companion.set_screen(mode)
                        if not done and companion.notes:
                            self.toast(companion.notes[-1], 6)
                    finally:
                        self.companion_busy = False
                threading.Thread(target=change, daemon=True).start()
            return
        if time.monotonic() < self.companion_retry:
            return
        self.companion_busy = True
        self.companion_retry = time.monotonic() + 10
        if current:
            self.companion = None
            self.pressed = None
            threading.Thread(target=current.stop, daemon=True).start()

        def start(serial=self.serial, sound=self.sound, control=self.control,
                  off=self.console_screen):
            try:
                self.companion_ready = Companion(serial, sound, control, off).start()
            finally:
                self.companion_busy = False
                self.dirty = True
        threading.Thread(target=start, daemon=True).start()

    def watch_connection(self):
        """Switches to USB as soon as it is plugged in, to Wi-Fi when unplugged.
        The last picture stays on screen during the switch."""
        if not self.streaming() or self.need_connect or self.connecting:
            return
        if self.mode == "wifi" and self.usb:
            log("USB plugged in: switching to USB.")
            self.toast("USB plugged in: switching for the best picture")
            self.restart()
        elif self.mode == "usb" and not self.usb:
            log("USB unplugged: switching to Wi-Fi.")
            self.toast("USB unplugged: switching to Wi-Fi...", 6)
            self.restart()

    def keep_streaming(self):
        """Keeps the pictures coming: starts the next recording just before
        Android's 3-minute limit, starts a capture again when no picture
        comes, and connects again after failures (waiting a bit longer
        after each quick failure)."""
        now = time.monotonic()
        busy = self.connecting or self.pending is not None
        if self.views and not self.need_connect:
            failed = []
            for view in self.views:
                stream = view.stream
                if stream is None:
                    if not busy:
                        self.need_connect = True     # a screen that just appeared
                    continue
                if stream.alive:
                    if stream.lifetime() > 3:
                        self.quick_fails = 0
                    if view.next_stream is None and stream.lifetime() > TIME_LIMIT - HANDOVER:
                        view.again()                     # seamless restart
                    elif stream.first_frame_at is None and view.next_stream is None \
                            and stream.lifetime() > FIRST_PICTURE_WAIT \
                            and not view.has_picture() and view.retries < 3:
                        view.retries += 1
                        log(f"No picture from the {view.name} screen yet: "
                            f"starting the capture again ({view.retries})")
                        view.again()
                    continue
                if view.next_stream is not None:
                    continue                             # update() swaps them
                if stream.lifetime() >= 3:
                    view.again()                         # ended normally
                else:
                    failed.append(view)
            if failed:
                errors = [e for v in failed for e in v.stream.errors]
                self.quick_fails += 1
                if errors:
                    self.status = f"The device said: {errors[-1]}"
                    log(self.status)
                self.need_connect = True
                self.next_try = now + (0 if self.quick_fails <= 1
                                       else min(2 * self.quick_fails, 10))
        elif not self.views and not busy:
            self.need_connect = True
        if self.need_connect and not self.connecting and self.pending is None \
                and now >= self.next_try:
            self.need_connect = False
            self.connecting = True
            if not any(v.has_picture() for v in self.views) and self.stage == "picture":
                self.set_stage("connect")
            threading.Thread(target=self._connect, args=(self.screen_choice,),
                             daemon=True).start()

    # -- home screen -------------------------------------------------------

    def start_mirror(self):
        self.state = "mirror"
        self.fade_since = time.monotonic()
        self.views = []
        self.anim.forget(("box",))
        self.quick_fails = 0
        self.next_try = 0
        self.need_connect = True
        self.status = ""
        self.stage = None
        self.set_stage("connect")
        self.anim.set("loading", 0.0)
        self.last_motion = time.monotonic()
        self.save()
        self.update_caption()
        self.toast("Move the mouse for the buttons. Esc: back to the menu.", 4)

    def go_home(self):
        self.uncool_now()
        self.home_since = self.fade_since = time.monotonic()
        self.toast_text = ""
        self.close_streams()
        self.stop_companion()
        self.stop_pad()
        self.views = []
        self.mode = None
        self.serial = None
        self.pending = None
        self.state = "home"
        if self.fullscreen:
            self.toggle_fullscreen()
        self.show_help = False
        self.update_caption()
        self.dirty = True

    def set_screen(self, choice):
        self.screen_choice = choice
        self.dirty = True
        self.save()

    def set_layout(self, layout):
        self.layout = layout
        self.dirty = True
        self.save()

    def device_text(self):
        if not self.usb_checked:
            return ("Looking for the device...", MUTED)
        if self.usb:
            return (f"Plugged in by USB ({self.usb}): ready, best picture.", (120, 220, 140))
        ip = self.args.ip or load_ip()
        if ip:
            return (f"Not on USB. Wi-Fi will be used ({ip}), if the device is "
                    "on the same network.", ACCENT)
        return ("No device on USB. Plug it in by USB the first time.", WARN)

    def list_screens_task(self):
        def work():
            self.busy = "Reading the device's screens..."
            self.dirty = True
            try:
                serial = find_usb(self.args.serial) or connect_wifi(self.args.ip)
                if not serial:
                    self.info_lines = ["Device not found. Plug it in by USB."]
                    return
                sizes = screen_sizes(serial)
                lines = []
                for index, (screen_id, _desc) in enumerate(list_screens(serial)):
                    name = "Main screen" if index == 0 else (
                        "Bottom screen" if index == 1 else f"Screen {index + 1}")
                    size = " x ".join(map(str, sizes[screen_id])) if screen_id in sizes else "?"
                    lines.append(f"{name}: {size}   (id {screen_id})")
                self.info_lines = lines or ["No screen found."]
            finally:
                self.busy = ""
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def open_folder(self):
        try:
            if os.name == "nt":
                os.startfile(HERE)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", HERE])
            else:
                subprocess.Popen(["xdg-open", HERE])
        except OSError:
            pass

    def build_exe_task(self):
        """From the source code only: makes ThorMirror.exe with PyInstaller."""
        def work():
            self.busy = "Building ThorMirror.exe... (a few minutes)"
            self.info_lines = []
            self.dirty = True
            log_path = os.path.join(HERE, "build.log")
            try:
                with open(log_path, "w", encoding="utf-8") as out:
                    cmd = [sys.executable.replace("pythonw.exe", "python.exe"),
                           "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--noupx",
                           "--name", "ThorMirror", "--collect-binaries", "av",
                           "--collect-submodules", "av",
                           "--collect-data", "_sounddevice_data",
                           "--icon", os.path.join("docs", "icon.ico"),
                           "--add-data", os.path.join("docs", "icon-64.png") + os.pathsep + "docs",
                           "thor_mirror.py"]
                    res = subprocess.run(cmd, cwd=HERE, stdout=out, stderr=subprocess.STDOUT,
                                         creationflags=NO_WINDOW)
                if res.returncode != 0:
                    self.info_lines = ["The build failed. Details: build.log"]
                    return
                package = os.path.join(HERE, "package", "ThorMirror")
                shutil.rmtree(os.path.join(HERE, "package"), ignore_errors=True)
                shutil.copytree(os.path.join(HERE, "dist", "ThorMirror"), package)
                os.makedirs(os.path.join(package, "licenses"), exist_ok=True)
                if not os.path.isfile(os.path.join(HERE, SERVER_JAR)):
                    self.info_lines.append("Note: thor-mirror-server.jar is missing, so the "
                                           "exe has no sound or control. Build the console "
                                           "part first.")
                for name in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", SERVER_JAR):
                    if os.path.isfile(os.path.join(HERE, name)):
                        shutil.copy2(os.path.join(HERE, name), package)
                release = os.path.join(HERE, "release")
                if os.path.isdir(release):
                    for name in os.listdir(release):
                        shutil.copy2(os.path.join(release, name), package)
                shutil.copy2(os.path.join(HERE, "LICENSE"),
                             os.path.join(package, "licenses", "ThorMirror-LICENSE.txt"))
                extra = os.path.join(HERE, "licenses")
                if os.path.isdir(extra):
                    for name in os.listdir(extra):
                        shutil.copy2(os.path.join(extra, name),
                                     os.path.join(package, "licenses", name))
                notice = os.path.join(HERE, "tools", "pt", "platform-tools", "NOTICE.txt")
                if os.path.isfile(notice):
                    shutil.copy2(notice, os.path.join(package, "licenses",
                                                      "platform-tools-NOTICE.txt"))
                self.info_lines.insert(0, "Done: package\\ThorMirror\\ThorMirror.exe")
                if os.name == "nt":
                    os.startfile(package)
            except Exception as exc:
                self.info_lines = [f"The build failed: {exc}"]
            finally:
                self.busy = ""
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def build_server_task(self):
        """From the source code only: builds thor-mirror-server.jar.
        The first time it downloads Java and Android tools (about 500 MB)."""
        def work():
            jar = os.path.join(HERE, SERVER_JAR)
            first = not os.path.isdir(os.path.join(HERE, "tools", "android-sdk"))
            self.busy = ("Building the console part... The first time, about 500 MB of "
                         "tools are downloaded: this can take 10 minutes or more."
                         if first else "Building the console part...")
            self.info_lines = []
            self.dirty = True
            log_path = os.path.join(HERE, "build-server.log")
            try:
                with open(log_path, "w", encoding="utf-8", errors="replace") as out:
                    res = subprocess.run(["cmd", "/c", "build-server.bat", "nopause"],
                                         cwd=HERE, stdout=out, stderr=subprocess.STDOUT,
                                         creationflags=NO_WINDOW)
                if res.returncode == 0 and os.path.isfile(jar):
                    self.info_lines = ["Console part built: thor-mirror-server.jar. "
                                       "Sound and control are ready."]
                elif res.returncode == 2:
                    self.info_lines = [
                        "Google's Android SDK license must be accepted first, by you.",
                        "Click 'Open the folder', double-click build-server.bat, read the",
                        "license and type y. Then click 'Build console part' again."]
                else:
                    self.info_lines = ["The build of the console part failed. "
                                       "Details: build-server.log"]
            except Exception as exc:
                self.info_lines = [f"The build of the console part failed: {exc}"]
            finally:
                self.busy = ""
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    # -- the menu: drawn on its own page, which slides in and fits any window --

    def wrap(self, text, font, width):
        """Lines of text that fit the width."""
        lines, line = [], ""
        for word in text.split():
            test = f"{line} {word}".strip()
            if font.size(test)[0] <= width or not line:
                line = test
            else:
                lines.append(line)
                line = word
        if line:
            lines.append(line)
        return lines

    def segmented(self, page, key, rect, items, mouse, held, font=None):
        """A row of choices with a gold pill that slides to the chosen one.
        items: [(text, action, selected)]. Returns Buttons for the clicks."""
        font = font or (self.font if rect[3] >= 44 else self.small)
        x, y, w, h = rect
        pygame.draw.rect(page, PANEL, rect, border_radius=12)
        count = len(items)
        each = (w - 8) / count
        chosen = next((i for i, item in enumerate(items) if item[2]), None)
        buttons = []
        for i, (text, action, _) in enumerate(items):
            seg = pygame.Rect(int(x + 4 + i * each), y + 4, int(each), h - 8)
            button = Button(seg, text, action, kind="ghost")
            button.key = f"{key}:{i}"
            hover = self.anim.go(("hover", button.key), 1.0 if seg.collidepoint(mouse) else 0.0, 18)
            press = self.anim.go(("press", button.key),
                                 1.0 if (seg.collidepoint(mouse) and held) else 0.0, 30)
            if hover > 0.01 and i != chosen:
                layer = pygame.Surface(seg.size, pygame.SRCALPHA)
                pygame.draw.rect(layer, (255, 255, 255, int(22 * hover + 18 * press)),
                                 layer.get_rect(), border_radius=9)
                page.blit(layer, seg.topleft)
            buttons.append(button)
        if chosen is not None:
            px = self.anim.go(("seg", key), float(chosen), 16)
            pill = pygame.Rect(int(x + 4 + px * each), y + 4, int(each), h - 8)
            press = max(self.anim.values.get(("press", f"{key}:{chosen}"), 0.0), 0.0)
            pill = pill.inflate(-int(pill.w * 0.03 * press), -int(pill.h * 0.06 * press))
            glow = pygame.Surface((pill.w + 12, pill.h + 12), pygame.SRCALPHA)
            pygame.draw.rect(glow, (*ACCENT, 45), glow.get_rect(), border_radius=14)
            page.blit(glow, (pill.x - 6, pill.y - 6))
            pygame.draw.rect(page, ACCENT, pill, border_radius=9)
        else:
            px = -10.0
        now = time.monotonic()
        for i, button in enumerate(buttons):
            near = max(0.0, 1.0 - abs(px - i))      # under the pill: dark text
            color = mix(TEXT, ACCENT_TEXT, near)
            text = button.text
            if font.size(text)[0] > button.rect.w - 10:
                font_used = self.small
            else:
                font_used = font
            label = font_used.render(text, True, color)
            page.blit(label, label.get_rect(center=button.rect.center))
            for rkey, pos, start in self.ripples:
                if rkey != button.key:
                    continue
                progress = (now - start) / 0.45
                if 0 <= progress < 1:
                    seg = button.rect
                    layer = pygame.Surface(seg.size, pygame.SRCALPHA)
                    radius = int(max(seg.w, seg.h) * (0.2 + 1.1 * ease(progress)))
                    pygame.draw.circle(layer, (255, 255, 255, int(60 * (1 - progress))),
                                       (pos[0] - seg.x, pos[1] - seg.y), radius)
                    mask = pygame.Surface(seg.size, pygame.SRCALPHA)
                    pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=9)
                    layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
                    page.blit(layer, seg.topleft)
                    self.anim.moving = True
        return buttons

    def draw_home(self, mouse):
        win_w, win_h = self.window.get_size()
        self.window.fill(BG)
        now = time.monotonic()
        width = min(760, win_w - 40)
        page_w = width + 40
        page = pygame.Surface((page_w, 1400), pygame.SRCALPHA)
        # where the page goes: computed from last frame's height (stable)
        content_h = getattr(self, "home_height", 900)
        scale = min(1.0, (win_h - 20) / content_h)
        out_w, out_h = int(page_w * scale), int(content_h * scale)
        ox, oy = (win_w - out_w) // 2, max(10, (win_h - out_h) // 2)
        # the page slides up and fades in when the menu opens
        enter = ease(min(1.0, (now - self.home_since) / 0.35))
        if enter < 1:
            self.anim.moving = True
        oy += int(24 * (1 - enter))
        mouse = ((mouse[0] - ox) / scale, (mouse[1] - oy) / scale)
        self.home_map = (scale, ox, oy)
        held = pygame.mouse.get_pressed()[0]
        x, y = 20, 10
        buttons = []

        def heading(text, at_x, at_y):
            page.blit(self.font.render(text, True, MUTED), (at_x, at_y))

        title = self.title_font.render(APP, True, TEXT)
        page.blit(title, (x, y))
        version = self.small.render(f"v{VERSION}  -  made for the AYN Thor", True, MUTED)
        page.blit(version, (x + title.get_width() + 14, y + 16))
        y += 54

        # Device card, with a dot that breathes while it looks
        text, color = self.device_text()
        pygame.draw.rect(page, PANEL, (x, y, width, 44), border_radius=10)
        pulse = 0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 200).x
        halo = pygame.Surface((30, 30), pygame.SRCALPHA)
        pygame.draw.circle(halo, (*color, int(70 * pulse)), (15, 15), 7 + int(6 * pulse))
        page.blit(halo, (x + 7, y + 7))
        pygame.draw.circle(page, color, (x + 22, y + 22), 7)
        page.blit(self.small.render(text, True, TEXT), (x + 40, y + 12))
        self.anim.moving = True                      # the dot breathes
        y += 62

        both = self.screen_choice == "both"
        heading("Screen", x, y)
        y += 32
        buttons += self.segmented(page, "screen", (x, y, width, 50), [
            ("Main screen", lambda: self.set_screen("main"), self.screen_choice == "main"),
            ("Bottom screen", lambda: self.set_screen("bottom"), self.screen_choice == "bottom"),
            ("Both screens", lambda: self.set_screen("both"), both),
        ], mouse, held)
        y += 58
        # the layout row opens and closes smoothly
        open_level = self.anim.go("layout_row", 1.0 if both else 0.0, 14)
        if open_level > 0.01:
            row = pygame.Surface((width, 44), pygame.SRCALPHA)
            row_buttons = self.segmented(row, "layout", (0, 0, width, 42), [
                ("Stacked", lambda: self.set_layout("stacked"), self.layout == "stacked"),
                ("Side by side", lambda: self.set_layout("side"), self.layout == "side"),
                ("Thor view + buttons", lambda: self.set_layout("thor"), self.layout == "thor"),
            ], (mouse[0] - x, mouse[1] - y), held)
            row.set_alpha(int(255 * open_level))
            page.blit(row, (x, y))
            if open_level > 0.5:
                for button in row_buttons:
                    button.rect.move_ip(x, y)
                buttons += row_buttons
            y += int(54 * open_level)
        y += 6

        heading("Quality", x, y)
        y += 32
        buttons += self.segmented(page, "quality", (x, y, width, 50), [
            (QUALITIES[q][0], (lambda q=q: self.choose_quality(q)), self.quality == q)
            for q in QUALITY_ORDER
        ], mouse, held)
        y += 56
        label, scale_q, usb, wifi = QUALITIES[self.quality]
        hint = f"{QUALITY_HINTS[self.quality]}  USB {usb} Mbit/s, Wi-Fi {wifi} Mbit/s"
        page.blit(self.small.render(hint, True, MUTED), (x, y))
        y += 38

        half = (width - 20) // 2
        heading("Sound", x, y)
        heading("Control from the PC", x + half + 20, y)
        y += 32
        buttons += self.segmented(page, "sound", (x, y, half, 48), [
            ("Console", lambda: self.set_sound("console"), self.sound == "console"),
            ("PC", lambda: self.set_sound("pc"), self.sound == "pc"),
            ("Both", lambda: self.set_sound("both"), self.sound == "both"),
        ], mouse, held)
        buttons += self.segmented(page, "control", (x + half + 20, y, half, 48), [
            ("Off", lambda: self.set_control(False), not self.control),
            ("On", lambda: self.set_control(True), self.control),
        ], mouse, held)
        y += 54
        sound_hint = {"console": "Sound stays on the console.",
                      "pc": "Sound on the PC, the console is silent.",
                      "both": "Sound on the PC and on the console."}[self.sound]
        control_hint = ("Mouse = touch, right click = Back, keyboard = keys."
                        if self.control else "The PC only shows the picture.")
        page.blit(self.small.render(sound_hint, True, MUTED), (x, y))
        page.blit(self.small.render(control_hint, True, MUTED), (x + half + 20, y))
        y += 40

        heading("Console screen while mirroring", x, y)
        heading("Cooler console", x + half + 20, y)
        y += 32
        buttons += self.segmented(page, "console", (x, y, half, 48), [
            ("Stays on", lambda: self.set_console_screen("on"), self.console_screen == "on"),
            ("Dark", lambda: self.set_console_screen("dark"), self.console_screen == "dark"),
            ("Off", lambda: self.set_console_screen("off"), self.console_screen == "off"),
        ], mouse, held)
        buttons += self.segmented(page, "cool", (x + half + 20, y, half, 48), [
            ("Off", lambda: self.set_cool(False), not self.cool),
            ("On (60 Hz)", lambda: self.set_cool(True), self.cool),
        ], mouse, held)
        y += 54
        left = self.wrap(CONSOLE_SCREEN_HINTS[self.console_screen], self.small, half)
        right = self.wrap("Caps the console at 60 images per second while mirroring: "
                          "it heats much less. Back to normal at the end." if self.cool else
                          "The console keeps its own refresh rate (up to 120 Hz on the "
                          "Thor): more heat.", self.small, half)
        for i, line in enumerate(left):
            page.blit(self.small.render(line, True, MUTED), (x, y + i * 21))
        for i, line in enumerate(right):
            page.blit(self.small.render(line, True, MUTED), (x + half + 20, y + i * 21))
        y += max(len(left), len(right)) * 21 + 14

        if self.companion_wanted() and not os.path.isfile(os.path.join(HERE, SERVER_JAR)):
            for line in self.wrap("thor-mirror-server.jar is missing: sound on the PC, "
                                  "control and the console screen options will not work."
                                  + ("" if FROZEN else " Click 'Build console part'."),
                                  self.small, width):
                page.blit(self.small.render(line, True, WARN), (x, y))
                y += 21
            y += 8

        # Start: breathes gently when the console is ready on USB
        start = Button((x, y, width, 64), "Start", self.start_mirror, kind="go",
                       enabled=not self.busy)
        if self.usb and not self.busy:
            glow_level = 0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 120).x
            glow = pygame.Surface((width + 24, 88), pygame.SRCALPHA)
            pygame.draw.rect(glow, (*GO_HOVER, int(28 + 40 * glow_level)), glow.get_rect(),
                             border_radius=20)
            page.blit(glow, (x - 12, y - 12))
        buttons.append(start)
        start.draw(page, self.font, mouse, self.anim, self.ripples, held)
        y += 80

        small_items = [("Show the screens", self.list_screens_task, False),
                       ("Open the folder", self.open_folder, False),
                       ("Help", self.toggle_help, self.show_help)]
        if not FROZEN and os.name == "nt":
            small_items.append(("Build console part", self.build_server_task, False))
            small_items.append(("Build the .exe", self.build_exe_task, False))
        row = row_of_buttons(x, y, width, 38, small_items)
        for button in row:
            button.enabled = not self.busy
            button.draw(page, self.small, mouse, self.anim, self.ripples, held)
        buttons += row
        y += 52

        if self.busy:
            dots = "." * (1 + int(now * 2.5) % 3)
            page.blit(self.small.render(self.busy.rstrip(".") + dots, True, ACCENT), (x, y))
            y += 30
        for line in self.info_lines:
            page.blit(self.small.render(line, True, TEXT), (x, y))
            y += 26

        self.home_height = y + 10
        crop = page.subsurface((0, 0, page_w, min(1400, self.home_height)))
        if scale < 0.999:
            crop = pygame.transform.smoothscale(crop, (int(page_w * scale),
                                                       int(crop.get_height() * scale)))
        if enter < 1:
            crop = crop.copy()
            crop.set_alpha(int(255 * enter))
        self.window.blit(crop, (ox, oy))
        self.buttons = buttons

    def set_sound(self, sound):
        """Sound: on the console, on the PC, or both."""
        if sound == self.sound:
            return
        self.sound = sound
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.toast(f"Sound: {SOUND_NAMES[sound]}")
            self.companion_retry = 0        # the console program changes now

    def next_sound(self):
        self.set_sound(SOUND_MODES[(SOUND_MODES.index(self.sound) + 1) % len(SOUND_MODES)])

    def set_control(self, on):
        if on == self.control:
            return
        self.control = on
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.toast("Control from the PC: on (F11 full screen, Esc menu)" if on
                       else "Control from the PC: off")
            self.companion_retry = 0

    def set_console_screen(self, mode):
        """The console's screen while mirroring: on, dark (lowest backlight,
        the console's own buttons still work) or off (panels off: PC control
        only on the AYN Thor). It lights up again when mirroring ends."""
        if mode == self.console_screen:
            return
        self.console_screen = mode
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.companion_retry = 0
            self.toast({"on": "Console screen: on",
                        "dark": "Console screen: dark (its buttons still work)",
                        "off": "Console screen: off (control it from the PC)"}[mode])

    def next_console_screen(self):
        """on -> dark -> off -> on."""
        order = ["on", "dark", "off"]
        self.set_console_screen(order[(order.index(self.console_screen) + 1) % 3])

    def choose_quality(self, quality):
        self.quality = quality
        self.dirty = True
        self.save()

    def toggle_help(self):
        self.show_help = not self.show_help
        self.dirty = True

    # -- picture ---------------------------------------------------------

    def view_sizes(self):
        """Size of each screen's picture: the real one once a picture came,
        else the last one seen (also from earlier sessions)."""
        sizes = []
        for view in self.views:
            size = view.source_size or self.known_sizes.get(view.name) or (1920, 1080)
            sizes.append(size)
        return sizes

    def boxes(self):
        """Where each screen goes in the window: [(w, h, x, y)]."""
        if not self.views:
            return None
        win_w, win_h = self.window.get_size()
        return layout_boxes(self.view_sizes(), win_w, win_h, self.layout)

    def update_pictures(self):
        boxes = self.boxes()
        if boxes is None:
            return
        for view, (w, h, _, _) in zip(self.views, boxes):
            if view.update((w, h)):
                self.dirty = True
                if view is self.views[0]:
                    self.fps_count += 1
                if view.source_size and self.known_sizes.get(view.name) != view.source_size:
                    self.known_sizes[view.name] = view.source_size
                if self.stage != "ready":
                    self.set_stage("ready")

    def toolbar_buttons(self, offset=0):
        """Buttons at the top of the picture while mirroring."""
        win_w = self.window.get_width()
        items = [("Menu", self.go_home, False),
                 (f"Screen: {SCREEN_NAMES.get(self.screen_choice, self.screen_choice)}",
                  self.next_screen, False),
                 (f"Quality: {QUALITIES[self.quality][0]}", self.next_quality, False)]
        if self.screen_choice == "both":
            items.append((f"Layout: {LAYOUT_NAMES[self.layout]}", self.toggle_layout,
                          self.layout == "thor"))
            if self.layout == "thor":
                items.append(("Set up buttons", self.start_teach, bool(self.teach)))
        items += [(f"Sound: {SOUND_NAMES[self.sound]}", self.next_sound, False),
                  ("Control: on" if self.control else "Control: off",
                   lambda: self.set_control(not self.control), self.control),
                  (f"Console: {CONSOLE_SCREEN_NAMES[self.console_screen]}",
                   self.next_console_screen, self.console_screen != "on"),
                  ("Exit full screen" if self.fullscreen else "Full screen",
                   self.toggle_fullscreen, False),
                  ("Info", self.toggle_info, self.show_info)]
        width = min(win_w - 20, 165 * len(items))
        return row_of_buttons((win_w - width) // 2, 10 + offset, width, 38, items, gap=8)

    def shown_boxes(self, targets):
        """The boxes as drawn this frame: they glide to their new place when
        the mode, the layout or full screen changes, instead of jumping."""
        snap = time.monotonic() < self.snap_until
        shown = []
        for view, (w, h, x, y) in zip(self.views, targets):
            key = ("box", view.name)
            if self.anim.values.get(key + ("w",)) is None:
                # a screen that appears: grows a little from its centre
                start = (x + w * 0.04, y + h * 0.04, w * 0.92, h * 0.92)
                self.anim.set(key + ("a",), 0.0)
            else:
                start = (None,) * 4
            values = []
            for part, target, first in zip("xywh", (x, y, w, h), start):
                if snap:
                    self.anim.set(key + (part,), float(target))
                values.append(self.anim.go(key + (part,), float(target), 16, first))
            alpha = self.anim.go(key + ("a",), 1.0, 12)
            shown.append((values, alpha))
        return shown

    def draw_mirror(self, mouse):
        win_w, win_h = self.window.get_size()
        self.window.fill((0, 0, 0))
        if not any(v.has_picture() for v in self.views):
            self.draw_loading(win_w, win_h)
        else:
            self.draw_screens()
        self.draw_indicator(win_w, win_h)
        self.buttons = []
        level = self.anim.go("toolbar", 1.0 if self.toolbar_shown else 0.0, 16)
        if level > 0.01:
            offset = int(-58 * (1 - ease(level)))
            bar = pygame.Surface((win_w, 58), pygame.SRCALPHA)
            bar.fill((0, 0, 0, int(150 * level)))
            self.window.blit(bar, (0, offset))
            buttons = self.toolbar_buttons(offset)
            held = pygame.mouse.get_pressed()[0]
            for button in buttons:
                button.draw(self.window, self.small, mouse, self.anim, self.ripples, held)
            if self.toolbar_shown:
                self.buttons = buttons

    def draw_screens(self):
        targets = self.boxes()
        shown = self.shown_boxes(targets)
        two = len(self.views) == 2
        thor_level = self.anim.go("thor", 1.0 if (two and self.layout == "thor") else 0.0, 12)
        frame_level = self.anim.go("frame", 1.0 if (two and self.layout != "thor") else 0.0, 12)
        if two and thor_level > 0.01:
            self.faded(self.draw_thor_body, thor_level)
        if two and frame_level > 0.01:
            rects = [values for values, _ in shown]
            left = min(r[0] for r in rects)
            top = min(r[1] for r in rects)
            right = max(r[0] + r[2] for r in rects)
            bottom = max(r[1] + r[3] for r in rects)
            pad = max(4, int(right - left) // 60)
            body = pygame.Rect(int(left - pad), int(top - pad), int(right - left + 2 * pad),
                               int(bottom - top + 2 * pad))
            layer = pygame.Surface(body.size, pygame.SRCALPHA)
            pygame.draw.rect(layer, (34, 34, 40, int(255 * frame_level)), layer.get_rect(),
                             border_radius=pad * 2)
            self.window.blit(layer, body.topleft)
        now = time.monotonic()
        for view, ((x, y, w, h), alpha) in zip(self.views, shown):
            rect = pygame.Rect(int(round(x)), int(round(y)),
                               max(2, int(round(w))), max(2, int(round(h))))
            surface = view.surface
            if surface is None:
                # this screen's first picture is on its way
                layer = pygame.Surface(rect.size, pygame.SRCALPHA)
                pulse = 0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 240).x
                layer.fill((30, 30, 37, int(255 * alpha)))
                bar_w = max(40, rect.w // 4)
                bx = int((rect.w - bar_w) * (0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 160).x))
                pygame.draw.rect(layer, (*ACCENT, int(160 * alpha * (0.6 + 0.4 * pulse))),
                                 (bx, rect.h // 2 - 2, bar_w, 4), border_radius=2)
                self.window.blit(layer, rect.topleft)
                self.anim.moving = True
                continue
            if surface.get_size() != rect.size:
                surface = pygame.transform.scale(surface, rect.size)
            if alpha < 0.99:
                surface = surface.copy()
                surface.set_alpha(int(255 * alpha))
            self.window.blit(surface, rect.topleft)
        if two and thor_level > 0.01:
            self.faded(self.draw_thor_controls, thor_level)

    def faded(self, paint, level):
        """Runs a drawing function, see-through while it fades in or out."""
        if level >= 0.99:
            paint()
            return
        real = self.window
        layer = pygame.Surface(real.get_size(), pygame.SRCALPHA)
        self.window = layer
        try:
            paint()
        finally:
            self.window = real
        layer.set_alpha(int(255 * level))
        real.blit(layer, (0, 0))

    LOADING_STEPS = (("connect", "Connecting"), ("prepare", "Preparing the console"),
                     ("picture", "First picture"))

    def draw_loading(self, win_w, win_h):
        """Start: a loading bar with the steps, instead of a plain message."""
        now = time.monotonic()
        order = [s for s, _ in self.LOADING_STEPS]
        index = order.index(self.stage) if self.stage in order else len(order) - 1
        spans = {"connect": (0.04, 0.30), "prepare": (0.34, 0.62), "picture": (0.66, 0.96)}
        low, high = spans.get(self.stage, (0.96, 1.0))
        waited = now - self.stage_since
        target = low + (high - low) * (1 - pow(2.718281828, -waited / 2.5))
        progress = self.anim.go("loading", target, 6)
        self.anim.moving = True                      # the bar's shine moves

        width = min(460, win_w - 60)
        x = (win_w - width) // 2
        y = win_h // 2 - 50
        title = {"connect": "Connecting to the console...",
                 "prepare": "Preparing the console...",
                 "picture": "Waiting for the first picture..."}.get(self.stage, "Starting...")
        self.text_center(title, y - 34, self.font, TEXT)
        pygame.draw.rect(self.window, (40, 40, 50), (x, y, width, 10), border_radius=5)
        fill = max(10, int(width * progress))
        pygame.draw.rect(self.window, ACCENT, (x, y, fill, 10), border_radius=5)
        # a light that runs along the filled part
        shine_x = x + int((now * 0.8 % 1.0) * (fill + 60)) - 30
        shine = pygame.Surface((60, 10), pygame.SRCALPHA)
        for i in range(60):
            a = int(90 * (1 - abs(i - 30) / 30))
            pygame.draw.line(shine, (255, 255, 255, a), (i, 0), (i, 9))
        clip = self.window.get_clip()
        self.window.set_clip(pygame.Rect(x, y, fill, 10))
        self.window.blit(shine, (shine_x, y))
        self.window.set_clip(clip)

        step_w = width // len(self.LOADING_STEPS)
        for i, (_, text) in enumerate(self.LOADING_STEPS):
            cx = x + step_w * i + step_w // 2
            cy = y + 34
            if i < index:
                color, radius = (110, 205, 130), 6
            elif i == index:
                pulse = 0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 300).x
                color, radius = mix(ACCENT, (255, 230, 170), pulse * 0.5), 6 + int(pulse * 2)
            else:
                color, radius = (70, 70, 84), 5
            pygame.draw.circle(self.window, color, (cx, cy), radius)
            label = self.small.render(text, True, TEXT if i <= index else MUTED)
            self.window.blit(label, label.get_rect(center=(cx, cy + 24)))
        link = {"usb": "over USB", "wifi": "over Wi-Fi"}.get(self.mode)
        if self.status:
            self.text_center(self.status, y + 104, self.small, WARN)
        elif link:
            self.text_center(link, y + 104, self.small, MUTED)
        self.text_center("Esc: back to the menu", y + 134, self.small, MUTED)

    def draw_indicator(self, win_w, win_h):
        """Small pill in the corner: link, quality and pictures per second,
        and short messages. Bright when the mouse moves, faint otherwise."""
        now = time.monotonic()
        lines = []
        if self.toast_text and now < self.toast_until + 0.4:
            fade_in = min(1.0, (now - self.toast_since) / 0.2)
            fade_out = min(1.0, max(0.0, (self.toast_until + 0.4 - now) / 0.4))
            lines.append((self.toast_text, TEXT, min(fade_in, fade_out), None))
        if self.show_info and self.state == "mirror":
            switching = self.need_connect or self.connecting or self.pending is not None
            if switching and self.views and any(v.has_picture() for v in self.views):
                dot, link = ACCENT, "Connecting..."
            elif self.mode == "usb":
                dot, link = (110, 205, 130), "USB"
            elif self.mode == "wifi":
                dot, link = (90, 170, 240), "Wi-Fi"
            else:
                dot, link = (120, 120, 135), "..."
            parts = [link, QUALITIES[self.quality][0]]
            if self.mode and not switching:
                parts.append(f"{self.fps_value:.0f} fps")
            if self.console_screen != "on":
                parts.append("console screen off")
            bright = 1.0 if (self.toolbar_shown or now - self.last_motion < 2.5) else 0.55
            level = self.anim.go("info", bright, 8)
            lines.append(("   ".join(parts), (225, 225, 232), level, dot))
        y = win_h - 12
        for text, color, level, dot in reversed(lines):
            if level <= 0.01:
                continue
            surf = self.small.render(text, True, color)
            extra = 18 if dot else 0
            w, h = surf.get_width() + 20 + extra, surf.get_height() + 8
            y -= h
            pill = pygame.Surface((w, h), pygame.SRCALPHA)
            pygame.draw.rect(pill, (10, 10, 14, int(185 * level)), pill.get_rect(),
                             border_radius=h // 2)
            if dot:
                pygame.draw.circle(pill, (*dot, int(255 * level)), (14, h // 2), 5)
            surf.set_alpha(int(255 * level))
            pill.blit(surf, (10 + extra, 4))
            self.window.blit(pill, (12, y))
            y -= 6
        if self.toast_text and now < self.toast_until + 0.4:
            self.anim.moving = True

    def draw(self):
        now = time.monotonic()
        self.anim.tick()
        if now - self.fps_since >= 1.0:
            self.fps_value = self.fps_count / (now - self.fps_since)
            self.fps_count = 0
            self.fps_since = now
            if self.show_info and self.state == "mirror":
                self.dirty = True
        if self.toast_text and now > self.toast_until + 0.4:
            self.toast_text = ""
            self.dirty = True
        toolbar = self.state == "mirror" and (now - self.last_motion < 2.5)
        if toolbar != self.toolbar_shown:
            self.toolbar_shown = toolbar
            pygame.mouse.set_visible(toolbar or self.state == "home" or not self.fullscreen)
            self.dirty = True
        if self.state == "mirror" and self.pad and now - self.last_anim >= 1 / 60 \
                and self.pad_animating():
            self.dirty = True
        if self.animating:
            self.dirty = True
        if not self.dirty:
            return
        self.dirty = False
        self.last_anim = now
        self.ripples = [r for r in self.ripples if now - r[2] < 0.45]

        mouse = pygame.mouse.get_pos()
        win_w, win_h = self.window.get_size()
        if self.state == "home":
            self.draw_home(mouse)
            if self.toast_text:
                self.draw_indicator(win_w, win_h)
        else:
            self.draw_mirror(mouse)
        if self.show_help:
            self.draw_help(win_w, win_h)
        fade = (now - self.fade_since) / 0.3
        if fade < 1:
            veil = pygame.Surface((win_w, win_h))
            veil.set_alpha(int(255 * (1 - ease(fade))))
            self.window.blit(veil, (0, 0))
            self.anim.moving = True
        pygame.display.flip()
        self.animating = self.anim.moving or bool(self.ripples)

    def text_center(self, text, y, font, color):
        win_w = self.window.get_width()
        surf = font.render(text, True, color)
        self.window.blit(surf, surf.get_rect(center=(win_w // 2, y)))

    def label(self, text, x, y):
        surf = self.small.render(text, True, (255, 255, 255))
        bg = pygame.Surface((surf.get_width() + 12, surf.get_height() + 6), pygame.SRCALPHA)
        bg.fill((0, 0, 0, 170))
        self.window.blit(bg, (x, y))
        self.window.blit(surf, (x + 6, y + 3))

    def text_box(self, text, cx, cy):
        max_w = self.window.get_width() - 60
        if self.small.size(text)[0] > max_w:
            while text and self.small.size(text + "...")[0] > max_w:
                text = text[:-1]
            text += "..."
        surf = self.small.render(text, True, (255, 255, 255))
        bg = pygame.Surface((surf.get_width() + 28, surf.get_height() + 14), pygame.SRCALPHA)
        bg.fill((20, 20, 20, 215))
        rect = bg.get_rect(center=(cx, cy))
        self.window.blit(bg, rect)
        self.window.blit(surf, surf.get_rect(center=(cx, cy)))

    def draw_help(self, win_w, win_h):
        lines = [
            f"{APP} {VERSION}",
            "",
            "While mirroring, move the mouse to show the buttons.",
            "",
            "With control on: mouse = touch, right click = Back,",
            "middle click = Home, keyboard = keys of the console.",
            "Ctrl+V pastes the PC's text on the console; what you copy",
            "on the console comes to the PC's clipboard.",
            "",
            "Q  or  1 2 3 4     quality: Smooth / Balanced / Quality / Max  (control off)",
            "B                  main screen / bottom screen / both",
            "L                  both screens: stacked / side by side / Thor view",
            "F                  corner info: link, quality, pictures per second",
            "O                  console screen off / on while mirroring  (control off)",
            "T                  Thor view: set up the small buttons  (control off)",
            "F11 or double click     full screen",
            "Esc                back to the menu",
            "",
            "USB is used when plugged in; Wi-Fi when unplugged.",
            "After the device restarts, plug it in by USB once.",
            "Choppy picture? Try Smooth or Balanced, or use USB.",
            "",
            "Click anywhere to close this help.",
        ]
        rendered = [self.small.render(line, True, TEXT) for line in lines]
        width = max(s.get_width() for s in rendered) + 40
        height = sum(s.get_height() + 4 for s in rendered) + 30
        panel = pygame.Surface((width, height), pygame.SRCALPHA)
        panel.fill((12, 12, 16, 235))
        x, y = (win_w - width) // 2, (win_h - height) // 2
        self.window.blit(panel, (x, y))
        yy = y + 15
        for surf in rendered:
            self.window.blit(surf, (x + 20, yy))
            yy += surf.get_height() + 4

    # -- the Thor view ------------------------------------------------------

    def wants_pad(self):
        return (self.state == "mirror" and self.screen_choice == "both"
                and self.layout == "thor" and self.serial is not None)

    def ensure_pad(self):
        """Starts, restarts or stops the button reader as the view needs it."""
        if not self.wants_pad():
            if self.pad:
                self.pad.stop()
                self.pad = None
            self.teach = None
            return
        if self.pad and self.pad.serial == self.serial and self.pad.alive:
            return
        if time.monotonic() < self.pad_retry:
            return
        if self.pad:
            self.pad.stop()
        self.pad = PadWatcher(self.serial, self.settings.get("pad_keys"))
        if self.teach:
            self.pad.learner = self.on_learn
        self.pad_retry = time.monotonic() + 5

    def stop_pad(self):
        if self.pad:
            self.pad.stop()
            self.pad = None

    # -- "Set up buttons": press each bottom button once ----------------------

    def start_teach(self):
        if not self.wants_pad():
            self.toast("Set up buttons works in Both screens > Thor view")
            return
        self.ensure_pad()
        with self.teach_lock:
            self.teach = {"step": 0, "found": {}, "until": 0.0}
        if self.pad:
            self.pad.learner = self.on_learn
        self.show_help = False
        self.dirty = True

    def on_learn(self, device, code):
        """Button reader thread: a key went down while teaching. Every code
        that arrives within 0.3 s belongs to the same button."""
        now = time.monotonic()
        with self.teach_lock:
            teach = self.teach
            if not teach or teach["step"] >= len(TEACH_STEPS):
                return
            if now > teach["until"]:
                if teach["until"] and now < teach["until"] + 0.3:
                    return                              # bounce of the last one
                if teach["until"]:
                    teach["step"] += 1
                    if teach["step"] >= len(TEACH_STEPS):
                        return
                teach["until"] = now + 0.3
            name = TEACH_STEPS[teach["step"]][0]
            teach["found"].setdefault(name, [])
            if (device, code) not in teach["found"][name]:
                teach["found"][name].append((device, code))
        log(f"Buttons: taught {code} ({device}) -> {name}")
        self.dirty = True

    def teach_tick(self):
        """Main loop: moves to the next step once a press is complete."""
        with self.teach_lock:
            teach = self.teach
            if not teach:
                return
            if teach["until"] and time.monotonic() > teach["until"] + 0.3:
                teach["step"] += 1
                teach["until"] = 0.0
                self.dirty = True
            done = teach["step"] >= len(TEACH_STEPS)
        if done:
            self.finish_teach()

    def skip_teach_step(self):
        with self.teach_lock:
            if self.teach:
                self.teach["step"] += 1
                self.teach["until"] = 0.0
        self.dirty = True

    def cancel_teach(self):
        self.teach = None
        if self.pad:
            self.pad.learner = None
        self.toast("Set up buttons: cancelled")

    def finish_teach(self):
        with self.teach_lock:
            found = self.teach["found"] if self.teach else {}
            self.teach = None
        if self.pad:
            self.pad.learner = None
        if not found:
            self.toast("Set up buttons: nothing was pressed, nothing changed")
            return
        uses, exact = {}, {}
        for name, codes in found.items():
            for device, code in codes:
                uses.setdefault(code, set()).add(name)
                exact.setdefault((device, code), set()).add(name)
        taught = {k: v for k, v in (self.settings.get("pad_keys") or {}).items()
                  if v not in found}
        for name, codes in found.items():
            # a button that also sends a code of another button: keep only
            # the codes that are its own, when it has some
            own = [dc for dc in codes if len(exact[dc]) == 1] or codes
            for device, code in own:
                # the same code from two buttons: tell them apart by device
                key = f"{device} {code}" if len(uses[code]) > 1 else code
                taught[key] = name
        self.settings["pad_keys"] = taught
        save_settings(self.settings)
        if self.pad:
            self.pad.custom = dict(taught)
        log(f"Buttons: saved {taught}")
        self.toast("Buttons saved: try them!", 3.5)

    def draw_teach(self, controls, g, s, ox, oy):
        teach = self.teach
        if not teach or teach["step"] >= len(TEACH_STEPS):
            return
        name, where = TEACH_STEPS[teach["step"]]
        control = controls.get(name)
        if control:
            kind, x, y, size, _ = control
            base_r = (size if isinstance(size, (int, float)) else max(size) / 2) * s
            pulse = (time.monotonic() * 1.6) % 1.0
            radius = int(base_r * (1.4 + 0.8 * pulse))
            ring = pygame.Surface((radius * 2 + 6, radius * 2 + 6), pygame.SRCALPHA)
            pygame.draw.circle(ring, (*ACCENT, int(230 * (1 - pulse))), (radius + 3, radius + 3),
                               radius, max(2, int(3 * s + 1)))
            at = (int(ox + x * s), int(oy + y * s))
            self.window.blit(ring, ring.get_rect(center=at))
            pygame.draw.circle(self.window, ACCENT, at, int(base_r * 1.3), max(2, int(2 * s + 1)))
        step = teach["step"] + 1
        win_w, win_h = self.window.get_size()
        self.text_box(f"Set up buttons {step}/{len(TEACH_STEPS)}: press {where} on the console",
                      win_w // 2, 90)
        self.text_center("Space: skip this one     Esc: cancel", 130, self.small, TEXT)

    def pad_font(self, size):
        size = max(9, int(size))
        font = self.pad_fonts.get(size)
        if font is None:
            font = pygame.font.SysFont("segoeui,arial", size, bold=True)
            self.pad_fonts[size] = font
        return font

    def thor_sizes(self):
        sizes = self.view_sizes()
        return sizes if len(sizes) == 2 else None

    def draw_thor_body(self):
        """The console's shell: two halves and the hinge."""
        sizes = self.thor_sizes()
        if not sizes:
            return
        g, s, ox, oy = thor_frame(sizes, *self.window.get_size())

        def rect(box):
            x, y, w, h = box
            return pygame.Rect(int(ox + x * s), int(oy + y * s), int(w * s), int(h * s))

        radius = max(6, int(g["pad"] * s * 1.6))
        hinge = pygame.Rect(int(ox + g["W"] * 0.06 * s), int(oy + (g["top"][3] - g["pad"]) * s),
                            int(g["W"] * 0.88 * s), int((g["bottom_y"] - g["top"][3] + 2 * g["pad"]) * s))
        pygame.draw.rect(self.window, (22, 22, 27), hinge, border_radius=max(3, radius // 3))
        for box in (g["top"], g["bottom"]):
            body = rect(box)
            pygame.draw.rect(self.window, (34, 34, 41), body, border_radius=radius)
            pygame.draw.rect(self.window, (52, 52, 62), body, width=max(1, int(2 * s)),
                             border_radius=radius)

    def draw_thor_controls(self):
        """Buttons and sticks, lit by what is pressed on the console."""
        sizes = self.thor_sizes()
        if not sizes:
            return
        g, s, ox, oy = thor_frame(sizes, *self.window.get_size())
        controls = thor_controls(g)
        now = time.monotonic()
        if self.pad:
            pressed, changed, sticks, triggers, ripples, _ = self.pad.snapshot()
        else:
            pressed, changed, sticks, triggers, ripples = {}, {}, {}, {}, []

        def glow(name):
            if pressed.get(name):
                return 1.0
            since = now - changed.get(name, -10)
            return max(0.0, 1.0 - since / 0.25)

        def mix(base, level, top=ACCENT):
            return tuple(int(b + (t - b) * level) for b, t in zip(base, top))

        def pt(x, y):
            return int(ox + x * s), int(oy + y * s)

        def label(text, center, size, level):
            color = mix((170, 170, 185), level, ACCENT_TEXT)
            surf = self.pad_font(size).render(text, True, color)
            self.window.blit(surf, surf.get_rect(center=center))

        base = (56, 56, 68)
        order = ["l2", "r2"] + [n for n in controls if n not in ("l2", "r2")]   # L2/R2 behind
        for name in order:
            kind, x, y, size, text = controls[name]
            center = pt(x, y)
            if kind == "face":
                letter, colour = FACE_BUTTONS[name]
                level = glow(name)
                dim = tuple(int(c * 0.45) for c in colour)
                bright = tuple(min(255, int(c * 1.15 + 30)) for c in colour)
                r = max(4, int(size * s * (0.92 if pressed.get(name) else 1.0)))
                pygame.draw.circle(self.window, (18, 18, 22), (center[0], center[1] + max(1, int(3 * s))), r)
                pygame.draw.circle(self.window, mix(dim, level, bright), center, r)
                surf = self.pad_font(size * s * 1.05).render(
                    letter, True, mix((235, 235, 240), level, (20, 20, 24)))
                self.window.blit(surf, surf.get_rect(center=center))
            elif kind == "stick":
                stick = sticks.get("l" if name == "lstick" else "r", (0.0, 0.0))
                r = max(6, int(size * s))
                moved = min(1.0, (stick[0] ** 2 + stick[1] ** 2) ** 0.5)
                click = glow("l3" if name == "lstick" else "r3")
                # light ring around the stick, like the Thor's
                ring = max(2, int(r * 0.10))
                pygame.draw.circle(self.window, mix((70, 40, 30), max(moved, click, 0.25)),
                                   center, r + ring, ring)
                pygame.draw.circle(self.window, (26, 26, 32), center, r)
                knob = (int(center[0] + stick[0] * r * 0.42), int(center[1] + stick[1] * r * 0.42))
                level = max(click, moved * 0.5)
                pygame.draw.circle(self.window, (18, 18, 22), (knob[0], knob[1] + max(1, int(3 * s))), int(r * 0.6))
                pygame.draw.circle(self.window, mix((66, 66, 78), level), knob, int(r * 0.6))
                pygame.draw.circle(self.window, mix((86, 86, 100), level), knob, int(r * 0.42), max(1, int(2 * s)))
            elif kind == "dpad":
                r = size * s
                arm_w, arm_l = r * 0.6, r * 0.98
                cx, cy = center
                hub = pygame.Rect(0, 0, int(arm_w), int(arm_w))
                hub.center = center
                pygame.draw.rect(self.window, base, hub)
                arms = {"up": (cx - arm_w / 2, cy - arm_l, arm_w, arm_l - arm_w / 2),
                        "down": (cx - arm_w / 2, cy + arm_w / 2, arm_w, arm_l - arm_w / 2),
                        "left": (cx - arm_l, cy - arm_w / 2, arm_l - arm_w / 2, arm_w),
                        "right": (cx + arm_w / 2, cy - arm_w / 2, arm_l - arm_w / 2, arm_w)}
                for arm, (ax, ay, aw, ah) in arms.items():
                    box = pygame.Rect(int(ax), int(ay), int(aw) + 1, int(ah) + 1)
                    pygame.draw.rect(self.window, mix(base, glow(arm)), box,
                                     border_radius=max(2, int(r * 0.12)))
            elif kind in ("shoulder", "trigger", "menu"):
                w, h = size
                box = pygame.Rect(0, 0, int(w * s), int(h * s))
                box.center = center
                level = glow(name)
                rounded = max(3, box.height // 2)
                shade = (40, 40, 49) if kind == "trigger" else base
                pygame.draw.rect(self.window, mix(shade, level), box, border_radius=rounded)
                amount = triggers.get(name, 0.0) if kind == "trigger" else 0.0
                if amount > 0.02 and level < 1.0:
                    fill = box.copy()
                    fill.width = max(rounded * 2, int(box.width * amount))
                    if name == "r2":
                        fill.right = box.right
                    pygame.draw.rect(self.window, mix(shade, 0.35 + amount * 0.65), fill,
                                     border_radius=rounded)
                if kind == "trigger":       # the label sits on the part above L1/R1
                    label_at = (center[0], box.y + int(box.height * 0.3))
                else:
                    label_at = center
                label(text, label_at, h * s * 0.5, max(level, amount))
            elif kind == "small":
                r = max(3, int(size * s))
                level = glow(name)
                pygame.draw.circle(self.window, (18, 18, 22), (center[0], center[1] + max(1, int(2 * s))), r)
                pygame.draw.circle(self.window, mix(base, level), center, r)

        # Ripples: a gold ring that grows and fades from each press
        for name, start in ripples:
            control = controls.get(name) or controls.get(
                {"up": "dpad", "down": "dpad", "left": "dpad", "right": "dpad",
                 "l3": "lstick", "r3": "rstick"}.get(name, ""), None)
            if not control:
                continue
            kind, x, y, size, _ = control
            progress = (now - start) / 0.6
            if not 0 <= progress < 1:
                continue
            base_r = (size if isinstance(size, (int, float)) else max(size) / 2) * s
            radius = int(base_r * (1.0 + 1.1 * progress))
            alpha = int(200 * (1 - progress))
            if radius < 2:
                continue
            colour = FACE_BUTTONS[name][1] if name in FACE_BUTTONS else ACCENT
            ring = pygame.Surface((radius * 2 + 4, radius * 2 + 4), pygame.SRCALPHA)
            pygame.draw.circle(ring, (*colour, alpha), (radius + 2, radius + 2), radius,
                               max(2, int(4 * s * (1 - progress) + 1)))
            self.window.blit(ring, ring.get_rect(center=pt(x, y)))
        self.draw_teach(controls, g, s, ox, oy)

    def pad_animating(self):
        """True while something in the Thor view moves (redraw needed)."""
        if self.teach:
            return True
        if not self.pad:
            return False
        last = self.pad.last_event
        now = time.monotonic()
        if last != self.pad_seen:
            self.pad_seen = last
            return True
        return now - last < 0.65      # glows fading out and ripples growing

    # -- actions ---------------------------------------------------------

    def toggle_fullscreen(self):
        # the pictures glide to their new place (see shown_boxes)
        self.ignore_resize_until = time.monotonic() + 0.6
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self.window_size = self.window.get_size()
            self.window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            self.window = pygame.display.set_mode(self.window_size, pygame.RESIZABLE)
            pygame.mouse.set_visible(True)
        self.dirty = True

    def toggle_info(self):
        self.show_info = not self.show_info
        self.dirty = True
        self.save()

    def set_quality(self, quality):
        if quality == self.quality:
            self.toast(f"Quality: {self.quality_text()}")
            return
        self.quality = quality
        log(f"Quality: {self.quality_text()}")
        self.toast(f"Quality: {self.quality_text()}")
        self.save()
        self.update_caption()
        self.restart()

    def next_quality(self):
        index = QUALITY_ORDER.index(self.quality)
        self.set_quality(QUALITY_ORDER[(index + 1) % len(QUALITY_ORDER)])

    def next_screen(self):
        """main -> bottom -> both -> main."""
        current = self.screen_choice if self.screen_choice in SCREEN_MODES else "main"
        self.screen_choice = SCREEN_MODES[(SCREEN_MODES.index(current) + 1) % len(SCREEN_MODES)]
        log(f"Showing: {SCREEN_NAMES[self.screen_choice]}.")
        self.toast(f"Showing: {SCREEN_NAMES[self.screen_choice]}")
        # The screens that stay keep their picture (and their capture, until
        # the new one has a picture); a screen that appears gets its place
        # at once, with a placeholder until its first picture.
        names = {"main": ["main"], "bottom": ["bottom"],
                 "both": ["main", "bottom"]}[self.screen_choice]
        old = {view.name: view for view in self.views}
        self.views = [old.pop(name, None) or View(name) for name in names]
        for view in old.values():
            view.close()
            self.anim.forget(("box", view.name))
        self.restart()
        self.save()
        self.update_caption()

    def toggle_layout(self):
        """Both screens: stacked -> side by side -> Thor view."""
        self.layout = LAYOUTS[(LAYOUTS.index(self.layout) + 1) % len(LAYOUTS)]
        self.toast({"stacked": "Stacked, like on the device",
                    "side": "Side by side",
                    "thor": "Thor view: the console's buttons light up when you press them"}
                   [self.layout], 3)
        self.dirty = True
        self.save()

    def controlling(self):
        return (self.state == "mirror" and self.control and self.companion is not None
                and self.companion.has_control())

    def screen_at(self, pos):
        """(screen index, fx, fy) of the point under the mouse, or None."""
        boxes = self.boxes()
        if not boxes:
            return None
        for view, (w, h, x, y) in zip(self.views, boxes):
            if x <= pos[0] < x + w and y <= pos[1] < y + h:
                index = 1 if view.name == "bottom" else 0
                return index, (pos[0] - x) / w, (pos[1] - y) / h, (w, h, x, y)
        return None

    def key_screen(self):
        """The screen that gets the keyboard: the main one, or the bottom one
        when it is the only one shown."""
        names = [view.name for view in self.views]
        return 1 if names == ["bottom"] else 0

    def mouse_down(self, event):
        if self.controlling() and not self.show_help \
                and not any(b.rect.collidepoint(event.pos) for b in self.buttons):
            if event.button == 1:
                hit = self.screen_at(event.pos)
                if hit:
                    index, fx, fy, box = hit
                    self.pressed = (index, box)
                    self.companion.touch(0, index, fx, fy)
                return
            if event.button in (2, 3):          # middle: Home, right: Back
                code = 3 if event.button == 2 else 4
                self.companion.key(0, self.key_screen(), code)
                self.companion.key(1, self.key_screen(), code)
                return
        if event.button == 1:
            self.click(event.pos)

    def mouse_move(self, event):
        if self.pressed and self.controlling():
            index, (w, h, x, y) = self.pressed
            fx = min(1.0, max(0.0, (event.pos[0] - x) / w))
            fy = min(1.0, max(0.0, (event.pos[1] - y) / h))
            self.companion.touch(2, index, fx, fy)

    def mouse_up(self, event):
        if event.button == 1 and self.pressed:
            index, (w, h, x, y) = self.pressed
            self.pressed = None
            if self.controlling():
                fx = min(1.0, max(0.0, (event.pos[0] - x) / w))
                fy = min(1.0, max(0.0, (event.pos[1] - y) / h))
                self.companion.touch(1, index, fx, fy)

    def click(self, pos):
        """Mouse click: help panel, buttons, or double click for full screen."""
        if self.show_help:
            self.show_help = False
            self.dirty = True
            return
        if self.state == "home":
            scale, ox, oy = self.home_map
            pos = ((pos[0] - ox) / scale, (pos[1] - oy) / scale)
        for button in self.buttons:
            if button.enabled and button.rect.collidepoint(pos):
                self.ripples.append((button.key, pos, time.monotonic()))
                button.action()
                self.dirty = True
                return
        if self.state == "mirror" and not self.controlling():
            now = time.monotonic()
            if now - self.last_click < 0.35:
                self.toggle_fullscreen()
            self.last_click = now

    def handle_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type in (pygame.VIDEORESIZE, pygame.WINDOWRESIZED,
                              pygame.WINDOWSIZECHANGED):
                # resized by hand: the pictures follow the window at once
                if time.monotonic() > self.ignore_resize_until:
                    self.snap_until = time.monotonic() + 0.25
                self.dirty = True
            elif event.type in (pygame.WINDOWEXPOSED, pygame.WINDOWRESTORED,
                                pygame.WINDOWMAXIMIZED):
                self.dirty = True
            elif event.type == pygame.MOUSEMOTION:
                if self.state == "mirror":
                    self.last_motion = time.monotonic()
                    self.mouse_move(event)
                    self.dirty = True       # button hover, corner info
                else:
                    self.dirty = True
            elif event.type == pygame.MOUSEBUTTONDOWN:
                self.mouse_down(event)
                self.dirty = True           # button pressed in
            elif event.type == pygame.MOUSEBUTTONUP:
                self.mouse_up(event)
                self.dirty = True
            elif event.type == pygame.KEYDOWN and self.teach:
                if event.key == pygame.K_ESCAPE:
                    self.cancel_teach()
                elif event.key == pygame.K_SPACE:
                    self.skip_teach_step()
            elif event.type == pygame.KEYDOWN:
                if self.forward_key(event, 0):
                    continue
                if not self.handle_key(event.key):
                    return False
            elif event.type == pygame.KEYUP:
                self.forward_key(event, 1)

        return True

    def forward_key(self, event, action):
        """With control on, keys go to the console (except F11 and Esc).
        Ctrl+V pastes the PC's clipboard on the console.
        Returns True when the key was sent."""
        if event.key == pygame.K_v and event.mod & pygame.KMOD_CTRL and self.state == "mirror":
            if action == 0:
                self.paste_from_pc()
            return True
        if not self.controlling() or event.key in (pygame.K_F11, pygame.K_ESCAPE):
            return False
        code = ANDROID_KEYS.get(event.key)
        if code is None:
            return action == 0 and event.key not in (pygame.K_h, pygame.K_F1)
        self.companion.key(action, self.key_screen(), code, android_meta(event.mod))
        return True

    def paste_from_pc(self):
        if not self.controlling():
            self.toast("Turn on 'Control' to paste on the console")
            return
        text = get_pc_clipboard()
        if not text:
            self.toast("The PC's clipboard has no text")
            return
        self.companion.paste(self.key_screen(), text)
        self.toast(f"Pasted on the console ({len(text)} characters)")

    def check_copies(self):
        """A toast when something copied on the console reached the PC."""
        companion = self.companion
        if companion and companion.copied_at and companion.copied_at != self.copy_seen:
            self.copy_seen = companion.copied_at
            self.toast("Copied from the console: paste it on the PC with Ctrl+V")

    def handle_key(self, key):
        """Keyboard shortcuts. Returns False to quit."""
        if key == pygame.K_ESCAPE:
            if self.show_help:
                self.show_help = False
                self.dirty = True
            elif self.fullscreen:
                self.toggle_fullscreen()
            elif self.state == "mirror":
                self.go_home()
            else:
                return False
            return True
        if key in (pygame.K_h, pygame.K_F1):
            self.toggle_help()
        elif key == pygame.K_F11:
            self.toggle_fullscreen()
        elif self.state == "home":
            if key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                self.start_mirror()
        elif key == pygame.K_b:
            self.next_screen()
        elif key == pygame.K_l:
            self.toggle_layout()
        elif key == pygame.K_q:
            self.next_quality()
        elif key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4,
                     pygame.K_KP1, pygame.K_KP2, pygame.K_KP3, pygame.K_KP4):
            digit = {pygame.K_1: 0, pygame.K_2: 1, pygame.K_3: 2, pygame.K_4: 3,
                     pygame.K_KP1: 0, pygame.K_KP2: 1, pygame.K_KP3: 2,
                     pygame.K_KP4: 3}[key]
            self.set_quality(QUALITY_ORDER[digit])
        elif key == pygame.K_f:
            self.toggle_info()
        elif key == pygame.K_t:
            self.start_teach()
        elif key == pygame.K_o:
            self.next_console_screen()
        return True

    # -- main loop -------------------------------------------------------

    def run(self):
        clock = pygame.time.Clock()
        try:
            while True:
                if not self.handle_events():
                    break
                self.check_copies()
                if self.state == "mirror":
                    self.watch_connection()
                    self.keep_streaming()
                    self.open_pending()
                    self.update_pictures()
                self.ensure_companion()
                self.sync_cool()
                self.ensure_pad()
                self.teach_tick()
                self.draw()
                # About 250 turns a second while mirroring: new pictures are
                # shown within 4 ms, without keeping a CPU core busy.
                clock.tick(250 if self.streaming() else (50 if self.animating else 30))
        finally:
            self.save()
            self.close_streams()
            if self.state == "mirror":
                self.uncool_now(wait=True)
            self.stop_companion()
            self.stop_pad()
            pygame.quit()


def main():
    global ADB
    parser = argparse.ArgumentParser(
        prog="thor_mirror",
        description=f"{APP} {VERSION}: shows an Android screen on the PC, "
                    "USB first, Wi-Fi when unplugged.")
    parser.add_argument("--screen", default=None,
                        help="main, bottom (second screen, AYN Thor), both, "
                             "or a screen id from --list-screens (default: last used)")
    parser.add_argument("--layout", default=None, choices=LAYOUTS,
                        help="with --screen both: stacked like on the device, side by side, "
                             "or thor (the whole console, its buttons lighting up)")
    parser.add_argument("--quality", default=None, choices=QUALITY_ORDER,
                        help="smooth, balanced, quality or max (default: last used, "
                             "else balanced)")
    parser.add_argument("--sound", default=None, choices=SOUND_MODES,
                        help="where the sound plays: console, pc or both (default: last used)")
    parser.add_argument("--control", default=None, choices=("on", "off"),
                        help="control the console with the PC's mouse and keyboard")
    parser.add_argument("--start", action="store_true",
                        help="start mirroring right away, without the menu")
    parser.add_argument("--list-screens", action="store_true",
                        help="list the device's screens and quit")
    parser.add_argument("--usb-bitrate", default=None,
                        help="video bitrate over USB, for example 30M (overrides the quality)")
    parser.add_argument("--wifi-bitrate", default=None,
                        help="video bitrate over Wi-Fi, for example 12M (overrides the quality)")
    parser.add_argument("--size", default=None,
                        help="encode the main screen at this size, for example 1280x720")
    parser.add_argument("--serial", default=None, help="device to use when several are connected")
    parser.add_argument("--ip", default=None, help="the device's Wi-Fi IP, if it is not found by itself")
    parser.add_argument("--adb", default=None, help="path of adb.exe")
    try:
        args = parser.parse_args()
    except SystemExit as exc:
        if exc.code:
            message("Unknown option. Options:\n\n" + parser.format_usage(), error=True)
        raise

    ADB = args.adb if args.adb and os.path.isfile(args.adb) else find_adb()
    if not ADB:
        message("adb was not found.\n\n"
                "Put adb.exe, AdbWinApi.dll and AdbWinUsbApi.dll in the same folder "
                f"as {APP}. They come with the {APP} download, or with Google's "
                "Android SDK Platform Tools:\n"
                "https://developer.android.com/tools/releases/platform-tools", error=True)
        return 1
    adb("start-server", timeout=15)

    if args.list_screens:
        serial = find_usb(args.serial) or connect_wifi(args.ip)
        if not serial:
            message("Device not found. Plug it in by USB.", error=True)
            return 1
        sizes = screen_sizes(serial)
        lines = []
        for index, (screen_id, desc) in enumerate(list_screens(serial)):
            name = "main" if index == 0 else ("bottom" if index == 1 else "")
            size = "x".join(map(str, sizes[screen_id])) if screen_id in sizes else "?"
            lines.append(f"{screen_id}  {name}  {size}  {desc}")
        message("Screens of the device:\n\n" + ("\n".join(lines) or "none found"))
        return 0

    try:
        if os.path.getsize(LOG_FILE) > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
    except OSError:
        pass
    log(f"{APP} {VERSION} - adb: {ADB}")
    build_key_map()
    Mirror(args).run()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        details = traceback.format_exc()
        log("Crash:\n" + details)
        message(f"{APP} stopped because of an error.\n\n{details.splitlines()[-1]}\n\n"
                f"Details are in {LOG_FILE}", error=True)
        sys.exit(1)
