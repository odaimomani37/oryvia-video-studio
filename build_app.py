#!/usr/bin/env python3
"""Build signed local AppKit/WKWebView shell and desktop shortcut."""
import plistlib
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parent
app = Path("/Applications/Oryvia Video Studio.app")
contents = app / "Contents"
(contents / "MacOS").mkdir(parents=True, exist_ok=True)
(contents / "Resources").mkdir(parents=True, exist_ok=True)
build = root / "build"
build.mkdir(exist_ok=True)
subprocess.run(["/usr/bin/swiftc", "-O", str(root / "macos/Studio.swift"), "-framework", "AppKit", "-framework", "WebKit",
                "-o", str(contents / "MacOS/OryviaVideoStudio")], check=True)
iconset = build / "Studio.iconset"
iconset.mkdir(exist_ok=True)
for n in (16, 32, 128, 256, 512, 1024):
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((n*.07, n*.07, n*.93, n*.93), radius=n*.21, fill="#171b2c")
    d.rounded_rectangle((n*.19, n*.26, n*.81, n*.74), radius=n*.1, fill="#7457f5")
    d.polygon([(n*.44,n*.38),(n*.44,n*.62),(n*.64,n*.50)], fill="#ffffff")
    d.ellipse((n*.23,n*.30,n*.29,n*.36), fill="#65e7ed")
    if n != 1024:
        im.save(iconset / f"icon_{n}x{n}.png")
    if n >= 32:
        k = n // 2
        im.save(iconset / f"icon_{k}x{k}@2x.png")
subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(contents / "Resources/Studio.icns")], check=True)
info = {"CFBundleName": "Oryvia Video Studio", "CFBundleDisplayName": "Oryvia Video Studio", "CFBundleIdentifier": "ai.oryvia.video-studio",
        "CFBundleExecutable": "OryviaVideoStudio", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1", "CFBundleIconFile": "Studio", "LSMinimumSystemVersion": "14.0",
        "NSHighResolutionCapable": True, "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True}}
with (contents / "Info.plist").open("wb") as f:
    plistlib.dump(info, f)
subprocess.run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)], check=True)
support = Path.home() / "Library/Application Support/OryviaVideoStudio"
support.mkdir(parents=True, exist_ok=True)
shortcut = Path.home() / "Desktop/Oryvia Video Studio.app"
if shortcut.is_symlink():
    shortcut.unlink()
if not shortcut.exists():
    shortcut.symlink_to(app, target_is_directory=True)
print("APP", app)
print("DESKTOP", shortcut)
print("Backend starts on opening the app; no LaunchAgent bootstrap required.")
