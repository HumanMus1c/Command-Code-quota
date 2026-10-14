"""Command Code Quota launcher."""

from __future__ import annotations

import argparse
import json
import sys


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Command Code GOAT usage dashboard")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chrome", action="store_true", help="run the server and open Chrome")
    mode.add_argument("--serve", action="store_true", help="run only the local server")
    mode.add_argument("--detach", action="store_true", help="remove the injected readout from Command Code")
    mode.add_argument("--watch", action="store_true", help="follow the Command Code process (registered at login)")
    mode.add_argument("--status", action="store_true", help="print host / port / watchdog diagnostics")
    mode.add_argument("--launch", action="store_true", help="start Command Code with a loopback debugging port")
    mode.add_argument("--probe", action="store_true", help="report the shape of the host bridge, values excluded")
    mode.add_argument("--install-shortcut", action="store_true",
                      help="add the loopback debugging arguments to your own Command Code shortcut")
    mode.add_argument("--uninstall-shortcut", action="store_true",
                      help="put the shortcut arguments back exactly as they were before")
    mode.add_argument("--install-mod", action="store_true",
                      help="build the readout payload and install it as a Command Code mod")
    mode.add_argument("--uninstall-mod", action="store_true",
                      help="remove the mod we installed, and only ours")
    mode.add_argument("--mod-status", action="store_true",
                      help="report whether the mod is installed and whether it matches the source")
    parser.add_argument("--auto-launch", action="store_true",
                        help="with --watch: start the host with a port once, when it is not running at all")
    parser.add_argument("--host", default="127.0.0.1", help="server host")
    parser.add_argument("--port", type=int, default=18927,
                        help="server port; 18927 is what --status probes, 0 chooses a free port")
    parser.add_argument("--demo", action="store_true", help="show generated demo data")
    parser.add_argument("--no-browser", action="store_true", help="do not open Chrome in --chrome mode")
    parser.add_argument(
        "--inject",
        action="store_true",
        help="also inject the readout into the running Command Code app",
    )
    return parser.parse_args()


def detach_widget() -> None:
    from app.inject import commandcode_profile_dir, detach

    result = detach(commandcode_profile_dir())
    if result.get("pages"):
        print(f"已从 {result['pages']} 个 Command Code 页面移除读数条。", flush=True)
    if not result.get("ok"):
        print(
            "未能完成移除："
            f"{result.get('reason') or result.get('errors')}；"
            "Command Code 需要正以环回调试端口运行（quota-launch.cmd）。",
            flush=True,
        )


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

    if args.install_shortcut or args.uninstall_shortcut:
        from app.launch_shortcut import apply as apply_shortcut
        from app.launch_shortcut import restore as restore_shortcut

        result = apply_shortcut() if args.install_shortcut else restore_shortcut()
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

    if args.watch or args.status or args.launch or args.probe:
        from app.watchdog import main as watchdog_main

        # --watch is the public name (it is what the HKCU Run key stores); the
        # watchdog's own loop is called --follow. Forwarding the public name here
        # made argparse reject it, so the login autostart died before the first
        # poll while every other mode flag worked.
        if args.status:
            chosen = ["--status"]
        elif args.launch:
            chosen = ["--launch"]
        elif args.probe:
            chosen = ["--probe"]
        else:
            chosen = ["--follow"]
            if args.auto_launch:
                chosen.append("--auto-launch")
        raise SystemExit(watchdog_main(chosen))

    if args.detach:
        detach_widget()
        return

    if args.chrome:
        from app.chrome_mode import main as chrome_main

        chrome_main(
            host=args.host,
            port=args.port,
            demo=args.demo,
            open_browser=not args.no_browser,
            inject=args.inject,
        )
        return

    from app.server import run_foreground

    run_foreground(host=args.host, port=args.port, demo=args.demo, inject=args.inject,
                   auto_launch=args.auto_launch)


if __name__ == "__main__":
    main()
