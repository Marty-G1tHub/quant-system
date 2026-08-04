from datetime import date
from pathlib import Path

from quant_system.clock import iso_now
from quant_system.database import Database
from quant_system.reporting import generate_daily_report


def test_daily_report_is_readable_dashboard(tmp_path: Path) -> None:
    database = Database(tmp_path / "report.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    output = generate_daily_report(
        database,
        tmp_path / "reports",
        date(2026, 7, 26),
        "test_strategy",
        {"daily_proxy": True},
    )
    content = output.read_text(encoding="utf-8")
    assert "A 股量化日报 · 2026-07-26" in content
    assert "尾盘候选" in content
    assert "返回管理看板" in content
    assert "日线代理" in content
    assert 'href="/reports/2026-07-26/market_review.html"' not in content


def test_daily_report_links_to_existing_market_review_route(tmp_path: Path) -> None:
    database = Database(tmp_path / "report-market-link.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    report_date = date(2026, 7, 26)
    database.execute(
        "INSERT INTO market_daily_summaries(trade_date,as_of_time,market_regime,score,"
        "confidence,core_indices_json,universe_count,up_count,down_count,flat_count,"
        "limit_up_count,limit_down_count,leading_sectors_json,lagging_sectors_json,headline,"
        "summary,metrics_json,reasons_json,risks_json,quality_json,source_status_json,"
        "is_complete,report_path,data_source,fetched_at,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            report_date.isoformat(),
            iso_now(),
            "NEUTRAL",
            50.0,
            1.0,
            "[]",
            1,
            1,
            0,
            0,
            0,
            0,
            "[]",
            "[]",
            "测试",
            "测试",
            "{}",
            "[]",
            "[]",
            "{}",
            "[]",
            1,
            str(tmp_path / "reports" / report_date.isoformat() / "market_review.html"),
            "fixture",
            iso_now(),
            iso_now(),
            iso_now(),
        ),
    )

    output = generate_daily_report(database, tmp_path / "reports", report_date, "test_strategy")

    content = output.read_text(encoding="utf-8")
    assert 'href="/reports/2026-07-26/market_review.html"' in content


def test_daily_report_upsert_refreshes_pnl(tmp_path: Path) -> None:
    database = Database(tmp_path / "report-pnl.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    report_date = date(2026, 7, 26)
    for daily_pnl in (10.0, 25.0):
        database.execute(
            "INSERT INTO account_snapshots(event_time,trade_date,cash,frozen_cash,market_value,"
            "equity,daily_pnl,drawdown,data_source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                iso_now(),
                report_date.isoformat(),
                100_000.0,
                0.0,
                0.0,
                100_000.0 + daily_pnl,
                daily_pnl,
                0.0,
                "fixture",
                iso_now(),
            ),
        )
        generate_daily_report(database, tmp_path / "reports", report_date, "test_strategy")

    assert database.fetch_one(
        "SELECT pnl FROM strategy_daily_report WHERE trade_date=?",
        (report_date.isoformat(),),
    ) == {"pnl": 25.0}
