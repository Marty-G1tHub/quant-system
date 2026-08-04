"""Smoke checks for the Windows one-click launcher and scheduled-task scripts."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _read(name: str) -> str:
    return (SCRIPTS / name).read_text(encoding="utf-8-sig")


def test_launcher_wires_dashboard_calendar_schedule_and_realtime_refresh() -> None:
    source = _read("launch_quant_system.ps1")
    for marker in (
        "start_dashboard.ps1",
        "update-calendar",
        "register_today_tasks.ps1",
        "market-realtime",
        "before_afternoon_cutoff",
        "launcher_state.json",
    ):
        assert marker in source


def test_task_registration_has_safe_windows_scheduler_settings() -> None:
    source = _read("register_today_tasks.ps1")
    for marker in (
        "-WakeToRun",
        "-StartWhenAvailable",
        "-RestartCount 3",
        "-MultipleInstances IgnoreNew",
        "Register-ScheduledTask",
        "-ErrorAction Stop",
        "principal_mode",
        "market-realtime",
        "plan-exits",
        "submit-exit-auction",
        "check-exit-auction",
        "fallback-exit",
    ):
        assert marker in source


def test_shortcut_targets_launcher_and_unregistration_is_manifest_based() -> None:
    shortcut = _read("create_shortcut.ps1")
    unregister = _read("unregister_today_tasks.ps1")
    assert "CreateShortcut" in shortcut
    assert "launch_quant_system.ps1" in shortcut
    assert ".lnk" in shortcut
    assert "today_tasks.json" in unregister
    assert "Unregister-ScheduledTask" in unregister


def test_shortcut_execution_chain_is_windows_powershell_51_encoding_safe() -> None:
    for name in (
        "create_shortcut.ps1",
        "launch_quant_system.ps1",
        "start_dashboard.ps1",
        "register_today_tasks.ps1",
        "run_job.ps1",
        "unregister_today_tasks.ps1",
    ):
        assert _read(name).isascii(), f"{name} must stay ASCII-safe for Windows PowerShell 5.1"
