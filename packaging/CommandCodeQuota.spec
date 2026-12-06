# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile build for the console exe.

The exe is GUI-subsystem (`console=False`): double-clicking it must not open a console.
It carries both modes - the panel and the `--service` backend - plus the web assets and
the mod sources the console installs. The system WebView2 runtime is deliberately not
bundled; it is the one external requirement the panel already documents.
"""

from pathlib import Path

HERE = Path(SPEC).resolve().parent
REPO = HERE.parent

datas = [
    (str(REPO / "app" / "web"), "app/web"),
    (str(REPO / "mod" / "index.ts"), "mod"),
    (str(REPO / "mod" / "package.json"), "mod"),
    (str(REPO / "assets" / "command-code-quota.ico"), "assets"),
]

# These are imported inside functions or resolved dynamically by dependencies, so the
# static walker cannot be trusted to bring them all in. `entry` is needed because the
# exe forwards --status / --install-mod / --serve to the same CLI the source uses.
hidden = [
    "entry",
    "app.chrome_mode",
    "app.credentials",
    "app.commandcode_api",
    "app.launch_shortcut",
    "app.mod_install",
    "app.opencode",
    "app.panel",
    "app.server",
    "app.service_health",
    "app.store",
    "app.system_theme",
    "app.transcripts",
    "app.watchdog",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "pythonnet",
    "bottle",
    "proxy_tools",
    "websocket",
]

a = Analysis(
    [str(REPO / "exe_entry.py")],
    pathex=[str(REPO)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "unittest",
        "pydoc_data",
        "matplotlib",
        "numpy",
        "scipy",
        "pandas",
        "kivy",
        "sdl2",
        "OpenGL",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CommandCodeQuota",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=str(REPO / "assets" / "command-code-quota.ico"),
)
