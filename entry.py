"""Command Code Quota launcher."""

from __future__ import annotations

import argparse
import json
import sys


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Command Code GOAT usage dashboard")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chrome", action="store_true",
                      help="run the server and open Chrome, which is how a browser session is captured")
    mode.add_argument("--panel", action="store_true",
                      help="open the dashboard in its own WebView2 window; never touches the service")
    mode.add_argument("--hud", action="store_true",
                      help="open the always-on-top readout window against the local service")
    mode.add_argument("--serve", action="store_true", help="run only the local server")
    mode.add_argument("--status", action="store_true", help="print backend / native plugin diagnostics")
    mode.add_argument("--install-mod", action="store_true",
                      help="build the readout payload and install it as a Command Code mod")
    mode.add_argument("--uninstall-mod", action="store_true",
                      help="remove the mod we installed, and only ours")
    mode.add_argument("--mod-status", action="store_true",
                      help="report whether the mod is installed and whether it matches the source")
    # Only the undo. Adding the debugging arguments to a shortcut was part of the
    # DevTools leg, and nothing offers it any more - but a machine still carrying that
    # patch needs the uninstaller to be able to take it back off.
    mode.add_argument("--uninstall-shortcut", action="store_true",
                      help="put the shortcut arguments back exactly as they were before we touched them")
    parser.add_argument("--host", default="127.0.0.1", help="server host")
    parser.add_argument("--port", type=int, default=18927,
                        help="server port; 18927 is what --status probes, 0 chooses a free port")
    parser.add_argument("--demo", action="store_true", help="show generated demo data")
    parser.add_argument("--no-browser", action="store_true", help="do not open Chrome in --chrome mode")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    from app.store import migrate_legacy_data_dir, migrate_legacy_database

    # That directory holds the history database, the encrypted credential and the
    # byte-for-byte .lnk backups the uninstaller restores, so it moves before
    # anything opens it - and never when the user pointed us somewhere explicit.
    action, detail = migrate_legacy_data_dir()
    if action != "none":
        print(f"数据目录迁移 {action}: {detail or '-'}", file=sys.stderr, flush=True)
    # Same rule for the store's own file name; it must run after the directory move
    # or it would rename a gauge.db that no longer sits where we look.
    database = migrate_legacy_database()
    if database != "none":
        print(f"数据库改名 {database}", file=sys.stderr, flush=True)

    if args.uninstall_shortcut:
        from app.launch_shortcut import restore as restore_shortcut

        result = restore_shortcut()
        print(json.dumps(result, ensure_ascii=False), flush=True)
        raise SystemExit(0 if result.get("ok") else 1)

    if args.install_mod or args.uninstall_mod or args.mod_status:
        from app.mod_install import install as install_mod
        from app.mod_install import status as mod_status
        from app.mod_install import uninstall as uninstall_mod

        if args.mod_status:
            result = mod_status()
        elif args.install_mod:
            result = install_mod()
        else:
            result = uninstall_mod()
        print(json.dumps(result, ensure_ascii=False), flush=True)
        raise SystemExit(0 if result.get("ok") else 1)

    if args.status:
        # The board is carried by the mod the host loads, so the only question left is
        # who is serving the port and whether that carrier is still stamping its
        # heartbeat. It used to also answer "is a debugging port open", which is the
        # wording that once read as "the target program is still opening ports".
        from app.watchdog import status as report_status

        print(json.dumps(report_status(), ensure_ascii=False, indent=2), flush=True)
        raise SystemExit(0)

    if args.panel:
        from app.panel import main as panel_main

        # The panel is a shell around the service's own dashboard, so it answers with an
        # exit code and never starts, restarts, or stops that service.
        raise SystemExit(panel_main(host=args.host, port=args.port))

    if args.hud:
        from app.hud import main as hud_main

        # A companion window, not a second dashboard: it reads /api/payload and stays
        # out of the host's session-scoped mod lifecycle entirely.
        raise SystemExit(hud_main(host=args.host, port=args.port))

    if args.chrome:
        from app.chrome_mode import main as chrome_main

        chrome_main(
            host=args.host,
            port=args.port,
            demo=args.demo,
            open_browser=not args.no_browser,
        )
        return

    from app.server import run_foreground

    run_foreground(host=args.host, port=args.port, demo=args.demo)


if __name__ == "__main__":
    main()
