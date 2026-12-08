"""The console's health card is only as honest as its checks.

Each test states one failure the card must name differently: a missing plugin, a foreign
mod directory, a service left running across a version bump, a host that never loaded the
carrier. A single "offline" state would answer none of them.
"""

from __future__ import annotations

import unittest

from app.service_health import evaluate


def facts(**overrides: object) -> dict:
    base: dict = {
        "pid": 1234,
        "uptime_seconds": 3720,
        "port": 18927,
        "demo": False,
        "configured": True,
        "credential_mode": "api_key",
        "key_source": "本地加密凭据",
        "upstream": {
            "state": "live",
            "age_ms": 12_000,
            "refresh_seconds": 60,
            "last_error": None,
        },
        "service_version": "22",
        "source_version": "22",
        "source_error": "",
        "mod": {"ok": True, "installed": True, "widget_version": "22", "reason": ""},
        "carrier": {
            "present": True,
            "pid": 4242,
            "alive": True,
            "fresh": True,
            "push": True,
            "injected": True,
            "version": "22",
            "age_seconds": 2.0,
            "rows": 5,
        },
        "host_processes": 1,
    }
    base.update(overrides)
    return base


def by_id(report: dict) -> dict:
    return {check["id"]: check for check in report["checks"]}


class HealthyTests(unittest.TestCase):
    def test_everything_green_names_no_action(self) -> None:
        report = evaluate(**facts())
        self.assertEqual(report["state"], "ok")
        self.assertEqual(len(report["checks"]), 6)
        for check in report["checks"]:
            self.assertNotIn("action", check)

    def test_info_does_not_outrank_ok_but_is_visible(self) -> None:
        report = evaluate(**facts(carrier={
            "present": False, "pid": 0, "alive": False, "fresh": False,
            "push": False, "injected": False, "version": "", "age_seconds": None, "rows": 0,
        }, host_processes=0))
        self.assertEqual(report["state"], "info")
        self.assertEqual(by_id(report)["carrier"]["level"], "info")

    def test_the_backend_names_which_build_is_serving(self) -> None:
        self.assertIn("源码版", by_id(evaluate(**facts()))["backend"]["detail"])
        self.assertIn("打包版", by_id(evaluate(**facts(frozen=True)))["backend"]["detail"])


class PluginTests(unittest.TestCase):
    def test_missing_plugin_offers_the_install_action(self) -> None:
        report = evaluate(**facts(mod={
            "ok": True, "installed": False, "reason": "not-installed",
        }, carrier={
            "present": False, "pid": 0, "alive": False, "fresh": False,
            "push": False, "injected": False, "version": "", "age_seconds": None, "rows": 0,
        }))
        check = by_id(report)["plugin"]
        self.assertEqual(check["level"], "warn")
        self.assertEqual(check["action"], "install")
        self.assertEqual(report["state"], "warn")

    def test_a_foreign_directory_is_an_error_not_an_install_offer(self) -> None:
        report = evaluate(**facts(mod={
            "ok": False, "installed": False, "reason": "foreign-dir",
        }))
        check = by_id(report)["plugin"]
        self.assertEqual(check["level"], "error")
        self.assertNotIn("action", check)
        self.assertIn("不是本插件创建的", check["detail"])

    def test_an_installed_payload_older_than_the_source_offers_a_reload(self) -> None:
        report = evaluate(**facts(
            mod={
                "ok": True, "installed": True, "widget_version": "21", "reason": "drift",
            },
            source_version="22",
        ))
        check = by_id(report)["plugin"]
        self.assertEqual(check["level"], "warn")
        # The button says 重载, not 更新: the action rewrites the files and the host
        # loads them on its next conversation; it does not hot-swap this one.
        self.assertEqual(check["action"], "reload")
        self.assertIn("v21", check["detail"])
        self.assertIn("v22", check["detail"])
        self.assertIn("重载", check["detail"])

    def test_a_native_install_reports_the_package_version(self) -> None:
        report = evaluate(**facts(mod={
            "ok": True, "installed": True, "native": True,
            "mod_version": "0.2.0", "source_mod_version": "0.2.0",
            "widget_version": "22", "reason": "",
        }))
        check = by_id(report)["plugin"]
        self.assertEqual(check["level"], "ok")
        self.assertEqual(check["title"], "原生插件")
        self.assertIn("v0.2.0", check["detail"])
        self.assertIn("package.json", check["detail"])

    def test_a_native_install_drift_compares_package_versions(self) -> None:
        report = evaluate(**facts(mod={
            "ok": True, "installed": True, "native": True,
            "mod_version": "0.1.0", "source_mod_version": "0.2.0",
            "widget_version": "22", "reason": "drift",
        }))
        check = by_id(report)["plugin"]
        self.assertEqual(check["level"], "warn")
        self.assertEqual(check["action"], "reload")
        self.assertIn("v0.1.0", check["detail"])
        self.assertIn("v0.2.0", check["detail"])
        self.assertNotIn("v22", check["detail"])


