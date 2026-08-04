import importlib
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from quant_system import __version__
from quant_system.database import Database
from quant_system.settings import load_settings
from quant_system.web import create_app


def client(tmp_path: Path) -> TestClient:
    root = Path(__file__).parents[2]
    settings = load_settings(root)
    app_settings = settings.app.model_copy(
        update={
            "database_path": tmp_path / "dashboard.db",
            "paths": settings.app.paths.model_copy(
                update={
                    "runtime": tmp_path / "runtime",
                    "logs": tmp_path / "logs",
                    "reports": tmp_path / "reports",
                    "backups": tmp_path / "backups",
                    "cache": tmp_path / "cache",
                }
            ),
        }
    )
    isolated = settings.model_copy(update={"app": app_settings})
    isolated.ensure_directories()
    return TestClient(create_app(isolated))


def test_dashboard_page_and_api(tmp_path: Path) -> None:
    value = client(tmp_path)
    page = value.get("/")
    assert page.status_code == 200
    assert "A 股量化控制台" in page.text
    response = value.get("/api/dashboard")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    payload = response.json()
    assert payload["meta"]["version"] == __version__
    assert payload["meta"]["mode"] == "PAPER"
    assert payload["summary"]["equity"] == 1_000_000
    assert payload["positions"] == []
    health = value.get("/api/health").json()
    assert health["version"] == __version__


def test_dashboard_rejects_invalid_date_and_log_name(tmp_path: Path) -> None:
    value = client(tmp_path)
    assert value.get("/api/dashboard?trade_date=not-a-date").status_code == 422
    assert value.get("/api/market/realtime?trade_date=not-a-date").status_code == 422
    assert value.get("/api/market/eod?trade_date=2026/07/28").status_code == 422
    assert value.get("/api/copilot?trade_date=invalid").status_code == 422
    assert value.get("/api/logs/secrets").status_code == 404
    assert value.get("/report/not-a-date").status_code == 404


def test_report_is_served_over_http(tmp_path: Path) -> None:
    value = client(tmp_path)
    folder = tmp_path / "reports" / "2026-07-26"
    folder.mkdir(parents=True)
    (folder / "report.html").write_text(
        "<!doctype html><title>量化日报</title><h1>日报内容</h1>", encoding="utf-8"
    )
    response = value.get("/report/2026-07-26")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "日报内容" in response.text


def test_market_pages_and_empty_api_are_explicit(tmp_path: Path) -> None:
    value = client(tmp_path)
    page = value.get("/")
    assert "今日大盘" in page.text
    assert "盘后分析" in page.text
    assert 'data-view-panel="market-realtime"' in page.text
    assert 'data-view-panel="market-eod"' in page.text
    assert 'data-view-panel="copilot"' in page.text
    assert 'data-action="market-realtime"' in page.text
    assert 'data-action="market-eod"' in page.text
    assert 'data-action="copilot"' in page.text
    assert 'id="actionGrid"' in page.text

    realtime = value.get("/api/market/realtime?trade_date=2026-07-28").json()
    assert realtime["meta"]["status"] == "no_data"
    assert realtime["meta"]["read_only"] is True
    assert realtime["snapshot"] is None
    assert realtime["analysis"] is None
    assert realtime["indexes"] == []
    assert realtime["sectors"] == []
    assert realtime["timeline"] == []

    eod = value.get("/api/market/eod?trade_date=2026-07-28").json()
    assert eod["meta"]["status"] == "no_data"
    assert eod["summary"] is None
    assert eod["analysis"] is None
    assert eod["sectors"] == []
    assert eod["intraday"] == []

    copilot = value.get("/api/copilot?trade_date=2026-07-28").json()
    assert copilot["meta"]["available"] is False
    assert copilot["meta"]["advisory_only"] is True
    assert copilot["meta"]["execution_authority"] == "NONE"
    assert copilot["reasoning"] is None


