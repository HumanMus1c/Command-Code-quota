"""The console's health checks: one row per thing that can make the board wrong.

Port reachability plus a fresh carrier stamp used to be the whole answer, and it cannot
explain the states an operator actually hits: the service is up but still holds the
widget version it read before an update, the mod is installed into a directory we do not
own, or the host is running and has never loaded the carrier. Each of those has a
different fix, so each gets its own check instead of one blended "offline" state.

Pure on purpose: the service gathers the facts, this module decides what they mean, and
the tests can hand it a state without a server, a host or a clock.
"""

from __future__ import annotations

from typing import Any

LEVELS = ("ok", "info", "warn", "error")


def _worst(levels: list[str]) -> str:
    for level in ("error", "warn", "info"):
        if level in levels:
            return level
    return "ok"


def _uptime(seconds: Any) -> str:
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        return "未知"
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} 天 {hours} 小时"
    if hours:
        return f"{hours} 小时 {minutes} 分"
    if minutes:
        return f"{minutes} 分 {secs} 秒"
    return f"{secs} 秒"


def _age(ms: Any) -> str:
    if ms is None:
        return "未知"
    try:
        seconds = max(0, int(float(ms) / 1000))
    except (TypeError, ValueError):
        return "未知"
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{seconds // 60} 分钟"
    if seconds < 86_400:
        return f"{seconds // 3600} 小时"
    return f"{seconds // 86_400} 天"


def _check(
    check_id: str,
    level: str,
    title: str,
    detail: str,
    action: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {"id": check_id, "level": level, "title": title, "detail": detail}
    if action:
        item["action"] = action
    return item


def _upstream_check(demo: bool, upstream: dict[str, Any]) -> dict[str, Any]:
    if demo:
        return _check("upstream", "ok", "额度同步", "演示数据由本机生成，不访问上游")
    state = str(upstream.get("state") or "")
    age = _age(upstream.get("age_ms"))
    interval = upstream.get("refresh_seconds")
    if state == "live":
        return _check("upstream", "ok", "额度同步", f"{age}前刷新 · 每 {interval} 秒拉取")
    if state == "refreshing":
        return _check("upstream", "ok", "额度同步", "正在向上游拉取额度")
    if state == "stale":
        return _check("upstream", "warn", "额度同步", f"已 {age}未刷新（间隔 {interval} 秒）")
    if state == "error":
        detail = str(upstream.get("last_error") or "上游请求失败")
        return _check("upstream", "error", "额度同步", detail)
    if state == "empty":
        return _check("upstream", "warn", "额度同步", "还没有拿到第一份额度快照")
    if state == "unconfigured":
        return _check("upstream", "info", "额度同步", "连接账户后开始同步")
    return _check("upstream", "warn", "额度同步", f"未知状态：{state or '空'}")


def _version_check(service_version: str, source_version: str, source_error: str) -> dict[str, Any]:
    if source_error:
        return _check("version", "warn", "版本", f"读不到插件源码：{source_error}")
    if not service_version or not source_version:
        return _check("version", "warn", "版本", "服务或源码没有版本号，无法比对")
    if service_version != source_version:
        # The board drops every payload whose version is not its own, so this is not a
        # cosmetic difference: until the service is restarted it feeds nothing.
        return _check(
            "version",
            "error",
            "版本",
            f"服务在推 v{service_version}，磁盘源码是 v{source_version}；重启后端才会加载新代码",
            "restart",
        )
    return _check("version", "ok", "版本", f"服务与源码均为 v{service_version}")


def _plugin_check(
    mod: dict[str, Any],
    source_version: str,
) -> dict[str, Any]:
    installed = bool(mod.get("installed"))
    reason = str(mod.get("reason") or "")
    # 0.2.0 runs the mod in the engine and draws through cmd.ui, so the version that
    # identifies the install is the package version, not the browser preview's. A pre-
    # native manifest has only widget_version, and is still read as the old leg.
    native = bool(mod.get("native"))
    label = "原生插件" if native else "读数条插件"
    installed_version = str(mod.get("mod_version") or mod.get("widget_version") or "?")
    source = str(mod.get("source_mod_version") or "") if native else source_version
    if not mod.get("ok", True):
        if reason == "foreign-dir":
            return _check(
                "plugin",
                "error",
                label,
                "~/.commandcode/mods/ccq-gauge 存在，但不是本插件创建的；不会覆盖或删除它",
            )
        return _check(
            "plugin",
            "error",
            label,
            str(mod.get("error") or reason or "插件状态读取失败"),
        )
    if not installed:
        return _check(
            "plugin",
            "warn",
            label,
            "未安装；安装后宿主的新对话会加载读数条",
            "install",
        )
    if reason == "drift":
        return _check(
            "plugin",
            "warn",
            label,
            f"已安装 v{installed_version}，源码是 v{source or '?'}；重载后新建对话生效",
            "reload",
        )
    matched = "入口与 package.json 与源码一致" if native else "载荷与源码一致"
    return _check(
        "plugin",
        "ok",
        label,
        f"已安装 v{installed_version}，{matched}",
    )


def _carrier_check(
    carrier: dict[str, Any],
    *,
    installed: bool,
    host_processes: int,
    service_version: str,
    mod_version: str,
    port: int,
) -> dict[str, Any]:
    present = bool(carrier.get("present"))
    native = bool(carrier.get("native"))
    label = "原生界面" if native else "宿主载体"
    if not present:
        if not installed:
            return _check("carrier", "info", label, "插件未安装；安装后宿主的新对话会加载它")
        if host_processes <= 0:
            return _check("carrier", "info", label, "Command Code 未运行；启动后新建对话会出现读数条")
        return _check(
            "carrier",
            "warn",
            label,
            f"宿主进程 {host_processes} 个在运行，但还没有插件心跳；新建一个对话或重启宿主",
        )

    pid = carrier.get("pid") or 0
    age = carrier.get("age_seconds")
    if not carrier.get("alive"):
        return _check("carrier", "warn", label, f"插件记录的宿主 PID {pid} 已不在进程表")
    if not carrier.get("fresh"):
        return _check("carrier", "warn", label, f"插件心跳停在 {age} 秒前")
    if not carrier.get("push"):
        detail = (
            f"插件在，但没有从 127.0.0.1:{port} 取到数据；检查后端或新建一个对话"
            if native
            else f"载体在，但没有向本机服务推送；检查 127.0.0.1:{port} 或新建一个对话"
        )
        return _check("carrier", "warn", label, detail)
    version = str(carrier.get("version") or "")
    if native:
        # A native stamp names the mod package. The payload version belongs to the
        # browser preview and never matches this on purpose.
        if version and mod_version and version != mod_version:
            return _check(
                "carrier",
                "info",
                label,
                f"宿主里加载的是 v{version}，磁盘插件是 v{mod_version}；重启宿主或在已打开的对话里执行 /mods reload ccq-gauge 后生效",
            )
    else:
        if version and service_version and version != service_version:
            return _check(
                "carrier",
                "error",
                label,
                f"载体 v{version} 与服务 v{service_version} 不一致，看板会丢弃每个载荷；重启后端或新建对话",
            )
        if version and mod_version and version != mod_version:
            # The board is mounted and talking, but its payload.js is the previous
            # install: the host reads mod files per conversation, so a new chat fixes it.
            return _check(
                "carrier",
                "info",
                label,
                f"宿主里加载的是 v{version}，磁盘插件是 v{mod_version}；新建一个对话后生效",
            )
    if not carrier.get("injected"):
        detail = (
            "插件连上了服务，但原生界面没有注册；检查 cmd.ui.capabilities.surface，或重启宿主 / 在已打开的对话里执行 /mods reload ccq-gauge"
            if native
            else "载体连上了服务，但读数条没有挂到页面；新建一个对话或重启宿主"
        )
        return _check("carrier", "warn", label, detail)
    rows = int(carrier.get("rows") or 0)
    running = f" · v{version}" if version else ""
    return _check(
        "carrier",
        "ok",
        label,
        f"宿主 PID {pid}{running} · 心跳 {age} 秒前 · 已上报 {rows} 次调用",
    )


def evaluate(
    *,
    pid: int,
    uptime_seconds: int,
    port: int,
    demo: bool,
    configured: bool,
    credential_mode: str,
    key_source: str,
    upstream: dict[str, Any],
    service_version: str,
    source_version: str,
    source_error: str,
    mod: dict[str, Any],
    carrier: dict[str, Any],
    host_processes: int,
    frozen: bool = False,
) -> dict[str, Any]:
    """Turn the service's facts into checks the console can render and act on."""
    checks: list[dict[str, Any]] = []

    mode = "演示模式" if demo else "真实数据"
    build = "打包版" if frozen else "源码版"
    checks.append(
        _check(
            "backend",
            "ok",
            "后端服务",
            f"PID {pid} · 127.0.0.1:{port} · {mode} · {build} · 已运行 {_uptime(uptime_seconds)}",
        )
    )

    if demo:
        checks.append(_check("credentials", "info", "账户连接", "演示实例使用合成数据，不访问上游"))
    elif configured:
        source = key_source or credential_mode or "凭据可用"
        checks.append(_check("credentials", "ok", "账户连接", f"已连接 · {source}"))
    else:
        checks.append(
            _check("credentials", "warn", "账户连接", "未连接账户；额度与用量不会刷新", "connect")
        )

    checks.append(_upstream_check(demo, upstream))
    checks.append(_version_check(service_version, source_version, source_error))

    mod = mod if isinstance(mod, dict) else {}
    carrier = carrier if isinstance(carrier, dict) else {}
    checks.append(_plugin_check(mod, source_version))
    checks.append(
        _carrier_check(
            carrier,
            installed=bool(mod.get("installed")),
            host_processes=host_processes,
            service_version=service_version,
            mod_version=str(mod.get("mod_version") or mod.get("widget_version") or ""),
            port=port,
        )
    )

    return {
        "state": _worst([str(item["level"]) for item in checks]),
        "checks": checks,
    }
