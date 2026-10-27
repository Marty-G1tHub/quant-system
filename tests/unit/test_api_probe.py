from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.data import api_probe


class _AkShare:
    def health_check(self):
        return {"provider": "akshare", "ok": True, "version": "fixture"}

    def get_trade_calendar(self, *_):
        return pd.DataFrame({"trade_date": ["2026-07-27", "2026-07-29"], "is_open": [1, 1]})

    def get_intraday_snapshot(self, *_):
        return pd.DataFrame({"symbol": ["000001"], "price": [10.0]})

    def get_daily_bars(self, *_):
        return pd.DataFrame({"symbol": ["000001"], "close": [10.0]})

    def get_limit_up_pool(self, *_):
        return pd.DataFrame({"symbol": ["000001"], "name": ["测试"]})

    def get_sector_strength(self):
        return pd.DataFrame({"sector_code": ["BK001"], "change_pct": [1.0]})


class _BaoStock:
    def health_check(self):
        return {"provider": "baostock", "ok": True, "version": "fixture"}

    def get_trade_calendar(self, *_):
        return pd.DataFrame({"trade_date": ["2026-07-27"], "is_open": [1]})

    def get_stock_basic(self):
        return pd.DataFrame({"symbol": ["600000"], "status": ["active"]})

    def get_sector_mapping(self, *_):
        return pd.DataFrame({"symbol": ["600000"], "sector_code": ["CSRC_J66"]})

    def get_daily_bars(self, *_):
        return pd.DataFrame({"symbol": ["600000"], "close": [10.0]})


class _Tencent:
    def health_check(self):
        return {"provider": "tencent", "ok": True, "rows": 1}

    def get_intraday_snapshot(self, *_):
        return pd.DataFrame({"symbol": ["000001", "600000"], "price": [10.0, 11.0]})

    def get_market_snapshot(self, *_):
        return pd.DataFrame({"symbol": ["000001", "600000"], "price": [10.0, 11.0]})

    def get_market_index_snapshot(self):
        return pd.DataFrame({"symbol": ["000001", "399001"], "price": [3000.0, 10000.0]})


def test_probe_writes_current_and_hashed_archive(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_probe, "AkShareProvider", _AkShare)
    monkeypatch.setattr(api_probe, "BaoStockProvider", _BaoStock)
    monkeypatch.setattr(api_probe, "TencentProvider", _Tencent)
    output = tmp_path / "api_probe.json"
    reports_root = tmp_path / "link_speed"

    result = api_probe.run_probe(output, reports_root=reports_root)

    archive = Path(result["evidence_archive"])
    assert output.exists()
    assert archive.exists()
    assert archive.parent.name == "api_probes"
    assert len(result["probe_payload_sha256"]) == 64
    assert result["environment"]["python"]
    assert "elapsed_ms" in result["akshare"][1]
    assert result["speed_report"]["html_path"]
    assert Path(result["speed_report"]["html_path"]).exists()
    assert (reports_root / "latest" / "speed_report.html").exists()


def test_probe_uses_previous_trade_day_before_open(tmp_path: Path, monkeypatch) -> None:
    current = datetime(2026, 7, 29, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(api_probe, "AkShareProvider", _AkShare)
    monkeypatch.setattr(api_probe, "BaoStockProvider", _BaoStock)
    monkeypatch.setattr(api_probe, "TencentProvider", _Tencent)
    monkeypatch.setattr(api_probe, "today", lambda: current.date())
    monkeypatch.setattr(api_probe, "now", lambda: current)

    result = api_probe.run_probe(
        tmp_path / "api_probe.json",
        reports_root=tmp_path / "link_speed",
    )

    assert result["market_data_date"] == "2026-07-27"


def test_probe_uses_previous_trade_day_on_weekend(tmp_path: Path, monkeypatch) -> None:
    class _WeekendAkShare(_AkShare):
        def get_trade_calendar(self, *_):
            return pd.DataFrame({"trade_date": ["2026-07-24"], "is_open": [1]})

    current = datetime(2026, 7, 25, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(api_probe, "AkShareProvider", _WeekendAkShare)
    monkeypatch.setattr(api_probe, "BaoStockProvider", _BaoStock)
    monkeypatch.setattr(api_probe, "TencentProvider", _Tencent)
    monkeypatch.setattr(api_probe, "today", lambda: current.date())
    monkeypatch.setattr(api_probe, "now", lambda: current)

    result = api_probe.run_probe(
        tmp_path / "api_probe.json",
        reports_root=tmp_path / "link_speed",
    )

    assert result["market_data_date"] == "2026-07-24"


def test_probe_continues_when_akshare_import_fails(tmp_path: Path, monkeypatch) -> None:
    class _BrokenAkShare(_AkShare):
        def health_check(self):
            raise RuntimeError("akshare broken")

        def get_trade_calendar(self, *_):
            raise RuntimeError("akshare broken")

        def get_daily_bars(self, *_):
            raise RuntimeError("akshare broken")

        def get_limit_up_pool(self, *_):
            raise RuntimeError("akshare broken")

        def get_sector_strength(self):
            raise RuntimeError("akshare broken")

    monkeypatch.setattr(api_probe, "AkShareProvider", _BrokenAkShare)
    monkeypatch.setattr(api_probe, "BaoStockProvider", _BaoStock)
    monkeypatch.setattr(api_probe, "TencentProvider", _Tencent)

    result = api_probe.run_probe(
        tmp_path / "api_probe.json",
        reports_root=tmp_path / "link_speed",
    )

    assert result["akshare"][0]["ok"] is False
    assert result["baostock"][1]["ok"] is True
    assert result["tencent"][1]["ok"] is True
    assert Path(result["speed_report"]["html_path"]).exists()
