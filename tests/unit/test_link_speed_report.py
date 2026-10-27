from __future__ import annotations

from pathlib import Path

from quant_system.reporting.link_speed import (
    collect_endpoint_rows,
    summarize_rows,
    write_link_speed_report,
)


def _sample_probe() -> dict:
    return {
        "verified_at": "2026-08-04T18:00:00+08:00",
        "market_data_date": "2026-08-03",
        "environment": {"python": "3.12.13", "platform": "Windows"},
        "probe_payload_sha256": "abc123def4567890",
        "evidence_archive": "runtime/api_probes/sample.json",
        "akshare": [
            {"provider": "akshare", "ok": True, "elapsed_ms": 12.5, "rows": 1},
            {
                "name": "get_daily_bars",
                "ok": True,
                "elapsed_ms": 320.0,
                "rows": 14,
            },
            {
                "name": "get_intraday_snapshot",
                "ok": None,
                "skipped": True,
                "elapsed_ms": 0.0,
                "reason": "outside window",
            },
        ],
        "baostock": [
            {
                "name": "get_stock_basic",
                "ok": False,
                "elapsed_ms": 80.0,
                "error": "timeout",
            }
        ],
        "tencent": [
            {
                "name": "get_market_index_snapshot",
                "ok": True,
                "elapsed_ms": 45.0,
                "rows": 5,
            }
        ],
    }


def test_collect_and_summarize_endpoint_rows() -> None:
    rows = collect_endpoint_rows(_sample_probe())
    summary = summarize_rows(rows)

    assert len(rows) == 5
    assert summary["success_count"] == 3
    assert summary["failed_count"] == 1
    assert summary["skipped_count"] == 1
    assert summary["total_elapsed_ms"] == 457.5
    assert summary["slowest"]["endpoint"] == "get_daily_bars"


def test_write_link_speed_report_archives_artifacts(tmp_path: Path) -> None:
    root = tmp_path / "link_speed"
    meta = write_link_speed_report(_sample_probe(), root)

    run_dir = Path(meta["report_dir"])
    assert (run_dir / "speed_report.json").exists()
    assert (run_dir / "speed_report.html").exists()
    assert (run_dir / "latency_chart.png").exists()
    assert (run_dir / "history_trend.png").exists()
    assert (root / "latest" / "speed_report.html").exists()
    assert (root / "history.jsonl").exists()
    assert (root / "history_trend.png").exists()
    assert (root / "INDEX.md").exists()
    assert meta["summary"]["total_elapsed_ms"] == 457.5

    html = (run_dir / "speed_report.html").read_text(encoding="utf-8")
    assert "get_daily_bars" in html
    assert "链路质量测速" in html or "测速报告" in html
    assert "latency_chart.png" in html
    assert "history_trend.png" in html

    # Same run_id rewrite must not duplicate history.jsonl rows.
    again = write_link_speed_report(_sample_probe(), root)
    assert again["run_id"] == meta["run_id"]
    history_lines = [
        line for line in (root / "history.jsonl").read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(history_lines) == 1
