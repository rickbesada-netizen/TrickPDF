"""Finds, downloads and installs new TrickPDF builds from GitHub Releases.

Every build publishes latest.json: its version, build number, and the SHA-256 of each
download. The app reads it in the background, downloads the file that suits how it was
installed, and checks the hash before anything runs.
"""

import ctypes
import glob
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import urllib.request

from PySide6.QtCore import QObject, Signal

try:
    from buildinfo import BUILD  # written by the GitHub build
except ImportError:
    BUILD = 0

RELEASES = "https://github.com/rickbesada-netizen/TrickPDF/releases/latest"
DOWNLOADS = "https://github.com/rickbesada-netizen/TrickPDF/releases/download/latest/"
# The build's own update test points this at a local server.
FEED = os.environ.get("TRICKPDF_UPDATE_FEED") or DOWNLOADS
FILES = {"installed": "TrickPDF-Setup.exe", "portable": "TrickPDF.exe"}
RUNNING, INSTALLING = "TrickPDF.Running", "TrickPDF.Setup"  # Windows mutex names, also in the .iss
SYNCHRONIZE = 0x00100000


def install_kind():
    """'installed', 'portable', or None (run from source, or an unknown layout)."""
    if not getattr(sys, "frozen", False) or not sys.platform.startswith("win"):
        return None
    folder = os.path.dirname(os.path.abspath(sys.executable))
    if glob.glob(os.path.join(folder, "unins*.exe")):
        return "installed"
    inside = os.path.abspath(getattr(sys, "_MEIPASS", folder)).lower()
    return None if inside.startswith(folder.lower() + os.sep) else "portable"


def for_everyone():
    """Installed for all users? Then installing needs an administrator prompt."""
    exe = os.path.abspath(sys.executable).lower()
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    return any(r and exe.startswith(r.lower() + os.sep) for r in roots)


def version_key(version, build=0):
    nums = tuple(int(n) for n in re.findall(r"\d+", str(version))[:3])
    return nums + (0,) * (3 - len(nums)) + (int(build or 0),)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _open(url):
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):  # Windows' own certificates are loaded already
        pass
    req = urllib.request.Request(url, headers={"User-Agent": "TrickPDF", "Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=30, context=context)


# ------------------------------------------------------------- Windows mutexes
_mutex = None


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = k.OpenMutexW.restype = ctypes.c_void_p
    k.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    k.OpenMutexW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    return k


def _exists(name):
    if not sys.platform.startswith("win"):
        return False
    k = _kernel32()
    h = k.OpenMutexW(SYNCHRONIZE, 0, name)
    if h:
        k.CloseHandle(h)
    return bool(h)


def mark_running():
    """Lets the installer see that TrickPDF is open."""
    global _mutex
    if sys.platform.startswith("win") and not _mutex:
        _mutex = _kernel32().CreateMutexW(None, 0, RUNNING)


def others_running():
    """Is another TrickPDF window open? (It may hold unsaved work.)"""
    global _mutex
    if _mutex:
        _kernel32().CloseHandle(_mutex)
        _mutex = None
    found = _exists(RUNNING)
    mark_running()
    return found


def being_installed():
    return _exists(INSTALLING)


# -------------------------------------------------------------------- updater
class Updater(QObject):
    """Checks and downloads on a background thread; signals arrive on the window's."""
    ready = Signal(str)              # version: downloaded and verified
    available = Signal(str)          # version: exists, but this copy can't install it itself
    current = Signal()               # already the newest
    failed = Signal(str)
    progress = Signal(int)           # percent downloaded

    def __init__(self, version, folder, parent=None):
        super().__init__(parent)
        self.key = version_key(version, BUILD)
        self.folder = os.path.join(folder, "updates")
        self.kind = install_kind()
        self.file = self.hash = self.version = None
        self._busy = threading.Lock()

    def check(self):
        """Start a check. False if one is already going on."""
        if not self._busy.acquire(blocking=False):
            return False
        threading.Thread(target=self._work, daemon=True).start()
        return True

    def _work(self):
        try:
            signal, args = self._look()
        except Exception as ex:
            signal, args = self.failed, (str(ex),)
        finally:
            self._busy.release()
        try:
            signal.emit(*args)
        except RuntimeError:  # the window has closed
            pass

    def _look(self):
        with _open(FEED + "latest.json") as r:
            info = json.loads(r.read(100_000))
        version = str(info["version"])
        if version_key(version, info.get("build")) <= self.key:
            self._tidy(None)
            return self.current, ()
        if not self.kind:
            return self.available, (version,)
        name = FILES[self.kind]
        want = str(info["files"][name]["sha256"]).lower()
        os.makedirs(self.folder, exist_ok=True)
        path = os.path.join(self.folder, f"{want[:12]}-{name}")
        self._tidy(path)
        if not (os.path.exists(path) and sha256(path) == want):
            self._download(FEED + name, path, want)
        self.file, self.hash, self.version = path, want, version
        return self.ready, (version,)

    def _download(self, url, path, want):
        part, h, done, shown = path + ".part", hashlib.sha256(), 0, -1
        with _open(url) as r, open(part, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            for chunk in iter(lambda: r.read(1 << 18), b""):
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                pct = done * 100 // total if total else 0
                if pct != shown:
                    shown = pct
                    self.progress.emit(pct)
        if h.hexdigest() != want:  # cut short, or a new build is being published right now
            os.remove(part)
            raise ValueError("the download was incomplete; it will be tried again later")
        os.replace(part, path)

    def _tidy(self, keep):
        """Delete downloads from earlier updates."""
        for f in glob.glob(os.path.join(glob.escape(self.folder), "*")):
            if f != keep:
                try:
                    os.remove(f)
                except OSError:  # still in use: next time
                    pass

    def install(self, relaunch, document=None):
        """Start installing. The app must quit straight after. Raises if it can't start."""
        if not self.file or sha256(self.file) != self.hash:
            self.file = None
            raise ValueError("the downloaded update is damaged; check for updates again")
        # The started program must not take itself for a part of this one.
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
        if self.kind == "installed":
            args = [self.file, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL",
                    "/ALLUSERS" if for_everyone() else "/CURRENTUSER",
                    f"/relaunch={int(bool(relaunch))}"]
            if document:
                args.append(f"/openfile={document}")
            subprocess.Popen(args, close_fds=True, env=env, cwd=self.folder)
            return
        exe = os.path.abspath(sys.executable)
        new, old = exe + ".new", exe + ".old"
        shutil.copyfile(self.file, new)
        if os.path.exists(old):
            os.remove(old)
        os.rename(exe, old)  # Windows lets a running program be renamed, not replaced
        try:
            os.rename(new, exe)
        except OSError:
            os.rename(old, exe)
            raise
        if relaunch:
            subprocess.Popen([exe, "--updated"] + ([document] if document else []),
                             close_fds=True, env=env, cwd=os.path.dirname(exe))


def clean_portable():
    """Remove the previous portable exe left behind by an update."""
    if install_kind() == "portable":
        try:
            os.remove(os.path.abspath(sys.executable) + ".old")
        except OSError:  # none, or it is still closing
            pass
