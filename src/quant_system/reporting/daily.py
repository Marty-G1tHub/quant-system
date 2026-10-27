from __future__ import annotations

import json
from datetime import date
from html import escape
from pathlib import Path
from typing import Any, cast

import pandas as pd

from quant_system.clock import iso_now
from quant_system.database import Database

REPORT_COLUMNS: dict[str, dict[str, str]] = {
    "candidates": {
        "symbol": "股票代码",
        "name": "股票名称",
        "total_score": "总分",
        "current_price": "当前价格",
        "theoretical_limit": "理论涨停价",
        "recommended_position": "建议仓位",
        "auto_order_allowed": "允许自动下单",
        "data_source": "数据源",
        "as_of_time": "数据时间",
    },
    "signals": {
        "symbol": "股票代码",
        "name": "股票名称",
        "side": "方向",
        "score": "评分",
        "quantity": "数量",
        "limit_price": "限价",
        "status": "状态",
        "signal_version": "版本",
        "expires_at": "过期时间",
    },
    "orders": {
        "order_id": "委托 ID",
        "symbol": "股票代码",
        "name": "股票名称",
        "side": "方向",
        "quantity": "委托数量",
        "filled_quantity": "成交数量",
        "limit_price": "委托价",
        "average_price": "成交均价",
        "status": "状态",
        "message": "说明",
        "created_at": "委托时间",
    },
    "trades": {
        "trade_id": "成交 ID",
        "symbol": "股票代码",
        "name": "股票名称",
        "side": "方向",
        "quantity": "数量",
        "price": "成交价",
        "commission": "佣金",
        "stamp_tax": "印花税",
        "transfer_fee": "过户费",
        "event_time": "成交时间",
    },
}

REPORT_TITLES = {
    "candidates": "尾盘候选",
    "signals": "交易信号",
    "orders": "委托记录",
    "trades": "成交记录",
}


def _report_table(name: str, frame: pd.DataFrame) -> str:
    if frame.empty:
        return '<div class="empty">当日无记录</div>'
    mapping = REPORT_COLUMNS[name]
    columns = [column for column in mapping if column in frame.columns]
    visible = frame[columns].copy().rename(columns=mapping)
    if name == "candidates" and "建议仓位" in visible:
        visible["建议仓位"] = visible["建议仓位"].map(
            lambda value: f"{float(value) * 100:.1f}%" if pd.notna(value) else "—"
        )
    if name == "candidates" and "允许自动下单" in visible:
        visible["允许自动下单"] = visible["允许自动下单"].map(
            lambda value: "是" if bool(value) else "否"
        )
    return cast(str, visible.to_html(index=False, escape=True, border=0, classes="report-table"))


def _money(value: Any) -> str:
    try:
        return f"¥{float(value):,.2f}"
    except (TypeError, ValueError):
        return "—"


