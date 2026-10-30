"""数据补全脚本（scripts/）的纯逻辑单测：清洗、备份、代码过滤、腾讯量单位判定。"""
from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
import sys
from pathlib import Path

import pandas as pd

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE daily_bars(symbol TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL,
          volume REAL, amount REAL, adjustment TEXT, data_source TEXT, PRIMARY KEY(symbol, trade_date, adjustment));
        CREATE TABLE intraday_snapshots(id INTEGER PRIMARY KEY, symbol TEXT, name TEXT, trade_date TEXT,
          prev_close REAL, limit_up REAL, limit_down REAL);
        CREATE TABLE data_quality_events(id INTEGER PRIMARY KEY, event_time TEXT, trade_date TEXT, provider TEXT,
          severity TEXT, check_name TEXT, details_json TEXT, created_at TEXT);
        """
    )
    # 腾讯“手”行：amount/(volume*close)≈100；新浪“股”行：≈1
    con.execute("INSERT INTO daily_bars VALUES('000001','2026-01-05',10,10,10,10,1000,1000000,'none','tencent')")
    con.execute("INSERT INTO daily_bars VALUES('000002','2026-01-05',10,10,10,10,100000,1000000,'none','baostock')")
    con.execute("INSERT INTO intraday_snapshots VALUES(1,'600001','*ST甲','2026-07-28',10,10.5,9.5)")  # 仍是 5%
    con.execute("INSERT INTO intraday_snapshots VALUES(2,'600002','*ST乙','2026-07-28',10,11.0,9.0)")  # 已是 10%
    con.commit()
    con.close()


def test_cleanup_volume_and_st_limit_dry_run_then_apply(tmp_path: Path) -> None:
    mod = _load("cleanup_daily_volume_units")
    db = tmp_path / "t.db"
    _make_db(db)
    out = tmp_path / "d.json"
    assert mod.main(["--db", str(db), "--out", str(out)]) == 0
    con = sqlite3.connect(db)
    assert con.execute("SELECT volume FROM daily_bars WHERE symbol='000001'").fetchone()[0] == 1000  # 干跑不改
    assert mod.main(["--db", str(db), "--out", str(out), "--apply"]) == 0
    assert con.execute("SELECT volume FROM daily_bars WHERE symbol='000001'").fetchone()[0] == 100000
    assert con.execute("SELECT volume FROM daily_bars WHERE symbol='000002'").fetchone()[0] == 100000  # 股行不变
    assert con.execute("SELECT limit_up, limit_down FROM intraday_snapshots WHERE id=1").fetchone() == (11.0, 9.0)
    assert con.execute("SELECT limit_up FROM intraday_snapshots WHERE id=2").fetchone()[0] == 11.0
    assert con.execute("SELECT count(*) FROM data_quality_events").fetchone()[0] == 1
    # 幂等：再跑不再有改动
    assert mod.main(["--db", str(db), "--out", str(out), "--apply"]) == 0
    assert con.execute("SELECT volume FROM daily_bars WHERE symbol='000001'").fetchone()[0] == 100000
    con.close()


def test_backup_snapshot_has_valid_sha256(tmp_path: Path) -> None:
    mod = _load("backup_db_snapshot")
    db = tmp_path / "t.db"
    _make_db(db)
    dst, digest = mod.backup(db, tmp_path / "bk", "unit")
    assert hashlib.sha256(dst.read_bytes()).hexdigest() == digest
    assert (dst.parent / (dst.name + ".sha256")).read_text().startswith(digest)
    assert sqlite3.connect(dst).execute("SELECT count(*) FROM daily_bars").fetchone()[0] == 2


def test_loader_only_accepts_a_share_codes() -> None:
    mod = _load("backfill_load")
    assert mod.is_a_share("600000.SH") and mod.is_a_share("688001.SH")
    assert mod.is_a_share("000001.SZ") and mod.is_a_share("300750.SZ")
    assert mod.is_a_share("430047.BJ") and mod.is_a_share("920001.BJ")
    assert not mod.is_a_share("900901.SH")  # B 股
    assert not mod.is_a_share("200011.SZ")  # B 股
    assert not mod.is_a_share("510300.SH")  # 基金
    assert mod.base_name("*ST美丽") == "美丽"


def test_tencent_volume_unit_inference() -> None:
    mod = _load("backfill_validate")
    t = pd.DataFrame(
        {
            "vol_lots": [1000.0, 100000.0],
            "amount_wan": [100.0, 100.0],  # 100 万元 = 1e6 元
            "close": [10.0, 10.0],
        }
    )
    out = mod.tx_to_shares(t)
    assert list(out["tx_volume"]) == [100000.0, 100000.0]


def test_daily_validate_requires_two_sources_for_amount_turnover_and_third_source_veto(tmp_path: Path) -> None:
    mod = _load("backfill_validate")
    xc = sqlite3.connect(tmp_path / "xc.sqlite")
    ft = sqlite3.connect(tmp_path / "ft.sqlite")
    fin = sqlite3.connect(tmp_path / "fin.sqlite")
    sina = pd.DataFrame(
        {
            "symbol": ["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ"],
            "trade_date": ["2026-01-05"] * 4,
            "open": [10.0] * 4, "high": [10.0] * 4, "low": [10.0] * 4, "close": [10.0] * 4,
            "volume": [100000.0] * 4,
            # 000002 新浪金额与腾讯差 10%（应置空）；000004 为 JSON 回退无金额
            "amount": [1000000.0, 1100000.0, 1000000.0, None],
            "turnover": [0.0123, 0.0200, 0.0123, None],
            "via": ["klc", "klc", "klc", "json"],
        }
    )
    tx = pd.DataFrame(
        {
            "symbol": sina["symbol"], "trade_date": sina["trade_date"],
            "open": [10.0] * 4, "close": [10.0] * 4, "high": [10.0] * 4, "low": [10.0] * 4,
            "vol_lots": [1000.0] * 4, "amount_wan": [100.0] * 4,
        }
    )
    sina.to_sql("sina_daily", xc, index=False)
    tx.to_sql("tx_daily", xc, index=False)
    pd.DataFrame({"symbol": sina["symbol"], "trade_date": sina["trade_date"],
                  "turnover_pct": [1.23, 1.23, 1.23, 1.23]}).to_sql("tx_turnover", xc, index=False)
    # ftshare：000003 成交量与新浪=腾讯矛盾 → conflict_third；000004 金额与腾讯一致 → 取 ft 金额
    pd.DataFrame({"trade_date": ["2026-01-05"] * 2, "trade_code": ["000003.SZ", "000004.SZ"],
                  "close": [10.0, 10.0], "volume": [50000.0, 100000.0], "turnover": [1000000.0, 1000400.0],
                  "turnover_rate": [0.0123, 0.0123]}).to_sql("ft_daily", ft, index=False)
    res = mod.daily_validate(xc, fin, "2026-01-05", "2026-01-01", ft)
    out = pd.read_sql("SELECT * FROM bars_checked ORDER BY symbol", fin).set_index("symbol")
    assert res["conflict_third_ftshare"] == 1
    assert out.loc["000003.SZ", "verdict"] == "conflict_third"
    assert out.loc["000001.SZ", "verdict"] == "confirmed"
    assert out.loc["000001.SZ", "amount"] == 1000000.0 and out.loc["000001.SZ", "turnover"] == 0.0123
    assert pd.isna(out.loc["000002.SZ", "amount"]) and pd.isna(out.loc["000002.SZ", "turnover"])
    assert out.loc["000004.SZ", "amount"] == 1000400.0 and out.loc["000004.SZ", "amount_src"] == "tencent=ftshare"
    assert out.loc["000004.SZ", "turnover"] == 0.0123


def test_sina_klc_refetch_replaces_json_only_when_klc_has_data(tmp_path: Path, monkeypatch) -> None:
    """via=json 的代码补抓 klc：klc 有数据才取代 JSON 行；klc 为空则保留 JSON 行、xlog 记 empty，不填值。"""
    import types

    mod = _load("backfill_xcheck_fetch")
    db = tmp_path / "x.sqlite"
    con = mod.connect(db)
    con.executemany(
        "INSERT INTO sina_daily VALUES(?,?,?,?,?,?,?,?,?,?)",
        [
            ("000001.SZ", "2022-06-01", 10, 11, 9, 10, 100, None, None, "json"),
            ("000002.SZ", "2022-06-01", 20, 21, 19, 20, 200, None, None, "json"),
        ],
    )
    con.commit()
    klc = pd.DataFrame(
        {"date": ["2015-01-05", "2022-06-01"], "open": [5.0, 10.0], "high": [5.5, 11.0], "low": [4.5, 9.0],
         "close": [5.0, 10.0], "volume": [50.0, 100.0], "amount": [250.0, 1000.0], "turnover": [0.01, 0.02]}
    )
    fake = types.SimpleNamespace(stock_zh_a_daily=lambda pfx, s, e, adj: klc if pfx == "sz000001" else pd.DataFrame())
    monkeypatch.setitem(sys.modules, "akshare", fake)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    mod.main(["sina_klc", "--db", str(db), "--start", "2010-01-01", "--end", "2023-10-08", "--sleep", "0"])
    con = sqlite3.connect(db)
    rows = con.execute("SELECT symbol, trade_date, amount, via FROM sina_daily ORDER BY 1, 2").fetchall()
    assert rows == [
        ("000001.SZ", "2015-01-05", 250.0, "klc"),
        ("000001.SZ", "2022-06-01", 1000.0, "klc"),
        ("000002.SZ", "2022-06-01", None, "json"),
    ]
    st = dict(con.execute("SELECT key, status FROM xlog WHERE task='sina_klc'").fetchall())
    assert st == {"000001.SZ": "ok", "000002.SZ": "empty"}


def test_round2_universe2010_name_helpers():
    m = _load("round2_load")
    # 去掉现名里的 ST 前缀，保留 S 股前缀（S 股涨跌幅规则靠名称判断）
    assert m._base_name("*ST康美") == "康美"
    assert m._base_name("ST东海A") == "东海A"
    assert m._base_name("S佳通") == "S佳通"
    assert m._risky_name("*ST海润") and m._risky_name("退市海润") and m._risky_name("PT水仙")
    assert not m._risky_name("平安银行")
    assert m._iso8("20120104") == "2012-01-04" and m._iso8(None) is None
