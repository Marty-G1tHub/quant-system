"""涨跌停价与涨跌幅（pct_change）重建 → staging/price_limits.sqlite（只写 staging）。

对每个已抓到 ftshare stk-limit 的交易日、主库每条两源（新浪+腾讯）日线：
- expected_pre = 上一根两源日线收盘；当日有 HFQ 步进因子（sina_hfq_xchecked_v1）时 = 上收 / 因子；
- ftshare pre_close 与 expected_pre 差 ≤0.005 → PRE_CONFIRMED，pct_change=(close/pre−1)×100；
  否则 pct_change 保持空（不猜）。
- 交易所规则（trading_rules.price_limit_rule，ST 用 universe_daily 已知 is_st）算涨跌停价，
  与 ftshare up_limit/down_limit 比对：一致→LIMIT_CONFIRMED，不一致→LIMIT_MISMATCH（只记录）。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proj" / "src"))

from quant_system.strategy.trading_rules import limit_prices, price_limit_rule  # noqa: E402

MAIN = ROOT / "proj" / "data" / "quant_system.db"
FT = ROOT / "staging" / "ftshare.sqlite"
OUT = ROOT / "staging" / "price_limits.sqlite"
RECHECK = ROOT / "staging" / "universe_recheck.sqlite"
TOL = 0.005 + 1e-6  # 除权参考价按分四舍五入，允许半分边界


def main() -> None:
    ft = sqlite3.connect(f"file:{FT}?mode=ro", uri=True)
    days = sorted(
        k for (k,) in ft.execute("SELECT qkey FROM fetch_log WHERE task='stklimit' AND status='ok'")
    )
    main_db = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    cal = [
        d
        for (d,) in main_db.execute(
            "SELECT trade_date FROM trade_calendar WHERE is_open=1 ORDER BY trade_date"
        )
    ]
    cal_index = {d: i for i, d in enumerate(cal)}
    basic = {
        s: (n, ld) for s, n, ld in main_db.execute("SELECT symbol,name,list_date FROM stock_basic")
    }
    hfq: dict[tuple[str, str], float] = {
        (s, d): f
        for s, d, f in main_db.execute(
            "SELECT symbol,effective_date,adjustment_factor FROM corporate_action_bases "
            "WHERE action_type='HFQ_FACTOR'"
        )
    }
    # universe 复核提案（两源确认的 ST 状态）优先于主库未知值
    st_prop: dict[tuple[str, str], int] = {}
    if RECHECK.exists():
        rc = sqlite3.connect(f"file:{RECHECK}?mode=ro", uri=True)
        st_prop = {
            (s, d): v
            for d, s, v in rc.execute(
                "SELECT trade_date,symbol,is_st FROM proposal WHERE st_known=1"
            )
        }
    out = sqlite3.connect(OUT)
    out.execute(
        "CREATE TABLE IF NOT EXISTS daily_price_limits(symbol TEXT, trade_date TEXT, close REAL,"
        " expected_pre REAL, ft_pre REAL, ft_up REAL, ft_down REAL, rule_up REAL, rule_down REAL,"
        " rule_name TEXT, pre_status TEXT, limit_status TEXT, pct_change REAL,"
        " PRIMARY KEY(symbol, trade_date))"
    )
    stats: dict[str, int] = defaultdict(int)
    for key in days:
        iso = f"{key[:4]}-{key[4:6]}-{key[6:8]}" if key.isdigit() else key[:10]
        ft_rows: dict[str, dict] = {}
        for (payload,) in ft.execute(
            "SELECT payload FROM ft_raw WHERE task='stklimit' AND qkey=?", (key,)
        ):
            data = json.loads(payload)
            for item in data.get("items", []) if isinstance(data, dict) else data:
                ft_rows[str(item["ts_code"])[:6]] = item
        bars = main_db.execute(
            "SELECT b.symbol,b.close,(SELECT p.close FROM daily_bars p WHERE p.symbol=b.symbol "
            "AND p.trade_date<b.trade_date AND p.data_source LIKE '%xcheck%' "
            "ORDER BY p.trade_date DESC LIMIT 1),"
            "(SELECT MAX(u.is_st) FROM universe_daily u WHERE u.symbol=b.symbol AND "
            "u.trade_date=b.trade_date AND u.st_known=1) "
            "FROM daily_bars b WHERE b.trade_date=? AND b.data_source LIKE '%xcheck%'",
            (iso,),
        ).fetchall()
        batch = []
        for symbol, close, prev, is_st in bars:
            item = ft_rows.get(symbol)
            if item is None:
                stats["ft_missing"] += 1
                continue
            if is_st is None:
                is_st = st_prop.get((symbol, iso))
            factor = hfq.get((symbol, iso))
            expected = (prev / factor if factor else prev) if prev else None
            ft_pre = item.get("pre_close")
            ft_pre = float(ft_pre) if ft_pre not in (None, "") else None
            pre_ok = expected is not None and ft_pre is not None and abs(expected - ft_pre) <= TOL
            pre_status = (
                "PRE_CONFIRMED" if pre_ok else ("PRE_NO_PREV" if prev is None else "PRE_MISMATCH")
            )
            stats[pre_status] += 1
            pct = round((close / ft_pre - 1) * 100, 4) if pre_ok and ft_pre else None
            name, list_date = basic.get(symbol, ("", None))
            rule_up = rule_down = None
            rule_name = "UNKNOWN_ST"
            limit_status = "LIMIT_UNCHECKED"
            if pre_ok and is_st is not None:
                listed = date.fromisoformat(list_date[:10]) if list_date else None
                n_days = None
                if list_date and list_date[:10] in cal_index and iso in cal_index:
                    n_days = cal_index[iso] - cal_index[list_date[:10]] + 1
                rule = price_limit_rule(
                    symbol,
                    ("ST" if is_st else "") + (name or "X").replace("ST", "").replace("*", ""),
                    date.fromisoformat(iso),
                    listed,
                    n_days,
                )
                rule_name = rule.name
                rule_up, rule_down = limit_prices(ft_pre, rule)
                ft_up = item.get("up_limit")
                ft_down = item.get("down_limit")
                same_up = (rule_up is None and ft_up in (None, "")) or (
                    rule_up is not None
                    and ft_up not in (None, "")
                    and abs(float(ft_up) - rule_up) <= 0.0051
                )
                same_down = ft_down in (None, "") or (
                    rule_down is not None and abs(float(ft_down) - rule_down) <= 0.0051
                )
                limit_status = "LIMIT_CONFIRMED" if same_up and same_down else "LIMIT_MISMATCH"
            stats[limit_status] += 1
            batch.append(
                (
                    symbol,
                    iso,
                    close,
                    expected,
                    ft_pre,
                    _num(item.get("up_limit")),
                    _num(item.get("down_limit")),
                    rule_up,
                    rule_down,
                    rule_name,
                    pre_status,
                    limit_status,
                    pct,
                )
            )
        out.executemany(
            "INSERT OR REPLACE INTO daily_price_limits VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", batch
        )
        out.commit()
        stats["days"] += 1
    print(json.dumps(stats, ensure_ascii=False, indent=1))


def _num(value: object) -> float | None:
    try:
        return None if value in (None, "") else float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    main()
