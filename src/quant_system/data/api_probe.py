from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from quant_system.clock import iso_now, now, today
from quant_system.data.providers import AkShareProvider, BaoStockProvider, TencentProvider
from quant_system.data.providers.akshare_provider import intraday_snapshot_window_open


def _call(name: str, function: Callable[[], pd.DataFrame]) -> dict[str, Any]:
    try:
        frame = function()
        return {
            "name": name,
            "ok": not frame.empty,
            "rows": len(frame),
            "columns": list(frame.columns),
            "sample": frame.head(2).to_dict(orient="records"),
        }
    except Exception as exc:
        return {"name": name, "ok": False, "error_type": type(exc).__name__, "error": str(exc)}


def _health(provider: Any) -> dict[str, Any]:
    try:
        value = provider.health_check()
        if not isinstance(value, dict):
            raise TypeError("health_check 返回类型不是 dict")
        return dict(value)
    except Exception as exc:
        return {
            "provider": provider.name,
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def _akshare_snapshot_probe(provider: AkShareProvider) -> dict[str, Any]:
    if not intraday_snapshot_window_open(now()):
        return {
            "name": "get_intraday_snapshot",
            "ok": None,
            "skipped": True,
            "reason": "AKShare 快照无源端时间戳，非交易窗口不冒充实时数据",
        }
    return _call(
        "get_intraday_snapshot",
        lambda: provider.get_intraday_snapshot(["000001"]),
    )


def run_probe(output: Path) -> dict[str, Any]:
    end, start = today(), today() - timedelta(days=20)
    ak, bao, tencent = AkShareProvider(), BaoStockProvider(), TencentProvider()
    calendar = ak.get_trade_calendar(start, end)
    calendar_dates = pd.to_datetime(calendar["trade_date"], errors="coerce").dt.date.dropna()
    current_time = now()
    eligible = calendar_dates[
        (calendar_dates < end)
        | ((calendar_dates == end) & ((current_time.hour, current_time.minute) >= (9, 25)))
    ]
    if eligible.empty:
        raise RuntimeError("接口探测找不到可用交易日")
    pool_date = max(eligible)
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
    serialized = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    output.write_text(serialized, encoding="utf-8")
    archive.write_text(serialized, encoding="utf-8")
    return result