class VersionTests(unittest.TestCase):
    def test_the_service_running_old_code_is_an_error_with_a_restart(self) -> None:
        report = evaluate(**facts(service_version="21", source_version="22"))
        check = by_id(report)["version"]
        self.assertEqual(check["level"], "error")
        self.assertEqual(check["action"], "restart")
        self.assertEqual(report["state"], "error")

    def test_an_unreadable_source_is_reported_not_guessed(self) -> None:
        report = evaluate(**facts(source_version="", source_error="找不到 const VERSION"))
        check = by_id(report)["version"]
        self.assertEqual(check["level"], "warn")
        self.assertIn("找不到", check["detail"])


class CarrierTests(unittest.TestCase):
    def native_carrier(self, **overrides: object) -> dict:
        carrier: dict = {
            "present": True, "pid": 4242, "alive": True, "fresh": True,
            "push": True, "injected": True, "version": "0.2.0",
            "age_seconds": 2.0, "rows": 5, "native": True, "surface": "native",
        }
        carrier.update(overrides)
        return carrier

    def native_mod(self, **overrides: object) -> dict:
        mod: dict = {
            "ok": True, "installed": True, "native": True,
            "mod_version": "0.2.0", "source_mod_version": "0.2.0",
            "widget_version": "22", "reason": "",
        }
        mod.update(overrides)
        return mod

    def test_a_native_carrier_is_compared_by_package_not_payload_version(self) -> None:
        # The status row's version is the browser preview's, and a native stamp names
        # the mod package. Comparing those two would paint a healthy board red.
        report = evaluate(**facts(
            mod=self.native_mod(),
            carrier=self.native_carrier(),
            service_version="22",
        ))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "ok", check)
        self.assertIn("v0.2.0", check["detail"])

    def test_a_native_carrier_waiting_for_a_reload_is_named(self) -> None:
        report = evaluate(**facts(
            mod=self.native_mod(),
            carrier=self.native_carrier(version="0.1.0"),
        ))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "info")
        self.assertIn("v0.1.0", check["detail"])
        self.assertIn("v0.2.0", check["detail"])
        self.assertIn("/mods reload ccq-gauge", check["detail"])

    def test_a_native_carrier_without_a_registered_surface_is_warned(self) -> None:
        report = evaluate(**facts(
            mod=self.native_mod(),
            carrier=self.native_carrier(injected=False),
        ))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "warn")
        self.assertIn("原生界面没有注册", check["detail"])

    def test_a_native_carrier_that_cannot_reach_the_service_is_warned(self) -> None:
        report = evaluate(**facts(
            mod=self.native_mod(),
            carrier=self.native_carrier(push=False),
        ))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "warn")
        self.assertIn("取到数据", check["detail"])

    def test_a_carrier_that_stopped_stamping_is_not_carrying(self) -> None:
        report = evaluate(**facts(carrier={
            "present": True, "pid": 4242, "alive": True, "fresh": False,
            "push": False, "injected": False, "version": "22", "age_seconds": 90.0, "rows": 5,
        }))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "warn")
        self.assertIn("90", check["detail"])

    def test_a_fresh_carrier_that_cannot_reach_the_service_is_warned(self) -> None:
        report = evaluate(**facts(carrier={
            "present": True, "pid": 4242, "alive": True, "fresh": True,
            "push": False, "injected": True, "version": "22", "age_seconds": 2.0, "rows": 5,
        }))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "warn")
        self.assertIn("推送", check["detail"])

    def test_a_carrier_version_mismatch_is_an_error(self) -> None:
        report = evaluate(**facts(carrier={
            "present": True, "pid": 4242, "alive": True, "fresh": True,
            "push": True, "injected": True, "version": "21", "age_seconds": 2.0, "rows": 5,
        }))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "error")
        self.assertIn("丢弃", check["detail"])

    def test_an_updated_plugin_waiting_for_a_new_chat_is_named(self) -> None:
        # The service and the host still run v21 together; the disk has v22. The board is
        # working, so this is information, not an error - but the number is worth seeing.
        report = evaluate(**facts(
            service_version="21",
            source_version="22",
            mod={"ok": True, "installed": True, "widget_version": "22", "reason": ""},
            carrier={
                "present": True, "pid": 4242, "alive": True, "fresh": True,
                "push": True, "injected": True, "version": "21",
                "age_seconds": 2.0, "rows": 5,
            },
        ))
        check = by_id(report)["carrier"]
        self.assertEqual(check["level"], "info")
        self.assertIn("v21", check["detail"])
        self.assertIn("v22", check["detail"])
        self.assertIn("新建一个对话", check["detail"])
        # The service still holds old code, so the version check is the error here.
        self.assertEqual(by_id(report)["version"]["level"], "error")

    def test_a_host_running_without_a_carrier_is_not_the_same_as_no_host(self) -> None:
        absent = {
            "present": False, "pid": 0, "alive": False, "fresh": False,
            "push": False, "injected": False, "version": "", "age_seconds": None, "rows": 0,
        }
        running = by_id(evaluate(**facts(carrier=absent, host_processes=2)))["carrier"]
        stopped = by_id(evaluate(**facts(carrier=absent, host_processes=0)))["carrier"]
        self.assertEqual(running["level"], "warn")
        self.assertEqual(stopped["level"], "info")
        self.assertIn("新建一个对话", running["detail"])


