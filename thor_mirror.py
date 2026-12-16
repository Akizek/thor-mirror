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
VERSION = "0.11.0"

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
    "on": "Unchanged while mirroring.",
    "dark": "Lowest light. Console buttons still work.",
    "off": "Screens off. Control from the PC only.",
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


# ------------------------------------------------------ file transfer ---
# Files go through adb's own "sync" protocol (the one behind adb push and
# adb pull), spoken straight to the adb server's socket: the exact progress
# is known, a transfer can be stopped, and no adb.exe is started per file.

SYNC_CHUNK = 64 * 1024              # the largest DATA block adb accepts
CONSOLE_DOWNLOADS = "/sdcard/Download"


class SyncError(Exception):
    pass


class AdbSync:
    """One sync session with a device. Use with "with"."""

    def __init__(self, serial, timeout=60):
        import socket
        port = int(os.environ.get("ANDROID_ADB_SERVER_PORT", "5037") or 5037)
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        try:
            self._request(f"host:transport:{serial}")
            self._request("sync:")
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _request(self, text):
        data = text.encode("utf-8")
        self.sock.sendall(f"{len(data):04x}".encode("ascii") + data)
        status = self._read(4)
        if status != b"OKAY":
            length = int(self._read(4), 16) if status == b"FAIL" else 0
            raise SyncError(self._read(length).decode("utf-8", "replace") or "refused")

    def _read(self, count):
        data = bytearray()
        while len(data) < count:
            chunk = self.sock.recv(min(count - len(data), 1 << 20))
            if not chunk:
                raise SyncError("the connection was closed")
            data += chunk
        return bytes(data)

    def _send(self, ident, payload):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        self.sock.sendall(ident + len(payload).to_bytes(4, "little") + payload)

    def _fail(self):
        length = int.from_bytes(self._read(4), "little")
        return SyncError(self._read(length).decode("utf-8", "replace"))

    def stat(self, path):
        """(is_dir, size) or None when the path does not exist (follows links)."""
        self._send(b"STA2", path)
        data = self._read(72)
        if data[:4] != b"STA2":
            raise SyncError("unexpected answer")
        if int.from_bytes(data[4:8], "little"):
            return None
        mode = int.from_bytes(data[24:28], "little")
        size = int.from_bytes(data[40:48], "little")
        return (mode & 0o170000) == 0o040000, size

    def listdir(self, path):
        """[(name, is_dir, size, mtime)] of a console folder, without "." and
        "..". A link to a folder (as /sdcard) counts as a folder. The session
        cannot be used again afterwards (adb's DONE has no fixed length for
        every version): a new AdbSync is needed."""
        self._send(b"LIS2", path.rstrip("/") + "/")
        entries = []
        while True:
            ident = self._read(4)
            if ident == b"DONE":
                break
            if ident == b"FAIL":
                raise self._fail()
            if ident != b"DNT2":
                raise SyncError("unexpected answer")
            head = self._read(72)
            length = int.from_bytes(head[68:72], "little")
            name = self._read(length).decode("utf-8", "replace")
            if name in (".", "..") or int.from_bytes(head[0:4], "little"):
                continue
            kind = int.from_bytes(head[20:24], "little") & 0o170000
            size = int.from_bytes(head[36:44], "little")
            mtime = int.from_bytes(head[52:60], "little", signed=True)
            entries.append([name, kind == 0o040000, size, mtime, kind == 0o120000])
        return entries

    def push(self, local, remote, progress, stopped):
        """Sends a PC file to the console. progress(bytes) after each block;
        stopped() -> True ends the transfer (SyncError "stopped")."""
        mtime = int(os.path.getmtime(local))
        self._send(b"SEND", f"{remote},{0o100644}")
        with open(local, "rb") as fh:
            while True:
                if stopped():
                    raise SyncError("stopped")
                block = fh.read(SYNC_CHUNK)
                if not block:
                    break
                self._send(b"DATA", block)
                progress(len(block))
        self.sock.sendall(b"DONE" + mtime.to_bytes(4, "little"))
        status = self._read(4)
        if status == b"FAIL":
            raise self._fail()
        self._read(4)
        if status != b"OKAY":
            raise SyncError("unexpected answer")

    def pull(self, remote, fh, progress, stopped):
        """Writes a console file into the open file fh."""
        self._send(b"RECV", remote)
        while True:
            if stopped():
                raise SyncError("stopped")
            ident = self._read(4)
            if ident == b"DONE":
                self._read(4)
                return
            if ident == b"FAIL":
                raise self._fail()
            if ident != b"DATA":
                raise SyncError("unexpected answer")
            length = int.from_bytes(self._read(4), "little")
            block = self._read(length)
            fh.write(block)
            progress(len(block))


def console_listdir(serial, path):
    """[(name, is_dir, size, mtime)] of a console folder (see AdbSync.listdir)."""
    with AdbSync(serial) as sync:
        entries = sync.listdir(path)
    links = [e for e in entries if e[4]]
    if links:
        with AdbSync(serial) as sync:       # where do the links lead?
            for entry in links:
                try:
                    info = sync.stat(path.rstrip("/") + "/" + entry[0])
                except SyncError:
                    info = None
                if info:
                    entry[1], entry[2] = info
    return [tuple(e[:4]) for e in entries]


def shell_quote(text):
    """The text as one word for the console's shell."""
    return "'" + text.replace("'", "'\\''") + "'"


def pc_downloads_folder():
    """Where files from the console go: Downloads\\Thor Mirror."""
    folder = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.name == "nt":
        try:                                # the real Downloads, even if moved
            import ctypes
            import ctypes.wintypes
            import uuid
            guid = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B")
            path = ctypes.c_wchar_p()
            got = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(ctypes.c_buffer(guid.bytes_le, 16)), 0, None,
                ctypes.byref(path))
            if got == 0 and path.value:
                folder = path.value
            ctypes.windll.ole32.CoTaskMemFree(path)
        except Exception:
            pass
    if not os.path.isdir(folder):
        folder = HERE
    folder = os.path.join(folder, "Thor Mirror")
    os.makedirs(folder, exist_ok=True)
    return folder


def free_name(name, taken):
    """name, or "name (2).ext", "name (3).ext"... the first one not taken(name)."""
    if not taken(name):
        return name
    stem, ext = os.path.splitext(name)
    if stem.endswith(".tar"):               # keep "x.tar.gz" together
        stem, ext = stem[:-4], ".tar" + ext
    for n in range(2, 1000):
        candidate = f"{stem} ({n}){ext}"
        if not taken(candidate):
            return candidate
    return f"{stem} ({int(time.time())}){ext}"


def safe_pc_name(name):
    """A console file name that Windows accepts."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(" .")
    if name.split(".")[0].upper() in ("CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                      *(f"LPT{i}" for i in range(1, 10))):
        name = "_" + name
    return name or "file"


def pick_pc_files(owner=None):
    """The Windows "Open" dialog, several files allowed: [paths] ([] if cancelled)."""
    if os.name == "nt":
        import ctypes
        import ctypes.wintypes as wt

        class OPENFILENAMEW(ctypes.Structure):
            _fields_ = [("lStructSize", wt.DWORD), ("hwndOwner", wt.HWND),
                        ("hInstance", wt.HINSTANCE), ("lpstrFilter", wt.LPCWSTR),
                        ("lpstrCustomFilter", wt.LPWSTR), ("nMaxCustFilter", wt.DWORD),
                        ("nFilterIndex", wt.DWORD), ("lpstrFile", wt.LPWSTR),
                        ("nMaxFile", wt.DWORD), ("lpstrFileTitle", wt.LPWSTR),
                        ("nMaxFileTitle", wt.DWORD), ("lpstrInitialDir", wt.LPCWSTR),
                        ("lpstrTitle", wt.LPCWSTR), ("Flags", wt.DWORD),
                        ("nFileOffset", wt.WORD), ("nFileExtension", wt.WORD),
                        ("lpstrDefExt", wt.LPCWSTR), ("lCustData", wt.LPARAM),
                        ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wt.LPCWSTR),
                        ("pvReserved", ctypes.c_void_p), ("dwReserved", wt.DWORD),
                        ("FlagsEx", wt.DWORD)]
        size = 1 << 16
        buffer = ctypes.create_unicode_buffer(size)
        ofn = OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
        ofn.hwndOwner = owner
        filters = ctypes.create_unicode_buffer("All files\0*.*\0\0")
        ofn.lpstrFilter = ctypes.cast(filters, wt.LPCWSTR)
        ofn.lpstrFile = ctypes.cast(buffer, wt.LPWSTR)
        ofn.nMaxFile = size
        ofn.lpstrTitle = "Send files to the console"
        # EXPLORER | ALLOWMULTISELECT | FILEMUSTEXIST | PATHMUSTEXIST | NOCHANGEDIR
        ofn.Flags = 0x80000 | 0x200 | 0x1000 | 0x800 | 0x8
        if not ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
            return []
        parts = buffer[:].split("\0")
        parts = parts[:parts.index("")] if "" in parts else parts
        if len(parts) == 1:
            return parts
        return [os.path.join(parts[0], name) for name in parts[1:]]
    try:
        import importlib                    # (hidden from PyInstaller: not on Windows)
        tkinter = importlib.import_module("tkinter")
        filedialog = importlib.import_module("tkinter.filedialog")
        root = tkinter.Tk()
        root.withdraw()
        paths = filedialog.askopenfilenames(title="Send files to the console")
        root.destroy()
        return list(paths)
    except Exception as exc:
        log(f"File dialog: {exc}")
        return []


def place_name(label):
    """Download (the folder's own name), Internal storage, SD card 2..."""
    if label == "Download":
        return label
    words = label.rsplit(" ", 1)
    if len(words) == 2 and words[1].isdigit():
        return f"{tr(words[0])} {words[1]}"
    return tr(label)


def size_text(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


class Transfers:
    """The file transfers, one after the other in a background thread.
    Each job: {"kind": "send"/"get", "name", "total", "done", "state",
    "error", "speed"...}; state: waiting, running, done, error, stopped."""

    def __init__(self, changed):
        self.jobs = []
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.changed = changed              # called when something moved
        self.thread = None
        self.cancel_all = False

    def add(self, job):
        job.update(done=0, state="waiting", error="", speed=0.0, stop=False)
        with self.lock:
            # finished jobs leave the list after a while
            self.jobs = [j for j in self.jobs if j["state"] in ("waiting", "running")
                         or time.monotonic() - j.get("ended", 0) < 20][-30:]
            self.jobs.append(job)
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        self.wake.set()
        self.changed()

    def busy(self):
        return any(j["state"] in ("waiting", "running") for j in self.jobs)

    def progress(self):
        """(done, total) of the jobs not finished, or None."""
        active = [j for j in self.jobs if j["state"] in ("waiting", "running")]
        if not active:
            return None
        return sum(j["done"] for j in active), sum(j["total"] for j in active)

    def stop(self, job=None):
        for j in ([job] if job else list(self.jobs)):
            if j["state"] in ("waiting", "running"):
                j["stop"] = True
                if j["state"] == "waiting":
                    j["state"], j["ended"] = "stopped", time.monotonic()
        self.changed()

    def _run(self):
        while True:
            job = next((j for j in self.jobs if j["state"] == "waiting"), None)
            if job is None:
                self.wake.clear()
                if not self.wake.wait(30):
                    return
                continue
            job["state"] = "running"
            job["started"] = time.monotonic()
            self.changed()
            try:
                (self._send if job["kind"] == "send" else self._get)(job)
                job["state"] = "done"
                log(f"Files: {job['kind']} {job['name']} done ({job['done']} bytes in "
                    f"{time.monotonic() - job['started']:.1f} s)")
            except Exception as exc:
                if job["stop"]:
                    job["state"] = "stopped"
                    log(f"Files: {job['kind']} {job['name']} stopped")
                else:
                    job["state"], job["error"] = "error", str(exc) or type(exc).__name__
                    log(f"Files: {job['kind']} {job['name']} failed: {job['error']}")
            job["ended"] = time.monotonic()
            self.changed()

    def _counter(self, job):
        last = [time.monotonic(), 0]

        def progress(count):
            job["done"] += count
            now = time.monotonic()
            if now - last[0] >= 0.25:
                job["speed"] = (job["done"] - last[1]) / (now - last[0])
                last[0], last[1] = now, job["done"]
                self.changed()
        return progress

    def _send(self, job):
        """PC -> console: one file into the console folder job["folder"]."""
        progress, stopped = self._counter(job), (lambda: job["stop"])
        with AdbSync(job["serial"]) as sync:
            name = free_name(job["name"], lambda n: sync.stat(f"{job['folder']}/{n}") is not None)
            remote = f"{job['folder']}/{name}"
            job["name"] = name
            try:
                sync.push(job["local"], remote, progress, stopped)
            except Exception:
                # the end of a cut file stays on the console: remove it
                adb("-s", job["serial"], "shell", f"rm -f {shell_quote(remote)}", timeout=10)
                raise
        # so that the console's apps (gallery, file managers) see it at once
        adb("-s", job["serial"], "shell",
            "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "
            + shell_quote("file://" + remote), timeout=10)

    def _get(self, job):
        """Console -> PC: a file, or a whole folder, into job["folder"] on the PC."""
        progress, stopped = self._counter(job), (lambda: job["stop"])
        target_dir = job["folder"]
        name = free_name(safe_pc_name(job["name"]),
                         lambda n: os.path.exists(os.path.join(target_dir, n)))
        job["name"] = name
        target = os.path.join(target_dir, name)
        if not job.get("is_dir"):
            with AdbSync(job["serial"]) as sync:
                self._pull_file(sync, job["remote"], target, progress, stopped)
            job["saved"] = target
            return
        files = []                          # (console path, PC path)

        def walk(remote, local):
            os.makedirs(local, exist_ok=True)
            for entry, is_dir, size, _ in console_listdir(job["serial"], remote):
                if stopped():
                    raise SyncError("stopped")
                child = os.path.join(local, safe_pc_name(entry))
                if is_dir:
                    walk(f"{remote}/{entry}", child)
                else:
                    files.append((f"{remote}/{entry}", child))
                    job["total"] += size
        job["total"] = 0
        walk(job["remote"], target)
        job["saved"] = target
        self.changed()
        with AdbSync(job["serial"]) as sync:
            for remote, local in files:
                self._pull_file(sync, remote, local, progress, stopped)

    @staticmethod
    def _pull_file(sync, remote, target, progress, stopped):
        part = target + ".part"
        try:
            with open(part, "wb") as fh:
                sync.pull(remote, fh, progress, stopped)
            os.replace(part, target)
        except BaseException:
            try:
                os.remove(part)
            except OSError:
                pass
            raise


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


def usb_waiting():
    """State of a device on USB that is not ready yet ('unauthorized': the
    console still shows "Allow USB debugging?"), or None."""
    try:
        for serial, state in list_devices():
            if state != "device" and not is_network_serial(serial):
                return state
    except Exception:
        pass
    return None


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
    save_console_id(serial)
    port = adb("-s", serial, "shell", "getprop service.adb.tcp.port").strip()
    if port != str(WIFI_PORT):
        log(f"Turning on adb over Wi-Fi (port {WIFI_PORT})...")
        adb("-s", serial, "tcpip", str(WIFI_PORT))
        time.sleep(2)
        adb("-s", serial, "wait-for-device", timeout=15)
    return ip


def connect_wifi(fixed_ip=None, deep=False, ports=False):
    """Connects over Wi-Fi. Returns the adb serial (ip:port), or None.
    A console paired once with wireless debugging connects again without
    any code: it is found on the network (mDNS), even when its port
    changed after a restart. Only Wireless debugging needs to be on."""
    # Already connected over Wi-Fi (adb often reconnects paired devices itself)
    for serial, state in list_devices():
        if state == "device" and is_network_serial(serial):
            return serial
    ip = fixed_ip or load_ip()
    # Wireless debugging (Android 11+): the console announces its address
    services = [address for _name, kind, address in mdns_services() if kind == "connect"]
    services.sort(key=lambda address: not (ip and address.startswith(ip + ":")))
    for target in services:
        out = adb("connect", target, timeout=8)
        if "connected to" in out and "failed" not in out and "cannot" not in out:
            if adb("-s", target, "get-state", timeout=5).strip() == "device":
                save_ip(target.split(":")[0])
                return target
    # adb over Wi-Fi turned on by Thor Mirror through USB (port 5555)
    if ip:
        target = f"{ip}:{WIFI_PORT}"
        adb("disconnect", target, timeout=5)
        if "connected to" in adb("connect", target, timeout=8):
            if adb("-s", target, "get-state", timeout=5).strip() == "device":
                return target
    # not found the usual ways: Thor Mirror looks for it on the network itself
    target = search_network(ip, deep=deep, ports=ports)
    if target:
        log(f"Wi-Fi search: found the console at {target}")
        save_ip(target.split(":")[0])
    return target


# ------------------------------------------------ finding the console on Wi-Fi ---
#
# When adb's own mDNS sees nothing (blocked by the PC, or the console's address
# changed), Thor Mirror looks for the console itself:
#   1. its own mDNS question (the console announces "adb-<serial>-xxxx", so its
#      serial number tells it apart from other Android devices),
#   2. the last known address: port 5555, then the Wireless debugging ports,
#   3. every address of the PC's network on port 5555.
# A console found this way is checked by its serial number (ro.serialno), saved
# at each connection: the MAC address is not used (Android changes it).
ID_FILE = os.path.join(HERE, "device_id.txt")
SCAN_PORTS = range(32768, 61000)      # Android picks the Wireless debugging port here


def load_console_id():
    try:
        with open(ID_FILE, encoding="ascii") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def save_console_id(serial):
    """Remembers the console's serial number (ro.serialno), to know it on Wi-Fi."""
    value = adb("-s", serial, "shell", "getprop ro.serialno", timeout=5).strip()
    if value and re.fullmatch(r"[\w.-]{3,64}", value):
        try:
            with open(ID_FILE, "w", encoding="ascii") as fh:
                fh.write(value)
        except OSError:
            pass
    return value


def _dns_name(data, pos):
    """A name in a DNS message (with compression): (name, position after it)."""
    labels, end, jumps = [], None, 0
    while pos < len(data):
        length = data[pos]
        if length == 0:
            pos += 1
            break
        if length & 0xC0 == 0xC0:
            if end is None:
                end = pos + 2
            pos = ((length & 0x3F) << 8) | data[pos + 1]
            jumps += 1
            if jumps > 20:
                break
            continue
        labels.append(data[pos + 1:pos + 1 + length].decode("utf-8", "replace"))
        pos += 1 + length
    return ".".join(labels), (end if end is not None else pos)


def mdns_query(service="_adb-tls-connect._tcp.local", wait=1.5):
    """Asks the network who offers this service (mDNS, without adb):
    [(instance name, "ip:port")]. Empty when nothing answers."""
    import socket
    import struct
    question = b"".join(bytes([len(p)]) + p.encode() for p in service.split(".")) + b"\0"
    packet = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + question + struct.pack(">HH", 12, 0x8001)
    ptrs, srvs, addrs = set(), {}, {}
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.bind(("", 0))
        sock.settimeout(0.3)
        for _ in range(2):
            sock.sendto(packet, ("224.0.0.251", 5353))
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                data, sender = sock.recvfrom(9000)
            except socket.timeout:
                continue
            try:
                count = sum(struct.unpack(">HHHH", data[4:12]))
                pos = 12
                qd = struct.unpack(">H", data[4:6])[0]
                for _ in range(qd):
                    _, pos = _dns_name(data, pos)
                    pos += 4
                for _ in range(count - qd):
                    name, pos = _dns_name(data, pos)
                    kind, _, _, size = struct.unpack(">HHIH", data[pos:pos + 10])
                    pos += 10
                    body = pos
                    pos += size
                    if kind == 12:                          # PTR: an instance
                        target, _ = _dns_name(data, body)
                        if target.lower().endswith(service.lower()):
                            ptrs.add(target)
                    elif kind == 33:                        # SRV: its port and host
                        port = struct.unpack(">H", data[body + 4:body + 6])[0]
                        host, _ = _dns_name(data, body + 6)
                        srvs[name] = (host, port, sender[0])
                    elif kind == 1 and size == 4:           # A: a host's address
                        addrs[name.lower()] = socket.inet_ntoa(data[body:body + 4])
            except (struct.error, IndexError):
                continue
        sock.close()
    except OSError as exc:
        log(f"Wi-Fi search: mDNS question failed ({exc})")
    found = []
    for name, (host, port, sender) in srvs.items():
        if ptrs and name not in ptrs and not name.lower().endswith(service.lower()):
            continue
        found.append((name.split(".")[0], f"{addrs.get(host.lower(), sender)}:{port}"))
    return found


def local_networks():
    """The PC's own IPv4 addresses on local networks (192.168.x.x...)."""
    import socket
    found = set()
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))
        found.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in found if re.match(r"(10|192\.168|172\.(1[6-9]|2\d|3[01]))\.", ip))


def open_ports(targets, timeout=0.35, workers=256):
    """[(ip, port)] of the targets that accept a TCP connection."""
    import socket
    from concurrent.futures import ThreadPoolExecutor

    def try_one(target):
        try:
            with socket.create_connection(target, timeout=timeout):
                return target
        except OSError:
            return None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [t for t in pool.map(try_one, targets) if t]


def try_connect(target, wanted_id=None):
    """adb connect to ip:port; True when it is the console (same serial number)."""
    out = adb("connect", target, timeout=8)
    if "connected to" not in out or "failed" in out or "cannot" in out:
        return False
    if adb("-s", target, "get-state", timeout=5).strip() != "device":
        adb("disconnect", target, timeout=5)
        return False
    if wanted_id:
        serial = adb("-s", target, "shell", "getprop ro.serialno", timeout=5).strip()
        if serial and serial != wanted_id:
            log(f"Wi-Fi search: {target} is another device ({serial})")
            adb("disconnect", target, timeout=5)
            return False
    return True


def search_network(ip=None, deep=True, ports=False):
    """Looks for the console on the network without adb's mDNS.
    Returns "ip:port" connected with adb, or None. deep: also tries the
    last address and the whole network on port 5555 (about a second);
    ports: also scans the Wireless debugging ports of the last address
    (a few seconds, only when the user clicks Start)."""
    wanted = load_console_id()
    # 1. our own mDNS question: the name holds the console's serial number
    answers = mdns_query()
    answers.sort(key=lambda a: not (wanted and wanted in a[0]))
    for name, address in answers:
        if wanted and wanted not in name and len(answers) > 1:
            continue
        log(f"Wi-Fi search: {name} announces {address}")
        if try_connect(address, wanted):
            return address
    if not deep:
        return None
    started = time.monotonic()
    # 2. the last known address: adb over Wi-Fi (5555), then Wireless debugging
    if ip:
        for _, port in open_ports([(ip, WIFI_PORT)]):
            if try_connect(f"{ip}:{port}", wanted):
                return f"{ip}:{port}"
        found = open_ports([(ip, p) for p in SCAN_PORTS], timeout=0.25, workers=800) \
            if ports else []
        if ports:
            log(f"Wi-Fi search: {ip} answers on {[p for _, p in found][:10]} "
                f"({time.monotonic() - started:.1f} s)")
        for _, port in found[:6]:
            if try_connect(f"{ip}:{port}", wanted):
                return f"{ip}:{port}"
    # 3. the whole network on port 5555
    for mine in local_networks():
        base = mine.rsplit(".", 1)[0]
        hosts = [(f"{base}.{n}", WIFI_PORT) for n in range(1, 255) if f"{base}.{n}" != mine]
        found = open_ports(hosts)
        log(f"Wi-Fi search: {base}.0/24 port {WIFI_PORT}: {[h for h, _ in found] or 'nothing'} "
            f"({time.monotonic() - started:.1f} s)")
        for host, port in found:
            if try_connect(f"{host}:{port}", wanted):
                return f"{host}:{port}"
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


# ------------------------------------------------------ pairing over Wi-Fi ---
#
# Android 11+ "Wireless debugging": no cable needed, even the first time.
# The console is paired once (QR code or 6-digit code), then found on the
# network by itself (mDNS) each time.

def mdns_services():
    """[(name, kind, address)] seen by adb on the network, kind being
    "pairing" or "connect"."""
    found = []
    for line in adb("mdns", "services", timeout=8).splitlines():
        parts = line.split()
        if len(parts) < 3 or "_adb-tls-" not in parts[1]:
            continue
        kind = "pairing" if "pairing" in parts[1] else "connect"
        found.append((parts[0], kind, parts[-1]))
    return found


class Pairer:
    """Background thread: waits for the console on the network, pairs with
    it (adb pair), then connects (adb connect). .status and .state for the
    window: "waiting", "pairing", "connecting", "done" or "failed"."""

    def __init__(self, mode, password, name=None, address=None, minutes=3):
        self.mode = mode                # "qr" or "code"
        self.password = password
        self.name = name                # QR: the name in the code
        self.address = address          # code: IP:port typed by the user, or None
        self.state = "waiting"
        self.status = "Waiting for the console..."
        self.serial = None
        self.ip = None
        self.alive = True
        self.until = time.monotonic() + minutes * 60
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.alive = False

    def connect_to(self, address):
        """After pairing: connects to the address typed by the user."""
        def work():
            self.state, self.status = "connecting", "Connecting..."
            out = adb("connect", address, timeout=10)
            log(f"Connecting to {address}: {out.strip()}")
            if "connected to" in out and "cannot" not in out:
                self.serial = address
                self.state, self.status = "done", "Connected without a cable! You can start."
            else:
                self.state = "need_address"
                self.status = ("Not connected. Check the IP address & Port at the top of the "
                               "Wireless debugging screen (not the pairing one).")
        threading.Thread(target=work, daemon=True).start()

    def _run(self):
        try:
            target = self.address
            while self.alive and target is None:
                if time.monotonic() > self.until:
                    self.state, self.status = "failed", "Nothing found on the network in time."
                    return
                for name, kind, address in mdns_services():
                    if kind == "pairing" and (self.mode == "code" or name == self.name):
                        target = address
                        break
                else:
                    time.sleep(1.0)
            if not self.alive:
                return
            self.state, self.status = "pairing", "Pairing..."
            out = adb("pair", target, self.password, timeout=20)
            log(f"Pairing with {target}: {out.strip()}")
            if "Successfully paired" not in out:
                self.state = "failed"
                self.status = ("Wrong code, or the pairing window closed on the console. "
                               "Try again." if self.mode == "code" else
                               "Pairing failed. Scan the code again.")
                return
            self.ip = target.split(":")[0]
            self.state, self.status = "connecting", "Paired! Connecting..."
            end = time.monotonic() + 20
            while self.alive and time.monotonic() < end:
                # adb often connects by itself right after pairing
                for serial, state in list_devices():
                    if state == "device" and is_network_serial(serial) \
                            and (self.ip in serial or "_adb-tls" in serial):
                        self.serial = serial
                        break
                if self.serial:
                    break
                for name, kind, address in mdns_services():
                    if kind == "connect" and address.startswith(self.ip + ":"):
                        if "connected to" in adb("connect", address, timeout=8):
                            self.serial = address
                            break
                if self.serial:
                    break
                time.sleep(1.0)
            if self.serial:
                self.state, self.status = "done", "Connected without a cable! You can start."
                log(f"Wireless debugging: connected to {self.serial}")
            else:
                # not found on the network: the user types the address shown
                # at the top of the Wireless debugging screen
                self.state = "need_address"
                self.status = ("Paired! Now type the IP address & Port shown at the top of "
                               "the Wireless debugging screen, then click Connect.")
        except Exception as exc:
            log(f"Pairing: {exc}")
            self.state, self.status = "failed", "Pairing failed. Details in thor_mirror.log"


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

    def __init__(self, serial, bitrate, size, screen_id, name, recorder=None):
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
        self.recorder = recorder    # a video being recorded (F10) gets the packets
        self.packets = 0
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
                        frames = decoder.decode(packet)
                        for frame in frames:
                            newest = frame
                            self.decoded += 1
                        self.packets += 1
                        if self.recorder is not None:
                            self.recorder.feed(self, packet, frames[-1] if frames else None)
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


