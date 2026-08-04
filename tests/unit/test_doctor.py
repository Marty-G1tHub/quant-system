from pathlib import Path

from quant_system.jobs.context import build_context
from quant_system.monitoring.doctor import run_doctor
from quant_system.settings import load_settings


def test_doctor_reports_default_paper_and_generic_live_entry(tmp_path: Path) -> None:
    settings = load_settings().model_copy(deep=True)
    settings.app.database_path = tmp_path / "doctor.db"
    settings.app.paths.runtime = tmp_path / "runtime"
    context = build_context(settings)

    result = run_doctor(context, online=False)

    assert result["mode"] == "PAPER"
    assert result["broker"]["ok"] is True
    assert result["live_adapter"]["configured"] is False
    assert result["live_adapter"]["note"].startswith("行情接口不等于交易接口")


def test_doctor_lists_failed_live_gates_without_importing_adapter(tmp_path: Path) -> None:
    settings = load_settings().model_copy(deep=True)
    settings.app.database_path = tmp_path / "doctor-live.db"
    settings.app.paths.runtime = tmp_path / "runtime"
    settings.app.live_trading = True
    settings.broker["mode"] = "live"
    context = build_context(settings)

    result = run_doctor(context, online=False)

    assert result["mode"] == "LIVE"
    assert result["broker"]["ok"] is False
    assert result["live_adapter"]["readiness"]["ready"] is False
    assert result["live_adapter"]["module_available"] is False
