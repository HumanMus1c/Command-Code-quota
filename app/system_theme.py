"""Resolve the operator's theme mode against the Windows app light/dark setting.

Both the console page and the panel's pre-window background read this one function, so
"跟随系统" cannot mean two things depending on which side asked first.
"""

from __future__ import annotations

try:  # pragma: no cover - exercised on Windows, where winreg exists
    import winreg
except ImportError:  # non-Windows test hosts still import the module
    winreg = None  # type: ignore[assignment]

MODES = ("system", "light", "dark")


def is_dark() -> bool:
    """True when Windows is set to the dark app theme; light on any read failure."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            try:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
            except FileNotFoundError:
                return False
    except OSError:
        return False


def resolve(mode: str) -> dict[str, str]:
    """Return the stored mode, the effective theme, and what Windows currently says."""
    mode = mode if mode in MODES else "system"
    system_dark = is_dark()
    dark = mode == "dark" or (mode == "system" and system_dark)
    return {
        "mode": mode,
        "effective": "dark" if dark else "light",
        "system": "dark" if system_dark else "light",
    }