def captures_folder():
    """Where screenshots (F9) and videos (F10) go: Videos\\Thor Mirror."""
    videos = os.path.join(os.path.expanduser("~"), "Videos")
    if not os.path.isdir(videos):
        videos = HERE
    folder = os.path.join(videos, "Thor Mirror")
    os.makedirs(folder, exist_ok=True)
    return folder


class Recorder:
    """Writes the H.264 picture of one screen into an .mp4 file, as it comes
    from the console: no new encoding, so it costs almost nothing and keeps
    the full quality. Each picture gets the time it arrived, because Android
    only sends pictures when the screen changes.

    Captures restart (3-minute limit, USB <-> Wi-Fi...): the newest one takes
    over at its very first packet, which holds a whole picture."""

    AUDIO_RATE = 48000
    AUDIO_FRAME = 1024                  # samples per AAC frame

    def __init__(self, path, with_sound=False):
        from fractions import Fraction
        self.base = path                # without ".mp4"
        self.with_sound = with_sound    # the console's sound comes (F10 video with sound)
        self.audio = None
        self.audio_fifo = None
        self.audio_resampler = None
        self.audio_next = None          # next audio pts, in samples
        self.audio_time_base = Fraction(1, self.AUDIO_RATE)
        self.time_base = Fraction(1, 1000)
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.source = None              # the Stream being recorded
        self.waiting = []               # packets before the picture size is known
        self.ready = False
        self.size = None
        self.out = None
        self.video = None
        self.part = 0
        self.files = []
        self.last_pts = -1
        self.closed = False

    def feed(self, source, packet, frame):
        """Stream thread: one H.264 packet (and the picture decoded from it)."""
        with self.lock:
            if self.closed:
                return
            if source is not self.source:
                if source.packets != 1:
                    return              # joined in the middle: wait for a new capture
                self.source, self.waiting, self.ready = source, [], False
            arrived = time.monotonic()
            if self.ready:
                self._write(packet, arrived)
                return
            # The size of the picture is known with the first decoded picture
            self.waiting.append((packet, arrived))
            if frame is None:
                del self.waiting[:-300]
                return
            try:
                self._open((frame.width, frame.height))
            except Exception as exc:
                log(f"Recording: cannot write the video: {exc}")
                self.closed = True
                return
            self.ready = True
            for old, when in self.waiting:
                self._write(old, when)
            self.waiting = []

    def _open(self, size):
        if self.out is not None and size == self.size:
            return                      # same size: the file goes on
        self._close_file()
        self.part += 1
        path = self.base + (f"_{self.part}" if self.part > 1 else "") + ".mp4"
        self.out = av.open(path, "w")
        self.video = self.out.add_stream("h264")
        self.video.width, self.video.height = size
        self.video.time_base = self.time_base
        self.audio = None
        if self.with_sound:
            try:
                self.audio = self.out.add_stream("aac", rate=self.AUDIO_RATE)
                try:
                    self.audio.layout = "stereo"
                except Exception:
                    self.audio.codec_context.layout = "stereo"
                try:
                    self.audio.bit_rate = 192000
                except Exception:
                    pass
                self.audio_fifo = av.AudioFifo()
                self.audio_resampler = None
                self.audio_next = None
            except Exception as exc:
                log(f"Recording: no sound track ({exc})")
                self.audio = None
        self.size = size
        self.file_start = None          # each file starts at 0 s
        self.last_pts = -1
        self.files.append(path)
        log(f"Recording to {path} ({size[0]} x {size[1]})")

    def _write(self, packet, arrived):
        if self.file_start is None:
            self.file_start = arrived
        pts = max(self.last_pts + 1, int((arrived - self.file_start) * 1000))
        self.last_pts = pts
        try:
            packet.stream = self.video
            packet.pts = packet.dts = pts
            packet.time_base = self.time_base
            self.out.mux(packet)
        except Exception as exc:
            log(f"Recording: {exc}")

    def feed_audio(self, data):
        """Companion thread: raw PCM of the console (48 kHz, stereo, 16-bit)."""
        with self.lock:
            if self.closed or not self.ready or self.audio is None or not data:
                return
            arrived = time.monotonic()
            samples = len(data) // 4
            if samples == 0:
                return
            data = data[:samples * 4]
            # Where this sound belongs in the video: by its arrival time, then
            # one piece after the other (back in step after a gap).
            due = int((arrived - self.file_start) * self.AUDIO_RATE) - samples
            buffered = self.audio_fifo.samples
            if self.audio_next is None or abs(due - (self.audio_next + buffered)) \
                    > self.AUDIO_RATE // 4:
                self.audio_fifo = av.AudioFifo()
                self.audio_next = max(0, due)
            try:
                pcm = np.frombuffer(data, dtype=np.int16).reshape(1, -1)
                frame = av.AudioFrame.from_ndarray(pcm, format="s16", layout="stereo")
                frame.sample_rate = self.AUDIO_RATE
                if self.audio_resampler is None:
                    self.audio_resampler = av.AudioResampler(
                        format=self.audio.codec_context.format.name or "fltp",
                        layout="stereo", rate=self.AUDIO_RATE)
                for part in self.audio_resampler.resample(frame):
                    self.audio_fifo.write(part)
                self._write_audio()
            except Exception as exc:
                log(f"Recording sound: {exc}")
                self.audio = None

    def _write_audio(self, flush=False):
        size = self.audio.codec_context.frame_size or self.AUDIO_FRAME
        while self.audio_fifo.samples >= size:
            frame = self.audio_fifo.read(size)
            frame.pts = self.audio_next
            frame.time_base = self.audio_time_base
            self.audio_next += size
            for packet in self.audio.encode(frame):
                self.out.mux(packet)
        if flush:
            for packet in self.audio.encode(None):
                self.out.mux(packet)

    def _close_file(self):
        if self.out is not None:
            if self.audio is not None:
                try:
                    self._write_audio(flush=True)
                except Exception as exc:
                    log(f"Recording sound: {exc}")
            try:
                self.out.close()
            except Exception as exc:
                log(f"Recording: closing the file: {exc}")
            self.out = None

    def stop(self):
        """Ends the video. Returns the files written."""
        with self.lock:
            self.closed = True
            self._close_file()
        kept = []
        for path in self.files:
            try:
                if os.path.getsize(path) > 1024:
                    kept.append(path)
                else:
                    os.remove(path)
            except OSError:
                pass
        return kept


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
        self.recorder = None        # video being recorded (F10)

    def start(self, serial, bitrate, size, screen_id):
        """Starts a capture. A running one keeps going until the new one has
        its first picture, so the window never goes black meanwhile."""
        self.params = (serial, bitrate, size, screen_id)
        new = Stream(serial, bitrate, size, screen_id, self.name, self.recorder)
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
        self.stop_recording()

    def start_recording(self, path, with_sound=False):
        """Records this screen's video from now on. The capture starts again so
        the file begins with a whole picture; the last one stays on screen."""
        self.recorder = Recorder(path, with_sound)
        self.again()

    def stop_recording(self):
        recorder, self.recorder = self.recorder, None
        for stream in (self.stream, self.next_stream):
            if stream:
                stream.recorder = None
        return recorder.stop() if recorder else []

    def screenshot(self, path):
        """Saves the last picture at the console's own size. True when saved."""
        frame = self.frame
        if frame is None:
            return False
        rgb = np.ascontiguousarray(frame.to_ndarray(format="rgb24"))
        surface = pygame.image.frombuffer(rgb.tobytes(), (frame.width, frame.height), "RGB")
        pygame.image.save(surface, path)
        return True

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
        named = re.search(r'name:\s+"([^"]*)"', line)
        if named and "name" not in current:
            current["name"] = named.group(1)
        for axis, _value, low, high in PAD_RANGE.findall(line):
            current["ranges"][axis] = (int(low), int(high))
    for device in devices.values():
        text = device.pop("text")
        device["gamepad"] = any(name in text for name in (
            "BTN_GAMEPAD", "BTN_SOUTH", "BTN_A ", "BTN_TL", "ABS_HAT0X", "0130"))
        device["right_rx"] = "ABS_RX" in device["ranges"]
        device["codes"] = {EVDEV_KEYS[name] for name in re.findall(r"\b(?:BTN|KEY)_\w+", text)
                           if name in EVDEV_KEYS}
    return devices


# Linux key codes of a gamepad (several names for the same code)
EVDEV_KEYS = {"BTN_A": 0x130, "BTN_SOUTH": 0x130, "BTN_GAMEPAD": 0x130,
              "BTN_B": 0x131, "BTN_EAST": 0x131, "BTN_X": 0x133, "BTN_NORTH": 0x133,
              "BTN_Y": 0x134, "BTN_WEST": 0x134, "BTN_TL": 0x136, "BTN_TR": 0x137,
              "BTN_TL2": 0x138, "BTN_TR2": 0x139, "BTN_SELECT": 0x13a, "BTN_START": 0x13b,
              "BTN_MODE": 0x13c, "BTN_THUMBL": 0x13d, "BTN_THUMBR": 0x13e,
              "BTN_DPAD_UP": 0x220, "BTN_DPAD_DOWN": 0x221, "BTN_DPAD_LEFT": 0x222,
              "BTN_DPAD_RIGHT": 0x223}
EVDEV_ABS = {"ABS_X": 0, "ABS_Y": 1, "ABS_Z": 2, "ABS_RX": 3, "ABS_RY": 4, "ABS_RZ": 5,
             "ABS_GAS": 9, "ABS_BRAKE": 10, "ABS_HAT0X": 16, "ABS_HAT0Y": 17}
# keyboard-gamepad buttons -> Linux codes. The letters are the ones printed on
# the AYN Thor, so they send the codes of its own buttons (see PAD_KEYS):
# A (right) = BTN_EAST, B (bottom) = BTN_SOUTH, X (top) = BTN_WEST/0x134,
# Y (left) = BTN_NORTH/0x133.
PAD_EVDEV_KEYS = {"a": 0x131, "b": 0x130, "x": 0x134, "y": 0x133, "l1": 0x136,
                  "r1": 0x137, "l3": 0x13d, "r3": 0x13e, "start": 0x13b, "select": 0x13a}
# The AYN Thor's gamepad has two modes (in the console's settings). The codes
# above are its "Xbox" mode. In "Standard" mode each button sends the code of
# its own letter (A = BTN_A...), so A / B and X / Y come out crossed.
PAD_EVDEV_STANDARD = {**PAD_EVDEV_KEYS, "a": 0x130, "b": 0x131, "x": 0x133, "y": 0x134}
FACE_SWAP = {"south": "east", "east": "south", "north": "west", "west": "north"}
FACE_MODES = {"xbox": "Xbox mode", "standard": "Standard mode"}


def find_gamepad(serial):
    """The console's own gamepad: (path, info) from 'getevent -lp', or None."""
    devices = parse_pad_devices(adb("-s", serial, "shell", "getevent -lp", timeout=10))
    pads = [(path, info) for path, info in devices.items() if info["gamepad"]]
    if not pads:
        return None
    # the one with the most buttons and sticks
    return max(pads, key=lambda p: len(p[1]["codes"]) + len(p[1]["ranges"]))


def signed32(text):
    value = int(text, 16)
    return value - (1 << 32) if value >= (1 << 31) else value


class PadWatcher:
    """Reads the console's buttons and sticks with getevent (background thread).
    The main thread reads .pressed, .sticks, .triggers and .ripples."""

    def __init__(self, serial, custom=None, standard=False):
        self.serial = serial
        self.custom = dict(custom or {})    # codes taught with "Set up buttons"
        self.standard = standard            # the console's gamepad in "Standard" mode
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
            pads = [f"{path} ({d.get('name', '?')})" for path, d in self.devices.items()
                    if d["gamepad"]]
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
                if self.standard:
                    name = FACE_SWAP.get(name, name)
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
    # the gamepad's own buttons, for a firmware or a setting that swaps them
    # (the D-pad, the sticks and L2 / R2 are read from the gamepad's axes)
    ("east", "A (right face button)"),
    ("south", "B (bottom face button)"),
    ("north", "X (top face button)"),
    ("west", "Y (left face button)"),
    ("l1", "L1 (left shoulder)"),
    ("r1", "R1 (right shoulder)"),
    ("l3", "L3 (press the left stick)"),
    ("r3", "R3 (press the right stick)"),
]
# where to circle a step's button in the view, when it is drawn under another name
TEACH_PLACE = {"l3": "lstick", "r3": "rstick"}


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

    def __init__(self, serial, sound, control, screen="on", record_audio=False):
        self.serial = serial
        self.record_audio = record_audio  # sound wanted for a video (F10), not played
        self.audio_listeners = []       # functions that get the raw sound (videos)
        self.has_audio = False
        self.audio_busy = False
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
        if self.sound == "console" and not self.want_control and self.want_screen == "on" \
                and not self.record_audio:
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
        elif self.record_audio:
            self._open_audio(play=False)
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

    def open_record_audio(self):
        """Blocking: the console's sound for a video, while it keeps playing
        on the console (sound "console"). Nothing is played on the PC."""
        if self.has_audio or self.audio_busy or not self.alive or self.port is None:
            return
        self.audio_busy = True
        try:
            self._open_audio(play=False)
        finally:
            self.audio_busy = False

    def _open_audio(self, play=True):
        try:
            sock, header = self._connect(f"AUDIO {self.sound if play else 'both'}")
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
        if play:
            try:
                self.player = AudioPlayer(rate, channels)
            except Exception as exc:
                self.notes.append(f"Sound: the PC cannot play it ({exc})")
                log(f"Sound player: {exc}")
                return
            log(f"Sound on the {'PC and the device' if self.sound == 'both' else 'PC'} "
                f"({parts[3] if len(parts) > 3 else ''})")
        else:
            log(f"Sound for the video ({parts[3] if len(parts) > 3 else ''})")
        self.has_audio = True

        def receive():
            try:
                while self.alive:
                    data = sock.recv(16384)
                    if not data:
                        break
                    if self.player:
                        self.player.feed(data)
                    for listener in list(self.audio_listeners):
                        listener(data)
            except OSError:
                pass
            self.has_audio = False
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

    def pad_key(self, action, screen, keycode):
        """A gamepad button (KEYCODE_BUTTON_A...), as from the console's gamepad."""
        self._send(bytes([4, action, screen]) + keycode.to_bytes(4, "big", signed=True))

    def evdev_open(self, path):
        data = path.encode("utf-8")
        self._send(bytes([6]) + len(data).to_bytes(2, "big") + data)

    def evdev(self, events):
        """[(type, code, value)] written into the console's gamepad device."""
        data = bytes([7, len(events)])
        for kind, code, value in events:
            data += kind.to_bytes(2, "big") + code.to_bytes(2, "big") \
                + int(value).to_bytes(4, "big", signed=True)
        self._send(data)

    def pad_axes(self, screen, values):
        """Sticks and triggers: (lx, ly, rx, ry, lt, rt), each from -1 to 1."""
        data = bytes([5, screen])
        for value in values:
            data += int(max(-1.0, min(1.0, value)) * 32767).to_bytes(2, "big", signed=True)
        self._send(data)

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


# ------------------------------------------------------------ language ---
#
# The window speaks English or French (chosen at the top of the menu).
# tr() gives the French text of an English one; texts with {names} are
# filled in after: tr("Console: {hz} Hz").format(hz=60).

LANG = "en"

FR = {
    # menu
    "made for the AYN Thor": "fait pour l'AYN Thor",
    "Looking for the console...": "Recherche de la console...",
    "Plugged in by USB: ready, best picture.": "Branchée en USB : prête, meilleure image.",
    "Not on USB: Wi-Fi will be used ({ip}).": "Pas en USB : le Wi-Fi sera utilisé ({ip}).",
    "{name} found on Wi-Fi ({ip}): ready, no cable or code needed.":
        "{name} trouvée en Wi-Fi ({ip}) : prête, sans câble ni code.",
    "No console found. Plug it in by USB, or pair it without a cable.":
        "Aucune console trouvée. Branche-la en USB, ou associe-la sans câble.",
    "Screen": "Écran",
    "Main screen": "Écran du haut",
    "Bottom screen": "Écran du bas",
    "Both screens": "Les deux",
    "Stacked": "Superposés",
    "Side by side": "Côte à côte",
    "Thor view": "Vue Thor",
    "Quality": "Qualité",
    "Smooth": "Fluide",
    "Balanced": "Équilibrée",
    "Max": "Max",
    "Most fluid. Good for weak Wi-Fi.": "La plus fluide. Bien pour un Wi-Fi faible.",
    "Fluid and sharp: the best mix.": "Fluide et nette : le meilleur choix.",
    "Sharp picture.": "Image nette.",
    "Sharpest. Best over USB.": "La plus nette. Idéal en USB.",
    "Sound": "Son",
    "Console": "Console",
    "PC": "PC",
    "Both": "Les deux",
    "Control from the PC": "Contrôle depuis le PC",
    "Off": "Non",
    "On": "Oui",
    "Console screen": "Écran de la console",
    "Stays on": "Allumé",
    "Dark": "Sombre",
    "Console refresh rate": "Fréquence de la console",
    "Sound stays on the console.": "Le son reste sur la console.",
    "Sound on the PC only.": "Le son seulement sur le PC.",
    "Sound on the PC and the console.": "Le son sur le PC et la console.",
    "Mouse = touch, right click = Back.": "Souris = toucher, clic droit = Retour.",
    "The PC only shows the picture.": "Le PC affiche seulement l'image.",
    "Unchanged while mirroring.": "Inchangé pendant le miroir.",
    "Lowest light. Console buttons still work.":
        "Luminosité au minimum. Les boutons de la console marchent.",
    "Screens off. Control from the PC only.":
        "Écrans éteints. Contrôle seulement depuis le PC.",
    "Cooler: the console heats much less.": "Plus frais : la console chauffe beaucoup moins.",
    "Smoother, but the console heats more.": "Plus fluide, mais la console chauffe plus.",
    "thor-mirror-server.jar is missing: sound on the PC, control and the console "
    "screen options will not work.":
        "thor-mirror-server.jar manque : le son sur le PC, le contrôle et les options "
        "de l'écran de la console ne marcheront pas.",
    "Start": "Démarrer",
    "Show the screens": "Voir les écrans",
    "Open the folder": "Ouvrir le dossier",
    "Help": "Aide",
    "Report a bug": "Signaler un bug",
    "Build console part": "Compiler la partie console",
    "Build the .exe": "Compiler le .exe",
    "New version {v} available": "Nouvelle version {v} disponible",
    "Download": "Télécharger",
    "Reading the console's screens...": "Lecture des écrans de la console...",
    "Console not found. Plug it in by USB.": "Console introuvable. Branche-la en USB.",
    # mirror
    "Menu": "Menu",
    "Layout": "Disposition",
    "Control": "Contrôle",
    "Full screen": "Plein écran",
    "Window": "Fenêtre",
    "Set up buttons": "Régler les boutons",
    "Connecting to the console...": "Connexion à la console...",
    "Preparing the console...": "Préparation de la console...",
    "Waiting for the first picture...": "En attente de la première image...",
    "Connecting": "Connexion",
    "Preparing the console": "Préparation",
    "First picture": "Première image",
    "over USB": "en USB",
    "over Wi-Fi": "en Wi-Fi",
    "Esc: back to the menu": "Échap : retour au menu",
    "Console not found. Plug it in by USB (once after each restart of the console, for Wi-Fi).":
        "Console introuvable. Branche-la en USB (une fois après chaque redémarrage, pour le Wi-Fi).",
    "Console not found. Turn on Wireless debugging on the console (same Wi-Fi as the PC), "
    "or plug it in by USB.":
        "Console introuvable. Active le Débogage sans fil sur la console (même Wi-Fi que le "
        "PC), ou branche-la en USB.",
    "Looking for the console on the Wi-Fi...": "Recherche de la console sur le Wi-Fi...",
    "Connecting...": "Connexion...",
    "screen dark": "écran sombre",
    "screen off": "écran éteint",
    "Move the mouse for the buttons. Esc: back to the menu.":
        "Bouge la souris pour les boutons. Échap : retour au menu.",
    "Quality: {q}": "Qualité : {q}",
    "Showing: {s}": "Affichage : {s}",
    "Sound: {s}": "Son : {s}",
    "Control from the PC: on (F11 full screen, Esc menu)":
        "Contrôle depuis le PC : oui (F11 plein écran, Échap menu)",
    "Control from the PC: off": "Contrôle depuis le PC : non",
    "Console screen: on": "Écran de la console : allumé",
    "Console screen: dark (its buttons still work)":
        "Écran de la console : sombre (ses boutons marchent)",
    "Console screen: off (control it from the PC)":
        "Écran de la console : éteint (contrôle-la depuis le PC)",
    "Console: {hz} Hz": "Console : {hz} Hz",
    "Now over USB": "Maintenant en USB",
    "Now over Wi-Fi": "Maintenant en Wi-Fi",
    "USB plugged in: switching for the best picture": "USB branché : passage en USB",
    "USB unplugged: switching to Wi-Fi...": "USB débranché : passage en Wi-Fi...",
    "Stacked, like on the console": "Superposés, comme sur la console",
    "Thor view: the console's buttons light up when you press them":
        "Vue Thor : les boutons de la console s'allument quand tu appuies",
    "Turn on 'Control' to paste on the console": "Active 'Contrôle' pour coller sur la console",
    "The PC's clipboard has no text": "Le presse-papiers du PC n'a pas de texte",
    "Pasted on the console ({n} characters)": "Collé sur la console ({n} caractères)",
    "Copied from the console: paste it on the PC with Ctrl+V":
        "Copié depuis la console : colle-le sur le PC avec Ctrl+V",
    "Set up buttons works in Both screens > Thor view":
        "Régler les boutons marche dans Les deux > Vue Thor",
    "Set up buttons: cancelled": "Réglage des boutons : annulé",
    "Set up buttons: nothing was pressed, nothing changed":
        "Réglage des boutons : rien n'a été appuyé, rien n'a changé",
    "Buttons saved: try them!": "Boutons enregistrés : essaie-les !",
    "Set up buttons {step}/{total}: press {where} on the console":
        "Réglage {step}/{total} : appuie sur {where} sur la console",
    "Something went wrong. Report it on GitHub (menu > Report a bug).":
        "Un problème est survenu. Signale-le sur GitHub (menu > Signaler un bug).",
    "Click anywhere to close this help.": "Clique n'importe où pour fermer l'aide.",
    "Without a cable": "Sans câble",
    "Back": "Retour",
    "Settings > System > Developer options > Wireless debugging: turn it on, "
    "then tap it to open it. Same Wi-Fi as this PC.":
        "Paramètres > Système > Options pour les développeurs > Débogage sans fil : "
        "active-le, puis touche-le pour l'ouvrir. Même Wi-Fi que ce PC.",
    "Tap Pair device with pairing code, and type the 6-digit code here.":
        "Touche « Associer l'appareil avec un code d'association », et tape ici le code "
        "à 6 chiffres.",
    "Console found on the network ({a}).": "Console trouvée sur le réseau ({a}).",
    "Looking for the console's pairing screen on the network...":
        "Recherche de l'écran d'association de la console sur le réseau...",
    "IP address & Port (top of the Wireless debugging screen)":
        "Adresse IP et port (en haut de l'écran Débogage sans fil)",
    "IP address & Port shown under the code (only if not found)":
        "Adresse IP et port affichés sous le code (seulement si non trouvée)",
    "Connect": "Connecter",
    "Hide the QR code": "Cacher le code QR",
    "Device with a camera? QR code": "Appareil avec caméra ? Code QR",
    "Pair device with QR code": "Associer avec un code QR",
    "Paired! Now type the IP address & Port shown at the top of the Wireless debugging "
    "screen, then click Connect.":
        "Associée ! Tape maintenant l'adresse IP et le port affichés en haut de l'écran "
        "Débogage sans fil, puis clique sur Connecter.",
    "Not connected. Check the IP address & Port at the top of the Wireless debugging "
    "screen (not the pairing one).":
        "Pas connectée. Vérifie l'adresse IP et le port en haut de l'écran Débogage sans fil "
        "(pas ceux de l'association).",
    "Type the IP address & Port shown at the top of Wireless debugging":
        "Tape l'adresse IP et le port affichés en haut de Débogage sans fil",

    "Connect without a cable": "Se connecter sans câble",
    "On the console: Settings > About > tap Build number 7 times (only once).":
        "Sur la console : Paramètres > À propos > touche 7 fois Numéro de build (une seule fois).",
    "Settings > System > Developer options > Wireless debugging: turn it on. "
    "The console and this PC must be on the same Wi-Fi.":
        "Paramètres > Système > Options pour les développeurs > Débogage sans fil : active-le. "
        "La console et ce PC doivent être sur le même Wi-Fi.",
    "Tap Pair device with QR code and scan this code, or tap Pair device "
    "with pairing code and type the 6 digits here.":
        "Touche Associer l'appareil avec un code QR et scanne ce code, ou touche Associer "
        "l'appareil avec un code d'association et tape les 6 chiffres ici.",
    "Scan with the console": "À scanner avec la console",
    "6-digit code": "Code à 6 chiffres",
    "Address (only if not found by itself)": "Adresse (seulement si elle n'est pas trouvée)",
    "Pair": "Associer",
    "New QR code": "Nouveau code QR",
    "Waiting for the console...": "En attente de la console...",
    "Nothing found on the network in time.": "Rien trouvé sur le réseau à temps.",
    "Pairing...": "Association...",
    "Wrong code, or the pairing window closed on the console. Try again.":
        "Mauvais code, ou la fenêtre d'association s'est fermée sur la console. Réessaie.",
    "Pairing failed. Scan the code again.": "L'association a échoué. Scanne le code à nouveau.",
    "Paired! Connecting...": "Associée ! Connexion...",
    "Connected without a cable! You can start.": "Connectée sans câble ! Tu peux démarrer.",
    "Paired, but not connected yet. Keep Wireless debugging on and click Start: "
    "Thor Mirror will find the console.":
        "Associée, mais pas encore connectée. Laisse le débogage sans fil activé et clique "
        "sur Démarrer : Thor Mirror trouvera la console.",
    "Pairing failed. Details in thor_mirror.log": "L'association a échoué. Détails dans thor_mirror.log",
    "Type the 6 digits shown on the console": "Tape les 6 chiffres affichés sur la console",
    "The address looks like 192.168.1.20:37123": "L'adresse ressemble à 192.168.1.20:37123",
    "HOME (small button, bottom left)": "HOME (petit bouton, en bas à gauche)",
    "BACK (small button, bottom right)": "RETOUR (petit bouton, en bas à droite)",
    "the AYN button (bottom middle)": "le bouton AYN (en bas au milieu)",
    "SELECT (small button, top left)": "SELECT (petit bouton, en haut à gauche)",
    "START (small button, top right)": "START (petit bouton, en haut à droite)",
    "A (right face button)": "A (bouton de droite)",
    "B (bottom face button)": "B (bouton du bas)",
    "X (top face button)": "X (bouton du haut)",
    "Y (left face button)": "Y (bouton de gauche)",
    "L1 (left shoulder)": "L1 (gâchette haute gauche)",
    "R1 (right shoulder)": "R1 (gâchette haute droite)",
    "L3 (press the left stick)": "L3 (enfonce le stick gauche)",
    "R3 (press the right stick)": "R3 (enfonce le stick droit)",
    "Space: skip this one     Backspace: default buttons     Esc: cancel":
        "Espace : passer     Retour arrière : boutons par défaut     Échap : annuler",
    "Buttons back to default": "Boutons remis par défaut",
    "Console gamepad": "Manette de la console",
    "Xbox mode": "Mode Xbox",
    "Standard mode": "Mode standard",
    "Console gamepad: {mode}": "Manette de la console : {mode}",
    # 0.10: lighter menu, captures, updates
    "Connected by USB": "Branchée en USB",
    "{name} on Wi-Fi": "{name} en Wi-Fi",
    "Wi-Fi ({ip})": "Wi-Fi ({ip})",
    "No console found": "Aucune console trouvée",
    "No console found. On the console: Settings > About > tap Build number 7 times, then "
    "Developer options > USB debugging. Plug it in with a data cable, or pair it without "
    "a cable.":
        "Aucune console trouvée. Sur la console : Paramètres > À propos > appuie 7 fois sur "
        "Numéro de build, puis Options pour les développeurs > Débogage USB. Branche-la avec "
        "un câble de données, ou associe-la sans câble.",
    "Allow USB debugging on the console": "Autorise le débogage USB sur la console",
    "On the console's screen: tick \"Always allow from this computer\", then tap Allow.":
        "Sur l'écran de la console : coche « Toujours autoriser sur cet ordinateur », "
        "puis touche Autoriser.",
    "Console not ready on USB": "Console pas prête en USB",
    "Unplug and plug the cable again, then allow USB debugging on the console.":
        "Débranche et rebranche le câble, puis autorise le débogage USB sur la console.",
    "Enter / Space": "Entrée / Espace",
    "Pair the console over Wi-Fi with a 6-digit code (once).":
        "Associer la console en Wi-Fi avec un code à 6 chiffres (une seule fois).",
    "Screens": "Écrans",
    "Captures": "Captures",
    "Folder": "Dossier",
    "Show the console's screens and their sizes": "Voir les écrans de la console et leur taille",
    "Screenshots (F9) and videos (F10)": "Captures d'écran (F9) et vidéos (F10)",
    "The program's folder: settings and thor_mirror.log":
        "Le dossier du programme : réglages et thor_mirror.log",
    "Shortcuts and tips (H)": "Raccourcis et astuces (H)",
    "Opens GitHub. Attach thor_mirror.log": "Ouvre GitHub. Joins thor_mirror.log",
    "More settings": "Plus de réglages",
    "Downloading {v}... {p}%": "Téléchargement de la {v}... {p} %",
    "Update failed": "La mise à jour a échoué",
    "Installing {v}...": "Installation de la {v}...",
    "Version {v}": "Version {v}",
    "Update": "Mettre à jour",
    "Screenshot saved in Videos\\Thor Mirror": "Capture enregistrée dans Vidéos\\Thor Mirror",
    "{n} screenshots saved in Videos\\Thor Mirror":
        "{n} captures enregistrées dans Vidéos\\Thor Mirror",
    "No picture yet": "Pas encore d'image",
    "Video saved in Videos\\Thor Mirror ({t})": "Vidéo enregistrée dans Vidéos\\Thor Mirror ({t})",
    "Nothing was recorded": "Rien n'a été enregistré",
    "Recording (F10 to stop).": "Enregistrement (F10 pour arrêter).",
    "Recording, one video per screen (F10 to stop).":
        "Enregistrement, une vidéo par écran (F10 pour arrêter).",
    "Screenshot (F9)": "Capture d'écran (F9)",
    "Stop the video (F10)": "Arrêter la vidéo (F10)",
    "Record a video (F10)": "Enregistrer une vidéo (F10)",
    # keyboard as a gamepad, app launcher
    "Keyboard: gamepad (F6 to type again)": "Clavier : manette (F6 pour retaper du texte)",
    "Keyboard: typing": "Clavier : texte",
    "Keyboard: gamepad": "Clavier : manette",
    "Keyboard": "Clavier",
    "Gamepad": "Manette",
    "Typing": "Texte",
    "Gamepad keys": "Touches de la manette",
    "Gamepad keys...": "Touches de la manette...",
    "Click a button, then press the key you want. Esc: cancel.":
        "Clique sur un bouton, puis appuie sur la touche voulue. Échap : annuler.",
    "Press a key...": "Appuie sur une touche...",
    "{key} is used by Thor Mirror: choose another key":
        "{key} est utilisée par Thor Mirror : choisis une autre touche",
    "Done": "Terminé",
    "Reset": "Par défaut",
    "Set them all": "Tout régler à la suite",
    "D-pad up": "Croix haut", "D-pad down": "Croix bas", "D-pad left": "Croix gauche",
    "D-pad right": "Croix droite",
    "Left stick up": "Stick gauche haut", "Left stick down": "Stick gauche bas",
    "Left stick left": "Stick gauche gauche", "Left stick right": "Stick gauche droite",
    "Right stick up": "Stick droit haut", "Right stick down": "Stick droit bas",
    "Right stick left": "Stick droit gauche", "Right stick right": "Stick droit droite",
    "Play with the keyboard as a gamepad (F6)": "Jouer avec le clavier comme une manette (F6)",
    "Open a game or an app of the console (F8)": "Ouvrir un jeu ou une appli de la console (F8)",
    "The keyboard types on the console (with control on).":
        "Le clavier écrit sur la console (avec le contrôle activé).",
    "Keys press the console's gamepad buttons (F6). Turns control on.":
        "Les touches appuient sur les boutons de la manette de la console (F6). Active le contrôle.",
    "Choose which key presses which button": "Choisir quelle touche appuie sur quel bouton",
    "Start mirroring first": "Démarre d'abord le miroir",
    "Opening {name}...": "Ouverture de {name}...",
    "Could not open {name}": "Impossible d'ouvrir {name}",
    "Apps": "Applis",
    "Drag to move the panel": "Glisse pour déplacer le panneau",
    "Open on:": "Ouvrir sur :",
    "More": "Plus",
    "Gamepad: waiting for the control of the console...":
        "Manette : en attente du contrôle de la console...",
    "Refresh rate, sound, control, console screen...":
        "Fréquence, son, contrôle, écran de la console...",
    "Type to search": "Tape pour chercher",
    "Games": "Jeux",
    "All": "Tout",
    "Top screen": "Écran du haut",
    "Reading the console's apps": "Lecture des applis de la console",
    "No game found: try All.": "Aucun jeu trouvé : essaie Tout.",
    "Nothing found.": "Rien trouvé.",
    "No app found.": "Aucune appli trouvée.",
    "Files": "Fichiers",
    "Send files to the console": "Envoyer des fichiers",
    "PC folder": "Dossier du PC",
    "Choose files on the PC: they go into the folder shown below":
        "Choisis des fichiers sur le PC : ils vont dans le dossier affiché en dessous",
    "Files from the console go to Downloads\\Thor Mirror":
        "Les fichiers de la console arrivent dans Téléchargements\\Thor Mirror",
    "Internal storage": "Mémoire interne",
    "SD card": "Carte SD",
    "Parent folder (Backspace)": "Dossier parent (Retour arrière)",
    "Read again (F5)": "Relire (F5)",
    "Reading the console's files": "Lecture des fichiers de la console",
    "Empty folder": "Dossier vide",
    "Cannot read this folder.": "Impossible de lire ce dossier.",
    "Copy to the PC (Downloads\\Thor Mirror)": "Copier sur le PC (Téléchargements\\Thor Mirror)",
    "Click to copy it to the PC": "Clique pour le copier sur le PC",
    "Transfers": "Transferts",
    "Stop all": "Tout arrêter",
    "Stop": "Arrêter",
    "Waiting": "En attente",
    "Done": "Terminé",
    "Stopped": "Arrêté",
    "Failed": "Échec",
    "Sent to the console: {name} ({where})": "Envoyé sur la console : {name} ({where})",
    "Saved on the PC: Downloads\\Thor Mirror\\{name}":
        "Enregistré sur le PC : Téléchargements\\Thor Mirror\\{name}",
    "Transfer failed: {name}": "Échec du transfert : {name}",
    "Send files to the console, get files from it (F12)":
        "Envoyer des fichiers sur la console, en récupérer (F12)",
}

