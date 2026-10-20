"""PyInstaller entry point; the modes live in ``app.exelaunch``."""

from __future__ import annotations

from app.exelaunch import main

if __name__ == "__main__":
    raise SystemExit(main())