def generate_daily_report(
    database: Database,
    report_root: Path,
    trade_date: date,
    strategy_id: str,
    extra: dict[str, Any] | None = None,
) -> Path:
    folder = report_root / trade_date.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    queries = {
        "candidates": "SELECT * FROM candidates WHERE trade_date=? ORDER BY total_score DESC",
        "signals": "SELECT * FROM signals WHERE trade_date=? ORDER BY created_at",
        "orders": "SELECT * FROM orders WHERE trade_date=? ORDER BY created_at",
        "trades": "SELECT * FROM trades WHERE trade_date=? ORDER BY event_time",
    }
    frames = {
        name: pd.DataFrame(database.fetch_all(sql, (trade_date.isoformat(),)))
        for name, sql in queries.items()
    }
    name_map = {
        str(row["symbol"]): str(row["name"] or "")
        for row in database.fetch_all("SELECT symbol,name FROM stock_basic")
    }
    for name, frame in frames.items():
        if not frame.empty and "symbol" in frame.columns:
            if "name" not in frame.columns:
                frame["name"] = frame["symbol"].map(lambda value: name_map.get(str(value), ""))
            else:
                frame["name"] = frame.apply(
                    lambda row: (
                        str(row["name"])
                        if pd.notna(row.get("name")) and str(row.get("name") or "").strip()
                        else name_map.get(str(row.get("symbol") or ""), "")
                    ),
                    axis=1,
                )
        frame.to_csv(folder / f"{name}.csv", index=False, encoding="utf-8-sig")
        frames[name] = frame
    account = (
        database.fetch_one(
            "SELECT * FROM account_snapshots WHERE trade_date=? "
            "ORDER BY event_time DESC,id DESC LIMIT 1",
            (trade_date.isoformat(),),
        )
        or {}
    )
    regime = (
        database.fetch_one(
            "SELECT * FROM market_regimes WHERE trade_date=? "
            "ORDER BY as_of_time DESC,id DESC LIMIT 1",
            (trade_date.isoformat(),),
        )
        or {}
    )
    market_summary = (
        database.fetch_one(
            "SELECT * FROM market_daily_summaries WHERE trade_date=?", (trade_date.isoformat(),)
        )
        or {}
    )
    summary = {
        "trade_date": trade_date.isoformat(),
        "strategy_id": strategy_id,
        "regime": regime.get("regime", "UNKNOWN"),
        "account": account,
        "counts": {name: len(frame) for name, frame in frames.items()},
        "daily_proxy": bool((extra or {}).get("daily_proxy", False)),
        "market_analysis": {
            "regime": market_summary.get("market_regime"),
            "score": market_summary.get("score"),
            "confidence": market_summary.get("confidence"),
            "summary": market_summary.get("summary"),
            "report_path": market_summary.get("report_path"),
        },
        "limitations": [
            "免费数据接口可能变化或限流",
            "日线代理不能精确还原 14:25",
            "成交模型不等同真实排队结果",
            "结果不构成收益承诺",
        ],
        "generated_at": iso_now(),
        **(extra or {}),
    }
    (folder / "report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    count_cards = "".join(
        f'<div class="metric"><span>{REPORT_TITLES[name]}</span><strong>{len(frame)}</strong></div>'
        for name, frame in frames.items()
    )
    account_cards = "".join(
        (
            f'<div class="metric"><span>{label}</span><strong>{escape(_money(account.get(key)))}</strong></div>'
        )
        for label, key in (
            ("账户权益", "equity"),
            ("可用资金", "cash"),
            ("持仓市值", "market_value"),
        )
    )
    limitations = "".join(f"<li>{escape(item)}</li>" for item in summary["limitations"])
    sections = "".join(
        f'<section><div class="section-head"><div><small>DATABASE TABLE</small><h2>{REPORT_TITLES[name]}</h2></div><code>{name}</code></div><div class="table-wrap">{_report_table(name, frame)}</div></section>'
        for name, frame in frames.items()
    )
    proxy_badge = "日线代理" if summary["daily_proxy"] else "实时/快照模式"
    market_section = ""
    if market_summary:
        market_link = (
            f"/reports/{trade_date.isoformat()}/market_review.html"
            if market_summary.get("report_path")
            else "#"
        )
        market_section = (
            '<section><div class="section-head"><div><small>MARKET EOD ANALYSIS</small>'
            "<h2>今日大盘盘后分析</h2></div><code>market_daily_summaries</code></div>"
            f'<div class="regime"><strong>{escape(str(market_summary.get("market_regime", "HALT")))}</strong>'
            f'<p>{escape(str(market_summary.get("summary", "未生成可用结论")))}</p></div>'
            f'<p style="margin-top:10px"><a class="button" href="{escape(market_link)}">打开完整盘后报告</a></p></section>'
        )
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A 股量化日报 {trade_date}</title>
<style>
:root{{--bg:#091018;--panel:#101923;--line:#223140;--text:#e7edf3;--muted:#8193a3;--green:#42e8a1;--amber:#f5bf58;--red:#ff6c7a;font-family:Inter,"Microsoft YaHei UI","Segoe UI",sans-serif}}
*{{box-sizing:border-box}}body{{margin:0;color:var(--text);background:radial-gradient(circle at 80% 0,#173047,transparent 32%),var(--bg)}}
.page{{max-width:1400px;margin:auto;padding:32px}}header{{display:flex;justify-content:space-between;gap:20px;align-items:flex-start;margin-bottom:18px}}
small{{color:#607487;font:10px Consolas,monospace;letter-spacing:.15em}}h1{{margin:7px 0;font-size:26px}}h2{{margin:5px 0 0;font-size:16px}}p{{margin:0;color:var(--muted);font-size:11px}}
.actions{{display:flex;gap:8px}}.button,.badge{{display:inline-flex;align-items:center;border-radius:7px;text-decoration:none;font-size:11px}}.button{{height:36px;padding:0 13px;border:1px solid var(--line);color:#b8c5cf;background:var(--panel)}}
.badge{{padding:6px 9px;color:var(--green);background:rgba(66,232,161,.12)}}.metrics{{display:grid;grid-template-columns:repeat(7,1fr);gap:9px;margin-bottom:10px}}
.metric{{min-height:92px;padding:14px;border:1px solid var(--line);border-radius:9px;background:linear-gradient(145deg,#121e29,var(--panel))}}.metric span{{display:block;color:var(--muted);font-size:10px}}.metric strong{{display:block;margin-top:13px;font:600 18px Consolas,"Microsoft YaHei UI",monospace}}
.context{{display:grid;grid-template-columns:1fr 1.5fr;gap:10px;margin-bottom:10px}}.context>div,section{{border:1px solid var(--line);border-radius:9px;background:rgba(16,25,35,.96);padding:16px}}
.regime{{display:flex;align-items:center;gap:13px}}.regime strong{{padding:12px;border:1px solid var(--amber);border-radius:50%;color:var(--amber);font:600 11px Consolas,monospace}}ul{{margin:8px 0 0;padding-left:18px;color:#98a8b5;font-size:10px;line-height:1.7}}
section{{margin-bottom:10px}}.section-head{{display:flex;align-items:flex-start;justify-content:space-between;margin-bottom:12px}}.section-head code{{padding:4px 6px;border:1px solid var(--line);border-radius:4px;color:#617588;font-size:9px}}
.table-wrap{{overflow:auto}}.report-table{{width:100%;border-collapse:collapse;white-space:nowrap;font-size:10px}}th{{padding:9px;text-align:left;color:#657a8d;border-bottom:1px solid var(--line);font:9px Consolas,monospace}}td{{padding:9px;color:#aab8c4;border-bottom:1px solid rgba(34,49,64,.7)}}tbody tr:hover{{background:rgba(66,232,161,.035)}}.empty{{padding:22px;text-align:center;color:#5f7282}}
footer{{display:flex;justify-content:space-between;color:#576a7b;font-size:9px;padding:5px 2px 20px}}
@media(max-width:900px){{.page{{padding:18px}}header{{flex-direction:column}}.metrics{{grid-template-columns:repeat(2,1fr)}}.context{{grid-template-columns:1fr}}}}
</style></head><body><div class="page">
<header><div><small>QUANT SYSTEM · DAILY REVIEW</small><h1>A 股量化日报 · {trade_date}</h1><p>生成时间 {escape(str(summary['generated_at']))} · 数据交易日 {escape(str(summary.get('market_data_date', trade_date)))}</p></div><div class="actions"><span class="badge">{escape(proxy_badge)}</span><a class="button" href="/">返回管理看板</a></div></header>
<div class="metrics">{account_cards}{count_cards}</div>
<div class="context"><div><small>MARKET REGIME</small><div class="regime"><strong>{escape(str(summary['regime']))}</strong><p>市场状态决定是否允许新开仓及仓位倍率。</p></div></div><div><small>LIMITATIONS</small><ul>{limitations}</ul></div></div>
{sections}
{market_section}
<footer><span>来源：本地 SQLite · {escape(strategy_id)}</span><span>基线策略不构成收益承诺</span></footer>
</div></body></html>"""
    path = folder / "report.html"
    path.write_text(html, encoding="utf-8")
    now = iso_now()
    database.execute(
        "INSERT INTO strategy_daily_report(trade_date,strategy_id,regime,candidates_count,signals_count,orders_count,trades_count,pnl,metrics_json,report_path,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(trade_date) DO UPDATE SET strategy_id=excluded.strategy_id,regime=excluded.regime,candidates_count=excluded.candidates_count,signals_count=excluded.signals_count,orders_count=excluded.orders_count,trades_count=excluded.trades_count,pnl=excluded.pnl,metrics_json=excluded.metrics_json,report_path=excluded.report_path,updated_at=excluded.updated_at",
        (
            trade_date.isoformat(),
            strategy_id,
            summary["regime"],
            len(frames["candidates"]),
            len(frames["signals"]),
            len(frames["orders"]),
            len(frames["trades"]),
            float(account.get("daily_pnl") or 0.0),
            json.dumps(summary, ensure_ascii=False, default=str),
            str(path),
            now,
            now,
        ),
    )
    return path