# Help panel, one list per language
HELP = {
    "en": [
        "While mirroring, move the mouse to show the buttons.",
        "",
        "With control on: mouse = touch, right click = Back,",
        "middle click = Home, keyboard = keys of the console.",
        "Ctrl+V pastes the PC's text on the console; what you copy",
        "on the console comes to the PC's clipboard.",
        "",
        "Q  or  1 2 3 4    quality  (control off)",
        "B                 main screen / bottom screen / both",
        "L                 both screens: stacked / side by side / Thor view",
        "R                 console at 60 Hz / 120 Hz  (control off)",
        "O                 console screen: on / dark / off  (control off)",
        "F                 corner info: link, quality, pictures per second",
        "F7  or  T         Thor view: set up the console's buttons  (T: control off)",
        "F9                screenshot   (Videos\\Thor Mirror)",
        "F10               start / stop a video recording (with sound)",
        "F8                apps of the console: open a game",
        "F12               files: send to the console / get from it",
        "F6                keyboard as a gamepad (keys: menu > More settings)",
        "F11 or double click    full screen",
        "Esc               back to the menu",
        "",
        "Colours: green = USB / cool / good, blue = Wi-Fi,",
        "gold = busy or your choice, red = problem.",
        "",
        "A problem? Menu > Report a bug (GitHub), with thor_mirror.log.",
    ],
    "fr": [
        "Pendant le miroir, bouge la souris pour voir les boutons.",
        "",
        "Avec le contrôle : souris = toucher, clic droit = Retour,",
        "clic du milieu = Accueil, clavier = touches de la console.",
        "Ctrl+V colle le texte du PC sur la console ; ce que tu copies",
        "sur la console arrive dans le presse-papiers du PC.",
        "",
        "Q  ou  1 2 3 4    qualité  (contrôle désactivé)",
        "B                 écran du haut / du bas / les deux",
        "L                 les deux : superposés / côte à côte / vue Thor",
        "R                 console à 60 Hz / 120 Hz  (contrôle désactivé)",
        "O                 écran de la console : allumé / sombre / éteint",
        "F                 infos dans le coin : liaison, qualité, images/s",
        "F7  ou  T         vue Thor : régler les boutons de la console",
        "F9                capture d'écran   (Vidéos\\Thor Mirror)",
        "F10               démarrer / arrêter une vidéo (avec le son)",
        "F8                applis de la console : ouvrir un jeu",
        "F12               fichiers : envoyer sur la console / récupérer",
        "F6                clavier comme manette (touches : menu > Plus de réglages)",
        "F11 ou double-clic    plein écran",
        "Échap             retour au menu",
        "",
        "Couleurs : vert = USB / frais / bon, bleu = Wi-Fi,",
        "doré = en cours ou ton choix, rouge = problème.",
        "",
        "Un problème ? Menu > Signaler un bug (GitHub), avec thor_mirror.log.",
    ],
}


def screen_label(mode):
    """Name of a console screen choice (Off is not the same word as for control in French)."""
    return {"en": {"on": "Stays on", "dark": "Dark", "off": "Off"},
            "fr": {"on": "Allumé", "dark": "Sombre", "off": "Éteint"}}[LANG][mode]


def tr(text):
    """The text in the chosen language."""
    if LANG == "fr":
        return FR.get(text, text)
    return text


# ------------------------------------------------- GitHub: bugs, updates ---

REPO = "Akizek/thor-mirror"
ISSUES_URL = f"https://github.com/{REPO}/issues/new/choose"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"


def open_url(url):
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception as exc:
        log(f"Cannot open {url}: {exc}")


def version_tuple(text):
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def latest_version():
    """(version, page, setup download, SHA-256 download) of the newest
    Release on GitHub, or None (no network, no Release yet, private
    repository...). Runs in a background thread at start."""
    import urllib.request
    try:
        request = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/releases/latest",
            headers={"User-Agent": f"ThorMirror/{VERSION}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=6) as answer:
            data = json.load(answer)
        tag = str(data.get("tag_name", ""))
        if tag and version_tuple(tag) > version_tuple(VERSION):
            setup = checksum = None
            for asset in data.get("assets") or []:
                name = str(asset.get("name", ""))
                url = asset.get("browser_download_url")
                if name.startswith("ThorMirror-Setup") and name.endswith(".exe"):
                    setup = (name, url, int(asset.get("size") or 0))
                elif name.startswith("ThorMirror-Setup") and name.endswith(".sha256"):
                    checksum = url
            version = ".".join(str(n) for n in version_tuple(tag))
            return version, data.get("html_url") or RELEASES_URL, setup, checksum
    except Exception as exc:
        log(f"Update check: {exc}")
    return None


def installed_copy():
    """True when this program was installed with ThorMirror-Setup (it can
    then update itself with the next setup)."""
    return FROZEN and os.name == "nt" and os.path.isfile(os.path.join(HERE, "unins000.exe"))


class Updater:
    """Downloads the setup of the new version in the background, checks it
    (size, SHA-256 when the Release has it), then runs it without questions.
    The setup closes Thor Mirror, installs over it (settings are kept) and
    opens the new version."""

    def __init__(self, setup, checksum):
        self.name, self.url, self.size = setup
        self.checksum_url = checksum
        self.state = "downloading"      # downloading, ready, installing, failed
        self.progress = 0.0
        self.error = ""
        self.path = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import hashlib
        import tempfile
        import urllib.request
        headers = {"User-Agent": f"ThorMirror/{VERSION}"}
        try:
            folder = os.path.join(tempfile.gettempdir(), "ThorMirror-update")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, os.path.basename(self.name))
            digest = hashlib.sha256()
            done = 0
            with urllib.request.urlopen(urllib.request.Request(self.url, headers=headers),
                                        timeout=20) as answer, open(path, "wb") as out:
                total = int(answer.headers.get("Content-Length") or self.size or 0)
                while True:
                    chunk = answer.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if total:
                        self.progress = min(1.0, done / total)
            if self.size and done != self.size:
                raise ValueError(f"incomplete download ({done} of {self.size} bytes)")
            if self.checksum_url:
                with urllib.request.urlopen(urllib.request.Request(
                        self.checksum_url, headers=headers), timeout=10) as answer:
                    expected = answer.read().decode("ascii", "replace").split()[0].lower()
                if expected != digest.hexdigest():
                    raise ValueError("the download is damaged (SHA-256 does not match)")
            self.progress = 1.0
            self.path = path
            self.state = "ready"
            log(f"Update downloaded: {path}")
        except Exception as exc:
            log(f"Update download failed: {exc}")
            self.error = str(exc)
            self.state = "failed"

    def install(self):
        """Starts the setup, silent, and returns True: the program must quit."""
        try:
            subprocess.Popen([self.path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                              "/CLOSEAPPLICATIONS"], close_fds=True)
            self.state = "installing"
            return True
        except OSError as exc:
            log(f"Cannot start the setup: {exc}")
            self.error = str(exc)
            self.state = "failed"
            return False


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
    "smooth": "Most fluid. Good for weak Wi-Fi.",
    "balanced": "Fluid and sharp: the best mix.",
    "quality": "Sharp picture.",
    "max": "Sharpest. Best over USB.",
}

# Colour code, the same everywhere: green = USB / cool / good,
# blue = Wi-Fi, gold = busy or your choice, red = problem.
GOOD = (110, 205, 130)
WIFI = (90, 170, 240)
BAD = (235, 95, 85)
QUALITY_COLORS = {
    "smooth": (95, 195, 215),        # light blue: the lightest picture
    "balanced": GOOD,
    "quality": ACCENT,
    "max": (240, 140, 70),           # orange: the heaviest
}
REFRESH_COLORS = {60: GOOD, 120: (240, 140, 70)}
CONSOLE_SCREEN_COLORS = {"on": ACCENT, "dark": (150, 140, 230), "off": (150, 150, 165)}


def fps_color(fps):
    return GOOD if fps >= 45 else (ACCENT if fps >= 20 else BAD)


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


def gradient_rect(surface, rect, top, bottom, radius):
    """A rounded rectangle filled with a vertical gradient."""
    rect = pygame.Rect(rect)
    layer = pygame.Surface(rect.size, pygame.SRCALPHA)
    for row in range(rect.h):
        pygame.draw.line(layer, mix(top, bottom, row / max(1, rect.h - 1)), (0, row),
                         (rect.w, row))
    mask = pygame.Surface(rect.size, pygame.SRCALPHA)
    round_rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=radius)
    layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    surface.blit(layer, rect.topleft)


# ------------------------------------------------- keyboard as a gamepad ---
#
# With "Keyboard: Gamepad", the chosen keys of the PC press the buttons of a
# gamepad on the console (sent as if from the console's own gamepad), and
# move its sticks. Keys are kept by their place on the keyboard (scancode),
# so the default WASD sits under the left hand on QWERTY and AZERTY alike.

# (name, label, Android keycode or None for a stick direction, default scancode)
PAD_ACTIONS = [
    ("up", "D-pad up", 19, 82), ("down", "D-pad down", 20, 81),
    ("left", "D-pad left", 21, 80), ("right", "D-pad right", 22, 79),
    # A, B, X, Y as printed on the AYN Thor (A right, B bottom, X top, Y left):
    # each one sends what the console's own button with that letter sends.
    ("a", "A", 97, 14), ("b", "B", 96, 15), ("x", "X", 100, 13), ("y", "Y", 99, 12),
    ("l1", "L1", 102, 20), ("r1", "R1", 103, 8), ("l2", "L2", 104, 30), ("r2", "R2", 105, 32),
    ("l3", "L3", 106, 6), ("r3", "R3", 107, 16),
    ("start", "Start", 108, 40), ("select", "Select", 109, 43),
    ("ls_up", "Left stick up", None, 26), ("ls_down", "Left stick down", None, 22),
    ("ls_left", "Left stick left", None, 4), ("ls_right", "Left stick right", None, 7),
    ("rs_up", "Right stick up", None, 96), ("rs_down", "Right stick down", None, 90),
    ("rs_left", "Right stick left", None, 92), ("rs_right", "Right stick right", None, 94),
]
PAD_ANDROID_KEYS = {name: code for name, _, code, _ in PAD_ACTIONS}
PAD_DEFAULTS = {name: scan for name, _, _, scan in PAD_ACTIONS}
PAD_LABELS = {name: label for name, label, _, _ in PAD_ACTIONS}
# keys Thor Mirror keeps for itself (they never reach the console)
PAD_RESERVED = (pygame.K_ESCAPE, pygame.K_F6, pygame.K_F7, pygame.K_F8, pygame.K_F9, pygame.K_F10,
                pygame.K_F11, pygame.K_F12)

# Names of keys by scancode (USB HID numbers), as on a QWERTY keyboard
SCAN_NAMES = {**{4 + i: chr(65 + i) for i in range(26)},
              **{30 + i: str((i + 1) % 10) for i in range(10)},
              40: "Enter", 41: "Esc", 42: "Backspace", 43: "Tab", 44: "Space",
              45: "-", 46: "=", 47: "[", 48: "]", 49: "\\", 51: ";", 52: "'", 53: "`",
              54: ",", 55: ".", 56: "/", 57: "Caps Lock",
              79: "Right", 80: "Left", 81: "Down", 82: "Up",
              89: "Num 1", 90: "Num 2", 91: "Num 3", 92: "Num 4", 93: "Num 5",
              94: "Num 6", 95: "Num 7", 96: "Num 8", 97: "Num 9", 98: "Num 0",
              224: "Left Ctrl", 225: "Left Shift", 226: "Left Alt", 228: "Right Ctrl",
              229: "Right Shift", 230: "Right Alt"}
# USB HID scancode -> PC/AT scancode, to ask Windows the name of the key in the
# PC's own keyboard layout (letters and digits move between QWERTY and AZERTY)
_AT_CODES = dict(zip(range(4, 30), (0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22, 0x23, 0x17,
                                    0x24, 0x25, 0x26, 0x32, 0x31, 0x18, 0x19, 0x10, 0x13,
                                    0x1F, 0x14, 0x16, 0x2F, 0x11, 0x2D, 0x15, 0x2C)))
_AT_CODES.update({30 + i: 0x02 + i for i in range(10)})


def scan_name(scancode, learned=None):
    """Name of the key at this place of the keyboard, in the PC's layout."""
    if learned and str(scancode) in learned:
        return learned[str(scancode)]
    if os.name == "nt" and scancode in _AT_CODES:
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(32)
            if ctypes.windll.user32.GetKeyNameTextW(_AT_CODES[scancode] << 16, buf, 32):
                return buf.value.upper()
        except Exception:
            pass
    return SCAN_NAMES.get(scancode, f"#{scancode}")


def read_apps(serial):
    """The device's games and apps with their names and icons, read by the
    console part (thor-mirror-server.jar). Returns ([app], [display ids])."""
    import base64
    import io
    jar = os.path.join(HERE, SERVER_JAR)
    if not os.path.isfile(jar):
        raise RuntimeError("thor-mirror-server.jar is missing")
    adb("-s", serial, "push", jar, SERVER_REMOTE, timeout=30)
    out = adb("-s", serial, "shell",
              f"CLASSPATH={SERVER_REMOTE} app_process / com.thormirror.Apps", timeout=120)
    apps, icons, screens = [], {}, []
    for line in out.splitlines():
        parts = line.rstrip("\r").split("\t")
        if parts[0].startswith("SCREEN "):
            fields = parts[0].split()
            if len(fields) == 3 and fields[2].lstrip("-").isdigit():
                screens.append(int(fields[2]))
        elif parts[0] == "APP" and len(parts) >= 4:
            apps.append({"label": parts[1] or parts[2].split("/")[0], "component": parts[2],
                         "kind": parts[3]})
        elif parts[0] == "ICON" and len(parts) >= 3:
            icons[parts[1]] = parts[2]
        elif parts[0].startswith(("ERR", "INFO")):
            log(f"App list on the device: {line.strip()}")
    bad = 0
    for app in apps:
        data = icons.get(app["component"])
        if data:
            try:
                app["icon"] = pygame.image.load(io.BytesIO(base64.b64decode(data)), "icon.png")
            except Exception as e:
                bad += 1
                if bad <= 3:
                    log(f"App icon of {app['component']} not readable ({len(data)} chars): {e}")
    log(f"App icons: {len(icons)} received, {sum('icon' in a for a in apps)} shown")
    # the same app can have two entries: keep one
    seen, unique = set(), []
    for app in apps:
        if app["component"] not in seen:
            seen.add(app["component"])
            unique.append(app)
    log(f"Apps on the device: {len(unique)} ({sum(a['kind'] == 'game' for a in unique)} games)")
    return unique, screens or [0]


# ------------------------------------------------------ smooth shapes ---
#
# pygame draws rounded corners and circles with hard, stair-step edges.
# These draw the same shapes with soft (anti-aliased) edges: the straight
# parts are plain rectangles, the round parts come from small pictures
# drawn four times bigger and scaled down, kept in a cache.

_SHAPES = {}
SMOOTH = 4


def _cached(key, make):
    shape = _SHAPES.get(key)
    if shape is None:
        if len(_SHAPES) > 600:
            _SHAPES.clear()
        shape = _SHAPES[key] = make()
    return shape


def _disc(radius, rgba, width=0):
    """A smooth circle (or ring) of this radius, on a (2r x 2r) surface."""
    def make():
        size = 2 * radius
        big = pygame.Surface((size * SMOOTH, size * SMOOTH), pygame.SRCALPHA)
        center = (size * SMOOTH / 2, size * SMOOTH / 2)
        pygame.draw.circle(big, (*rgba[:3], 255), center, radius * SMOOTH)
        if width and width < radius:
            pygame.draw.circle(big, (0, 0, 0, 0), center, (radius - width) * SMOOTH)
        disc = pygame.transform.smoothscale(big, (size, size))
        if rgba[3] < 255:
            disc.fill((255, 255, 255, rgba[3]), special_flags=pygame.BLEND_RGBA_MULT)
        return disc
    return _cached(("disc", radius, rgba, width), make)


def _rgba(color):
    color = tuple(int(c) for c in color)
    if len(color) == 3:
        return (*color, 255)
    # nearby see-through levels share one cached picture (fades animate them)
    return (*color[:3], 255 if color[3] >= 253 else color[3] & ~3)


def aa_circle(surface, color, center, radius, width=0):
    """pygame.draw.circle with soft edges."""
    radius = int(round(radius))
    if radius < 1:
        return
    rgba = _rgba(color)
    disc = _disc(radius, rgba, int(width))
    surface.blit(disc, (int(round(center[0])) - radius, int(round(center[1])) - radius))