class UpstreamTests(unittest.TestCase):
    def test_an_upstream_error_carries_the_reason(self) -> None:
        report = evaluate(**facts(upstream={
            "state": "error", "age_ms": 300_000, "refresh_seconds": 60,
            "last_error": "上游 502",
        }))
        check = by_id(report)["upstream"]
        self.assertEqual(check["level"], "error")
        self.assertEqual(check["detail"], "上游 502")

    def test_unconfigured_is_one_warning_not_two(self) -> None:
        report = evaluate(**facts(
            configured=False,
            upstream={"state": "unconfigured", "age_ms": None, "refresh_seconds": 60,
                      "last_error": None},
            carrier={"present": False, "pid": 0, "alive": False, "fresh": False,
                     "push": False, "injected": False, "version": "", "age_seconds": None, "rows": 0},
        ))
        checks = by_id(report)
        self.assertEqual(checks["credentials"]["level"], "warn")
        self.assertEqual(checks["credentials"]["action"], "connect")
        self.assertEqual(checks["upstream"]["level"], "info")

    def test_demo_does_not_claim_the_account_is_connected(self) -> None:
        report = evaluate(**facts(demo=True, configured=True))
        checks = by_id(report)
        self.assertEqual(checks["credentials"]["level"], "info")
        self.assertEqual(checks["upstream"]["level"], "ok")


if __name__ == "__main__":
    unittest.main()
