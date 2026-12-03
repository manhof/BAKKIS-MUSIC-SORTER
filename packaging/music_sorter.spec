# PyInstaller spec for Music Sorter. Built by ../build_mac_app.sh; see ../PACKAGING.md.
#
# Windowed macOS .app targeting Apple Silicon (arm64) by default (or universal2 if configured).
# pywebview uses macOS system WebKit, so no heavy browser engines are bundled.
import os
import platform
import re
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
APP_NAME = "Music Sorter"
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "bakkis_sorter" / "__init__.py").read_text()).group(1)
IDENTITY = os.environ.get("CODESIGN_IDENTITY") or None
TARGET_ARCH = os.environ.get("MUSIC_SORTER_ARCH") or os.environ.get("BAKKIS_ARCH", platform.machine())

# Collect libsonare native dylib, signatures, and models
sonare_datas, sonare_binaries, sonare_hidden = collect_all("libsonare")

datas = [
    (str(ROOT / "bakkis_sorter" / "web"), "bakkis_sorter/web"),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD_PARTY_LICENSES.txt"), "."),
] + sonare_datas

binaries = sonare_binaries
hiddenimports = ["webview.platforms.cocoa", "libsonare", "tinytag"] + sonare_hidden

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PIL", "pytest", "PyInstaller", "setuptools", "mutagen"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    target_arch=TARGET_ARCH,
    codesign_identity=IDENTITY,
    entitlements_file=str(ROOT / "packaging" / "entitlements.plist") if IDENTITY else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME)
app = BUNDLE(
    coll,
    name=f"{APP_NAME}.app",
    icon=str(ROOT / "assets" / "icon" / "AppIcon.icns"),
    bundle_identifier="com.musicsorter.app",
    version=VERSION,
    info_plist={
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "13.0",
        "LSApplicationCategoryType": "public.app-category.music",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "MIT License. Originally created by BAKKIS.",
    },
)