def round_rect(surface, color, rect, width=0, border_radius=0):
    """pygame.draw.rect(..., border_radius=r) with soft round corners."""
    rect = pygame.Rect(rect)
    if rect.w <= 0 or rect.h <= 0:
        return rect
    r = int(min(border_radius, rect.w // 2, rect.h // 2))
    if r < 2:
        return pygame.draw.rect(surface, color, rect, width, border_radius=max(0, r))
    rgba = _rgba(color)
    width = int(width)
    x, y, w, h = rect
    disc = _disc(r, rgba, width)
    corners = ((0, 0, x, y), (r, 0, x + w - r, y), (0, r, x, y + h - r),
               (r, r, x + w - r, y + h - r))
    for sx, sy, dx, dy in corners:
        surface.blit(disc, (dx, dy), (sx, sy, r, r))
    if width <= 0 or width >= r:
        if w > 2 * r:
            pygame.draw.rect(surface, rgba, (x + r, y, w - 2 * r, r))
            pygame.draw.rect(surface, rgba, (x + r, y + h - r, w - 2 * r, r))
        if h > 2 * r:
            pygame.draw.rect(surface, rgba, (x, y + r, w, h - 2 * r))
    else:
        if w > 2 * r:
            pygame.draw.rect(surface, rgba, (x + r, y, w - 2 * r, width))
            pygame.draw.rect(surface, rgba, (x + r, y + h - width, w - 2 * r, width))
        if h > 2 * r:
            pygame.draw.rect(surface, rgba, (x, y + r, width, h - 2 * r))
            pygame.draw.rect(surface, rgba, (x + w - width, y + r, width, h - 2 * r))
    return rect


# ---------------------------------------------------------------- icons ---
#
# Small line icons (Wi-Fi, USB, play, camera...), drawn by the program
# itself: no picture files, nothing under copyright. Each one is drawn four
# times bigger on a 24 x 24 grid, then scaled down smoothly, which gives
# clean, anti-aliased edges. Kept in a cache by name, size and colour.

ICON_CACHE = {}


def _icon_paint(name, s, color):
    """Draws one icon on a transparent surface of s x s pixels (s = 4 x size)."""
    surf = pygame.Surface((s, s), pygame.SRCALPHA)
    k = s / 24.0
    w = max(2, int(round(2.0 * k)))           # stroke width
    c = (*color, 255)

    def p(x, y):
        return (x * k, y * k)

    def dot(x, y, r=None):
        pygame.draw.circle(surf, c, p(x, y), (r * k) if r else w / 2)

    def line(*points, closed=False):
        pts = [p(x, y) for x, y in points]
        if closed:
            pts.append(pts[0])
        for a, b in zip(pts, pts[1:]):
            pygame.draw.line(surf, c, a, b, w)
        for a in pts:                          # round ends and joins
            pygame.draw.circle(surf, c, a, w / 2)

    def arc(cx, cy, r, start, end, steps=24):
        import math
        pts = []
        for i in range(steps + 1):
            a = math.radians(start + (end - start) * i / steps)
            pts.append((cx + r * math.cos(a), cy - r * math.sin(a)))
        line(*pts)

    def ring(cx, cy, r):
        pygame.draw.circle(surf, c, p(cx, cy), r * k, w)

    def rrect(x, y, rw, rh, radius, fill=False):
        rect = pygame.Rect(int(x * k), int(y * k), int(rw * k), int(rh * k))
        pygame.draw.rect(surf, c, rect, 0 if fill else w, border_radius=int(radius * k))

    def erase_circle(cx, cy, r):
        pygame.draw.circle(surf, (0, 0, 0, 0), p(cx, cy), r * k)

    if name == "play":
        pts = [p(7, 4.5), p(7, 19.5), p(19.5, 12)]
        pygame.draw.polygon(surf, c, pts)
        line((7, 4.5), (7, 19.5), (19.5, 12), closed=True)
    elif name == "wifi":
        arc(12, 19.5, 5, 45, 135)
        arc(12, 19.5, 10, 45, 135)
        arc(12, 19.5, 15, 47, 133)
        dot(12, 19.5, 1.6)
    elif name == "usb":
        line((12, 4), (12, 18))
        pygame.draw.polygon(surf, c, [p(12, 1.5), p(9.3, 5.5), p(14.7, 5.5)])
        dot(12, 19.6, 2.3)
        line((12, 15), (6.5, 11.5), (6.5, 8.5))
        rrect(5, 6, 3, 3, 0.5, fill=True)
        line((12, 12.5), (17.5, 9.5), (17.5, 7.5))
        dot(17.5, 6.5, 1.7)
    elif name == "screens":                     # two screens, one over the other
        rrect(3, 2.5, 18, 10, 2)
        rrect(5, 14.5, 14, 7.5, 2)
    elif name == "folder":
        line((3, 7), (3, 18.5), (21, 18.5), (21, 8.5), (12, 8.5), (10, 5.5), (3, 5.5),
             closed=True)
    elif name == "help":
        ring(12, 12, 9.5)
        arc(12, 9.5, 2.8, 160, -50, 16)
        line((13.8, 11.6), (12, 13), (12, 14))
        dot(12, 17.2, 1.2)
    elif name == "bug":
        rrect(8, 8, 8, 12, 4)
        line((12, 11), (12, 20))
        line((9, 5.5), (10.5, 8))
        line((15, 5.5), (13.5, 8))
        line((3.5, 13), (8, 13))
        line((16, 13), (20.5, 13))
        line((4.5, 8), (8, 10))
        line((19.5, 8), (16, 10))
        line((4.5, 19), (8, 17))
        line((19.5, 19), (16, 17))
    elif name == "camera":
        line((3, 8), (7.5, 8), (9.5, 5), (14.5, 5), (16.5, 8), (21, 8), (21, 19), (3, 19),
             closed=True)
        ring(12, 13, 3.6)
    elif name == "record":
        dot(12, 12, 7)
    elif name == "stop":
        rrect(6, 6, 12, 12, 2.5, fill=True)
    elif name == "download":
        line((12, 3.5), (12, 15))
        line((7, 10.5), (12, 15.5), (17, 10.5))
        line((4, 15.5), (4, 20), (20, 20), (20, 15.5))
    elif name == "upload":
        line((12, 15.5), (12, 4))
        line((7, 8.5), (12, 3.5), (17, 8.5))
        line((4, 15.5), (4, 20), (20, 20), (20, 15.5))
    elif name == "up":
        line((6, 14.5), (12, 8.5), (18, 14.5))
    elif name == "file":
        line((6, 3), (14, 3), (19, 8), (19, 21), (6, 21), closed=True)
        line((14, 3), (14, 8), (19, 8))
    elif name == "sliders":
        line((4, 7), (20, 7))
        line((4, 12), (20, 12))
        line((4, 17), (20, 17))
        dot(9, 7, 2.6)
        dot(15, 12, 2.6)
        dot(7.5, 17, 2.6)
    elif name == "chevron":
        line((6, 9.5), (12, 15.5), (18, 9.5))
    elif name == "sound":
        pygame.draw.polygon(surf, c, [p(3, 9), p(7, 9), p(12, 4.5), p(12, 19.5), p(7, 15),
                                      p(3, 15)])
        arc(13, 12, 3.5, -50, 50, 12)
        arc(13, 12, 7.5, -50, 50, 16)
    elif name == "pointer":
        pts = [(5, 3), (5, 19), (9.5, 15), (12.5, 21), (15, 20), (12, 14), (18, 14)]
        line(*pts, closed=True)
    elif name == "moon":
        dot(11.5, 12.5, 8.5)
        erase_circle(16, 8.5, 7)
    elif name == "pulse":
        line((2.5, 12), (7, 12), (9.5, 5.5), (14, 18.5), (16.5, 12), (21.5, 12))
    elif name == "search":
        ring(10.5, 10.5, 6.5)
        line((15.5, 15.5), (20.5, 20.5))
    elif name == "alert":
        line((12, 3.5), (21.5, 20), (2.5, 20), closed=True)
        line((12, 9.5), (12, 14))
        dot(12, 17, 1.2)
    elif name == "update":
        arc(12, 12, 8, 70, 330, 28)
        pygame.draw.polygon(surf, c, [p(16.2, 2.8), p(16.8, 9.5), p(10.8, 6.8)])
    elif name == "check":
        line((5, 12.5), (10, 17.5), (19.5, 7))
    elif name == "fullscreen":
        line((3.5, 9), (3.5, 3.5), (9, 3.5))
        line((15, 3.5), (20.5, 3.5), (20.5, 9))
        line((20.5, 15), (20.5, 20.5), (15, 20.5))
        line((9, 20.5), (3.5, 20.5), (3.5, 15))
    elif name == "menu":
        line((4, 7), (20, 7))
        line((4, 12), (20, 12))
        line((4, 17), (20, 17))
    elif name == "gamepad":
        line((7, 7.5), (17, 7.5), (21, 15.5), (19.5, 19), (16, 18), (14, 15), (10, 15),
             (8, 18), (4.5, 19), (3, 15.5), closed=True)
        line((7.5, 10), (7.5, 13))
        line((6, 11.5), (9, 11.5))
        dot(15.5, 10.5, 1.2)
        dot(17.5, 12.5, 1.2)
    elif name == "grid":
        for gx in (4, 13.5):
            for gy in (4, 13.5):
                rrect(gx, gy, 6.5, 6.5, 1.8)
    elif name == "close":
        line((6, 6), (18, 18))
        line((18, 6), (6, 18))
    elif name == "info":
        ring(12, 12, 9.5)
        line((12, 11), (12, 17))
        dot(12, 7.6, 1.3)
    return surf


def icon(name, size, color=(255, 255, 255)):
    """The icon as a surface of size x size pixels."""
    size = max(8, int(size))
    key = (name, size, tuple(color))
    surf = ICON_CACHE.get(key)
    if surf is None:
        big = _icon_paint(name, size * 4, tuple(color))
        surf = pygame.transform.smoothscale(big, (size, size))
        ICON_CACHE[key] = surf
    return surf


def blit_icon(surface, name, center, size, color=(255, 255, 255), alpha=255):
    surf = icon(name, size, color)
    if alpha < 255:
        surf = surf.copy()
        surf.set_alpha(alpha)
    surface.blit(surf, surf.get_rect(center=(int(center[0]), int(center[1]))))


class Button:
    def __init__(self, rect, text, action, selected=False, kind="normal", enabled=True,
                 dot=None, key=None, icon=None, tip=None):
        self.dot = dot              # a small colour-code dot before the text
        self.icon = icon            # name of a line icon before the text
        self.tip = tip              # help text shown when the mouse rests on it
        self.menu = None            # opens this list (toolbar): drawn with an arrow
        self.rect = pygame.Rect(rect)
        self.text = text
        self.action = action
        self.selected = selected
        self.kind = kind            # "normal", "go" or "small"
        self.enabled = enabled
        # The same button from one frame to the next (its text can change:
        # "Quality: Smooth" -> "Quality: Balanced"), for its animations.
        self.key = key or text.split(":")[0]

    def draw_hero(self, surface, font, hover, anim, ripples, held):
        """The big buttons of the menu (Start, Connect without a cable):
        a gradient, a soft glow, an icon, and a shine that sweeps across."""
        h = anim.go(("hover", self.key), 1.0 if hover else 0.0, 14)
        press = anim.go(("press", self.key), 1.0 if (hover and held) else 0.0, 30)
        if self.kind == "hero":
            top, bottom, glow_color = (82, 206, 128), (34, 140, 82), (70, 200, 120)
        else:
            top, bottom, glow_color = (96, 176, 246), (46, 112, 200), (90, 170, 240)
        if not self.enabled:
            top, bottom = (60, 60, 70), (44, 44, 52)
        top = mix(top, (255, 255, 255), 0.12 * h)
        rect = self.rect.inflate(-int(self.rect.w * 0.02 * press), -int(self.rect.h * 0.06 * press))
        rect.y += int(2 * press)
        radius = min(18, rect.h // 2)
        # glow under the button, stronger on hover
        glow = pygame.Surface((rect.w + 12, rect.h + 12), pygame.SRCALPHA)
        round_rect(glow, (*glow_color, int(10 + 45 * h)), glow.get_rect(),
                         border_radius=radius + 6)
        surface.blit(glow, (rect.x - 6, rect.y - 3))
        gradient_rect(surface, rect, top, bottom, radius)
        # light line along the top edge
        round_rect(surface, mix(top, (255, 255, 255), 0.45),
                         (rect.x + radius, rect.y + 1, rect.w - 2 * radius, 2), border_radius=1)
        # a shine that sweeps across every few seconds
        now = time.monotonic()
        phase = (now % 3.2) / 1.1
        if phase < 1 and self.enabled:
            shine = pygame.Surface((rect.h, rect.h), pygame.SRCALPHA)
            for i in range(rect.h):
                a = int(55 * (1 - abs(i - rect.h / 2) / (rect.h / 2)))
                pygame.draw.line(shine, (255, 255, 255, a), (i, 0), (i, rect.h))
            clip = surface.get_clip()
            surface.set_clip(rect.inflate(-6, -6))
            surface.blit(shine, (rect.x - rect.h + int((rect.w + rect.h) * ease(phase)), rect.y))
            surface.set_clip(clip)
        anim.moving = True
        # icon + text
        label = font.render(self.text, True, (255, 255, 255))
        icon = rect.h * 0.30
        total = label.get_width() + icon * 2.2
        left = rect.centerx - total / 2
        cy = rect.centery
        name = self.icon or ("play" if self.kind == "hero" else "wifi")
        size = int(icon * (2.0 if self.kind == "hero" else 1.7))
        blit_icon(surface, name, (left + icon * 0.8 + 1, cy + 2), size, (0, 0, 0), 60)
        blit_icon(surface, name, (left + icon * 0.8, cy), size)
        shadow = font.render(self.text, True, (0, 0, 0))
        shadow.set_alpha(70)
        surface.blit(shadow, (left + icon * 2.2 + 1, cy - label.get_height() // 2 + 2))
        surface.blit(label, (left + icon * 2.2, cy - label.get_height() // 2))
        for key, pos, start in ripples:
            if key != self.key:
                continue
            progress = (now - start) / 0.45
            if 0 <= progress < 1:
                layer = pygame.Surface(rect.size, pygame.SRCALPHA)
                aa_circle(layer, (255, 255, 255, int(70 * (1 - progress))),
                                   (pos[0] - rect.x, pos[1] - rect.y),
                                   int(rect.w * (0.1 + 0.9 * ease(progress))))
                mask = pygame.Surface(rect.size, pygame.SRCALPHA)
                round_rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=radius)
                layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
                surface.blit(layer, rect.topleft)

    def draw(self, surface, font, mouse, anim=None, ripples=(), held=False):
        hover = self.enabled and self.rect.collidepoint(mouse)
        if anim is None:
            anim = Anim()
        if self.kind in ("hero", "hero2"):
            self.draw_hero(surface, font, hover, anim, ripples, held)
            return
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
            round_rect(shadow, (0, 0, 0, int(70 * h * (1 - press))),
                             shadow.get_rect(), border_radius=14)
            surface.blit(shadow, (rect.x - 4, rect.y - 1))
        round_rect(surface, color, rect, border_radius=10)
        if sel > 0.02 or h > 0.02:
            edge = mix(color, (255, 255, 255), 0.25)
            round_rect(surface, edge, rect, width=1, border_radius=10)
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
            aa_circle(layer, (255, 255, 255, int(70 * (1 - progress))),
                               (pos[0] - rect.x, pos[1] - rect.y), radius)
            mask = pygame.Surface(rect.size, pygame.SRCALPHA)
            round_rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=10)
            layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
            surface.blit(layer, rect.topleft)
            anim.moving = True
        text = self.text
        icon_size = int(min(22, rect.h * 0.5))
        room = rect.w - 12 - (16 if self.dot else 0) - (14 if self.menu else 0) \
            - (icon_size + 8 if self.icon else 0)
        if text and font.size(text)[0] > room:
            while len(text) > 1 and font.size(text + "...")[0] > room:
                text = text[:-1]
            text = text.rstrip() + "..."
        label = font.render(text, True, text_color)
        center_x = rect.centerx
        if self.menu:
            center_x -= 7
            ax, ay = rect.right - 15, rect.centery
            if self.selected:                       # open: arrow up
                points = [(ax - 4, ay + 2), (ax + 4, ay + 2), (ax, ay - 3)]
            else:
                points = [(ax - 4, ay - 2), (ax + 4, ay - 2), (ax, ay + 3)]
            pygame.draw.polygon(surface, text_color, points)
        if self.icon and not text:
            blit_icon(surface, self.icon, (center_x, rect.centery), icon_size,
                      self.dot or text_color)
        elif self.icon:
            total = label.get_width() + icon_size + 8
            left = center_x - total // 2
            blit_icon(surface, self.icon, (left + icon_size / 2, rect.centery), icon_size,
                      self.dot if (self.dot and self.enabled) else text_color)
            surface.blit(label, label.get_rect(midleft=(left + icon_size + 8, rect.centery)))
        elif self.dot and self.enabled:
            total = label.get_width() + 16
            left = center_x - total // 2
            aa_circle(surface, self.dot, (left + 5, rect.centery), 5)
            surface.blit(label, label.get_rect(midleft=(left + 16, rect.centery)))
        else:
            surface.blit(label, label.get_rect(center=(center_x, rect.centery)))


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
        global LANG
        LANG = self.settings.get("lang", "en") if self.settings.get("lang") in ("en", "fr") \
            else "en"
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
        # The console's refresh rate while mirroring: 60 Hz (cooler, default)
        # or 120 Hz. The console's own setting comes back at the end.
        self.face_mode = self.settings.get("face_buttons", "xbox")
        if self.face_mode not in FACE_MODES:
            self.face_mode = "xbox"
        self.refresh = self.settings.get("refresh", 60)
        if self.refresh not in (60, 120):
            self.refresh = 60
        self.cool_on = None             # (serial, Hz) set on the console now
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
        self.usb_waiting = None         # a console on USB not allowed yet
        self.last_deep_search = 0.0     # last network scan for the console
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
        self.dropdown = None            # (toolbar list open, since when)
        self.pair_qr = self.pair_code = None
        self.pair_qr_image = None
        self.pair_fields = {"code": "", "addr": ""}
        self.pair_focus = "code"
        self.pair_found = None
        self.show_qr = False
        self.home_since = time.monotonic()  # the menu slides in
        self.home_map = (1.0, 0, 0)     # menu page: scale and position
        self.home_height = 900
        self.update = None              # (version, page, setup, sha) of a newer Release
        self.wifi_found = None          # (serial, model) of the console on Wi-Fi
        self.models = {}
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
        self.tips = []                  # (place, help text) shown on mouse rest
        self.tip_since = None
        self.show_more = bool(self.settings.get("show_more", False))
        self.updater = None             # download of a new version
        self.recording = False          # video recording running (F10)
        self.record_since = 0.0
        self.flash_since = 0.0          # white flash of a screenshot
        self.record_audio_retry = 0.0
        # keyboard as a gamepad
        self.pad_mode = bool(self.settings.get("pad_mode", False))
        self.pad_keys = dict(PAD_DEFAULTS)
        saved_keys = self.settings.get("pad_keys")
        if isinstance(saved_keys, dict) and saved_keys \
                and all(isinstance(v, str) for v in saved_keys.values()):
            # up to 0.10.0, "Set up buttons" saved its codes under "pad_keys" too
            # (and the gamepad keys then wrote over them): move them to their own place
            self.settings.setdefault("thor_buttons", saved_keys)
            saved_keys = None
        if isinstance(saved_keys, dict):
            for name, scan in saved_keys.items():
                if name in PAD_DEFAULTS and isinstance(scan, int):
                    self.pad_keys[name] = scan
        self.pad_names = dict(self.settings.get("pad_names") or {})
        self.pad_down = set()
        self.pad_logged = 0
        self.pad_device = None          # (path, info) of the console's own gamepad
        self.pad_device_serial = None
        self.pad_device_busy = False
        self.pad_device_open = None     # the companion that has it open
        self.pad_setup = None           # the gamepad keys panel, when open
        # app launcher
        self.apps_open = False
        self.apps = []
        self.apps_serial = None
        self.apps_screens = [0]
        self.apps_loading = False
        self.apps_error = ""
        self.apps_query = ""
        self.apps_scroll = 0.0
        self.apps_tab = self.settings.get("apps_tab", "games")
        if self.apps_tab not in ("games", "all"):
            self.apps_tab = "games"
        self.apps_target = 1 if self.settings.get("apps_screen") == 1 else 0
        self.apps_pos = None            # where the panel was dragged
        self.apps_drag = None
        self.apps_header = pygame.Rect(0, 0, 0, 0)
        # file transfer panel (F12)
        self.files_open = False
        self.files_path = CONSOLE_DOWNLOADS
        self.files_ask = None
        self.files_entries = []
        self.files_places = []
        self.files_listed = None        # (serial, folder) of the list shown
        self.files_loading = False
        self.files_error = ""
        self.files_scroll = 0.0
        self.transfers = Transfers(lambda: setattr(self, "dirty", True))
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
        # Segoe UI Semibold reads better than the thin regular weight on
        # dark backgrounds; Arial where it is missing.
        names = "segoeuisemibold,segoeui,arial"
        self.title_font = pygame.font.SysFont("segoeuibold,segoeui,arial", 36, bold=True)
        self.font = pygame.font.SysFont(names, 23)
        self.small = pygame.font.SysFont(names, 19)
        threading.Thread(target=self._watch_usb, daemon=True).start()
        threading.Thread(target=self._check_update, daemon=True).start()
        if self.state == "mirror":
            self.toast("Move the mouse for the buttons. Esc: back to the menu.", 4)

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
                    sound=self.sound, control=self.control, show_more=self.show_more,
                    pad_mode=self.pad_mode, pad_keys=self.pad_keys, pad_names=self.pad_names,
                    console_screen=self.console_screen, refresh=self.refresh, lang=LANG,
                    face_buttons=self.face_mode,
                    sizes={k: list(v) for k, v in self.known_sizes.items()})
        data.pop("show_fps", None)
        data.pop("screen_off", None)
        data.pop("cool", None)
        if not self.fullscreen:
            data["window"] = list(self.window.get_size())
        self.settings = data
        save_settings(data)

    def toast(self, text, seconds=2.5):
        """A short message in the corner indicator: it never covers the picture
        for long and never blocks anything."""
        text = tr(text)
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
        """Background thread: checks every 2 s whether the device is on USB.
        On the menu without USB, it also looks for the console on Wi-Fi and
        connects to a paired one by itself (no code needed again)."""
        adb("start-server", timeout=15)
        last_wifi = 0.0
        while True:
            usb = find_usb(self.args.serial)
            waiting = None if usb else usb_waiting()
            if waiting != self.usb_waiting:
                self.usb_waiting = waiting
                self.dirty = True
            if usb != self.usb or not self.usb_checked:
                self.usb = usb
                self.usb_checked = True
                if self.state == "home":
                    self.dirty = True
            if self.state == "home" and not usb and time.monotonic() - last_wifi > 5:
                last_wifi = time.monotonic()
                found = self._look_on_wifi()
                if found != self.wifi_found:
                    self.wifi_found = found
                    self.dirty = True
            elif usb and self.wifi_found:
                self.wifi_found = None
            time.sleep(2)

    def _look_on_wifi(self):
        """(serial or address, model or None) of the console on Wi-Fi, or None."""
        serial = None
        for candidate, state in list_devices():
            if state == "device" and is_network_serial(candidate):
                serial = candidate
                break
        if serial is None:
            # the quick ways every few seconds; the deep search (a few
            # seconds of network scan) at most once a minute
            deep = time.monotonic() - self.last_deep_search > 60
            if deep:
                self.last_deep_search = time.monotonic()
            serial = connect_wifi(self.args.ip, deep=deep)
        if serial is None:
            return None
        model = self.models.get(serial)
        if model is None:
            model = adb("-s", serial, "shell", "getprop ro.product.model", timeout=5).strip()
            model = model if model and "error" not in model.lower() else ""
            self.models[serial] = model
        return serial, model

    def _check_update(self):
        """Background: is there a newer version on GitHub?"""
        found = latest_version()
        if found:
            log(f"New version on GitHub: {found[0]}")
            self.update = found
            self.dirty = True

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
            self.status = "Looking for the console on the Wi-Fi..."
            self.dirty = True
            target = connect_wifi(args.ip, deep=True, ports=True)
            if target:
                self.status = ""
                save_console_id(target)
                self.set_stage("prepare")
                self.pending = (target, "wifi", self.plan_for(target, choice), choice)
                return
            self.status = ("Console not found. Turn on Wireless debugging on the console "
                           "(same Wi-Fi as the PC), or plug it in by USB.")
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

    def set_refresh(self, hz):
        if hz == self.refresh:
            return
        self.refresh = hz
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.toast(tr("Console: {hz} Hz").format(hz=hz))

    def next_refresh(self):
        self.set_refresh(120 if self.refresh == 60 else 60)

    def _cool_work(self, serial, hz):
        """Background: sets the console's refresh rate (60 or 120 Hz), or puts
        its own setting back (hz None). Its own values are kept in
        settings.json first, so they come back even after a crash (at the
        next connection)."""
        try:
            saved = self.settings.get("refresh_restore")
            if hz:
                if not saved:
                    saved = read_refresh(serial)
                    self.settings["refresh_restore"] = saved
                    save_settings(self.settings)
                if hz == 60:
                    write_refresh(serial, {key: "60.0" for key in REFRESH_KEYS})
                else:
                    write_refresh(serial, {"peak_refresh_rate": "120.0",
                                           "min_refresh_rate": saved.get("min_refresh_rate")})
                self.cool_on = (serial, hz)
                log(f"Console refresh rate: {hz} Hz (its own: {saved})")
            else:
                if saved:
                    write_refresh(serial, saved)
                    log(f"Console refresh rate back to {saved}")
                self.settings.pop("refresh_restore", None)
                save_settings(self.settings)
                self.cool_on = None
        except Exception as exc:
            log(f"Console refresh rate: {exc}")
        finally:
            self.cool_busy = False

    def sync_cool(self):
        """Main loop: the console's refresh rate follows the choice."""
        if self.cool_busy or not self.serial or self.state != "mirror" \
                or self.need_connect or self.connecting:
            return
        if self.cool_on == (self.serial, self.refresh):
            return
        self.cool_busy = True
        threading.Thread(target=self._cool_work, args=(self.serial, self.refresh),
                         daemon=True).start()

    def uncool_now(self, wait=False):
        """End of mirroring: the console's own refresh rate comes back."""
        if not self.cool_on and not self.settings.get("refresh_restore"):
            return
        serial = self.serial or (self.cool_on[0] if self.cool_on else None)
        if not serial:
            return
        if wait:
            self._cool_work(serial, None)
        else:
            self.cool_busy = True
            threading.Thread(target=self._cool_work, args=(serial, None), daemon=True).start()

    def companion_wanted(self):
        return self.sound != "console" or self.control or self.console_screen != "on" \
            or (bool(self.views) and self.is_recording())

    def record_sound(self, data):
        """Companion thread: the console's sound goes into the videos being recorded."""
        for view in self.views:
            recorder = view.recorder
            if recorder is not None:
                recorder.feed_audio(data)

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
            if self.record_sound not in current.audio_listeners:
                current.audio_listeners.append(self.record_sound)
            if self.is_recording() and not current.has_audio and not current.audio_busy \
                    and not current.failed and time.monotonic() > self.record_audio_retry:
                self.record_audio_retry = time.monotonic() + 15
                threading.Thread(target=current.open_record_audio, daemon=True).start()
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
                  off=self.console_screen, record=self.is_recording()):
            try:
                self.companion_ready = Companion(serial, sound, control, off, record).start()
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
        self.pad_release_all()
        self.apps_open = False
        self.files_open = False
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
                    lines.append(f"{tr(name)}: {size}")
                    log(f"{name}: {size} (id {screen_id})")
                self.info_lines = lines or ["No screen found."]
            finally:
                self.busy = ""
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def start_update(self):
        if self.update and self.update[2] and (self.updater is None
                                               or self.updater.state == "failed"):
            log(f"Updating to {self.update[0]}")
            self.updater = Updater(self.update[2], self.update[3])

    def check_updater(self):
        """Main loop: the new version is downloaded -> run its setup and quit."""
        upd = self.updater
        if upd and upd.state == "ready":
            self.dirty = True
            return not upd.install()
        if upd and upd.state == "downloading":
            self.dirty = True
        return True

    # -- keyboard as a gamepad (F6) ------------------------------------------

    def pad_by_scan(self):
        return {scan: name for name, scan in self.pad_keys.items()}

    def set_pad_mode(self, on):
        if on == self.pad_mode:
            return
        self.pad_release_all()
        self.pad_mode = on
        if on and self.serial and not self.pad_device_busy \
                and self.pad_device_serial != self.serial:
            self.find_pad_device()
        if on and not self.control:
            self.set_control(True)          # the gamepad goes through control
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.toast("Keyboard: gamepad (F6 to type again)" if on else "Keyboard: typing")

    def pad_press(self, name, down):
        if down == (name in self.pad_down):
            return                          # held: no repeats
        if down:
            self.pad_down.add(name)
        else:
            self.pad_down.discard(name)
        companion = self.companion
        if not self.controlling():
            return
        if self.pad_device and self.pad_device_serial == self.serial:
            events = self.pad_events(name, down)
            if events is not None:
                if self.pad_device_open is not companion:
                    companion.evdev_open(self.pad_device[0])
                    self.pad_device_open = companion
                if events:
                    companion.evdev(events)
                return
        elif not self.pad_device_busy and self.pad_device_serial != self.serial:
            self.find_pad_device()
        code = PAD_ANDROID_KEYS.get(name)
        if code is not None:
            companion.pad_key(0 if down else 1, self.key_screen(), code)
        if code is None or name in ("l2", "r2"):
            companion.pad_axes(self.key_screen(), self.pad_axes())

    def find_pad_device(self):
        """Background: the console's gamepad device, to press its buttons for real."""
        self.pad_device_busy = True
        serial = self.serial

        def work():
            try:
                found = find_gamepad(serial)
                self.pad_device = found
                log(f"Gamepad: console pad {found[0] if found else 'not found'}"
                    + (f", keys {sorted(found[1]['codes'])}, axes {sorted(found[1]['ranges'])}"
                       if found else ""))
            except Exception as exc:
                log(f"Gamepad: {exc}")
                self.pad_device = None
            finally:
                self.pad_device_serial = serial
                self.pad_device_busy = False
        threading.Thread(target=work, daemon=True).start()

    def pad_events(self, name, down):
        """Linux input events for this gamepad change, or None when the console's
        pad cannot do it (then it is sent as an Android key instead)."""
        info = self.pad_device[1]
        codes, ranges = info["codes"], info["ranges"]
        held = self.pad_down

        def axis(axis_name, amount):
            low, high = ranges[axis_name]
            middle = (low + high) / 2
            return (3, EVDEV_ABS[axis_name], int(round(middle + amount * (high - middle)
                                                       if amount >= 0
                                                       else middle + amount * (middle - low))))

        def trigger(axis_name, on):
            low, high = ranges[axis_name]
            return (3, EVDEV_ABS[axis_name], high if on else low)
        evdev_keys = PAD_EVDEV_STANDARD if self.face_mode == "standard" else PAD_EVDEV_KEYS
        if name in evdev_keys:
            code = evdev_keys[name]
            return [(1, code, 1 if down else 0)] if code in codes else None
        if name in ("up", "down", "left", "right"):
            if "ABS_HAT0X" in ranges and "ABS_HAT0Y" in ranges:
                x = ("right" in held) - ("left" in held)
                y = ("down" in held) - ("up" in held)
                return [(3, 16, x), (3, 17, y)]
            code = {"up": 0x220, "down": 0x221, "left": 0x222, "right": 0x223}[name]
            return [(1, code, 1 if down else 0)] if code in codes else None
        if name in ("l2", "r2"):
            right_rx = info.get("right_rx", False)
            axis_name = ("ABS_Z" if right_rx else "ABS_BRAKE") if name == "l2" else \
                ("ABS_RZ" if right_rx else "ABS_GAS")
            events = []
            if axis_name in ranges:
                events.append(trigger(axis_name, down))
            code = 0x138 if name == "l2" else 0x139
            if code in codes:
                events.append((1, code, 1 if down else 0))
            return events or None
        lx, ly, rx, ry, _, _ = self.pad_axes()
        if name.startswith("ls_"):
            if "ABS_X" not in ranges or "ABS_Y" not in ranges:
                return None
            return [axis("ABS_X", lx), axis("ABS_Y", ly)]
        right = ("ABS_RX", "ABS_RY") if info.get("right_rx") else ("ABS_Z", "ABS_RZ")
        if right[0] not in ranges or right[1] not in ranges:
            return None
        return [axis(right[0], rx), axis(right[1], ry)]

    def pad_axes(self):
        held = self.pad_down

        def stick(prefix):
            x = (f"{prefix}_right" in held) - (f"{prefix}_left" in held)
            y = (f"{prefix}_down" in held) - (f"{prefix}_up" in held)
            if x and y:
                x, y = x * 0.7071, y * 0.7071
            return float(x), float(y)
        lx, ly = stick("ls")
        rx, ry = stick("rs")
        return (lx, ly, rx, ry, 1.0 if "l2" in held else 0.0, 1.0 if "r2" in held else 0.0)

    def pad_release_all(self):
        for name in list(self.pad_down):
            self.pad_press(name, False)
        self.pad_down.clear()

    def open_pad_setup(self):
        self.pad_setup = {"wait": None}
        self.dropdown = None
        self.dirty = True

    def pad_setup_key(self, event):
        wait = self.pad_setup["wait"]
        if wait is None:
            if event.key == pygame.K_ESCAPE:
                self.close_pad_setup()
            return
        if event.key == pygame.K_ESCAPE:
            self.pad_setup["wait"] = None
        elif event.key in PAD_RESERVED:
            self.toast(tr("{key} is used by Thor Mirror: choose another key").format(
                key=pygame.key.name(event.key).upper()), 3)
        else:
            scan = event.scancode
            old = self.pad_keys.get(wait)
            for name, other in self.pad_keys.items():
                if other == scan and name != wait:
                    self.pad_keys[name] = old   # the two swap their keys
            self.pad_keys[wait] = scan
            name = pygame.key.name(event.key)
            if name:
                self.pad_names[str(scan)] = name.upper() if len(name) == 1 else name.title()
            # the next one, to set them all quickly
            order = [n for n, _, _, _ in PAD_ACTIONS]
            index = order.index(wait) + 1
            self.pad_setup["wait"] = order[index] if index < len(order) \
                and self.pad_setup.get("chain") else None
            self.save()
        self.dirty = True

    def close_pad_setup(self):
        self.pad_setup = None
        self.save()
        self.dirty = True

    def reset_pad_keys(self):
        self.pad_keys = dict(PAD_DEFAULTS)
        self.pad_setup["wait"] = None
        self.save()

    def draw_pad_setup(self, mouse):
        """The keys of the gamepad: click one, press the new key."""
        win_w, win_h = self.window.get_size()
        veil = pygame.Surface((win_w, win_h), pygame.SRCALPHA)
        veil.fill((0, 0, 0, 190))
        self.window.blit(veil, (0, 0))
        held = pygame.mouse.get_pressed()[0]
        rows = (len(PAD_ACTIONS) + 1) // 2
        row_h = 40
        width = min(880, win_w - 30)
        height = min(win_h - 30, 150 + rows * row_h + 70)
        scale = min(1.0, (win_h - 30) / (150 + rows * row_h + 70))
        row_h = int(row_h * scale)
        x, y = (win_w - width) // 2, (win_h - height) // 2
        round_rect(self.window, (26, 26, 33), (x, y, width, height), border_radius=16)
        round_rect(self.window, (78, 78, 94), (x, y, width, height), width=1, border_radius=16)
        blit_icon(self.window, "gamepad", (x + 38, y + 38), 30, ACCENT)
        self.window.blit(self.title_font.render(tr("Gamepad keys"), True, TEXT), (x + 64, y + 16))
        hint = tr("Click a button, then press the key you want. Esc: cancel.")
        self.window.blit(self.small.render(hint, True, MUTED), (x + 24, y + 70))
        buttons = []
        col_w = (width - 60) // 2
        top = y + 104
        wait = self.pad_setup["wait"]
        for i, (name, label, _, _) in enumerate(PAD_ACTIONS):
            cx = x + 20 + (i // rows) * (col_w + 20)
            cy = top + (i % rows) * row_h
            row = pygame.Rect(cx, cy, col_w, row_h - 6)
            hover = row.collidepoint(mouse)
            waiting = wait == name
            fill = mix((34, 34, 42), ACCENT, 0.25) if waiting else \
                ((44, 44, 54) if hover else (34, 34, 42))
            round_rect(self.window, fill, row, border_radius=9)
            text = self.small.render(tr(label), True, TEXT)
            self.window.blit(text, (row.x + 14, row.centery - text.get_height() // 2))
            cap_text = tr("Press a key...") if waiting else \
                scan_name(self.pad_keys.get(name), self.pad_names)
            cap = self.small.render(cap_text, True, ACCENT_TEXT if waiting else TEXT)
            cap_rect = pygame.Rect(0, 0, max(60, cap.get_width() + 22), row.h - 10)
            cap_rect.midright = (row.right - 8, row.centery)
            round_rect(self.window, ACCENT if waiting else (60, 60, 74), cap_rect,
                       border_radius=7)
            self.window.blit(cap, cap.get_rect(center=cap_rect.center))
            if waiting:
                self.anim.moving = True

            def choose(name=name):
                self.pad_setup["wait"] = None if self.pad_setup["wait"] == name else name
                self.pad_setup["chain"] = False
            buttons.append(Button(row, "", choose, kind="ghost", key=f"pk:{name}"))
        by = y + height - 58
        done = Button((x + width - 160, by, 140, 42), tr("Done"), self.close_pad_setup,
                      kind="go", key="pk:done", icon="check")
        reset = Button((x + width - 320, by, 150, 42), tr("Reset"), self.reset_pad_keys,
                       kind="small", key="pk:reset", icon="update")

        def all_keys():
            self.pad_setup["wait"] = PAD_ACTIONS[0][0]
            self.pad_setup["chain"] = True
        chain = Button((x + 20, by, 200, 42), tr("Set them all"), all_keys, kind="small",
                       key="pk:all", icon="gamepad")
        for b in (done, reset, chain):
            b.draw(self.window, self.small, mouse, self.anim, self.ripples, held)
        self.buttons = [done, reset, chain] + buttons

    # -- app launcher (F8) -------------------------------------------------------

    def open_apps(self):
        if self.state != "mirror" or not self.serial:
            self.toast("Start mirroring first")
            return
        self.files_open = False
        self.apps_open = True
        self.apps_scroll = 0.0
        self.apps_query = ""
        self.dropdown = None
        if self.apps_serial != self.serial or not self.apps:
            self.load_apps()
        self.dirty = True

    def close_apps(self):
        self.apps_open = False
        self.dirty = True

    def load_apps(self):
        if self.apps_loading:
            return
        self.apps_loading = True
        self.apps_error = ""
        serial = self.serial

        def work():
            try:
                apps, screens = read_apps(serial)
                self.apps, self.apps_screens, self.apps_serial = apps, screens, serial
                if not apps:
                    self.apps_error = "No app found."
            except Exception as exc:
                log(f"App list: {exc}")
                self.apps_error = str(exc)
            finally:
                self.apps_loading = False
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def launch_app(self, app):
        screen = self.apps_target if len(self.apps_screens) > 1 else 0
        display = self.apps_screens[screen] if screen < len(self.apps_screens) else 0
        serial = self.serial
        self.close_apps()
        self.toast(tr("Opening {name}...").format(name=app["label"]))
        log(f"Launching {app['component']} on display {display}")

        def work():
            out = adb("-s", serial, "shell", "am", "start", "--display", str(display),
                      "-a", "android.intent.action.MAIN",
                      "-c", "android.intent.category.LAUNCHER", "-n", app["component"],
                      timeout=10)
            if "Error" in out:
                log(f"Launch: {out.strip()}")
                self.toast(tr("Could not open {name}").format(name=app["label"]), 4)
        threading.Thread(target=work, daemon=True).start()

    def shown_apps(self):
        query = self.apps_query.lower().strip()
        apps = [a for a in self.apps
                if (self.apps_tab == "all" or a["kind"] == "game")
                and (not query or query in a["label"].lower())]
        apps.sort(key=lambda a: (a["kind"] != "game", a["label"].lower()))
        return apps

    def apps_key(self, event):
        if event.key == pygame.K_ESCAPE:
            self.close_apps()
        elif event.key == pygame.K_BACKSPACE:
            self.apps_query = self.apps_query[:-1]
            self.apps_scroll = 0.0
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            apps = self.shown_apps()
            if apps:
                self.launch_app(apps[0])
        elif event.unicode and event.unicode.isprintable() and len(self.apps_query) < 40:
            self.apps_query += event.unicode
            self.apps_scroll = 0.0
        self.dirty = True

    def draw_apps(self, mouse):
        """The console's games and apps: click one to open it on the console."""
        win_w, win_h = self.window.get_size()
        held = pygame.mouse.get_pressed()[0]
        self.tips = []
        # A side panel that can be dragged by its title: the game stays in view
        width, height = min(640, win_w - 20), min(win_h - 20, 900)
        if self.apps_pos is None:
            self.apps_pos = (win_w - width - 12, (win_h - height) // 2)
        x = int(min(max(0, self.apps_pos[0]), win_w - width))
        y = int(min(max(0, self.apps_pos[1]), win_h - 60))
        self.apps_pos = (x, y)
        panel = pygame.Rect(x, y, width, height)
        shadow = pygame.Surface((width + 24, height + 24), pygame.SRCALPHA)
        round_rect(shadow, (0, 0, 0, 110), shadow.get_rect(), border_radius=24)
        self.window.blit(shadow, (x - 12, y - 6))
        round_rect(self.window, (24, 24, 30), panel, border_radius=16)
        round_rect(self.window, (78, 78, 94), panel, width=1, border_radius=16)
        self.apps_header = pygame.Rect(x, y, width - 64, 62)
        grip = self.apps_header.collidepoint(mouse) or self.apps_drag is not None
        for gx in (0, 6):
            for gy in (0, 6, 12):
                aa_circle(self.window, ACCENT if grip else (90, 90, 104),
                          (x + 16 + gx, y + 25 + gy), 2)
        buttons = []
        blit_icon(self.window, "grid", (x + 50, y + 36), 26, ACCENT)
        self.window.blit(self.title_font.render(tr("Apps"), True, TEXT), (x + 74, y + 14))
        if grip:
            self.add_tip(self.apps_header, tr("Drag to move the panel"))
        close = Button((x + width - 56, y + 14, 42, 42), "", self.close_apps, kind="small",
                       key="apps:close", icon="close")
        close.draw(self.window, self.small, mouse, self.anim, self.ripples, held)
        buttons.append(close)
        # search box, tabs, which screen
        bar_y = y + 70
        box = pygame.Rect(x + 20, bar_y, int(width * 0.52), 42)
        round_rect(self.window, (38, 38, 48), box, border_radius=10)
        blit_icon(self.window, "search", (box.x + 20, box.centery), 18, MUTED)
        caret = "|" if int(time.monotonic() * 2) % 2 == 0 else " "
        text = self.apps_query + caret if self.apps_query else tr("Type to search")
        self.window.blit(self.small.render(text, True, TEXT if self.apps_query else MUTED),
                         (box.x + 38, box.centery - 11))
        self.anim.moving = True
        tabs_x = box.right + 12
        buttons += self.segmented(self.window, "apps_tab",
                                  (tabs_x, bar_y, x + width - 20 - tabs_x, 42), [
            (tr("Games"), lambda: self.set_apps_tab("games"), self.apps_tab == "games"),
            (tr("All"), lambda: self.set_apps_tab("all"), self.apps_tab == "all"),
        ], mouse, held)
        bar_y += 52
        if len(self.apps_screens) > 1:
            label = self.small.render(tr("Open on:"), True, MUTED)
            self.window.blit(label, (x + 22, bar_y + 21 - label.get_height() // 2))
            left = x + 30 + label.get_width()
            buttons += self.segmented(self.window, "apps_screen",
                                      (left, bar_y, x + width - 20 - left, 42), [
                (tr("Top screen"), lambda: self.set_apps_target(0), self.apps_target == 0),
                (tr("Bottom screen"), lambda: self.set_apps_target(1), self.apps_target == 1),
            ], mouse, held)
            bar_y += 52
        # the grid
        area = pygame.Rect(x + 12, bar_y + 6, width - 24, y + height - bar_y - 16)
        if self.apps_loading:
            dots = "." * (1 + int(time.monotonic() * 2.5) % 3)
            label = self.font.render(tr("Reading the console's apps") + dots, True, MUTED)
            self.window.blit(label, label.get_rect(center=area.center))
            self.buttons = buttons
            return
        apps = self.shown_apps()
        if not apps:
            message = self.apps_error or ("No game found: try All." if self.apps_tab == "games"
                                          else "Nothing found.")
            label = self.font.render(tr(message), True, MUTED)
            self.window.blit(label, label.get_rect(center=area.center))
            self.buttons = buttons
            return
        tile_w, tile_h = 148, 136
        cols = max(1, area.w // tile_w)
        tile_w = area.w // cols
        rows = (len(apps) + cols - 1) // cols
        max_scroll = max(0, rows * tile_h - area.h)
        self.apps_scroll = max(0.0, min(self.apps_scroll, max_scroll))
        scroll = self.anim.go("apps_scroll", self.apps_scroll, 18)
        clip = self.window.get_clip()
        self.window.set_clip(area)
        for i, app in enumerate(apps):
            tile = pygame.Rect(area.x + (i % cols) * tile_w, area.y + (i // cols) * tile_h
                               - int(scroll), tile_w, tile_h)
            if tile.bottom < area.y or tile.top > area.bottom:
                continue
            inner = tile.inflate(-10, -10)
            hover = inner.collidepoint(mouse) and area.collidepoint(mouse)
            lift = self.anim.go(("hover", "app:" + app["component"]), 1.0 if hover else 0.0, 18)
            if lift > 0.02:
                round_rect(self.window, mix((26, 26, 33), (56, 56, 70), lift), inner,
                           border_radius=14)
            surf = app.get("icon")
            icon_y = inner.y + 12 - int(3 * lift)
            if surf is not None:
                self.window.blit(surf, (inner.centerx - 32, icon_y))
            else:
                round_rect(self.window, (60, 60, 74), (inner.centerx - 32, icon_y, 64, 64),
                           border_radius=14)
                letter = self.font.render(app["label"][:1].upper(), True, TEXT)
                self.window.blit(letter, letter.get_rect(center=(inner.centerx, icon_y + 32)))
            lines = self.label_lines(app["label"], self.small, inner.w - 10, 2)
            for j, line in enumerate(lines):
                label = self.small.render(line, True, TEXT if lift < 0.5 else (255, 255, 255))
                self.window.blit(label, label.get_rect(midtop=(inner.centerx,
                                                               icon_y + 70 + j * 20)))
            if hover and any(part.endswith("…") for part in lines):
                self.add_tip(inner, app["label"])
            if area.colliderect(tile):
                visible = tile.clip(area)
                buttons.append(Button(visible, "", (lambda a=app: self.launch_app(a)),
                                      kind="ghost", key="app:" + app["component"]))
        self.window.set_clip(clip)
        if not held:
            self.draw_tip(mouse)
        if max_scroll:
            bar_h = max(30, int(area.h * area.h / (rows * tile_h)))
            bar_y2 = area.y + int((area.h - bar_h) * scroll / max_scroll)
            round_rect(self.window, (70, 70, 86), (area.right - 4, bar_y2, 4, bar_h),
                       border_radius=2)
        self.buttons = buttons

    def label_lines(self, text, font, width, most):
        """Text on at most `most` lines; long words are cut, the end gets "…"."""
        lines, line = [], ""
        for word in text.split():
            if font.size(word)[0] > width:          # a word longer than the line
                while len(word) > 1 and font.size(word + "…")[0] > width:
                    word = word[:-1]
                word += "…"
            test = f"{line} {word}".strip()
            if font.size(test)[0] <= width:
                line = test
            else:
                lines.append(line)
                line = word
        if line:
            lines.append(line)
        if len(lines) > most:
            last = lines[most - 1]
            while last and font.size(last + "…")[0] > width:
                last = last[:-1]
            lines = lines[:most - 1] + [last.rstrip() + "…"]
        return lines

    def set_apps_tab(self, tab):
        self.apps_tab = tab
        self.apps_scroll = 0.0
        self.settings["apps_tab"] = tab

    def set_apps_target(self, screen):
        self.apps_target = screen
        self.settings["apps_screen"] = screen

    # -- files: send to / get from the console (F12) ------------------------

    def open_files(self):
        if self.state != "mirror" or not self.serial:
            self.toast("Start mirroring first")
            return
        self.apps_open = False
        self.files_open = True
        self.dropdown = None
        if self.files_listed != (self.serial, self.files_path) or self.files_error:
            self.files_go(self.files_path)
        self.dirty = True

    def close_files(self):
        self.files_open = False
        self.dirty = True

    def toggle_files(self):
        self.close_files() if self.files_open else self.open_files()

    def files_go(self, path):
        """Shows a console folder in the panel (read in the background)."""
        self.files_path = path.rstrip("/") or "/"
        self.files_scroll = 0.0
        self.files_loading = True
        self.files_error = ""
        self.dirty = True
        serial, wanted = self.serial, self.files_path
        self.files_ask = wanted

        def work():
            try:
                places = [("Download", CONSOLE_DOWNLOADS), ("Internal storage", "/sdcard")]
                try:                        # memory cards: /storage/XXXX-XXXX
                    cards = [name for name, is_dir, _, _ in console_listdir(serial, "/storage")
                             if is_dir and name not in ("emulated", "self")]
                except Exception:
                    cards = []
                for i, name in enumerate(sorted(cards)):
                    label = "SD card" if len(cards) == 1 else f"SD card {i + 1}"
                    places.append((label, f"/storage/{name}"))
                self.files_places = places
                entries = [e for e in console_listdir(serial, wanted) if not e[0].startswith(".")]
                entries.sort(key=lambda e: (not e[1], e[0].lower()))
                if self.files_ask == wanted:
                    self.files_entries = entries
                    self.files_listed = (serial, wanted)
            except Exception as exc:
                log(f"Files: cannot read {wanted}: {exc}")
                if self.files_ask == wanted:
                    self.files_entries = []
                    self.files_error = "Cannot read this folder."
                    self.files_listed = None
            finally:
                if self.files_ask == wanted:
                    self.files_loading = False
                self.dirty = True
        threading.Thread(target=work, daemon=True).start()

    def files_root(self):
        """The place (Download, Internal storage, SD card) the folder is in."""
        best = None
        for label, path in self.files_places or [("Download", CONSOLE_DOWNLOADS),
                                                 ("Internal storage", "/sdcard")]:
            if self.files_path == path or self.files_path.startswith(path + "/"):
                if best is None or len(path) > len(best[1]):
                    best = (label, path)
        return best

    def files_up(self):
        root = self.files_root()
        if root and root[1] == self.files_path:
            if root[1] == CONSOLE_DOWNLOADS:
                self.files_go("/sdcard")
            return
        self.files_go(self.files_path.rsplit("/", 1)[0] or "/")

    def files_can_go_up(self):
        root = self.files_root()
        return not (root and root[1] == self.files_path and root[1] != CONSOLE_DOWNLOADS)

    def files_key(self, event):
        if event.key == pygame.K_ESCAPE or event.key == pygame.K_F12:
            self.close_files()
        elif event.key == pygame.K_BACKSPACE and self.files_can_go_up():
            self.files_up()
        elif event.key == pygame.K_F5:
            self.files_go(self.files_path)
        self.dirty = True

    def send_files(self):
        """PC -> console: the Windows file picker, then the files go into the
        folder shown in the panel (Download by default)."""
        if not self.serial:
            self.toast("Start mirroring first")
            return
        if self.fullscreen:                 # the picker cannot show over full screen
            self.toggle_fullscreen()
        owner = None
        try:
            owner = pygame.display.get_wm_info().get("window")
        except Exception:
            pass
        self.pad_release_all()
        paths = pick_pc_files(owner)
        self.last_motion = time.monotonic()
        folder = self.files_path if self.files_open else CONSOLE_DOWNLOADS
        for path in paths:
            if not os.path.isfile(path):
                continue
            self.transfers.add({"kind": "send", "serial": self.serial, "local": path,
                                "name": os.path.basename(path), "folder": folder,
                                "total": os.path.getsize(path)})
        if paths:
            log(f"Files: sending {len(paths)} file(s) to {folder}")
        self.dirty = True

    def get_file(self, entry):
        """Console -> PC: a file or a folder into Downloads\\Thor Mirror."""
        name, is_dir, size, _ = entry
        remote = f"{self.files_path.rstrip('/')}/{name}"
        self.transfers.add({"kind": "get", "serial": self.serial, "remote": remote,
                            "name": name, "is_dir": is_dir, "total": 0 if is_dir else size,
                            "folder": pc_downloads_folder()})
        log(f"Files: getting {remote}")

    def open_pc_downloads(self):
        self.open_path(pc_downloads_folder())

    def check_transfers(self):
        """A message when a transfer ends; the console folder shown is read
        again when files arrived in it."""
        for job in self.transfers.jobs:
            if job.get("told") or job["state"] in ("waiting", "running"):
                continue
            job["told"] = True
            if job["state"] == "done" and job["kind"] == "send":
                where = job["folder"].replace("/sdcard/", "").replace("/storage/", "")
                self.toast(tr("Sent to the console: {name} ({where})").format(
                    name=job["name"], where=where), 4)
                if self.files_open and self.files_path == job["folder"] \
                        and not self.transfers.busy():
                    self.files_go(self.files_path)
            elif job["state"] == "done":
                self.toast(tr("Saved on the PC: Downloads\\Thor Mirror\\{name}").format(
                    name=job["name"]), 4)
            elif job["state"] == "error":
                self.toast(tr("Transfer failed: {name}").format(name=job["name"]), 5)

    def draw_files(self, mouse):
        """The console's files: send files from the PC, get files to the PC."""
        win_w, win_h = self.window.get_size()
        win = self.window
        held = pygame.mouse.get_pressed()[0]
        self.tips = []
        width, height = min(640, win_w - 20), min(win_h - 20, 900)
        if self.apps_pos is None:
            self.apps_pos = (win_w - width - 12, (win_h - height) // 2)
        x = int(min(max(0, self.apps_pos[0]), win_w - width))
        y = int(min(max(0, self.apps_pos[1]), win_h - 60))
        self.apps_pos = (x, y)
        panel = pygame.Rect(x, y, width, height)
        shadow = pygame.Surface((width + 24, height + 24), pygame.SRCALPHA)
        round_rect(shadow, (0, 0, 0, 110), shadow.get_rect(), border_radius=24)
        win.blit(shadow, (x - 12, y - 6))
        round_rect(win, (24, 24, 30), panel, border_radius=16)
        round_rect(win, (78, 78, 94), panel, width=1, border_radius=16)
        self.apps_header = pygame.Rect(x, y, width - 64, 62)
        grip = self.apps_header.collidepoint(mouse) or self.apps_drag is not None
        for gx in (0, 6):
            for gy in (0, 6, 12):
                aa_circle(win, ACCENT if grip else (90, 90, 104), (x + 16 + gx, y + 25 + gy), 2)
        blit_icon(win, "folder", (x + 50, y + 36), 26, ACCENT)
        win.blit(self.title_font.render(tr("Files"), True, TEXT), (x + 74, y + 14))
        if grip:
            self.add_tip(self.apps_header, tr("Drag to move the panel"))
        buttons = []
        close = Button((x + width - 56, y + 14, 42, 42), "", self.close_files, kind="small",
                       key="files:close", icon="close")
        buttons.append(close)
        # send / open the PC folder
        bar_y = y + 70
        half = (width - 50) // 2
        buttons.append(Button((x + 20, bar_y, half + 40, 44), tr("Send files to the console"),
                              self.send_files, kind="go", key="files:send", icon="upload",
                              tip=tr("Choose files on the PC: they go into the folder shown "
                                     "below")))
        buttons.append(Button((x + 30 + half + 40, bar_y, width - 50 - half - 40, 44),
                              tr("PC folder"), self.open_pc_downloads, key="files:pc",
                              icon="folder",
                              tip=tr("Files from the console go to Downloads\\Thor Mirror")))
        for button in buttons:
            button.draw(win, self.small, mouse, self.anim, self.ripples, held)
            if button.tip:
                self.add_tip(button.rect, button.tip)
        bar_y += 54
        # places: Download, Internal storage, SD card
        places = self.files_places or [("Download", CONSOLE_DOWNLOADS),
                                       ("Internal storage", "/sdcard")]
        root = self.files_root()
        buttons += self.segmented(win, "files_place", (x + 20, bar_y, width - 40, 42), [
            (place_name(label), (lambda p=path: self.files_go(p)),
             root is not None and root[1] == path)
            for label, path in places[:4]], mouse, held)
        bar_y += 52
        # where we are: Up, the path, Refresh
        up_ok = self.files_can_go_up()
        up = Button((x + 20, bar_y, 42, 38), "", self.files_up, kind="small", key="files:up",
                    icon="up", enabled=up_ok, tip=tr("Parent folder (Backspace)"))
        refresh = Button((x + width - 62, bar_y, 42, 38), "",
                         lambda: self.files_go(self.files_path), kind="small",
                         key="files:refresh", icon="update", tip=tr("Read again (F5)"))
        for button in (up, refresh):
            button.draw(win, self.small, mouse, self.anim, self.ripples, held)
            self.add_tip(button.rect, button.tip)
        buttons += [up, refresh]
        shown = self.files_path
        if root:
            shown = place_name(root[0]) + shown[len(root[1]):].replace("/", "  ›  ")
        path_w = width - 156
        if self.small.size(shown)[0] > path_w:
            while len(shown) > 1 and self.small.size("…" + shown)[0] > path_w:
                shown = shown[1:]
            shown = "…" + shown
        label = self.small.render(shown, True, TEXT)
        win.blit(label, (x + 74, bar_y + 19 - label.get_height() // 2))
        bar_y += 46
        # transfers, at the bottom
        jobs = [j for j in self.transfers.jobs if j["state"] in ("waiting", "running")
                or time.monotonic() - j.get("ended", 0) < 12]
        jobs = sorted(jobs, key=lambda j: j["state"] not in ("running", "waiting"))[:4]
        jobs_h = (34 + 46 * len(jobs)) if jobs else 0
        bottom = y + height - 14 - jobs_h
        if jobs:
            self.draw_transfers(jobs, pygame.Rect(x + 14, bottom + 6, width - 28, jobs_h - 6),
                                mouse, held, buttons)
            self.anim.moving = True
        # the folder's files
        area = pygame.Rect(x + 12, bar_y, width - 24, bottom - bar_y)
        round_rect(win, (30, 30, 38), area, border_radius=12)
        if self.files_loading or self.files_error or not self.files_entries:
            if self.files_loading:
                text = tr("Reading the console's files") + "." * (1 + int(time.monotonic() * 2.5) % 3)
                self.anim.moving = True
            else:
                text = tr(self.files_error or "Empty folder")
            label = self.font.render(text, True, MUTED)
            win.blit(label, label.get_rect(center=area.center))
            self.files_draw_end(buttons, mouse, held)
            return
        row_h = 46
        entries = self.files_entries
        max_scroll = max(0, len(entries) * row_h + 8 - area.h)
        self.files_scroll = max(0.0, min(self.files_scroll, max_scroll))
        scroll = self.anim.go("files_scroll", self.files_scroll, 18)
        clip = win.get_clip()
        win.set_clip(area)
        for i, entry in enumerate(entries):
            name, is_dir, size, mtime = entry
            row = pygame.Rect(area.x + 6, area.y + 4 + i * row_h - int(scroll), area.w - 12,
                              row_h - 4)
            if row.bottom < area.y or row.top > area.bottom:
                continue
            hover = row.collidepoint(mouse) and area.collidepoint(mouse)
            lift = self.anim.go(("hover", f"file:{name}"), 1.0 if hover else 0.0, 18)
            if lift > 0.02:
                round_rect(win, mix((30, 30, 38), (58, 58, 72), lift), row, border_radius=9)
            blit_icon(win, "folder" if is_dir else "file", (row.x + 22, row.centery), 22,
                      ACCENT if is_dir else MUTED)
            get_rect = pygame.Rect(row.right - 44, row.y + 3, 40, row.h - 6)
            info = "" if is_dir else size_text(size)
            info_s = self.small.render(info, True, MUTED)
            name_w = row.w - 60 - 54 - info_s.get_width() - 12
            text = self.label_lines(name, self.small, name_w, 1)[0] if name_w > 20 else ""
            win.blit(self.small.render(text, True, TEXT), (row.x + 44, row.centery - 11))
            win.blit(info_s, (get_rect.x - 10 - info_s.get_width(), row.centery - 11))
            if text.endswith("…") and hover:
                self.add_tip(row, name)
            if area.colliderect(row):
                get = Button(get_rect.clip(area), "", (lambda e=entry: self.get_file(e)),
                             kind="small", key=f"file:get:{name}", icon="download",
                             tip=tr("Copy to the PC (Downloads\\Thor Mirror)"))
                if lift > 0.02 or get_rect.collidepoint(mouse):
                    get.draw(win, self.small, mouse, self.anim, self.ripples, held)
                else:
                    blit_icon(win, "download", get_rect.center, 18, (110, 110, 126))
                if get_rect.collidepoint(mouse):
                    self.add_tip(get_rect, get.tip)
                buttons.append(get)
                action = (lambda p=f"{self.files_path.rstrip('/')}/{name}": self.files_go(p)) \
                    if is_dir else (lambda e=entry: self.get_file(e))
                buttons.append(Button(row.clip(area), "", action, kind="ghost",
                                      key=f"file:{name}"))
                if hover and not get_rect.collidepoint(mouse) and not is_dir:
                    self.add_tip(row, tr("Click to copy it to the PC"))
        win.set_clip(clip)
        if max_scroll:
            total = len(entries) * row_h + 8
            bar_h = max(30, int(area.h * area.h / total))
            bar_y2 = area.y + int((area.h - bar_h) * scroll / max_scroll)
            round_rect(win, (70, 70, 86), (area.right - 5, bar_y2, 4, bar_h), border_radius=2)
        self.files_draw_end(buttons, mouse, held)

    def files_draw_end(self, buttons, mouse, held):
        if not held:
            self.draw_tip(mouse)
        self.buttons = buttons

    def draw_transfers(self, jobs, rect, mouse, held, buttons):
        """The transfers under way (and the ones just finished), with a bar."""
        win = self.window
        title = self.small.render(tr("Transfers").upper() if LANG == "en" else tr("Transfers"),
                                  True, MUTED)
        win.blit(title, (rect.x + 6, rect.y))
        if sum(j["state"] in ("waiting", "running") for j in jobs) > 1:
            stop_all = Button((rect.right - 120, rect.y - 4, 120, 28), tr("Stop all"),
                              self.transfers.stop, kind="small", key="files:stopall")
            stop_all.draw(win, self.small, mouse, self.anim, self.ripples, held)
            buttons.append(stop_all)
        y = rect.y + 30
        for job in jobs:
            row = pygame.Rect(rect.x, y, rect.w, 40)
            round_rect(win, (32, 32, 41), row, border_radius=9)
            blit_icon(win, "upload" if job["kind"] == "send" else "download",
                      (row.x + 18, row.centery), 18, ACCENT if job["kind"] == "send" else WIFI)
            state = job["state"]
            total = max(1, job["total"])
            part = min(1.0, job["done"] / total)
            if state == "running":
                speed = job.get("speed", 0)
                status = f"{int(part * 100)}%" + (f"  ·  {size_text(speed)}/s" if speed else "")
                color = TEXT
            elif state == "waiting":
                status, color = tr("Waiting"), MUTED
            elif state == "done":
                status, color, part = tr("Done"), GOOD, 1.0
            elif state == "stopped":
                status, color = tr("Stopped"), MUTED
            else:
                status, color = tr("Failed"), BAD
            status_s = self.small.render(status, True, color)
            right = row.right - (44 if state in ("waiting", "running") else 10)
            name_w = right - status_s.get_width() - 16 - (row.x + 36)
            text = self.label_lines(job["name"], self.small, max(30, name_w), 1)[0]
            win.blit(self.small.render(text, True, TEXT), (row.x + 36, row.y + 5))
            win.blit(status_s, (right - status_s.get_width(), row.y + 5))
            if state == "error" and row.collidepoint(mouse):
                self.add_tip(row, job["error"])
            bar = pygame.Rect(row.x + 36, row.bottom - 9, right - row.x - 36, 4)
            round_rect(win, (54, 54, 66), bar, border_radius=2)
            shown = self.anim.go(("xfer", id(job)), part, 10)
            if shown > 0.005:
                fill = bar.copy()
                fill.w = max(4, int(bar.w * shown))
                round_rect(win, GOOD if state == "done" else
                           (BAD if state == "error" else ACCENT), fill, border_radius=2)
            if state in ("waiting", "running"):
                stop = Button((row.right - 38, row.y + 5, 30, 30), "",
                              (lambda j=job: self.transfers.stop(j)), kind="small",
                              key=f"xfer:stop:{id(job)}", icon="close", tip=tr("Stop"))
                stop.draw(win, self.small, mouse, self.anim, self.ripples, held)
                buttons.append(stop)
            y += 46

    # -- screenshots (F9) and videos (F10) --------------------------------

    def capture_name(self, view):
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        part = "" if len(self.views) == 1 else ("_top" if view.name == "main" else "_bottom")
        return os.path.join(captures_folder(), f"ThorMirror_{stamp}{part}")

    def take_screenshot(self):
        if self.state != "mirror":
            return
        saved = 0
        for view in self.views:
            try:
                saved += view.screenshot(self.capture_name(view) + ".png")
            except Exception as exc:
                log(f"Screenshot failed: {exc}")
        if saved:
            self.flash_since = time.monotonic()
            self.toast(tr("Screenshot saved in Videos\\Thor Mirror") if saved == 1 else
                       tr("{n} screenshots saved in Videos\\Thor Mirror").format(n=saved))
            log(f"Screenshot: {saved} picture(s)")
        else:
            self.toast("No picture yet")

    def is_recording(self):
        return any(view.recorder for view in self.views)

    def toggle_recording(self):
        if self.state != "mirror":
            return
        if self.is_recording():
            files = []
            for view in self.views:
                files += view.stop_recording()
            seconds = int(time.monotonic() - self.record_since)
            log(f"Recording stopped after {seconds} s: {files}")
            self.toast(tr("Video saved in Videos\\Thor Mirror ({t})").format(
                t=f"{seconds // 60}:{seconds % 60:02d}") if files
                else tr("Nothing was recorded"), 4)
            self.dirty = True
            return
        if not self.views or not any(v.has_picture() for v in self.views):
            self.toast("No picture yet")
            return
        with_sound = os.path.isfile(os.path.join(HERE, SERVER_JAR))
        for view in self.views:
            view.start_recording(self.capture_name(view), with_sound)
        self.record_since = time.monotonic()
        self.record_audio_retry = 0.0
        self.toast(tr("Recording (F10 to stop).") if len(self.views) == 1
                   else tr("Recording, one video per screen (F10 to stop)."), 3.5)
        self.dirty = True

    def open_captures(self):
        folder = captures_folder()
        self.open_path(folder)

    def open_folder(self):
        self.open_path(HERE)

    def open_path(self, path):
        try:
            if os.name == "nt":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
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

    def segmented(self, page, key, rect, items, mouse, held, font=None, colors=None,
                  tips=None):
        """A row of choices with a gold pill that slides to the chosen one.
        items: [(text, action, selected)]. Returns Buttons for the clicks."""
        font = font or (self.font if rect[3] >= 44 else self.small)
        x, y, w, h = rect
        round_rect(page, PANEL, rect, border_radius=12)
        count = len(items)
        each = (w - 8) / count
        chosen = next((i for i, item in enumerate(items) if item[2]), None)
        buttons = []
        for i, (text, action, _) in enumerate(items):
            seg = pygame.Rect(int(x + 4 + i * each), y + 4, int(each), h - 8)
            button = Button(seg, text, action, kind="ghost")
            button.key = f"{key}:{i}"
            if tips and i < len(tips):
                self.add_tip(seg, tips[i])
            hover = self.anim.go(("hover", button.key), 1.0 if seg.collidepoint(mouse) else 0.0, 18)
            press = self.anim.go(("press", button.key),
                                 1.0 if (seg.collidepoint(mouse) and held) else 0.0, 30)
            if hover > 0.01 and i != chosen:
                layer = pygame.Surface(seg.size, pygame.SRCALPHA)
                round_rect(layer, (255, 255, 255, int(22 * hover + 18 * press)),
                                 layer.get_rect(), border_radius=9)
                page.blit(layer, seg.topleft)
            buttons.append(button)
        if chosen is not None:
            px = self.anim.go(("seg", key), float(chosen), 16)
            pill = pygame.Rect(int(x + 4 + px * each), y + 4, int(each), h - 8)
            press = max(self.anim.values.get(("press", f"{key}:{chosen}"), 0.0), 0.0)
            pill = pill.inflate(-int(pill.w * 0.03 * press), -int(pill.h * 0.06 * press))
            glow = pygame.Surface((pill.w + 12, pill.h + 12), pygame.SRCALPHA)
            # the pill takes the colour of the choice (colour code), and
            # changes colour smoothly as it slides
            if colors:
                low = int(px)
                high = min(len(colors) - 1, low + 1)
                pill_color = mix(colors[low], colors[high], px - low)
            else:
                pill_color = ACCENT
            round_rect(glow, (*pill_color, 45), glow.get_rect(), border_radius=14)
            page.blit(glow, (pill.x - 6, pill.y - 6))
            round_rect(page, pill_color, pill, border_radius=9)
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
                    aa_circle(layer, (255, 255, 255, int(60 * (1 - progress))),
                                       (pos[0] - seg.x, pos[1] - seg.y), radius)
                    mask = pygame.Surface(seg.size, pygame.SRCALPHA)
                    round_rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=9)
                    layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
                    page.blit(layer, seg.topleft)
                    self.anim.moving = True
        return buttons

    def device_status(self):
        """(icon, short text, colour, longer help) of the console, for the menu."""
        if not self.usb_checked:
            return ("search", tr("Looking for the console..."), MUTED, "")
        if self.usb:
            return ("usb", tr("Connected by USB"), GOOD,
                    tr("Plugged in by USB: ready, best picture."))
        if self.wifi_found:
            serial, model = self.wifi_found
            name = model or tr("Console")
            if model and "thor" in model.lower() and "ayn" not in model.lower():
                name = "AYN " + model
            ip = serial.split(":")[0] if ":" in serial else serial
            return ("wifi", tr("{name} on Wi-Fi").format(name=name), WIFI,
                    tr("{name} found on Wi-Fi ({ip}): ready, no cable or code needed.").format(
                        name=name, ip=ip))
        if self.usb_waiting == "unauthorized":
            return ("alert", tr("Allow USB debugging on the console"), ACCENT,
                    tr("On the console's screen: tick \"Always allow from this computer\", "
                       "then tap Allow."))
        if self.usb_waiting:
            return ("alert", tr("Console not ready on USB"), BAD,
                    tr("Unplug and plug the cable again, then allow USB debugging "
                       "on the console."))
        ip = self.args.ip or load_ip()
        if ip:
            return ("wifi", tr("Wi-Fi ({ip})").format(ip=ip), WIFI,
                    tr("Not on USB: Wi-Fi will be used ({ip}).").format(ip=ip))
        return ("alert", tr("No console found"), BAD,
                tr("No console found. On the console: Settings > About > tap Build number "
                   "7 times, then Developer options > USB debugging. Plug it in with a "
                   "data cable, or pair it without a cable."))

    def device_text(self):
        _, _, color, text = self.device_status()
        return (text or tr("Looking for the console..."), color)

    def add_tip(self, rect, text):
        """Help text shown when the mouse rests on this place (page coordinates)."""
        if text:
            self.tips.append((pygame.Rect(rect), text))

    def draw_tip(self, mouse, to_window=lambda r: r):
        """The help bubble of the place under the mouse, after a short rest."""
        now = time.monotonic()
        found = None
        for rect, text in reversed(self.tips):
            if to_window(rect).collidepoint(mouse):
                found = (text, to_window(rect))
                break
        if not found:
            self.tip_since = None
            return
        text, rect = found
        if self.tip_since is None or self.tip_since[0] != text:
            self.tip_since = (text, now)
        wait = now - self.tip_since[1] - 0.45
        if wait < 0:
            self.anim.moving = True
            return
        level = ease(min(1.0, wait / 0.15))
        if level < 1:
            self.anim.moving = True
        win_w, win_h = self.window.get_size()
        lines = self.wrap(text, self.small, 340)
        surfs = [self.small.render(line, True, TEXT) for line in lines]
        w = max(s.get_width() for s in surfs) + 28
        h = sum(s.get_height() for s in surfs) + 18
        x = min(max(8, mouse[0] - w // 2), win_w - w - 8)
        y = rect.bottom + 8
        if y + h > win_h - 8:
            y = rect.top - h - 8
        bubble = pygame.Surface((w, h + 8), pygame.SRCALPHA)
        round_rect(bubble, (0, 0, 0, 110), (2, 4, w - 2, h + 2), border_radius=12)
        round_rect(bubble, (40, 40, 50), (0, 0, w, h), border_radius=10)
        round_rect(bubble, (86, 86, 104), (0, 0, w, h), width=1, border_radius=10)
        yy = 9
        for surf in surfs:
            bubble.blit(surf, (14, yy))
            yy += surf.get_height()
        bubble.set_alpha(int(255 * level))
        self.window.blit(bubble, (x, y + int(4 * (1 - level))))

    def draw_home(self, mouse):
        win_w, win_h = self.window.get_size()
        self.window.fill(BG)
        now = time.monotonic()
        width = min(760, win_w - 40)
        page_w = width + 40
        page = pygame.Surface((page_w, 1600), pygame.SRCALPHA)
        content_h = self.home_height
        scale = min(1.0, (win_h - 20) / content_h)
        out_w, out_h = int(page_w * scale), int(content_h * scale)
        ox, oy = (win_w - out_w) // 2, max(10, (win_h - out_h) // 2)
        enter = ease(min(1.0, (now - self.home_since) / 0.35))
        if enter < 1:
            self.anim.moving = True
        oy += int(24 * (1 - enter))
        window_mouse = mouse
        mouse = ((mouse[0] - ox) / scale, (mouse[1] - oy) / scale)
        self.home_map = (scale, ox, oy)
        held = pygame.mouse.get_pressed()[0]
        x, y = 20, 10
        half = (width - 20) // 2
        buttons = []
        self.tips = []

        def heading(text, at_x, at_y, icon_name=None):
            color = (200, 200, 212)
            if icon_name:
                blit_icon(page, icon_name, (at_x + 10, at_y + 15), 19, MUTED)
                at_x += 28
            page.blit(self.font.render(tr(text), True, color), (at_x, at_y))

        # Title, and the language at the top right
        title = self.title_font.render(APP, True, TEXT)
        page.blit(title, (x, y))
        version = self.small.render(f"v{VERSION}", True, MUTED)
        page.blit(version, (x + title.get_width() + 12, y + 17))
        self.add_tip((x, y, title.get_width() + version.get_width() + 14, 44),
                     tr("made for the AYN Thor"))
        buttons += self.segmented(page, "lang", (x + width - 110, y + 4, 110, 38), [
            ("EN", lambda: self.set_lang("en"), LANG == "en"),
            ("FR", lambda: self.set_lang("fr"), LANG == "fr"),
        ], mouse, held)
        y += 58

        # The console: a short pill with an icon and a dot that breathes
        icon_name, text, color, longer = self.device_status()
        label = self.font.render(text, True, TEXT)
        pill = pygame.Rect(x, y, label.get_width() + 78, 42)
        round_rect(page, PANEL, pill, border_radius=21)
        round_rect(page, mix(PANEL, color, 0.35), pill, width=1, border_radius=21)
        pulse = 0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 200).x
        halo = pygame.Surface((34, 34), pygame.SRCALPHA)
        aa_circle(halo, (*color, int(55 * pulse)), (17, 17), 10 + int(6 * pulse))
        page.blit(halo, (x + 6, y + 4))
        blit_icon(page, icon_name, (x + 23, y + 21), 22, color)
        page.blit(label, (x + 46, y + 21 - label.get_height() // 2))
        self.add_tip(pill, longer)
        self.anim.moving = True
        # A new version on GitHub: a small green pill on the same line
        if self.update:
            buttons += self.draw_update_pill(page, pill.right + 12, y, x + width, mouse, held)
        y += 58

        both = self.screen_choice == "both"
        heading("Screen", x, y, "screens")
        y += 34
        buttons += self.segmented(page, "screen", (x, y, width, 50), [
            (tr("Main screen"), lambda: self.set_screen("main"), self.screen_choice == "main"),
            (tr("Bottom screen"), lambda: self.set_screen("bottom"),
             self.screen_choice == "bottom"),
            (tr("Both screens"), lambda: self.set_screen("both"), both),
        ], mouse, held)
        y += 58
        open_level = self.anim.go("layout_row", 1.0 if both else 0.0, 14)
        if open_level > 0.01:
            row = pygame.Surface((width, 44), pygame.SRCALPHA)
            saved = len(self.tips)
            row_buttons = self.segmented(row, "layout", (0, 0, width, 42), [
                (tr("Stacked"), lambda: self.set_layout("stacked"), self.layout == "stacked"),
                (tr("Side by side"), lambda: self.set_layout("side"), self.layout == "side"),
                (tr("Thor view"), lambda: self.set_layout("thor"), self.layout == "thor"),
            ], (mouse[0] - x, mouse[1] - y), held, tips=[
                tr("Stacked, like on the console"), "",
                tr("Thor view: the console's buttons light up when you press them")])
            self.tips[saved:] = [(r.move(x, y), t) for r, t in self.tips[saved:]]
            row.set_alpha(int(255 * open_level))
            page.blit(row, (x, y))
            if open_level > 0.5:
                for button in row_buttons:
                    button.rect.move_ip(x, y)
                buttons += row_buttons
            else:
                del self.tips[saved:]
            y += int(52 * open_level)
        y += 8

        heading("Quality", x, y, "pulse")
        y += 34
        buttons += self.segmented(page, "quality", (x, y, width, 50), [
            (tr(QUALITIES[q][0]), (lambda q=q: self.choose_quality(q)), self.quality == q)
            for q in QUALITY_ORDER
        ], mouse, held, colors=[QUALITY_COLORS[q] for q in QUALITY_ORDER], tips=[
            f"{tr(QUALITY_HINTS[q])}  USB {QUALITIES[q][2]} Mbit/s · Wi-Fi {QUALITIES[q][3]} Mbit/s"
            for q in QUALITY_ORDER])
        y += 66

        # More settings: closed by default, with a one-line summary
        y = self.draw_more(page, x, y, width, half, mouse, held, buttons)

        if self.companion_wanted() and not os.path.isfile(os.path.join(HERE, SERVER_JAR)):
            for line in self.wrap(tr("thor-mirror-server.jar is missing: sound on the PC, "
                                     "control and the console screen options will not work."),
                                  self.small, width):
                page.blit(self.small.render(line, True, BAD), (x, y))
                y += 22
            y += 8

        # The two big buttons: Start, and Connect without a cable
        y += 6
        gap = 20
        start_w = int((width - gap) * 0.64)
        start = Button((x, y, start_w, 72), tr("Start"), self.start_mirror, kind="hero",
                       enabled=not self.busy, key="Start", icon="play")
        pair = Button((x + start_w + gap, y, width - start_w - gap, 72),
                      tr("Without a cable"), self.open_pair, kind="hero2",
                      enabled=not self.busy, key="Pair", icon="wifi")
        start.draw(page, self.title_font, mouse, self.anim, self.ripples, held)
        pair.draw(page, self.font, mouse, self.anim, self.ripples, held)
        self.add_tip(start.rect, tr("Enter / Space"))
        self.add_tip(pair.rect, tr("Pair the console over Wi-Fi with a 6-digit code (once)."))
        buttons += [start, pair]
        y += 90

        # Small buttons with icons at the bottom
        small_items = [("screens", tr("Screens"), self.list_screens_task,
                        tr("Show the console's screens and their sizes")),
                       ("camera", tr("Captures"), self.open_captures,
                        tr("Screenshots (F9) and videos (F10)")),
                       ("folder", tr("Folder"), self.open_folder,
                        tr("The program's folder: settings and thor_mirror.log")),
                       ("help", tr("Help"), self.toggle_help, tr("Shortcuts and tips (H)")),
                       ("bug", tr("Report a bug"), lambda: open_url(ISSUES_URL),
                        tr("Opens GitHub. Attach thor_mirror.log"))]
        gap = 8
        # each button as wide as its text needs, the room left shared evenly
        needs = [self.small.size(text)[0] + 50 for _, text, _, _ in small_items]
        extra = max(0, (width - gap * (len(small_items) - 1) - sum(needs)) // len(small_items))
        bx = x
        for i, (icon_name, text, action, tip) in enumerate(small_items):
            each = needs[i] + extra
            if i == len(small_items) - 1:
                each = x + width - bx
            button = Button((bx, y, each, 40), text, action,
                            selected=(action == self.toggle_help and self.show_help),
                            kind="small", key=f"foot:{icon_name}", icon=icon_name)
            button.enabled = not self.busy
            button.draw(page, self.small, mouse, self.anim, self.ripples, held)
            self.add_tip(button.rect, tip)
            buttons.append(button)
            bx += each + gap
        y += 50

        if self.busy:
            dots = "." * (1 + int(now * 2.5) % 3)
            page.blit(self.small.render(tr(self.busy).rstrip(".") + dots, True, ACCENT), (x, y))
            y += 30
        for line in self.info_lines:
            page.blit(self.small.render(tr(line), True, MUTED), (x, y))
            y += 26

        self.home_height = y + 10
        crop = page.subsurface((0, 0, page_w, min(1600, self.home_height)))
        if scale < 0.999:
            crop = pygame.transform.smoothscale(crop, (int(page_w * scale),
                                                       int(crop.get_height() * scale)))
        if enter < 1:
            crop = crop.copy()
            crop.set_alpha(int(255 * enter))
        self.window.blit(crop, (ox, oy))
        self.buttons = buttons
        if not held and not self.show_help:
            self.draw_tip(window_mouse, lambda r: pygame.Rect(
                ox + r.x * scale, oy + r.y * scale, r.w * scale, r.h * scale))

    def more_summary(self):
        sound = tr({"console": "Console", "pc": "PC", "both": "Both"}[self.sound])
        return "   ·   ".join([
            f"{tr('Sound')}: {sound}",
            f"{tr('Control')}: {tr('On' if self.control else 'Off')}",
            f"{tr('Screen')}: {screen_label(self.console_screen)}",
            f"{self.refresh} Hz"] + ([tr("Gamepad")] if self.pad_mode else []))

    def toggle_more(self):
        self.show_more = not self.show_more
        self.save()

    def draw_more(self, page, x, y, width, half, mouse, held, buttons):
        """"More settings": a bar that opens (sound, control, console screen,
        refresh rate). Closed, it only shows a one-line summary."""
        bar = pygame.Rect(x, y, width, 46)
        hover = self.anim.go(("hover", "more"), 1.0 if bar.collidepoint(mouse) else 0.0, 18)
        level = self.anim.go("more", 1.0 if self.show_more else 0.0, 14)
        round_rect(page, mix(PANEL, HOVER, 0.35 * hover), bar, border_radius=12)
        blit_icon(page, "sliders", (x + 24, y + 23), 20, MUTED)
        name = self.font.render(tr("More settings"), True, TEXT)
        page.blit(name, (x + 44, y + 23 - name.get_height() // 2))
        summary_alpha = int(255 * (1 - level))
        if summary_alpha > 5:
            room = width - name.get_width() - 110
            text = self.more_summary()
            while text and self.small.size(text)[0] > room:
                text = text[:-2].rstrip() + "…" if not text.endswith("…") else text[:-2] + "…"
            summary = self.small.render(text, True, MUTED)
            summary.set_alpha(summary_alpha)
            page.blit(summary, (bar.right - 46 - summary.get_width(),
                                y + 23 - summary.get_height() // 2))
        chevron = icon("chevron", 20, MUTED)
        chevron = pygame.transform.rotate(chevron, 180 * level)
        page.blit(chevron, chevron.get_rect(center=(bar.right - 24, y + 23)))
        button = Button(bar, "", self.toggle_more, kind="ghost", key="more")
        buttons.append(button)
        self.ripple_on(page, bar, "more", 12)
        y += 54
        if level < 0.01:
            return y + 4

        # The settings, drawn on their own layer that unrolls
        layer = pygame.Surface((width, 520), pygame.SRCALPHA)
        local = (mouse[0] - x, mouse[1] - y)
        inner = []
        saved = len(self.tips)
        yy = 4

        def pair(left, right):
            nonlocal yy
            for (title, icon_name, key, items, colors, tips), lx in (
                    (left, 0), (right, half + 20)):
                blit_icon(layer, icon_name, (lx + 10, yy + 15), 19, MUTED)
                layer.blit(self.font.render(tr(title), True, (200, 200, 212)), (lx + 28, yy))
                inner.extend(self.segmented(layer, key, (lx, yy + 34, half, 46), items, local,
                                            held, colors=colors, tips=tips))
            yy += 94

        pair(("Sound", "sound", "sound", [
                (tr("Console"), lambda: self.set_sound("console"), self.sound == "console"),
                (tr("PC"), lambda: self.set_sound("pc"), self.sound == "pc"),
                (tr("Both"), lambda: self.set_sound("both"), self.sound == "both")], None,
              [tr("Sound stays on the console."), tr("Sound on the PC only."),
               tr("Sound on the PC and the console.")]),
             ("Control from the PC", "pointer", "control", [
                (tr("Off"), lambda: self.set_control(False), not self.control),
                (tr("On"), lambda: self.set_control(True), self.control)], [MUTED, GOOD],
              [tr("The PC only shows the picture."),
               tr("Mouse = touch, right click = Back.")]))
        pair(("Console screen", "moon", "console", [
                (screen_label(m), (lambda m=m: self.set_console_screen(m)),
                 self.console_screen == m) for m in ("on", "dark", "off")],
              [CONSOLE_SCREEN_COLORS[m] for m in ("on", "dark", "off")],
              [tr(CONSOLE_SCREEN_HINTS[m]) for m in ("on", "dark", "off")]),
             ("Console refresh rate", "pulse", "refresh", [
                ("60 Hz", lambda: self.set_refresh(60), self.refresh == 60),
                ("120 Hz", lambda: self.set_refresh(120), self.refresh == 120)],
              [REFRESH_COLORS[60], REFRESH_COLORS[120]],
              [tr("Cooler: the console heats much less."),
               tr("Smoother, but the console heats more.")]))
        # Keyboard: typing or gamepad, and its keys
        blit_icon(layer, "gamepad", (10, yy + 15), 19, MUTED)
        layer.blit(self.font.render(tr("Keyboard"), True, (200, 200, 212)), (28, yy))
        inner.extend(self.segmented(layer, "padmode", (0, yy + 34, half, 46), [
            (tr("Typing"), lambda: self.set_pad_mode(False), not self.pad_mode),
            (tr("Gamepad"), lambda: self.set_pad_mode(True), self.pad_mode)], local, held,
            colors=[ACCENT, GOOD], tips=[
                tr("The keyboard types on the console (with control on)."),
                tr("Keys press the console's gamepad buttons (F6). Turns control on.")]))
        keys_button = Button((half + 20, yy + 34, half, 46), tr("Gamepad keys..."),
                             self.open_pad_setup, kind="small", key="padkeys", icon="gamepad")
        keys_button.draw(layer, self.small, local, self.anim, self.ripples, held)
        self.add_tip(keys_button.rect, tr("Choose which key presses which button"))
        inner.append(keys_button)
        yy += 94
        if not FROZEN and os.name == "nt":
            dev = row_of_buttons(0, yy, width, 40, [
                (tr("Build console part"), self.build_server_task, False),
                (tr("Build the .exe"), self.build_exe_task, False)])
            for b in dev:
                b.kind = "small"
                b.enabled = not self.busy
                b.draw(layer, self.small, local, self.anim, self.ripples, held)
            inner.extend(dev)
            yy += 50
        full = yy + 4
        shown = int(full * ease(level))
        if level < 0.999:
            self.anim.moving = True
        part = layer.subsurface((0, 0, width, max(1, shown))).copy()
        part.set_alpha(int(255 * level))
        page.blit(part, (x, y))
        if level > 0.5:
            for b in inner:
                b.rect.move_ip(x, y)
            buttons.extend(inner)
            self.tips[saved:] = [(r.move(x, y), t) for r, t in self.tips[saved:]]
        else:
            del self.tips[saved:]
        return y + shown + 6

    def ripple_on(self, page, rect, key, radius):
        now = time.monotonic()
        for rkey, pos, start in self.ripples:
            if rkey != key:
                continue
            progress = (now - start) / 0.45
            if 0 <= progress < 1:
                layer = pygame.Surface(rect.size, pygame.SRCALPHA)
                aa_circle(layer, (255, 255, 255, int(50 * (1 - progress))),
                                   (pos[0] - rect.x, pos[1] - rect.y),
                                   int(rect.w * (0.1 + 0.9 * ease(progress))))
                mask = pygame.Surface(rect.size, pygame.SRCALPHA)
                round_rect(mask, (255, 255, 255, 255), mask.get_rect(),
                                 border_radius=radius)
                layer.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
                page.blit(layer, rect.topleft)
                self.anim.moving = True

    def draw_update_pill(self, page, left, y, right, mouse, held):
        """New version on GitHub: a green pill, with Update (installed copy:
        download and install by itself) or Download (opens the page)."""
        version_new = self.update[0]
        upd = self.updater
        if upd and upd.state == "downloading":
            text = tr("Downloading {v}... {p}%").format(v=version_new, p=int(upd.progress * 100))
        elif upd and upd.state == "failed":
            text = tr("Update failed")
        elif upd and upd.state in ("ready", "installing"):
            text = tr("Installing {v}...").format(v=version_new)
        else:
            text = tr("Version {v}").format(v=version_new)
        label = self.small.render(text, True, GOOD)
        busy = upd is not None and upd.state in ("downloading", "ready", "installing")
        can_install = installed_copy() and bool(self.update[2])
        action_text = tr("Update") if can_install else tr("Download")
        button_w = self.small.size(action_text)[0] + 52
        w = min(right - left, label.get_width() + (60 if busy else 66 + button_w))
        rect = pygame.Rect(right - w, y, w, 42)
        round_rect(page, (26, 50, 34), rect, border_radius=21)
        round_rect(page, mix((26, 50, 34), GOOD, 0.6), rect, width=1, border_radius=21)
        blit_icon(page, "update", (rect.x + 22, rect.centery), 18, GOOD)
        page.blit(label, (rect.x + 40, rect.centery - label.get_height() // 2))
        if upd and upd.state == "downloading":
            bar = pygame.Rect(rect.x + 16, rect.bottom - 7, rect.w - 32, 3)
            round_rect(page, (40, 70, 50), bar, border_radius=2)
            round_rect(page, GOOD, (bar.x, bar.y, int(bar.w * upd.progress), 3),
                             border_radius=2)
            self.anim.moving = True
        self.add_tip(rect, upd.error if (upd and upd.state == "failed" and upd.error)
                     else tr("New version {v} available").format(v=version_new))
        if busy:
            return []
        button = Button((rect.right - button_w - 6, y + 5, button_w, 32), action_text,
                        self.start_update if can_install else (lambda: open_url(self.update[1])),
                        kind="go", key="update", icon="download")
        button.draw(page, self.small, mouse, self.anim, self.ripples, held)
        return [button]

    # -- connect without a cable (wireless debugging) ---------------------

    def open_pair(self):
        import secrets
        self.state = "pair"
        self.home_since = self.fade_since = time.monotonic()
        self.pair_fields = {"code": "", "addr": ""}
        self.pair_focus = "code"
        self.pair_code = None
        self.pair_found = None
        self.show_qr = False
        self.pair_qr = None
        self.pair_qr_name = "thor-mirror-" + secrets.token_hex(3)
        self.pair_qr_pass = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789")
                                    for _ in range(10))
        self.pair_qr_image = None
        self.dirty = True
        threading.Thread(target=self._scan_pairing, daemon=True).start()

    def _scan_pairing(self):
        """Background, while the page is open: is the console's pairing
        screen visible on the network? (Shown on the page.)"""
        while self.state == "pair":
            found = None
            for name, kind, address in mdns_services():
                if kind == "pairing" and not name.startswith("thor-mirror-"):
                    found = address
                    break
            if found != self.pair_found:
                self.pair_found = found
                self.dirty = True
            time.sleep(2)

    def toggle_qr(self):
        self.show_qr = not self.show_qr
        if self.show_qr and self.pair_qr is None:
            self.pair_qr = Pairer("qr", self.pair_qr_pass, name=self.pair_qr_name)
        self.dirty = True

    def close_pair(self):
        for pairer in (self.pair_qr, self.pair_code):
            if pairer:
                pairer.stop()
        self.pair_qr = self.pair_code = None
        self.state = "home"
        self.home_since = self.fade_since = time.monotonic()
        self.dirty = True

    def start_code_pair(self):
        addr = self.pair_fields["addr"].strip() or None
        if addr and not re.fullmatch(r"\d+\.\d+\.\d+\.\d+:\d+", addr):
            self.toast("The address looks like 192.168.1.20:37123")
            return
        # paired already, but not connected: this address is the one to connect to
        if self.pair_code and self.pair_code.state == "need_address":
            if not addr:
                self.toast("Type the IP address & Port shown at the top of Wireless debugging")
                return
            self.pair_code.connect_to(addr)
            return
        code = self.pair_fields["code"]
        if len(code) != 6:
            self.toast("Type the 6 digits shown on the console")
            return
        if self.pair_code:
            self.pair_code.stop()
        self.pair_code = Pairer("code", code, address=addr or self.pair_found, minutes=1)
        self.pair_fields["addr"] = ""
        self.dirty = True

    def pair_key(self, event):
        """Typing in the pairing page. Six digits typed: pairs by itself."""
        if event.key == pygame.K_ESCAPE:
            self.close_pair()
            return
        if event.key == pygame.K_TAB:
            self.pair_focus = "addr" if self.pair_focus == "code" else "code"
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.start_code_pair()
        elif event.key == pygame.K_BACKSPACE:
            field = self.pair_focus
            self.pair_fields[field] = self.pair_fields[field][:-1]
        elif event.key == pygame.K_v and event.mod & pygame.KMOD_CTRL:
            text = (get_pc_clipboard() or "").strip()
            if self.pair_focus == "code":
                text = "".join(c for c in text if c.isdigit())[:6 - len(self.pair_fields["code"])]
            self.pair_fields[self.pair_focus] += text
        else:
            char = event.unicode
            if self.pair_focus == "code" and char.isdigit() and len(self.pair_fields["code"]) < 6:
                self.pair_fields["code"] += char
                if len(self.pair_fields["code"]) == 6 and (
                        self.pair_found or self.pair_fields["addr"]):
                    self.start_code_pair()
            elif self.pair_focus == "addr" and (char.isdigit() or char in ".:") \
                    and len(self.pair_fields["addr"]) < 21:
                self.pair_fields["addr"] += char
        self.dirty = True

    def qr_surface(self, size):
        """The QR code, for a device with a camera: WIFI:T:ADB;S:name;P:password;;"""
        if self.pair_qr_image is None or self.pair_qr_image.get_width() > size:
            try:
                import segno
                text = f"WIFI:T:ADB;S:{self.pair_qr_name};P:{self.pair_qr_pass};;"
                matrix = segno.make(text, error="m", micro=False).matrix
                cells = len(matrix) + 4                     # a white border
                cell = max(1, size // cells)
                image = pygame.Surface((cells * cell, cells * cell))
                image.fill((255, 255, 255))
                for row, line in enumerate(matrix):
                    for col, dark in enumerate(line):
                        if dark:
                            image.fill((0, 0, 0), ((col + 2) * cell, (row + 2) * cell, cell, cell))
                self.pair_qr_image = image
            except Exception as exc:
                log(f"QR code: {exc}")
                self.pair_qr_image = pygame.Surface((size, size))
                self.pair_qr_image.fill((60, 60, 70))
        return self.pair_qr_image

    def draw_pair(self, mouse):
        win_w, win_h = self.window.get_size()
        self.window.fill(BG)
        now = time.monotonic()
        width = min(860, win_w - 40)
        x = (win_w - width) // 2
        y = max(16, (win_h - getattr(self, "pair_height", 700)) // 2)
        top = y
        held = pygame.mouse.get_pressed()[0]
        buttons = []
        back = Button((x, y + 2, 120, 44), tr("Back"), self.close_pair, key="p:back")
        back.draw(self.window, self.font, mouse, self.anim, self.ripples, held)
        buttons.append(back)
        title = self.title_font.render(tr("Connect without a cable"), True, TEXT)
        self.window.blit(title, (x + 140, y))
        y += 66

        main_w = width if not self.show_qr else width - 300
        steps = [tr("On the console: Settings > About > tap Build number 7 times (only once)."),
                 tr("Settings > System > Developer options > Wireless debugging: turn it on, "
                    "then tap it to open it. Same Wi-Fi as this PC."),
                 tr("Tap Pair device with pairing code, and type the 6-digit code here.")]
        for i, step in enumerate(steps):
            aa_circle(self.window, ACCENT, (x + 15, y + 14), 15)
            number = self.font.render(str(i + 1), True, ACCENT_TEXT)
            self.window.blit(number, number.get_rect(center=(x + 15, y + 14)))
            for line in self.wrap(step, self.font, main_w - 50):
                self.window.blit(self.font.render(line, True, TEXT), (x + 44, y))
                y += 30
            y += 12
        y += 6

        # The six digits, big
        code = self.pair_fields["code"]
        box_w = min(70, (main_w - 5 * 12) // 6)
        for i in range(6):
            box = pygame.Rect(x + i * (box_w + 12), y, box_w, 80)
            focus = self.pair_focus == "code" and i == min(len(code), 5)
            round_rect(self.window, (38, 38, 48), box, border_radius=12)
            round_rect(self.window, ACCENT if focus else (74, 74, 90), box,
                             width=3 if focus else 2, border_radius=12)
            if i < len(code):
                digit = self.title_font.render(code[i], True, TEXT)
                self.window.blit(digit, digit.get_rect(center=box.center))
            elif focus and int(now * 2) % 2 == 0:
                pygame.draw.line(self.window, ACCENT, (box.centerx, box.y + 22),
                                 (box.centerx, box.bottom - 22), 3)
        code_rect = pygame.Rect(x, y, 6 * (box_w + 12), 80)
        y += 96

        # Found on the network?
        if self.pair_found:
            dot, text = GOOD, tr("Console found on the network ({a}).").format(a=self.pair_found)
        else:
            dot, text = MUTED, tr("Looking for the console's pairing screen on the network...")
        aa_circle(self.window, dot, (x + 8, y + 13), 7)
        for line in self.wrap(text, self.small, main_w - 30):
            self.window.blit(self.small.render(line, True, dot if self.pair_found else MUTED),
                             (x + 24, y + 1))
            y += 24
        y += 10

        # The address, when it is not found by itself (or to connect after pairing)
        need_address = self.pair_code is not None and self.pair_code.state == "need_address"
        label = tr("IP address & Port (top of the Wireless debugging screen)") if need_address \
            else tr("IP address & Port shown under the code (only if not found)")
        self.window.blit(self.small.render(label, True, ACCENT if need_address else MUTED), (x, y))
        y += 28
        addr_box = pygame.Rect(x, y, min(340, main_w), 48)
        round_rect(self.window, (38, 38, 48), addr_box, border_radius=10)
        round_rect(self.window, ACCENT if self.pair_focus == "addr" else (74, 74, 90),
                         addr_box, width=2, border_radius=10)
        addr = self.pair_fields["addr"]
        cursor = "|" if self.pair_focus == "addr" and int(now * 2) % 2 == 0 else ""
        shown = self.font.render((addr + cursor) if addr else "192.168.1.20:37123", True,
                                 TEXT if addr else (92, 92, 106))
        self.window.blit(shown, (addr_box.x + 14, addr_box.centery - shown.get_height() // 2))
        y += 66

        action = tr("Connect") if need_address else tr("Pair")
        pair = Button((x, y, min(420, main_w), 64), action, self.start_code_pair, kind="hero2",
                      key="p:pair")
        pair.draw(self.window, self.title_font, mouse, self.anim, self.ripples, held)
        buttons.append(pair)
        y += 84

        for name, rect in (("code", code_rect), ("addr", addr_box)):
            def focus(name=name):
                self.pair_focus = name
            buttons.append(Button(rect, "", focus, kind="ghost", key=f"p:{name}"))

        # Where it stands, colour coded
        pairer = self.pair_code or (self.pair_qr if self.show_qr else None)
        if pairer:
            color = {"waiting": MUTED, "pairing": ACCENT, "connecting": ACCENT,
                     "need_address": ACCENT, "done": GOOD, "failed": BAD}[pairer.state]
            text = tr(pairer.status)
            if pairer.state in ("waiting", "pairing", "connecting"):
                text = text.rstrip(".") + "." * (1 + int(now * 2.5) % 3)
            aa_circle(self.window, color, (x + 9, y + 15), 8)
            for line in self.wrap(text, self.font, width - 30):
                self.window.blit(self.font.render(line, True, color), (x + 28, y))
                y += 32
            if pairer.state == "done":
                go = Button((x, y + 10, min(420, width), 68), tr("Start"), self.pair_start,
                            kind="hero", key="p:start")
                go.draw(self.window, self.title_font, mouse, self.anim, self.ripples, held)
                buttons.append(go)
                y += 90

        # A camera on the device? The QR code, on the side
        qr_toggle = Button((x + width - 290, top + 66 if not self.show_qr else top + 66, 290, 40),
                           tr("Hide the QR code") if self.show_qr
                           else tr("Device with a camera? QR code"),
                           self.toggle_qr, key="p:qr")
        if not self.show_qr:
            qr_toggle.rect.topleft = (x, y + 6)
            y += 56
        qr_toggle.draw(self.window, self.small, mouse, self.anim, self.ripples, held)
        buttons.append(qr_toggle)
        if self.show_qr:
            image = self.qr_surface(260)
            qr_rect = image.get_rect(topleft=(x + width - 275, top + 122))
            round_rect(self.window, PANEL, qr_rect.inflate(16, 16), border_radius=12)
            self.window.blit(image, qr_rect)
            caption = self.small.render(tr("Pair device with QR code"), True, MUTED)
            self.window.blit(caption, caption.get_rect(midtop=(qr_rect.centerx,
                                                               qr_rect.bottom + 14)))
        self.pair_height = y - top + 10
        self.anim.moving = True                     # dots and cursor move
        self.buttons = buttons

    def pair_start(self):
        self.close_pair()
        self.start_mirror()

    def set_lang(self, lang):
        global LANG
        LANG = lang
        self.dirty = True
        self.save()
        self.update_caption()

    def set_sound(self, sound):
        """Sound: on the console, on the PC, or both."""
        if sound == self.sound:
            return
        self.sound = sound
        self.save()
        self.dirty = True
        if self.state == "mirror":
            self.toast(tr("Sound: {s}").format(s=tr({"console": "Console", "pc": "PC",
                                                     "both": "Both"}[sound])))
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

    def files_button_text(self):
        """"Files", or the progress of the transfers: "Files 42%"."""
        progress = self.transfers.progress()
        if progress and progress[1]:
            return f"{tr('Files')} {int(100 * progress[0] / progress[1])}%"
        return tr("Files")

    def toolbar_buttons(self, offset=0):
        """Buttons at the top of the picture while mirroring: short labels,
        a colour dot for the colour code, on two rows if the window is narrow."""
        win_w = self.window.get_width()
        # (text, action, selected, dot, key)
        # Only what is used while playing; the rest is in the "More" list.
        screen_text = tr({"main": "Main screen", "bottom": "Bottom screen",
                          "both": "Both screens"}.get(self.screen_choice, "Main screen"))
        items = [(tr("Menu"), self.go_home, False, None, "t:menu"),
                 (screen_text, "screen", False, None, "t:screen"),
                 (tr(QUALITIES[self.quality][0]), "quality", False,
                  QUALITY_COLORS[self.quality], "t:quality"),
                 (tr("Gamepad") if self.pad_mode else tr("Keyboard"), "pad", False,
                  GOOD if self.pad_mode else None, "t:pad"),
                 (tr("Apps"), self.open_apps, self.apps_open, None, "t:apps"),
                 (self.files_button_text(), self.toggle_files, self.files_open, None,
                  "t:files"),
                 (tr("More"), "more", False, None, "t:more"),
                 ("", self.take_screenshot, False, None, "t:shot")]
        if self.is_recording():
            seconds = int(time.monotonic() - self.record_since)
            items.append((f"{seconds // 60}:{seconds % 60:02d}", self.toggle_recording, False,
                          BAD, "t:rec"))
        else:
            items.append(("", self.toggle_recording, False, BAD, "t:rec"))
        items.append(("", self.toggle_fullscreen, False, None, "t:full"))
        icons = {"t:menu": "menu", "t:full": "fullscreen", "t:shot": "camera",
                 "t:pad": "gamepad", "t:apps": "grid", "t:more": "sliders",
                 "t:files": "folder",
                 "t:rec": "stop" if self.is_recording() else "record"}
        tips = {"t:shot": tr("Screenshot (F9)"),
                "t:rec": tr("Stop the video (F10)") if self.is_recording()
                else tr("Record a video (F10)"),
                "t:full": (tr("Window") if self.fullscreen else tr("Full screen")) + " (F11)",
                "t:menu": "Esc", "t:more": tr("Refresh rate, sound, control, console screen..."),
                "t:pad": tr("Play with the keyboard as a gamepad (F6)"),
                "t:apps": tr("Open a game or an app of the console (F8)"),
                "t:files": tr("Send files to the console, get files from it (F12)")}
        gap, height = 8, 40
        widths = [(48 if not text else
                   max(96, self.small.size(text)[0] + (38 if dot else 26)
                       + (26 if key in icons else 0)))
                  + (14 if isinstance(action, str) else 0)
                  for text, action, _, dot, key in items]
        rows, row, used = [], [], 0
        for item, w in zip(items, widths):
            if row and used + gap + w > win_w - 20:
                rows.append(row)
                row, used = [], 0
            row.append((item, w))
            used += w + (gap if len(row) > 1 else 0)
        rows.append(row)
        buttons = []
        y = 9 + offset
        for row in rows:
            total = sum(w for _, w in row) + gap * (len(row) - 1)
            x = (win_w - total) // 2
            for (text, action, selected, dot, key), w in row:
                menu = action if isinstance(action, str) else None
                if menu:                  # opens a list to choose directly
                    action = (lambda m=menu: self.toggle_dropdown(m))
                    selected = self.dropdown is not None and self.dropdown[0] == menu
                button = Button((x, y, w, height), text, action, selected, dot=dot, key=key,
                                icon=icons.get(key), tip=tips.get(key))
                button.menu = menu
                buttons.append(button)
                x += w + gap
            y += height + 8
        self.toolbar_height = y - offset + 2
        return buttons

    # -- lists in the toolbar: choose directly --------------------------------

    def dropdown_items(self, menu):
        """[(label, action, chosen, colour dot)] for one toolbar list."""
        if menu == "screen":
            items = [(tr(name), (lambda c=c: self.show_screens(c)), self.screen_choice == c,
                      None)
                     for c, name in (("main", "Main screen"), ("bottom", "Bottom screen"),
                                     ("both", "Both screens"))]
            if self.screen_choice == "both":
                items.append((tr("Layout"), None, False, None))
                items += [(tr(name), (lambda c=c: self.choose_layout(c)), self.layout == c, None)
                          for c, name in (("stacked", "Stacked"), ("side", "Side by side"),
                                          ("thor", "Thor view"))]
                if self.layout == "thor":
                    items.append((tr("Set up buttons"), self.start_teach, False, None))
            return items
        if menu == "more":
            sound = {"console": "Console", "pc": "PC", "both": "Both"}
            items = [(tr("Sound"), None, False, None)]
            items += [(tr(sound[c]), (lambda c=c: self.set_sound(c)), self.sound == c, None)
                      for c in ("console", "pc", "both")]
            items.append((tr("Control from the PC"), None, False, None))
            items += [(tr("Off"), lambda: self.set_control(False), not self.control, None),
                      (tr("On"), lambda: self.set_control(True), self.control, GOOD)]
            items.append((tr("Console screen"), None, False, None))
            items += [(screen_label(m), (lambda m=m: self.set_console_screen(m)),
                       self.console_screen == m,
                       CONSOLE_SCREEN_COLORS[m] if m != "on" else None)
                      for m in ("on", "dark", "off")]
            items.append((tr("Console refresh rate"), None, False, None))
            items += [("60 Hz", lambda: self.set_refresh(60), self.refresh == 60,
                       REFRESH_COLORS[60]),
                      ("120 Hz", lambda: self.set_refresh(120), self.refresh == 120,
                       REFRESH_COLORS[120])]
            items.append((tr("Console gamepad"), None, False, None))
            items += [(tr(label), (lambda m=m: self.set_face_mode(m)), self.face_mode == m, None)
                      for m, label in FACE_MODES.items()]
            if self.screen_choice == "both" and self.layout == "thor":
                items.append((tr("Thor view"), None, False, None))
                items.append((tr("Set up buttons") + "   F7", self.start_teach, False, None))
            return items
        if menu == "layout":
            return [(tr(name), (lambda c=c: self.choose_layout(c)), self.layout == c, None)
                    for c, name in (("stacked", "Stacked"), ("side", "Side by side"),
                                    ("thor", "Thor view"))]
        if menu == "quality":
            items = []
            for q in QUALITY_ORDER:
                label, _, usb, wifi = QUALITIES[q]
                rate = wifi if self.mode == "wifi" else usb
                items.append((f"{tr(label)}   {rate} Mbit/s", (lambda q=q: self.set_quality(q)),
                              self.quality == q, QUALITY_COLORS[q]))
            return items
        if menu == "refresh":
            return [("60 Hz", lambda: self.set_refresh(60), self.refresh == 60, REFRESH_COLORS[60]),
                    ("120 Hz", lambda: self.set_refresh(120), self.refresh == 120,
                     REFRESH_COLORS[120])]
        if menu == "sound":
            return [(tr(name), (lambda c=c: self.set_sound(c)), self.sound == c, None)
                    for c, name in (("console", "Console"), ("pc", "PC"), ("both", "Both"))]
        if menu == "control":
            return [(tr("Off"), lambda: self.set_control(False), not self.control, None),
                    (tr("On"), lambda: self.set_control(True), self.control, GOOD)]
        if menu == "pad":
            return [(tr("Keyboard: typing"), lambda: self.set_pad_mode(False),
                     not self.pad_mode, None),
                    (tr("Keyboard: gamepad"), lambda: self.set_pad_mode(True),
                     self.pad_mode, GOOD),
                    (tr("Gamepad keys..."), self.open_pad_setup, False, None)]
        if menu == "console":
            return [(screen_label(m), (lambda m=m: self.set_console_screen(m)),
                     self.console_screen == m,
                     CONSOLE_SCREEN_COLORS[m] if m != "on" else None)
                    for m in ("on", "dark", "off")]
        return []

    def toggle_dropdown(self, menu):
        if self.dropdown and self.dropdown[0] == menu:
            self.dropdown = None
        else:
            self.dropdown = (menu, time.monotonic())
        self.dirty = True

    def draw_dropdown(self, toolbar, mouse, held):
        """The open list, under its toolbar button. Returns its Buttons."""
        if not self.dropdown:
            return []
        menu, since = self.dropdown
        anchor = next((b for b in toolbar if b.menu == menu), None)
        if anchor is None:
            self.dropdown = None
            return []
        items = self.dropdown_items(menu)
        item_h = 38 if len(items) > 8 else 40
        col_w = max(self.small.size(t)[0] for t, _, _, _ in items) + 96
        y = anchor.rect.bottom + 6
        # Too tall for the window: two columns, cut at a heading
        places = [(0, i) for i in range(len(items))]
        columns = 1
        if y + 8 + item_h * len(items) > self.window.get_height() - 8:
            heads = [i for i, it in enumerate(items) if it[1] is None and i > 0]
            if heads:
                cut = min(heads, key=lambda i: abs(i - len(items) / 2))
                places = [(0, i) if i < cut else (1, i - cut) for i in range(len(items))]
                columns = 2
        rows = max(r for _, r in places) + 1
        width = max(anchor.rect.w, col_w * columns)
        col_w = width // columns
        x = min(max(8, anchor.rect.x), self.window.get_width() - width - 8)
        opening = ease(min(1.0, (time.monotonic() - since) / 0.16))
        if opening < 1:
            self.anim.moving = True
        height = 8 + item_h * rows
        # Drawn straight on the window with solid colours: nothing of the
        # picture shows through, whatever is under the mouse.
        win = self.window
        clip = win.get_clip()
        win.set_clip(pygame.Rect(x - 4, y - 4, width + 8, int((height + 8) * opening)))
        shadow = pygame.Surface((width + 16, height + 16), pygame.SRCALPHA)
        round_rect(shadow, (0, 0, 0, 120), shadow.get_rect(), border_radius=16)
        win.blit(shadow, (x - 8, y - 4))
        panel_rect = pygame.Rect(x, y, width, height)
        round_rect(win, (26, 26, 33), panel_rect, border_radius=12)
        round_rect(win, (78, 78, 94), panel_rect, width=1, border_radius=12)
        buttons = []
        for i, (text, action, chosen, dot) in enumerate(items):
            col, r = places[i]
            row = pygame.Rect(x + 4 + col * col_w, y + 4 + r * item_h, col_w - 8, item_h)
            if action is None:                       # a small heading
                label = self.small.render(text.upper() if LANG == "en" else text, True, MUTED)
                win.blit(label, (row.x + 12, row.bottom - label.get_height() - 4))
                continue
            hover = self.anim.go(("dd", menu, i), 1.0 if row.collidepoint(mouse) else 0.0, 20)
            base = (26, 26, 33)
            if chosen:
                base = mix(base, ACCENT, 0.22)
            fill = mix(base, (255, 255, 255), 0.10 * hover + (0.05 if held and hover > 0.5 else 0))
            if chosen or hover > 0.01:
                round_rect(win, fill, row, border_radius=9)
            left = row.x + 14
            if dot:
                aa_circle(win, dot, (left + 6, row.centery), 6)
            label = self.small.render(text, True, ACCENT if chosen else TEXT)
            win.blit(label, (left + 22, row.centery - label.get_height() // 2))
            if chosen:                               # a check mark
                cx, cy = row.right - 20, row.centery
                pygame.draw.lines(win, ACCENT, False,
                                  [(cx - 6, cy), (cx - 2, cy + 4), (cx + 6, cy - 5)], 3)

            def choose(action=action):
                self.dropdown = None
                action()
            buttons.append(Button(row, text, choose, kind="ghost", key=f"dd:{menu}:{i}"))
        win.set_clip(clip)
        return buttons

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
        flash = (time.monotonic() - self.flash_since) / 0.35
        if flash < 1:                       # screenshot: a short white flash
            veil = pygame.Surface((win_w, win_h))
            veil.fill((255, 255, 255))
            veil.set_alpha(int(150 * (1 - ease(flash))))
            self.window.blit(veil, (0, 0))
            self.anim.moving = True
        self.draw_indicator(win_w, win_h)
        self.buttons = []
        self.tips = []
        level = self.anim.go("toolbar", 1.0 if self.toolbar_shown else 0.0, 16)
        if level > 0.01:
            bar_h = getattr(self, "toolbar_height", 58)
            offset = int(-bar_h * (1 - ease(level)))
            buttons = self.toolbar_buttons(offset)
            bar = pygame.Surface((win_w, self.toolbar_height), pygame.SRCALPHA)
            bar.fill((0, 0, 0, int(165 * level)))
            self.window.blit(bar, (0, offset))
            held = pygame.mouse.get_pressed()[0]
            for button in buttons:
                button.draw(self.window, self.small, mouse, self.anim, self.ripples, held)
            listed = self.draw_dropdown(buttons, mouse, held)
            if self.toolbar_shown:
                # the open list first: it lies over the picture and the toolbar
                self.buttons = listed + buttons
                if not self.dropdown and not held:
                    self.tips = [(b.rect, b.tip) for b in buttons if b.tip]
                    self.draw_tip(mouse)
        else:
            self.dropdown = None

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
            round_rect(layer, (34, 34, 40, int(255 * frame_level)), layer.get_rect(),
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
                round_rect(layer, (*ACCENT, int(160 * alpha * (0.6 + 0.4 * pulse))),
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
        self.text_center(tr(title), y - 34, self.font, TEXT)
        round_rect(self.window, (40, 40, 50), (x, y, width, 10), border_radius=5)
        fill = max(10, int(width * progress))
        round_rect(self.window, ACCENT, (x, y, fill, 10), border_radius=5)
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
                color, radius = GOOD, 6
            elif i == index:
                pulse = 0.5 + 0.5 * pygame.math.Vector2(1, 0).rotate(now * 300).x
                color, radius = mix(ACCENT, (255, 230, 170), pulse * 0.5), 6 + int(pulse * 2)
            else:
                color, radius = (70, 70, 84), 5
            aa_circle(self.window, color, (cx, cy), radius)
            label = self.small.render(tr(text), True, TEXT if i <= index else MUTED)
            self.window.blit(label, label.get_rect(center=(cx, cy + 24)))
        link = {"usb": "over USB", "wifi": "over Wi-Fi"}.get(self.mode)
        if self.status:
            self.text_center(tr(self.status), y + 104, self.small,
                             WIFI if self.status.startswith("Looking") else BAD)
        elif link:
            self.text_center(tr(link), y + 104, self.small, GOOD if self.mode == "usb" else WIFI)
        self.text_center(tr("Esc: back to the menu"), y + 134, self.small, MUTED)

    def draw_indicator(self, win_w, win_h):
        """Small pill in the corner, colour coded: link (green USB, blue
        Wi-Fi, gold connecting), quality, console Hz, pictures per second
        (green smooth, gold so-so, red choppy), and short messages.
        Bright when the mouse moves, faint otherwise."""
        now = time.monotonic()
        lines = []                       # ([(text, colour)], level, dot)
        if self.toast_text and now < self.toast_until + 0.4:
            fade_in = min(1.0, (now - self.toast_since) / 0.2)
            fade_out = min(1.0, max(0.0, (self.toast_until + 0.4 - now) / 0.4))
            lines.append(([(self.toast_text, TEXT)], min(fade_in, fade_out), None))
        if self.show_info and self.state == "mirror":
            switching = self.need_connect or self.connecting or self.pending is not None
            if self.status:
                dot, link = BAD, tr("Connecting...")
            elif switching and self.views and any(v.has_picture() for v in self.views):
                dot, link = ACCENT, tr("Connecting...")
            elif self.mode == "usb":
                dot, link = GOOD, "USB"
            elif self.mode == "wifi":
                dot, link = WIFI, "Wi-Fi"
            else:
                dot, link = (120, 120, 135), "..."
            parts = []
            if self.is_recording():
                seconds = int(now - self.record_since)
                parts.append((f"REC {seconds // 60}:{seconds % 60:02d}", BAD))
            parts += [(link, dot),
                     (tr(QUALITIES[self.quality][0]), QUALITY_COLORS[self.quality]),
                     (f"{self.refresh} Hz", REFRESH_COLORS[self.refresh])]
            if self.mode and not switching:
                parts.append((f"{self.fps_value:.0f} fps", fps_color(self.fps_value)))
            if self.console_screen != "on":
                parts.append((tr("screen dark" if self.console_screen == "dark"
                                 else "screen off"), CONSOLE_SCREEN_COLORS[self.console_screen]))
            bright = 1.0 if (self.toolbar_shown or now - self.last_motion < 2.5) else 0.6
            level = self.anim.go("info", bright, 8)
            lines.append((parts, level, dot))
        y = win_h - 12
        for parts, level, dot in reversed(lines):
            if level <= 0.01:
                continue
            surfs = [self.small.render(text, True, color) for text, color in parts]
            gap = 16
            text_w = sum(s.get_width() for s in surfs) + gap * (len(surfs) - 1)
            extra = 18 if dot else 0
            h = max(s.get_height() for s in surfs) + 10
            w = text_w + 22 + extra
            y -= h
            pill = pygame.Surface((w, h), pygame.SRCALPHA)
            round_rect(pill, (10, 10, 14, int(200 * level)), pill.get_rect(),
                             border_radius=h // 2)
            if dot:
                aa_circle(pill, (*dot, int(255 * level)), (15, h // 2), 6)
            at = 11 + extra
            for i, surf in enumerate(surfs):
                if i:
                    aa_circle(pill, (90, 90, 100, int(255 * level)),
                                       (at - gap // 2, h // 2), 2)
                surf.set_alpha(int(255 * level))
                pill.blit(surf, (at, 5))
                at += surf.get_width() + gap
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
        toolbar = self.state == "mirror" and (now - self.last_motion < 2.5
                                              or self.dropdown is not None)
        if toolbar != self.toolbar_shown:
            self.toolbar_shown = toolbar
            pygame.mouse.set_visible(toolbar or self.state == "home" or not self.fullscreen)
            self.dirty = True
        if self.state == "mirror" and self.pad and now - self.last_anim >= 1 / 60 \
                and self.pad_animating():
            self.dirty = True
        if self.animating:
            self.dirty = True
        if self.state == "mirror" and self.views and self.is_recording() \
                and int(now) != getattr(self, "rec_tick", None):
            self.rec_tick = int(now)        # the recording clock
            self.dirty = True
        if not self.dirty:
            return
        self.dirty = False
        self.last_anim = now
        self.ripples = [r for r in self.ripples if now - r[2] < 0.45]

        mouse = pygame.mouse.get_pos()
        win_w, win_h = self.window.get_size()
        if self.state in ("home", "pair"):
            if self.state == "home":
                self.draw_home(mouse)
            else:
                self.draw_pair(mouse)
            if self.toast_text:
                self.draw_indicator(win_w, win_h)
        else:
            self.draw_mirror(mouse)
        if self.apps_open and self.state == "mirror":
            self.draw_apps(mouse)
        elif self.apps_open:
            self.apps_open = False
        if self.files_open and self.state == "mirror":
            self.draw_files(mouse)
        elif self.files_open:
            self.files_open = False
        if self.pad_setup:
            self.draw_pad_setup(mouse)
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
        lines = [f"{APP} {VERSION}", ""] + HELP[LANG] + ["", tr("Click anywhere to close this help.")]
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
        self.pad = PadWatcher(self.serial, self.settings.get("thor_buttons"),
                              self.face_mode == "standard")
        if self.teach:
            self.pad.learner = self.on_learn
        self.pad_retry = time.monotonic() + 5

    def stop_pad(self):
        if self.pad:
            self.pad.stop()
            self.pad = None

    # -- "Set up buttons": press each button once ------------------------------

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

    def set_face_mode(self, mode):
        """The console's gamepad mode, Xbox or Standard: A / B and X / Y swap."""
        if mode == self.face_mode:
            return
        self.pad_release_all()
        self.face_mode = mode
        if self.pad:
            self.pad.standard = mode == "standard"
        self.save()
        log(f"Console gamepad: {mode} mode")
        self.toast(tr("Console gamepad: {mode}").format(mode=tr(FACE_MODES[mode])))
        self.dirty = True

    def reset_teach(self):
        """Forget every taught button: back to the codes of the AYN Thor."""
        with self.teach_lock:
            self.teach = None
        self.settings.pop("thor_buttons", None)
        if self.pad:
            self.pad.learner = None
            self.pad.custom = {}
        self.save()
        log("Buttons: back to default")
        self.toast("Buttons back to default")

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
        taught = {k: v for k, v in (self.settings.get("thor_buttons") or {}).items()
                  if v not in found}
        for name, codes in found.items():
            # a button that also sends a code of another button: keep only
            # the codes that are its own, when it has some
            own = [dc for dc in codes if len(exact[dc]) == 1] or codes
            for device, code in own:
                # the same code from two buttons: tell them apart by device
                key = f"{device} {code}" if len(uses[code]) > 1 else code
                taught[key] = name
        self.settings["thor_buttons"] = taught
        self.save()
        if self.pad:
            self.pad.custom = dict(taught)
        log(f"Buttons: saved {taught}")
        self.toast("Buttons saved: try them!", 3.5)

    def draw_teach(self, controls, g, s, ox, oy):
        teach = self.teach
        if not teach or teach["step"] >= len(TEACH_STEPS):
            return
        name, where = TEACH_STEPS[teach["step"]]
        control = controls.get(TEACH_PLACE.get(name, name))
        if control:
            kind, x, y, size, _ = control
            base_r = (size if isinstance(size, (int, float)) else max(size) / 2) * s
            pulse = (time.monotonic() * 1.6) % 1.0
            radius = int(base_r * (1.4 + 0.8 * pulse))
            ring = pygame.Surface((radius * 2 + 6, radius * 2 + 6), pygame.SRCALPHA)
            aa_circle(ring, (*ACCENT, int(230 * (1 - pulse))), (radius + 3, radius + 3),
                               radius, max(2, int(3 * s + 1)))
            at = (int(ox + x * s), int(oy + y * s))
            self.window.blit(ring, ring.get_rect(center=at))
            aa_circle(self.window, ACCENT, at, int(base_r * 1.3), max(2, int(2 * s + 1)))
        step = teach["step"] + 1
        win_w, win_h = self.window.get_size()
        self.text_box(tr("Set up buttons {step}/{total}: press {where} on the console").format(
                          step=step, total=len(TEACH_STEPS), where=tr(where)),
                      win_w // 2, 90)
        self.text_center(tr("Space: skip this one     Backspace: default buttons     Esc: cancel"),
                         130, self.small, TEXT)

    def pad_font(self, size):
        size = max(9, int(size))
        font = self.pad_fonts.get(size)
        if font is None:
            font = pygame.font.SysFont("segoeuibold,segoeui,arial", size, bold=True)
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
        round_rect(self.window, (22, 22, 27), hinge, border_radius=max(3, radius // 3))
        for box in (g["top"], g["bottom"]):
            body = rect(box)
            round_rect(self.window, (34, 34, 41), body, border_radius=radius)
            round_rect(self.window, (52, 52, 62), body, width=max(1, int(2 * s)),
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
                aa_circle(self.window, (18, 18, 22), (center[0], center[1] + max(1, int(3 * s))), r)
                aa_circle(self.window, mix(dim, level, bright), center, r)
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
                aa_circle(self.window, mix((70, 40, 30), max(moved, click, 0.25)),
                                   center, r + ring, ring)
                aa_circle(self.window, (26, 26, 32), center, r)
                knob = (int(center[0] + stick[0] * r * 0.42), int(center[1] + stick[1] * r * 0.42))
                level = max(click, moved * 0.5)
                aa_circle(self.window, (18, 18, 22), (knob[0], knob[1] + max(1, int(3 * s))), int(r * 0.6))
                aa_circle(self.window, mix((66, 66, 78), level), knob, int(r * 0.6))
                aa_circle(self.window, mix((86, 86, 100), level), knob, int(r * 0.42), max(1, int(2 * s)))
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
                    round_rect(self.window, mix(base, glow(arm)), box,
                                     border_radius=max(2, int(r * 0.12)))
            elif kind in ("shoulder", "trigger", "menu"):
                w, h = size
                box = pygame.Rect(0, 0, int(w * s), int(h * s))
                box.center = center
                level = glow(name)
                rounded = max(3, box.height // 2)
                shade = (40, 40, 49) if kind == "trigger" else base
                round_rect(self.window, mix(shade, level), box, border_radius=rounded)
                amount = triggers.get(name, 0.0) if kind == "trigger" else 0.0
                if amount > 0.02 and level < 1.0:
                    fill = box.copy()
                    fill.width = max(rounded * 2, int(box.width * amount))
                    if name == "r2":
                        fill.right = box.right
                    round_rect(self.window, mix(shade, 0.35 + amount * 0.65), fill,
                                     border_radius=rounded)
                if kind == "trigger":       # the label sits on the part above L1/R1
                    label_at = (center[0], box.y + int(box.height * 0.3))
                else:
                    label_at = center
                label(text, label_at, h * s * 0.5, max(level, amount))
            elif kind == "small":
                r = max(3, int(size * s))
                level = glow(name)
                aa_circle(self.window, (18, 18, 22), (center[0], center[1] + max(1, int(2 * s))), r)
                aa_circle(self.window, mix(base, level), center, r)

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
            aa_circle(ring, (*colour, alpha), (radius + 2, radius + 2), radius,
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
            self.toast(tr("Quality: {q}").format(q=self.quality_text()))
            return
        self.quality = quality
        log(f"Quality: {self.quality_text()}")
        self.toast(tr("Quality: {q}").format(q=self.quality_text()))
        self.save()
        self.update_caption()
        self.restart()

    def next_quality(self):
        index = QUALITY_ORDER.index(self.quality)
        self.set_quality(QUALITY_ORDER[(index + 1) % len(QUALITY_ORDER)])

    def next_screen(self):
        """main -> bottom -> both -> main."""
        current = self.screen_choice if self.screen_choice in SCREEN_MODES else "main"
        self.show_screens(SCREEN_MODES[(SCREEN_MODES.index(current) + 1) % len(SCREEN_MODES)])

    def show_screens(self, choice):
        """While mirroring: shows the main screen, the bottom one or both."""
        if choice == self.screen_choice and self.views:
            return
        self.screen_choice = choice
        log(f"Showing: {SCREEN_NAMES[self.screen_choice]}.")
        self.toast(tr("Showing: {s}").format(s=tr({"main": "Main screen",
                                                      "bottom": "Bottom screen",
                                                      "both": "Both screens"}[self.screen_choice])))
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
        self.choose_layout(LAYOUTS[(LAYOUTS.index(self.layout) + 1) % len(LAYOUTS)])

    def choose_layout(self, layout):
        self.layout = layout
        self.toast({"stacked": "Stacked, like on the console",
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
        panel = self.apps_open or self.files_open
        if panel and event.button == 1 and not self.pad_setup \
                and self.apps_header.collidepoint(event.pos):
            self.apps_drag = (event.pos[0] - self.apps_pos[0], event.pos[1] - self.apps_pos[1])
            return
        if panel or self.pad_setup:
            if event.button == 1:
                self.click(event.pos)
            return
        if self.dropdown and event.button == 1:
            self.click(event.pos)           # the list takes the click
            return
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
        if self.apps_drag is not None:
            self.apps_pos = (event.pos[0] - self.apps_drag[0], event.pos[1] - self.apps_drag[1])
            self.dirty = True
            return
        if self.pressed and self.controlling():
            index, (w, h, x, y) = self.pressed
            fx = min(1.0, max(0.0, (event.pos[0] - x) / w))
            fy = min(1.0, max(0.0, (event.pos[1] - y) / h))
            self.companion.touch(2, index, fx, fy)

    def mouse_up(self, event):
        if self.apps_drag is not None and event.button == 1:
            self.apps_drag = None
            return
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
        if self.state == "home" and not self.pad_setup:
            scale, ox, oy = self.home_map
            pos = ((pos[0] - ox) / scale, (pos[1] - oy) / scale)
        for button in self.buttons:
            if button.enabled and button.rect.collidepoint(pos):
                self.ripples.append((button.key, pos, time.monotonic()))
                if self.dropdown and not button.menu and not button.key.startswith("dd:"):
                    self.dropdown = None
                button.action()
                self.dirty = True
                return
        if self.dropdown:                   # a click elsewhere closes the list
            self.dropdown = None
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
            elif event.type == pygame.KEYDOWN and self.pad_setup:
                self.pad_setup_key(event)
            elif event.type == pygame.KEYDOWN and self.apps_open:
                self.apps_key(event)
            elif event.type == pygame.KEYDOWN and self.files_open:
                self.files_key(event)
            elif event.type == pygame.MOUSEWHEEL and self.files_open:
                self.files_scroll -= event.y * 90
                self.dirty = True
            elif event.type == pygame.MOUSEWHEEL and self.apps_open:
                self.apps_scroll -= event.y * 90
                self.dirty = True
            elif event.type == pygame.WINDOWFOCUSLOST:
                self.pad_release_all()      # keys let go outside the window
            elif event.type == pygame.KEYDOWN and self.state == "pair":
                self.pair_key(event)
            elif event.type == pygame.KEYDOWN and self.teach:
                if event.key == pygame.K_ESCAPE:
                    self.cancel_teach()
                elif event.key == pygame.K_SPACE:
                    self.skip_teach_step()
                elif event.key == pygame.K_BACKSPACE:
                    self.reset_teach()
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
        if self.pad_mode and self.state == "mirror" and not self.controlling() \
                and event.scancode in self.pad_by_scan():
            if action == 0:
                self.toast("Gamepad: waiting for the control of the console...")
                if self.pad_logged < 8:
                    self.pad_logged += 1
                    companion = self.companion
                    log(f"Gamepad: no control yet (control={self.control}, companion="
                        f"{'yes' if companion else 'no'}, socket="
                        f"{'yes' if companion and companion.has_control() else 'no'})")
            return True
        if not self.controlling() or event.key in (pygame.K_F11, pygame.K_ESCAPE, pygame.K_F6,
                                                    pygame.K_F7, pygame.K_F8, pygame.K_F9,
                                                    pygame.K_F10, pygame.K_F12):
            return False
        if self.pad_mode:
            name = self.pad_by_scan().get(event.scancode)
            if name:
                if self.pad_logged < 8:
                    self.pad_logged += 1
                    log(f"Gamepad: key {pygame.key.name(event.key)} (scancode "
                        f"{event.scancode}) -> {name} {'down' if action == 0 else 'up'}")
                self.pad_press(name, action == 0)
                return True
            if action == 0 and self.pad_logged < 8:
                self.pad_logged += 1
                log(f"Gamepad: key {pygame.key.name(event.key)} (scancode {event.scancode}) "
                    "is not a gamepad key")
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
        self.toast(tr("Pasted on the console ({n} characters)").format(n=len(text)))

    def check_copies(self):
        """A toast when something copied on the console reached the PC."""
        companion = self.companion
        if companion and companion.copied_at and companion.copied_at != self.copy_seen:
            self.copy_seen = companion.copied_at
            self.toast("Copied from the console: paste it on the PC with Ctrl+V")

    def handle_key(self, key):
        """Keyboard shortcuts. Returns False to quit."""
        if key == pygame.K_ESCAPE:
            if self.files_open:
                self.close_files()
            elif self.dropdown:
                self.dropdown = None
                self.dirty = True
            elif self.show_help:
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
        elif key == pygame.K_F6:
            self.set_pad_mode(not self.pad_mode)
        elif key == pygame.K_F8:
            self.close_apps() if self.apps_open else self.open_apps()
        elif key == pygame.K_F12:
            self.toggle_files()
        elif key == pygame.K_F9:
            self.take_screenshot()
        elif key == pygame.K_F10:
            self.toggle_recording()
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
        elif key in (pygame.K_t, pygame.K_F7):
            self.start_teach()
        elif key == pygame.K_o:
            self.next_console_screen()
        elif key == pygame.K_r:
            self.next_refresh()
        return True

    # -- main loop -------------------------------------------------------

    def run(self):
        clock = pygame.time.Clock()
        try:
            while True:
                if not self.handle_events():
                    break
                self.check_copies()
                self.check_transfers()
                if not self.check_updater():
                    break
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
    # Finding consoles on the network (wireless debugging) needs adb's mDNS
    os.environ.setdefault("ADB_MDNS_OPENSCREEN", "1")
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
        text = (f"{APP} stopped because of an error.\n\n{details.splitlines()[-1]}\n\n"
                f"Details are in {LOG_FILE}\n\n"
                "Open the bug report page on GitHub? (attach thor_mirror.log)")
        print(text, flush=True)
        answer = 0
        if os.name == "nt":
            try:
                import ctypes
                # MB_YESNO | MB_ICONERROR -> 6 = Yes
                answer = ctypes.windll.user32.MessageBoxW(None, text, APP, 0x4 | 0x10)
            except Exception:
                pass
        if answer == 6:
            open_url(ISSUES_URL)
        sys.exit(1)
