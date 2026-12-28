"""Build ~/Applications/Jarvis.app: a small native launcher (app/launcher.c) that runs this project's
Python code inside the app's own process, so macOS asks for permissions as "Jarvis".

Run:  uv run scripts/build_app.py

Only the launcher, icon and Info.plist live in the app; the Python code stays in this folder, so
editing Jarvis never needs a rebuild. Rebuilding re-signs the app, and macOS may then ask for its
permissions again.
"""

import plistlib
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.config import ROOT  # noqa: E402

APP = Path.home() / "Applications" / "Jarvis.app"
BUNDLE_ID = "com.jarvis.assistant"
VENV_PYTHON = ROOT / ".venv" / "bin" / "python"

INFO = {
    "CFBundleName": "Jarvis",
    "CFBundleDisplayName": "Jarvis",
    "CFBundleIdentifier": BUNDLE_ID,
    "CFBundleExecutable": "Jarvis",
    "CFBundleIconFile": "AppIcon",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "CFBundleShortVersionString": "1.0",
    "LSMinimumSystemVersion": "14.0",
    "LSUIElement": True,  # menu-bar app: no Dock icon
    "NSHighResolutionCapable": True,
    "NSMicrophoneUsageDescription":
        "Jarvis listens for “Hey Jarvis” and to what you say after it. Audio never leaves this Mac.",
    "NSCalendarsFullAccessUsageDescription":
        "Jarvis reads your calendar when you ask what's on, and adds events after you say yes.",
    "NSCalendarsUsageDescription":
        "Jarvis reads your calendar when you ask what's on, and adds events after you say yes.",
    "NSContactsUsageDescription":
        "Jarvis looks up a person's number or email when you ask it to message them.",
    "NSAppleEventsUsageDescription":
        "Jarvis controls apps like Music, Messages and Mail when you ask, after you say yes.",
}


def python_home() -> Path:
    """The interpreter the venv points at, via uv's version-stable link (cpython-3.14-...), so a
    Python patch update doesn't break the app."""
    cfg = dict(line.split(" = ", 1) for line in (ROOT / ".venv" / "pyvenv.cfg").read_text().splitlines()
               if " = " in line)
    home = Path(cfg["home"]).parent
    version = sysconfig.get_python_version()
    lib = home / "lib" / f"libpython{version}.dylib"
    if not lib.exists():
        raise SystemExit(f"{lib} is missing; this Python can't be embedded. Run `uv sync` and try again.")
    return home


def build_launcher(out: Path):
    home = python_home()
    version = sysconfig.get_python_version()
    subprocess.run(["clang", "-O2", "-Wall", "-o", str(out), str(ROOT / "app" / "launcher.c"),
                    f"-I{home}/include/python{version}", f"-L{home}/lib", f"-lpython{version}",
                    f'-DJARVIS_PROJECT="{ROOT}"', f'-DJARVIS_PYTHON="{VENV_PYTHON}"'], check=True)
    # The library records its exact patch-version path; point at the stable link instead.
    linked = subprocess.run(["otool", "-L", str(out)], capture_output=True, text=True, check=True).stdout
    old = next(line.split()[0] for line in linked.splitlines() if "libpython" in line)
    subprocess.run(["install_name_tool", "-change", old, str(home / "lib" / f"libpython{version}.dylib"),
                    str(out)], check=True)


# ---- icon: the holographic rings orb on a dark rounded square --------------------------------

