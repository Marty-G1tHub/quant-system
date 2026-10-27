from __future__ import annotations

import hashlib
import json
import platform
import sys
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from quant_system.clock import iso_now, now, today
from quant_system.data.providers import AkShareProvider, BaoStockProvider, TencentProvider
from quant_system.data.providers.akshare_provider import intraday_snapshot_window_open
from quant_system.reporting.link_speed import write_link_speed_report


def _call(name: str, function: Callable[[], pd.DataFrame]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        frame = function()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "name": name,
            "ok": not frame.empty,
            "rows": len(frame),
            "elapsed_ms": elapsed_ms,
            "columns": list(frame.columns),
            "sample": frame.head(2).to_dict(orient="records"),
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "name": name,
            "ok": False,
            "elapsed_ms": elapsed_ms,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def _health(provider: Any) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        value = provider.health_check()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if not isinstance(value, dict):
            raise TypeError("health_check 返回类型不是 dict")
        payload = dict(value)
        payload["elapsed_ms"] = elapsed_ms
        return payload
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "provider": getattr(provider, "name", "unknown"),
            "ok": False,
            "elapsed_ms": elapsed_ms,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def _akshare_snapshot_probe(provider: AkShareProvider) -> dict[str, Any]:
    if not intraday_snapshot_window_open(now()):
        return {
            "name": "get_intraday_snapshot",
            "ok": None,
            "skipped": True,
            "elapsed_ms": 0.0,
            "reason": "AKShare 快照无源端时间戳，非交易窗口不冒充实时数据",
        }
    return _call(
        "get_intraday_snapshot",
        lambda: provider.get_intraday_snapshot(["000001"]),
    )


def _resolve_pool_date(ak: AkShareProvider, bao: BaoStockProvider, end: date, start: date) -> date:
    current_time = now()
    for provider_name, getter in (
        ("akshare", lambda: ak.get_trade_calendar(start, end)),
        ("baostock", lambda: bao.get_trade_calendar(start, end)),
    ):
        try:
            calendar = getter()
        except Exception:
            continue
        if calendar is None or getattr(calendar, "empty", True):
            continue
        calendar_dates = pd.to_datetime(calendar["trade_date"], errors="coerce").dt.date.dropna()
        eligible = calendar_dates[
            (calendar_dates < end)
            | ((calendar_dates == end) & ((current_time.hour, current_time.minute) >= (9, 25)))
        ]
        if not eligible.empty:
            return max(eligible)
        _ = provider_name
    # Last-resort local fallback keeps probe reportable when calendars are down.
    candidate = end
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    if (current_time.hour, current_time.minute) < (9, 25) and candidate == end:
        candidate -= timedelta(days=1)
        while candidate.weekday() >= 5:
            candidate -= timedelta(days=1)
    return candidate


def run_probe(output: Path, reports_root: Path | None = None) -> dict[str, Any]:
    end, start = today(), today() - timedelta(days=20)
    ak, bao, tencent = AkShareProvider(), BaoStockProvider(), TencentProvider()
    pool_date = _resolve_pool_date(ak, bao, end, start)
    result: dict[str, Any] = {
        "verified_at": iso_now(),
        "market_data_date": pool_date.isoformat(),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
        "akshare": [
            _health(ak),
            _call("get_trade_calendar", lambda: ak.get_trade_calendar(start, end)),
            _akshare_snapshot_probe(ak),
            _call("get_daily_bars", lambda: ak.get_daily_bars("000001", start, end)),
            _call("get_limit_up_pool", lambda: ak.get_limit_up_pool(pool_date)),
            _call("get_sector_strength", ak.get_sector_strength),
        ],
        "baostock": [
            _health(bao),
            _call("get_trade_calendar", lambda: bao.get_trade_calendar(start, end)),
            _call("get_stock_basic", bao.get_stock_basic),
            _call("get_sector_mapping", lambda: bao.get_sector_mapping(end)),
            _call("get_daily_bars", lambda: bao.get_daily_bars("600000", start, end)),
        ],
        "tencent": [
            _health(tencent),
            _call(
                "get_intraday_snapshot",
                lambda: tencent.get_intraday_snapshot(["000001", "600000"]),
            ),
            _call(
                "get_market_snapshot",
                lambda: tencent.get_market_snapshot(
                    ["000001", "600000", "300750", "688981", "830799"]
                ),
            ),
            _call("get_market_index_snapshot", tencent.get_market_index_snapshot),
        ],
    }
    evidence = json.dumps(
        {
            "market_data_date": result["market_data_date"],
            "akshare": result["akshare"],
            "baostock": result["baostock"],
            "tencent": result["tencent"],
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).encode("utf-8")
    result["probe_payload_sha256"] = hashlib.sha256(evidence).hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    archive_dir = output.parent / "api_probes"
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = str(result["verified_at"]).replace(":", "").replace("+", "_")
    archive = archive_dir / f"{stamp}_{result['probe_payload_sha256'][:12]}.json"
    result["evidence_archive"] = str(archive.resolve())

    if reports_root is None:
        reports_root = output.resolve().parent.parent / "reports" / "link_speed"
    speed_report = write_link_speed_report(result, Path(reports_root))
    result["speed_report"] = speed_report

    serialized = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    output.write_text(serialized, encoding="utf-8")
    archive.write_text(serialized, encoding="utf-8")
    return result