def test_dashboard_actions_are_allowlisted_and_token_protected(tmp_path: Path) -> None:
    value = client(tmp_path)
    actions = value.get("/api/actions")
    assert actions.status_code == 200
    payload = actions.json()
    assert payload["mode"] == "PAPER"
    names = {item["name"] for item in payload["actions"]}
    assert {
        "doctor",
        "market-realtime",
        "execute-buy",
        "market-eod",
        "copilot",
        "copilot-review",
        "backtest",
    } <= names

    assert value.post("/api/actions/market-realtime").status_code == 403
    token = value.get("/api/action-token").json()["token"]
    headers = {"X-Quant-Action-Token": token}
    assert value.post("/api/actions/not-a-command", headers=headers).status_code == 404
    assert (
        value.post("/api/actions/market-eod?trade_date=not-a-date", headers=headers).status_code
        == 422
    )
    assert (
        value.post(
            "/api/actions/market-realtime?trade_date=2026-07-29", headers=headers
        ).status_code
        == 422
    )


def test_backtest_api_returns_safe_persisted_result(tmp_path: Path) -> None:
    value = client(tmp_path)
    database = Database(tmp_path / "dashboard.db")
    backtest_id = "a" * 32
    folder = tmp_path / "reports" / "backtest" / "run-one"
    folder.mkdir(parents=True)
    (folder / "trades.csv").write_text(
        "symbol,signal_date,entry_date,exit_date,entry,exit,quantity,entry_fees,exit_fees,pnl,return,holding_days\n"
        "600000,2026-07-01,2026-07-02,2026-07-03,10,10.2,100,5,5,10,0.01,1\n",
        encoding="utf-8-sig",
    )
    (folder / "equity_drawdown.png").write_bytes(b"png")
    database.execute(
        "INSERT INTO backtest_runs(backtest_id,requested_start,requested_end,status,initial_cash,"
        "metrics_json,output_dir,input_start,input_end,input_rows,input_symbols,started_at,ended_at,timezone) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            backtest_id,
            "2026-07-01",
            "2026-07-31",
            "SUCCESS",
            1_000_000,
            '{"total_return":0.01,"trade_count":1,"daily_proxy":true}',
            str(folder),
            "2026-06-01",
            "2026-07-31",
            1000,
            50,
            "2026-08-02T01:00:00+08:00",
            "2026-08-02T01:01:00+08:00",
            "Asia/Shanghai",
        ),
    )
    response = value.get(f"/api/backtests/{backtest_id}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["selected"]["metrics"]["daily_proxy"] is True
    assert payload["selected"]["trades"][0]["symbol"] == "600000"
    assert payload["selected"]["chart_url"].endswith("/run-one/equity_drawdown.png")
    assert value.get("/api/backtests/../../secrets").status_code == 404


def _seed_market_tables(tmp_path: Path) -> None:
    database = Database(tmp_path / "dashboard.db")
    now = "2026-07-28T14:25:00+08:00"
    database.execute(
        "INSERT INTO market_intraday_snapshots("
        "trade_date,as_of_time,market_session,indices_json,universe_count,quoted_count,"
        "up_count,down_count,flat_count,limit_up_count,limit_down_count,advancing_ratio,"
        "median_change_pct,total_amount,amount_change_pct,quote_coverage,source_lag_seconds,"
        "quality_status,source_status_json,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "2026-07-28",
            now,
            "AFTERNOON",
            '[{"symbol":"000001","name":"上证指数","price":3420.1,'
            '"pct_change":0.88,"high":3430.0,"low":3390.0}]',
            5200,
            5100,
            3200,
            1700,
            200,
            76,
            4,
            0.6275,
            0.61,
            935000000000.0,
            8.2,
            0.9807,
            18.0,
            "PASS",
            '{"tencent":"ok","akshare":"fallback"}',
            "tencent+local",
            now,
            now,
            now,
            "Asia/Shanghai",
        ),
    )
    snapshot = database.fetch_one(
        "SELECT id FROM market_intraday_snapshots WHERE trade_date=?", ("2026-07-28",)
    )
    assert snapshot is not None
    for analysis_type, as_of, regime, score, headline in (
        ("REALTIME", now, "RISK_ON", 78.0, "市场宽度与指数同向走强"),
        ("EOD", "2026-07-28T15:00:00+08:00", "NEUTRAL", 65.0, "收盘量能改善"),
    ):
        database.execute(
            "INSERT INTO market_analysis_results("
            "trade_date,analysis_type,as_of_time,market_snapshot_id,analysis_version,regime,"
            "score,confidence,headline,summary,metrics_json,reasons_json,risks_json,quality_json,"
            "source_status_json,is_actionable,data_source,fetched_at,created_at,updated_at,timezone"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "2026-07-28",
                analysis_type,
                as_of,
                snapshot["id"],
                "0.3.0",
                regime,
                score,
                0.92,
                headline,
                headline,
                '{"core_index_count":5,"breadth_score":80}',
                '["上涨家数占优"]',
                '["免费行情接口可能波动"]',
                '{"quote_coverage":0.9807,"max_lag_seconds":18}',
                '{"tencent":"ok"}',
                1,
                "tencent+local",
                as_of,
                as_of,
                as_of,
                "Asia/Shanghai",
            ),
        )
    database.execute(
        "INSERT INTO sector_rotation_snapshots("
        "trade_date,as_of_time,analysis_type,sector_code,sector_name,sector_type,rank_no,"
        "change_pct,advancing_ratio,up_count,down_count,flat_count,limit_up_count,"
        "constituent_count,quote_coverage,total_amount,amount_change_pct,momentum_score,"
        "rotation_signal,metrics_json,quality_json,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "2026-07-28",
            now,
            "REALTIME",
            "I001",
            "半导体",
            "industry",
            1,
            2.35,
            0.8,
            40,
            8,
            2,
            3,
            50,
            1.0,
            65000000000.0,
            12.0,
            88.5,
            "LEADING",
            "{}",
            "{}",
            "local_aggregation",
            now,
            now,
            now,
            "Asia/Shanghai",
        ),
    )
    eod_time = "2026-07-28T15:00:00+08:00"
    database.execute(
        "INSERT INTO sector_rotation_snapshots("
        "trade_date,as_of_time,analysis_type,sector_code,sector_name,sector_type,rank_no,"
        "change_pct,advancing_ratio,up_count,down_count,flat_count,limit_up_count,"
        "constituent_count,quote_coverage,total_amount,amount_change_pct,momentum_score,"
        "rotation_signal,metrics_json,quality_json,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "2026-07-28",
            eod_time,
            "EOD",
            "I001",
            "半导体",
            "industry",
            1,
            2.1,
            0.78,
            39,
            9,
            2,
            3,
            50,
            1.0,
            70000000000.0,
            10.0,
            84.0,
            "LEADING",
            "{}",
            "{}",
            "local_aggregation",
            eod_time,
            eod_time,
            eod_time,
            "Asia/Shanghai",
        ),
    )
    analysis = database.fetch_one(
        "SELECT id FROM market_analysis_results WHERE trade_date=? AND analysis_type='EOD'",
        ("2026-07-28",),
    )
    assert analysis is not None
    database.execute(
        "INSERT INTO market_daily_summaries("
        "trade_date,as_of_time,analysis_result_id,market_regime,score,confidence,core_indices_json,"
        "universe_count,advancing_ratio,up_count,down_count,flat_count,limit_up_count,limit_down_count,"
        "total_amount,amount_change_pct,leading_sectors_json,lagging_sectors_json,headline,summary,"
        "metrics_json,reasons_json,risks_json,quality_json,source_status_json,is_complete,data_source,"
        "fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "2026-07-28",
            eod_time,
            analysis["id"],
            "NEUTRAL",
            65.0,
            0.9,
            "[]",
            5200,
            0.62,
            3200,
            1800,
            200,
            76,
            4,
            1010000000000.0,
            7.5,
            '["半导体"]',
            '["煤炭"]',
            "收盘量能改善",
            "上涨家数占优，但风险状态仍为中性。",
            '{"amount_vs_5d":1.08,"breadth_score":72}',
            '["宽度强于五日均值"]',
            '["量能数据缺少同时间历史基线"]',
            '{"quote_coverage":0.98}',
            '{"tencent":"ok"}',
            1,
            "tencent+local",
            eod_time,
            eod_time,
            eod_time,
            "Asia/Shanghai",
        ),
    )


