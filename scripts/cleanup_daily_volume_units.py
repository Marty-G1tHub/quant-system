#!/usr/bin/env python
"""清洗：daily_bars 成交量单位统一为“股”，并核查 ST 涨跌停价（2026-07-06 主板 ST 改 10%）。

默认干跑（只统计并写 JSON 明细）；加 --apply 才修改。判定与项目一致：复用
``normalize_volume_to_shares``（amount/(volume*close) 落在 50..200 视为“手”→×100），
``volume_unit_mismatch_mask`` 仅用于报告无法判定的可疑行（不改动）。
每个被修改的行把旧值写入明细文件，并写一条 data_quality_events 审计记录。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import logs_dir  # noqa: E402

from quant_system.data.normalize import normalize_volume_to_shares, volume_unit_mismatch_mask

ST_REFORM_DATE = "2026-07-06"


def scan_volume(con: sqlite3.Connection) -> tuple[pd.DataFrame, dict]:
    df = pd.read_sql_query(
        "SELECT symbol, trade_date, adjustment, close, volume, amount, data_source FROM daily_bars", con
    )
    fixed = normalize_volume_to_shares(df)
    changed = fixed["volume"].ne(df["volume"]) & df["volume"].notna()
    diff = df.loc[changed, ["symbol", "trade_date", "adjustment", "volume", "data_source"]].copy()
    diff["new_volume"] = fixed.loc[changed, "volume"]
    suspicious = volume_unit_mismatch_mask(fixed)
    stats = {
        "total_rows": int(len(df)),
        "rows_to_convert_lots_to_shares": int(changed.sum()),
        "by_source": {k: int(v) for k, v in diff["data_source"].value_counts().items()},
        "unjudgeable_suspicious_after_fix": int(suspicious.sum()),
        "rows_missing_amount_or_volume": int((df["amount"].isna() | df["volume"].isna()).sum()),
    }
    return diff, stats


def scan_st_limit(con: sqlite3.Connection) -> tuple[list[tuple], dict]:
    """核查 2026-07-06 起主板 ST 的存量涨跌停价（intraday_snapshots.limit_up/down）。

    以 price_limit_rule 重新计算期望值；与存量不一致（含仍按 5% 的）行列入修正清单。
    candidates/signals 仅 3 行且均为非 ST 的 2026-08-11 记录；universe_daily.limit_rule_version
    只存规则名（MAIN_ST），比例由运行时按日期决定，因此无需改。
    """
    from quant_system.strategy.trading_rules import limit_prices, price_limit_rule

    rows = con.execute(
        "SELECT id, symbol, name, trade_date, prev_close, limit_up, limit_down FROM intraday_snapshots"
        " WHERE trade_date >= ? AND prev_close > 0 AND (name LIKE '%ST%')", (ST_REFORM_DATE,)
    ).fetchall()
    fixes: list[tuple] = []
    ratios: dict[str, int] = {}
    for rid, sym, name, td, prev, up, dn in rows:
        if not str(sym).startswith(("00", "60")):
            continue
        rule = price_limit_rule(str(sym), name, date.fromisoformat(td))
        eu, ed = limit_prices(prev, rule)
        key = f"{round(up / prev - 1, 2)}"
        ratios[key] = ratios.get(key, 0) + 1
        if eu is None or up is None or abs(up - eu) > 0.0051 or abs(dn - ed) > 0.0051:
            fixes.append((eu, ed, rid))
    return fixes, {
        "reform_date": ST_REFORM_DATE,
        "intraday_snapshots_mainboard_st_rows_since_reform": sum(ratios.values()),
        "stored_limit_up_ratio_distribution": ratios,
        "rows_to_recompute": len(fixes),
        "other_tables": "candidates/signals 3 行（非 ST）、orders/exit_*/replay_orders/minute_bars 为空；universe_daily 仅存规则名",
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=Path("data/quant_system.db"))
    p.add_argument("--apply", action="store_true")
    p.add_argument("--out", type=Path, default=logs_dir() / "cleanup_volume_detail.json")
    a = p.parse_args(argv)
    con = sqlite3.connect(a.db, timeout=60)
    con.execute("PRAGMA busy_timeout=60000")
    diff, stats = scan_volume(con)
    st_fixes, stats["st_limit"] = scan_st_limit(con)
    stats["applied"] = False
    a.out.write_text(
        json.dumps({"stats": stats, "rows": diff.to_dict("records")}, ensure_ascii=False), encoding="utf-8"
    )
    if a.apply and (len(diff) or st_fixes):
        now = datetime.now().isoformat(timespec="seconds")
        with con:
            if st_fixes:
                con.executemany("UPDATE intraday_snapshots SET limit_up=?, limit_down=? WHERE id=?", st_fixes)
            if len(diff):
                con.executemany(
                    "UPDATE daily_bars SET volume=? WHERE symbol=? AND trade_date=? AND adjustment=?",
                    [(r.new_volume, r.symbol, r.trade_date, r.adjustment) for r in diff.itertuples()],
                )
            con.execute(
                "INSERT INTO data_quality_events(event_time, trade_date, provider, severity, check_name, details_json, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (now, None, "cleanup", "info", "daily_volume_lots_to_shares", json.dumps(stats, ensure_ascii=False), now),
            )
        stats["applied"] = True
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
