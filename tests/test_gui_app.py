from __future__ import annotations

import importlib
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gui.app as app_module
from gui.desktop_backend import LaunchResult, PendingLogin, ProfileState, SwitchResult, SyncReport


class ImmediateThread:
    def __init__(self, *, target, daemon=True):
        self.target = target

    def start(self):
        self.target()


class GuiContractTests(unittest.TestCase):
    def make_app(self):
        app = object.__new__(app_module.App)
        app.root = Mock()
        app._profiles = []
        app._sel = -1
        app._q = queue.Queue()
        app._busy = False
        app._usage_busy = False
        app._startup_error = ""
        app._email_cache = {}
        app._claude_up = False
        app._claude_detection_error = False
        app._btn_usage = Mock()
        app._btn_switch = Mock()
        app._set_status = Mock()
        app._refresh = Mock()
        app._refresh_claude_ui = Mock()
        return app

    def profile(self, *, active=True, state=ProfileState.ACTIVE):
        return app_module.Profile(
            "alpha", "Alpha", "", 1.0, "hash", active, True, state=state
        )

    def test_headless_import_does_not_construct_tk_root(self) -> None:
        with patch("tkinter.Tk") as root_constructor:
            importlib.reload(app_module)
        root_constructor.assert_not_called()

    def test_startup_audit_failure_blocks_prepare_action(self) -> None:
        app = self.make_app()
        app._startup_error = "fixture audit failure"
        backend = Mock()

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "showerror"
        ) as showerror:
            app._on_prepare_login()

        backend.begin_new_login.assert_not_called()
        showerror.assert_called_once()

    def test_empty_startup_audit_error_still_blocks_actions(self) -> None:
        root = Mock()
        backend = Mock()
        backend.audit_and_migrate.side_effect = OSError()

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.App, "_build"
        ), patch.object(app_module, "_start_ipc"):
            app = app_module.App(root)

        self.assertEqual("OSError", app._startup_error)

    def test_prepare_queues_actual_pending_root_and_managed_launch_result(self) -> None:
        app = self.make_app()
        pending = PendingLogin("pending-fixture", Path("C:/fixture/pending-fixture"))
        launch = LaunchResult(True, pending.name, pending.user_data_dir)
        backend = Mock()
        backend.begin_new_login.return_value = pending
        backend.launch_pending.return_value = launch

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "askyesno", return_value=True
        ), patch.object(app_module.threading, "Thread", ImmediateThread):
            app._on_prepare_login()

        self.assertEqual(("prep_ok", (pending, launch)), app._q.get_nowait())
        backend.begin_new_login.assert_called_once_with()
        backend.launch_pending.assert_called_once_with()
        backend.launch_active.assert_not_called()
        backend.stop_desktop.assert_not_called()
        self.assertFalse(hasattr(backend, "prepare_new_login") and backend.prepare_new_login.called)

    def test_prepare_failure_discards_pending_login(self) -> None:
        pending = PendingLogin("pending-fixture", Path("C:/fixture/pending-fixture"))
        for launch in (
            LaunchResult(False, pending.name, pending.user_data_dir, "fixture launch failure"),
            LaunchResult(True, pending.name, Path("C:/fixture/wrong-root")),
        ):
            with self.subTest(launch=launch):
                app = self.make_app()
                backend = Mock()
                backend.begin_new_login.return_value = pending
                backend.launch_pending.return_value = launch
                with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
                    app_module.messagebox, "askyesno", return_value=True
                ), patch.object(app_module.threading, "Thread", ImmediateThread):
                    app._on_prepare_login()

                kind, message = app._q.get_nowait()
                self.assertEqual("prep_err", kind)
                self.assertTrue(message)
                backend.discard_pending_login.assert_called_once_with(pending.name)

    def test_save_and_verify_use_schema_three_backend_contracts(self) -> None:
        app = self.make_app()
        app._profiles = [self.profile()]
        app._sel = 0
        backend = Mock()
        backend.finalize_current.return_value = SimpleNamespace(name="alpha")
        backend.verify_profile.return_value = SimpleNamespace(
            name="alpha", state=ProfileState.READY, issue=""
        )
        dialog = SimpleNamespace(result=("alpha", "Alpha", "note"), top=Mock())

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module, "SaveDialog", return_value=dialog
        ), patch.object(app_module.messagebox, "askyesno", return_value=True), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._on_save_current()
            self.assertEqual(("save_ok", "alpha"), app._q.get_nowait())
            app._busy = False
            app._on_update()
            self.assertEqual(("verify_ok", "alpha"), app._q.get_nowait())

        backend.finalize_current.assert_called_once_with("alpha", "Alpha", "note")
        backend.verify_profile.assert_called_once_with("alpha")

    def test_corrupt_verify_result_is_reported_as_error(self) -> None:
        app = self.make_app()
        app._profiles = [self.profile()]
        app._sel = 0
        backend = Mock()
        backend.verify_profile.return_value = SimpleNamespace(
            name="alpha", state=ProfileState.CORRUPT, issue="identity mismatch"
        )

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "askyesno", return_value=True
        ), patch.object(app_module.threading, "Thread", ImmediateThread):
            app._on_update()

        self.assertEqual(("verify_err", "identity mismatch"), app._q.get_nowait())

    def test_switch_result_relaunch_flag_is_honored_and_history_warning_is_separate(self) -> None:
        app = self.make_app()
        backend = Mock()
        backend.launch_active.return_value = LaunchResult(True, "alpha", Path("C:/fixture/alpha"))
        result = SwitchResult(
            True,
            "alpha",
            history=SyncReport(False, message="fixture history failure"),
            should_relaunch=True,
        )

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "showwarning"
        ) as warning, patch.object(app_module.threading, "Thread", ImmediateThread):
            app._handle_result("switch_ok", result)
            backend.launch_active.assert_called_once_with()
            warning.assert_called_once()
            self.assertEqual("launch_ok", app._q.get_nowait()[0])

            backend.reset_mock()
            app._handle_result("switch_ok", SwitchResult(True, "beta", should_relaunch=False))
            backend.launch_active.assert_not_called()

    def test_tick_worker_only_queues_and_ui_handler_schedules_next_tick(self) -> None:
        app = self.make_app()
        backend = Mock()
        backend.desktop_running.return_value = True
        backend.active_user_data_dir.return_value = Path("C:/fixture/active")
        app._apply_tick = Mock()

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module, "_load_json", return_value={"lastKnownAccountUuid": "uuid"}
        ), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._tick()

        self.assertEqual(("tick", (True, True)), app._q.get_nowait())
        app.root.after.assert_not_called()
        app._handle_result("tick", (True, True))
        app._apply_tick.assert_called_once_with(True, True)
        app.root.after.assert_called_once_with(5000, app._tick)

    def test_sync_preserves_partial_failure_counts_and_explains_scope_and_restart(self):
        app = self.make_app()
        backend = Mock()
        report = SyncReport(
            False, added=2, updated=1, skipped=4, failed=1, conflicts=1,
            folders=2, message="fixture locked card",
        )
        backend.sync_histories.return_value = report
        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "askyesno", return_value=True
        ) as confirm, patch.object(app_module.threading, "Thread", ImmediateThread):
            app._on_sync_histories()
        self.assertEqual(("sync_done", report), app._q.get_nowait())
        self.assertIn("different accounts", confirm.call_args.args[1])
        self.assertIn("JSONL files are never read or changed", confirm.call_args.args[1])
        with patch.object(app_module.messagebox, "showwarning") as warning:
            app._handle_result("sync_done", report)
        self.assertEqual("History Sync Needs Attention", warning.call_args.args[0])
        for text in ("2 added, 1 updated, 4 skipped, 1 failed", "fixture locked card", "Restart", "Logins remain separate"):
            self.assertIn(text, warning.call_args.args[1])
        self.assertFalse(app._busy)
        backend.stop_desktop.assert_not_called()
        backend.launch_active.assert_not_called()

    def test_sync_failure_without_folders_preserves_failure_title_and_message(self):
        app = self.make_app()
        report = SyncReport(False, failed=1, message="fixture backend failure")
        with patch.object(app_module.messagebox, "showwarning") as warning:
            app._handle_result("sync_done", report)
        warning.assert_called_once()
        self.assertEqual("History Sync Needs Attention", warning.call_args.args[0])
        self.assertIn("fixture backend failure", warning.call_args.args[1])
        self.assertEqual("fixture backend failure", report.message)

    def test_sync_no_eligible_folders_is_not_reported_as_restored(self):
        app = self.make_app()
        with patch.object(app_module.messagebox, "showwarning") as warning:
            app._handle_result("sync_done", SyncReport(True, message="Open Code in each profile"))
        self.assertEqual("No Eligible Code Folders", warning.call_args.args[0])
        self.assertIn("Open Code in each profile", warning.call_args.args[1])

    def test_sync_success_shows_added_updated_and_skipped_counts(self):
        app = self.make_app()
        with patch.object(app_module.messagebox, "showinfo") as info:
            app._handle_result("sync_done", SyncReport(True, added=3, updated=2, skipped=5, folders=2))
        self.assertEqual("Local Code Cards Synced", info.call_args.args[0])
        self.assertIn("3 added, 2 updated, 5 skipped, 0 failed", info.call_args.args[1])

    def test_sync_skipped_profile_leads_status_and_dialog(self):
        app = self.make_app()
        app._set_status = Mock()
        report = SyncReport(
            True, skipped=4, folders=2, profiles_skipped=1, not_synced=("Main (no verified account/org folder)",),
            message="1 profile NOT synced: Main (no verified account/org folder)",
        )
        with patch.object(app_module.messagebox, "showwarning") as warning:
            app._handle_result("sync_done", report)
        self.assertEqual("History Sync Needs Attention", warning.call_args.args[0])
        visible = warning.call_args.args[1]
        self.assertTrue(visible.startswith("1 profile NOT synced: Main (no verified account/org folder)"), visible)
        self.assertEqual(1, visible.count("NOT synced"))
        self.assertIn("1 profile NOT synced: Main", app._set_status.call_args.args[0])

    def test_sync_dialog_bounds_issues_without_changing_full_report(self):
        app = self.make_app()
        message = "\n".join(
            f"C:/fixture/very-long-profile-path/local_{index}.json: issue {index} " + "details " * 100
            for index in range(20)
        )
        report = SyncReport(False, added=7, updated=2, skipped=15, failed=3, folders=2, message=message)
        with patch.object(app_module.messagebox, "showwarning") as warning:
            app._handle_result("sync_done", report)
        visible = warning.call_args.args[1]
        self.assertIn("7 added, 2 updated, 15 skipped, 3 failed", visible)
        self.assertIn("local_0.json: issue 0", visible)
        self.assertNotIn("very-long-profile-path", visible)
        self.assertNotIn("local_5.json", visible)
        self.assertIn("and 15 more issues", visible)
        self.assertLess(len(visible), 1800)
        self.assertTrue(all(len(line) <= 160 for line in visible.splitlines() if "local_" in line))
        self.assertEqual(message, report.message)

    def test_tick_process_detection_error_is_queued(self) -> None:
        app = self.make_app()
        backend = Mock()
        backend.desktop_running.side_effect = OSError("fixture detection failure")
        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._tick()
        self.assertEqual(("tick", (False, False, True)), app._q.get_nowait())

    def test_usage_refresh_reads_only_backend_active_root(self) -> None:
        app = self.make_app()
        app._profiles = [self.profile()]
        app._sel = 0
        active_root = Path("C:/fixture/active")
        backend = Mock()
        backend.active_user_data_dir.return_value = active_root

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module, "_CRYPTO_OK", True
        ), patch.object(
            app_module, "_usage_via_cookies", return_value={"fetched": 1.0}
        ) as usage, patch.object(app_module.threading, "Thread", ImmediateThread):
            app._on_refresh_usage()

        usage.assert_called_once_with(active_root)
        self.assertEqual("usage_ok", app._q.get_nowait()[0])

    def test_usage_refresh_rejects_inactive_profile_without_reading_cookie(self) -> None:
        app = self.make_app()
        app._profiles = [self.profile(active=False, state=ProfileState.READY)]
        app._sel = 0
        with patch.object(app_module, "_CRYPTO_OK", True), patch.object(
            app_module, "_usage_via_cookies"
        ) as usage, patch.object(app_module.messagebox, "showinfo") as showinfo:
            app._on_refresh_usage()
        usage.assert_not_called()
        self.assertEqual("Active Account Only", showinfo.call_args.args[0])

    def test_usage_result_persists_safe_cache_but_keeps_email_in_memory(self) -> None:
        app = self.make_app()
        app._profiles = [self.profile()]
        app._sel = 0
        backend = Mock()
        result = {
            "five_hour": {"utilization": 10},
            "seven_day": {"utilization": 20},
            "fetched": 123.0,
            "email": "fixture@example.invalid",
            "plan": "Fixture",
        }
        app._render_usage = Mock()
        with patch.object(app_module, "_desktop_backend", return_value=backend):
            app._handle_result("usage_ok", ("alpha", result))

        backend.update_profile_usage.assert_called_once_with(
            "alpha",
            {
                "five_hour": {"utilization": 10},
                "seven_day": {"utilization": 20},
                "fetched": 123.0,
            },
            "Fixture",
        )
        self.assertEqual("fixture@example.invalid", app._email_cache["alpha"])

    def test_launch_and_stop_backend_work_is_queued(self) -> None:
        app = self.make_app()
        backend = Mock()
        backend.launch_active.return_value = LaunchResult(
            True, "alpha", Path("C:/fixture/active")
        )
        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "askyesno", return_value=True
        ), patch.object(app_module.threading, "Thread", ImmediateThread):
            app._on_launch()
            self.assertEqual("launch_ok", app._q.get_nowait()[0])
            app._busy = False
            app._on_stop()
            self.assertEqual(("stop_ok", None), app._q.get_nowait())

    def test_pump_reschedules_after_handler_error(self) -> None:
        app = self.make_app()
        app._q.put(("fixture", None))
        app._handle_result = Mock(side_effect=RuntimeError("fixture handler error"))
        app._pump()
        app.root.after.assert_called_once_with(150, app._pump)

    def switch_pair(self):
        return [
            app_module.Profile("alpha", "A", "", 1.0, "h", True, True, state=ProfileState.ACTIVE),
            app_module.Profile("beta", "B", "", 1.0, "h", False, True, state=ProfileState.READY),
        ]

    def test_switch_enqueues_desktop_then_cli_partner(self) -> None:
        app = self.make_app()
        app._profiles = self.switch_pair()
        app._sel = 1
        desktop = Mock()
        desktop.switch.return_value = SwitchResult(True, "beta")
        cli = Mock()
        cli.switch_to.return_value = SimpleNamespace(
            ok=True, target="beta", needs_login=False, warnings=())

        with patch.object(app_module, "_desktop_backend", return_value=desktop), patch.object(
            app_module, "_cli_backend", return_value=cli
        ), patch.object(app_module.messagebox, "askyesno", return_value=True), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._on_switch()

        self.assertEqual("switch_ok", app._q.get_nowait()[0])
        self.assertEqual("cli_switch", app._q.get_nowait()[0])
        cli.switch_to.assert_called_once_with("beta", "alpha")

    def test_switch_reopens_selected_profile_without_cli_swap(self) -> None:
        # The selected profile's window may be closed; Switch must reopen it.
        app = self.make_app()
        app._profiles = [self.profile()]
        app._sel = 0
        desktop = Mock()
        desktop.switch.return_value = SwitchResult(True, "alpha")
        cli = Mock()

        with patch.object(app_module, "_desktop_backend", return_value=desktop), patch.object(
            app_module, "_cli_backend", return_value=cli
        ), patch.object(app_module.messagebox, "askyesno", return_value=True), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._on_switch()

        self.assertEqual(("switch_ok", desktop.switch.return_value), app._q.get_nowait())
        desktop.switch.assert_called_once_with("alpha")
        cli.switch_to.assert_not_called()
        self.assertTrue(app._q.empty())

    def test_startup_warns_when_main_claude_app_is_signed_in(self) -> None:
        app = self.make_app()
        app._migration_report = None
        backend = Mock()
        backend.signed_in_main_app_roots.return_value = [Path("C:/fixture/main-app")]

        with patch.object(app_module, "_desktop_backend", return_value=backend), patch.object(
            app_module.messagebox, "showwarning"
        ) as warning:
            app._show_startup_audit()

        title, message = warning.call_args.args
        self.assertEqual("Main Claude App Is Signed In", title)
        self.assertIn("C:", message)

    def test_cli_partner_failure_never_touches_desktop_switch(self) -> None:
        app = self.make_app()
        app._profiles = self.switch_pair()
        app._sel = 1
        desktop = Mock()
        desktop.switch.return_value = SwitchResult(True, "beta")
        cli = Mock()
        cli.switch_to.side_effect = RuntimeError("cli boom")

        with patch.object(app_module, "_desktop_backend", return_value=desktop), patch.object(
            app_module, "_cli_backend", return_value=cli
        ), patch.object(app_module.messagebox, "askyesno", return_value=True), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._on_switch()

        self.assertEqual(("switch_ok", desktop.switch.return_value), app._q.get_nowait())
        self.assertEqual(("cli_switch", "cli boom"), app._q.get_nowait())
        desktop.stop_desktop.assert_not_called()
        self.assertTrue(app._q.empty())

    def test_unpair_handler_signs_out_active_profile_and_enqueues_ok(self) -> None:
        app = self.make_app()
        app._profiles = [app_module.Profile(
            "alpha", "A", "", 1.0, "h", True, True,
            state=ProfileState.ACTIVE, cli_paired=True)]
        app._sel = 0
        cli = Mock()
        cli.unpair.return_value = SimpleNamespace(
            ok=True, profile="alpha", parked_store="_unclaimed-x",
            parked_live="_unclaimed-live", message="Unpaired 'alpha'.")

        with patch.object(app_module, "_cli_backend", return_value=cli), patch.object(
            app_module.messagebox, "askyesno", return_value=True
        ), patch.object(app_module.threading, "Thread", ImmediateThread):
            app._on_unpair_cli()

        cli.unpair.assert_called_once_with("alpha", sign_out_live=True)
        self.assertEqual("cli_unpair_ok", app._q.get_nowait()[0])

    def test_pool_add_runs_on_worker_and_enqueues_backend_result(self) -> None:
        app = self.make_app()
        cli = Mock()
        cli.pool_add.return_value = SimpleNamespace(
            ok=True, name="work", cancelled=False, timed_out=False,
            email="w@example.invalid", message="Added pool account 'work'.")

        with patch.object(app_module, "_cli_backend", return_value=cli), patch.object(
            app_module.threading, "Thread", ImmediateThread
        ):
            app._start_pool_add("work")

        cli.pool_add.assert_called_once_with("work")
        self.assertEqual(("pool_add_ok", cli.pool_add.return_value), app._q.get_nowait())
        self.assertTrue(app._busy)  # cleared only by the queue handler, never the worker


if __name__ == "__main__":
    unittest.main()