def render_icon(size: int = 1024) -> np.ndarray:
    """RGBA float image. Same shapes as the "rings" orb in jarvis/ui/orb.html, frozen mid-listen."""
    y, x = (np.mgrid[0:size, 0:size] + 0.5) / size * 2 - 1
    y = -y
    # macOS icon grid: an 824/1024 rounded square ("squircle"-ish superellipse).
    half = 824 / 1024
    sx, sy = np.abs(x) / half, np.abs(y) / half
    shape = np.clip((1 - (sx ** 5 + sy ** 5) ** (1 / 5)) * size / 3, 0, 1)
    bg = np.stack([0.035 + 0.03 * (1 - y) / 2, 0.05 + 0.04 * (1 - y) / 2, 0.10 + 0.07 * (1 - y) / 2], -1)

    uv = np.stack([x, y], -1) / 0.80  # the orb fills most of the square
    r = np.linalg.norm(uv, axis=-1)
    an = np.arctan2(uv[..., 1], uv[..., 0]) / (2 * np.pi) + 0.5
    L, spin = 0.15, 0.6

    def band(d, w):
        return 1 - np.clip(np.abs(d) / w, 0, 1) ** 2 * (3 - 2 * np.clip(np.abs(d) / w, 0, 1))

    def smooth(a, b, v):
        t = np.clip((v - a) / (b - a), 0, 1)
        return t * t * (3 - 2 * t)

    e = 1.1 * np.exp(-(r / (0.09 + 0.06 * L)) ** 2) + (0.028 + 0.03 * L) / (r + 0.035)
    e += 0.95 * band(r - (0.27 + 0.05 * L), 0.009)
    e += 0.75 * smooth(0.30, 0.36, np.mod(an * 14 + spin * 0.55, 1)) * band(r - (0.42 + 0.08 * L), 0.013)
    R3 = 0.58 + 0.11 * L
    e += 0.8 * smooth(-0.1, 0.05, np.sin((an - spin * 0.22) * 2 * np.pi * 2) - 0.15) * band(r - R3, 0.008)
    e += 0.10 * np.exp(-((r - R3) / 0.10) ** 2)
    tick = 1 - smooth(0.12, 0.2, np.mod(an * 72 - spin * 0.07, 1))
    major = 1 - smooth(0.10, 0.2, np.mod(an * 8 - spin * 0.07 / 9, 1))
    e += 0.38 * tick * band(r - (0.74 + 0.09 * L), 0.024 + 0.02 * major)
    e *= 1 - smooth(0.86, 1.0, r)
    cyan = np.array([0.30, 0.84, 1.00])
    glow = e[..., None] * cyan + np.maximum(e - 1, 0)[..., None] * 0.6

    rgb = np.clip(bg + glow, 0, 1)
    return np.concatenate([rgb * shape[..., None], shape[..., None]], -1)  # premultiplied


def write_png(path: Path, rgba: np.ndarray):
    """Minimal PNG writer (straight alpha, 8-bit), so the build needs no imaging library."""
    alpha = rgba[..., 3:4]
    rgb = np.where(alpha > 0, rgba[..., :3] / np.maximum(alpha, 1e-6), 0)
    img = (np.concatenate([rgb, alpha], -1) * 255 + 0.5).clip(0, 255).astype(np.uint8)
    h, w, _ = img.shape
    raw = b"".join(b"\x00" + img[row].tobytes() for row in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def build_icon(resources: Path, work: Path):
    master = work / "icon_1024.png"
    write_png(master, render_icon())
    iconset = work / "AppIcon.iconset"
    iconset.mkdir()
    for pt in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = pt * scale
            name = f"icon_{pt}x{pt}{'@2x' if scale == 2 else ''}.png"
            subprocess.run(["sips", "-z", str(px), str(px), str(master), "--out", str(iconset / name)],
                           check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(resources / "AppIcon.icns")], check=True)
    shutil.copy(master, ROOT / "app" / "icon_1024.png")  # kept for the README / a look


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        app = work / "Jarvis.app"
        macos, resources = app / "Contents" / "MacOS", app / "Contents" / "Resources"
        macos.mkdir(parents=True)
        resources.mkdir()
        print("Compiling the launcher...")
        build_launcher(macos / "Jarvis")
        print("Drawing the icon...")
        build_icon(resources, work)
        with (app / "Contents" / "Info.plist").open("wb") as f:
            plistlib.dump(INFO, f)
        # Ad-hoc signature: macOS ties the app's permissions to it.
        subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True)
        APP.parent.mkdir(exist_ok=True)
        if APP.exists():
            shutil.rmtree(APP)
        shutil.move(str(app), APP)
    # Tell Finder and Launch Services about the new app and icon.
    subprocess.run(["/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/"
                    "Support/lsregister", "-f", str(APP)], check=True)
    print(f"Built {APP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