def test_market_api_decodes_and_normalizes_rows(tmp_path: Path, monkeypatch) -> None:
    web_app = importlib.import_module("quant_system.web.app")
    current = datetime(2026, 7, 28, 14, 25, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(web_app, "today", lambda: current.date())
    monkeypatch.setattr(web_app, "now", lambda: current)
    value = client(tmp_path)
    _seed_market_tables(tmp_path)

    realtime = value.get("/api/market/realtime?trade_date=2026-07-28")
    assert realtime.status_code == 200
    payload = realtime.json()
    assert payload["meta"]["status"] == "ok"
    assert payload["meta"]["session"] == "AFTERNOON"
    assert payload["snapshot"]["advancers"] == 3200
    assert payload["snapshot"]["max_lag_seconds"] == 18.0
    assert payload["indexes"][0]["name"] == "上证指数"
    assert payload["analysis"]["reasons"] == ["上涨家数占优"]
    assert payload["analysis"]["warnings"] == ["免费行情接口可能波动"]
    assert payload["analysis"]["data_quality"]["quote_coverage"] == 0.9807
    assert payload["sectors"][0]["up_ratio"] == 0.8
    assert payload["sectors"][0]["rotation_score"] == 88.5

    eod = value.get("/api/market/eod?trade_date=2026-07-28")
    assert eod.status_code == 200
    review = eod.json()
    assert review["meta"]["status"] == "ok"
    assert review["summary"]["regime"] == "NEUTRAL"
    assert review["summary"]["comparisons"]["amount_vs_5d"] == 1.08
    assert review["analysis"]["regime"] == "NEUTRAL"
    assert review["sectors"][0]["sector_name"] == "半导体"


def test_today_realtime_api_uses_complete_eod_summary_after_close(
    tmp_path: Path, monkeypatch
) -> None:
    web_app = importlib.import_module("quant_system.web.app")
    current = datetime(2026, 7, 29, 0, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(web_app, "today", lambda: current.date())
    monkeypatch.setattr(web_app, "now", lambda: current)
    value = client(tmp_path)
    _seed_market_tables(tmp_path)

    payload = value.get("/api/market/realtime?trade_date=2026-07-28").json()

    assert payload["meta"]["status"] == "closed"
    assert "已自动切换" in payload["meta"]["stale_reason"]
    assert payload["meta"]["scope"] == "沪深A股"
    assert payload["snapshot"]["advancers"] == 3200
    assert payload["snapshot"]["decliners"] == 1800
    assert payload["snapshot"]["total_amount"] == 1010000000000.0
    assert payload["analysis"]["analysis_type"] == "EOD"


def test_today_realtime_api_marks_preclose_snapshot_stale_without_eod_summary(
    tmp_path: Path, monkeypatch
) -> None:
    web_app = importlib.import_module("quant_system.web.app")
    target = date(2026, 7, 28)
    current = datetime(2026, 7, 29, 0, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(web_app, "today", lambda: current.date())
    monkeypatch.setattr(web_app, "now", lambda: current)
    value = client(tmp_path)
    _seed_market_tables(tmp_path)
    database = Database(tmp_path / "dashboard.db")
    database.execute("DELETE FROM market_daily_summaries WHERE trade_date=?", (target.isoformat(),))
    database.execute(
        "DELETE FROM market_analysis_results WHERE trade_date=? AND analysis_type='EOD'",
        (target.isoformat(),),
    )

    payload = value.get("/api/market/realtime?trade_date=2026-07-28").json()

    assert payload["meta"]["status"] == "stale"
    assert "未覆盖收盘" in payload["meta"]["stale_reason"]
    assert payload["snapshot"]["amount_change_pct"] is None


def test_today_realtime_api_uses_eod_when_no_realtime_snapshot_exists(
    tmp_path: Path, monkeypatch
) -> None:
    web_app = importlib.import_module("quant_system.web.app")
    current = datetime(2026, 7, 29, 21, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(web_app, "today", lambda: current.date())
    monkeypatch.setattr(web_app, "now", lambda: current)
    value = client(tmp_path)
    _seed_market_tables(tmp_path)
    database = Database(tmp_path / "dashboard.db")
    database.execute(
        "DELETE FROM market_analysis_results WHERE trade_date=? AND analysis_type='REALTIME'",
        ("2026-07-28",),
    )
    payload = value.get("/api/market/realtime?trade_date=2026-07-28").json()

    assert payload["meta"]["status"] == "closed"
    assert payload["snapshot"]["advancers"] == 3200
    assert payload["analysis"]["analysis_type"] == "EOD"
