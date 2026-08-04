from __future__ import annotations

import json
from datetime import date
from html import escape
from pathlib import Path
from typing import Any

import pandas as pd

from quant_system.clock import iso_now
from quant_system.database import Database

JSON_FIELDS = (
    "core_indices_json",
    "leading_sectors_json",
    "lagging_sectors_json",
    "metrics_json",
    "reasons_json",
    "risks_json",
    "quality_json",
    "source_status_json",
)


def _decoded(row: dict[str, Any] | None) -> dict[str, Any]:
    value = dict(row or {})
    for field in JSON_FIELDS:
        raw = value.get(field)
        if not isinstance(raw, str):
            continue
        try:
            value[field.removesuffix("_json")] = json.loads(raw)
        except json.JSONDecodeError:
            value[field.removesuffix("_json")] = raw
    return value


def _number(value: Any, digits: int = 2) -> str:
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _pct(value: Any) -> str:
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "—"


def _amount(value: Any) -> str:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return "—"
    if abs(amount) >= 100_000_000:
        return f"{amount / 100_000_000:,.1f} 亿元"
    if abs(amount) >= 10_000:
        return f"{amount / 10_000:,.1f} 万元"
    return f"{amount:,.0f} 元"


def _index_cards(rows: Any) -> str:
    if not isinstance(rows, list) or not rows:
        return '<div class="empty">核心指数数据缺失</div>'
    cards = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("symbol") or "指数"
        change = item.get("pct_change")
        tone = "up" if float(change or 0) > 0 else "down" if float(change or 0) < 0 else ""
        cards.append(
            f'<div class="metric"><span>{escape(str(name))}</span>'
            f'<strong>{escape(_number(item.get("price")))}</strong>'
            f'<small class="{tone}">{escape(_number(change))}%</small></div>'
        )
    return "".join(cards) or '<div class="empty">核心指数数据缺失</div>'


def _list(items: Any, empty: str) -> str:
    if not isinstance(items, (list, tuple)) or not items:
        return f'<div class="empty">{escape(empty)}</div>'
    return "<ul>" + "".join(f"<li>{escape(str(item))}</li>" for item in items) + "</ul>"


def generate_market_review(database: Database, report_root: Path, trade_date: date) -> Path:
    """Generate source-backed EOD HTML/JSON/CSV artifacts from persisted analysis."""

    day = trade_date.isoformat()
    summary = _decoded(
        database.fetch_one("SELECT * FROM market_daily_summaries WHERE trade_date=?", (day,))
    )
    if not summary:
        raise RuntimeError(f"{day} 尚无 market_daily_summaries，请先运行 market-eod")
    analysis = _decoded(
        database.fetch_one(
            "SELECT * FROM market_analysis_results WHERE trade_date=? AND analysis_type='EOD' "
            "ORDER BY as_of_time DESC,id DESC LIMIT 1",
            (day,),
        )
    )
    intraday = pd.DataFrame(
        database.fetch_all(
            "SELECT * FROM market_intraday_snapshots WHERE trade_date=? ORDER BY as_of_time",
            (day,),
        )
    )
    sectors = pd.DataFrame(
        database.fetch_all(
            "SELECT * FROM sector_rotation_snapshots WHERE trade_date=? AND analysis_type='EOD' "
            "ORDER BY as_of_time DESC,rank_no",
            (day,),
        )
    )
    if not sectors.empty:
        latest = sectors["as_of_time"].max()
        sectors = sectors[sectors["as_of_time"] == latest].copy()
    folder = report_root / day
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "market_review.html"
    summary["report_path"] = str(path)
    intraday.to_csv(folder / "market_intraday.csv", index=False, encoding="utf-8-sig")
    sectors.to_csv(folder / "sector_rotation.csv", index=False, encoding="utf-8-sig")

    execution = {
        name: int(
            (
                database.fetch_one(
                    f"SELECT COUNT(*) AS count FROM {name} WHERE trade_date=?", (day,)
                )
                or {}
            ).get("count", 0)
        )
        for name in ("candidates", "signals", "orders", "trades", "risk_events")
    }
    payload = {
        "trade_date": day,
        "generated_at": iso_now(),
        "summary": summary,
        "analysis": analysis,
        "execution": execution,
        "intraday_points": len(intraday),
        "sector_rows": len(sectors),
        "limitations": [
            "免费公开行情可能限流、断连或调整字段。",
            "行业涨跌幅为成分股中位数本地聚合代理，不是交易所行业指数。",
            "盘后结论是确定性规则复盘，不构成收益承诺或投资建议。",
            "首次运行缺少 5/20 日市场总成交额基线时会降低置信度。",
        ],
    }
    json_path = folder / "market_review.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    sector_table = (
        '<div class="empty">行业轮动数据缺失</div>'
        if sectors.empty
        else sectors[
            [
                column
                for column in (
                    "rank_no",
                    "sector_name",
                    "change_pct",
                    "advancing_ratio",
                    "limit_up_count",
                    "total_amount",
                    "rotation_signal",
                    "quote_coverage",
                )
                if column in sectors
            ]
        ]
        .rename(
            columns={
                "rank_no": "排名",
                "sector_name": "行业",
                "change_pct": "涨跌幅(%)",
                "advancing_ratio": "上涨比例",
                "limit_up_count": "涨停数",
                "total_amount": "成交额",
                "rotation_signal": "轮动状态",
                "quote_coverage": "行情覆盖率",
            }
        )
        .to_html(index=False, escape=True, border=0, classes="data-table")
    )
    raw_metrics = summary.get("metrics")
    metrics: dict[str, Any] = raw_metrics if isinstance(raw_metrics, dict) else {}
    raw_quality = summary.get("quality")
    quality: dict[str, Any] = raw_quality if isinstance(raw_quality, dict) else {}
    reasons = analysis.get("reasons") or summary.get("reasons")
    risks = analysis.get("risks") or summary.get("risks") or payload["limitations"]
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A 股大盘复盘 {day}</title><style>
:root{{--bg:#081018;--panel:#101a24;--line:#223341;--text:#e7edf3;--muted:#8395a5;--green:#40dfa0;--red:#ff6d79;--amber:#f4bd5b;font-family:Inter,"Microsoft YaHei UI","Segoe UI",sans-serif}}
*{{box-sizing:border-box}}body{{margin:0;color:var(--text);background:radial-gradient(circle at 80% 0,#153149,transparent 32%),var(--bg)}}
.page{{max-width:1400px;margin:auto;padding:30px}}header{{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}}h1{{margin:7px 0;font-size:27px}}h2{{margin:0 0 13px;font-size:16px}}p{{color:var(--muted);line-height:1.7}}code,small{{color:#6f8496}}.button{{padding:9px 13px;border:1px solid var(--line);border-radius:7px;color:#b8c7d1;text-decoration:none}}
.metrics{{display:grid;grid-template-columns:repeat(5,1fr);gap:9px;margin:17px 0}}.metric,section{{border:1px solid var(--line);border-radius:9px;background:rgba(16,26,36,.96)}}.metric{{padding:14px;min-height:90px}}.metric span,.metric small{{display:block;font-size:10px}}.metric strong{{display:block;margin:12px 0 4px;font:600 18px Consolas,monospace}}.up{{color:var(--red)}}.down{{color:var(--green)}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:10px}}section{{padding:17px;margin-bottom:10px}}.regime{{display:flex;gap:14px;align-items:center}}.orb{{display:grid;place-items:center;width:78px;height:78px;border:1px solid var(--amber);border-radius:50%;color:var(--amber);font:600 11px Consolas,monospace}}ul{{padding-left:19px;color:#a5b4bf;line-height:1.8;font-size:11px}}.facts{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}}.fact{{padding:11px;background:#0c151d;border-radius:7px}}.fact span{{display:block;color:var(--muted);font-size:9px}}.fact strong{{display:block;margin-top:7px;font:600 15px Consolas,monospace}}
.table-wrap{{overflow:auto}}.data-table{{width:100%;border-collapse:collapse;white-space:nowrap;font-size:10px}}th,td{{padding:9px;border-bottom:1px solid var(--line);text-align:left}}th{{color:#6e8294}}td{{color:#adbbc6}}.empty{{padding:22px;color:#647787;text-align:center}}footer{{display:flex;justify-content:space-between;color:#5d7181;font-size:9px;padding:8px 2px}}
@media(max-width:900px){{.page{{padding:16px}}header{{flex-direction:column}}.metrics{{grid-template-columns:repeat(2,1fr)}}.grid{{grid-template-columns:1fr}}.facts{{grid-template-columns:repeat(2,1fr)}}}}
</style></head><body><div class="page">
<header><div><small>QUANT SYSTEM · MARKET REVIEW</small><h1>今日大盘盘后分析 · {day}</h1><p>数据截止 {escape(str(summary.get('as_of_time', '—')))} · 来源 {escape(str(summary.get('data_source', '—')))} · 本页只读</p></div><a class="button" href="/">返回管理看板</a></header>
<div class="metrics">{_index_cards(summary.get('core_indices'))}</div>
<div class="grid"><section><h2>盘后结论</h2><div class="regime"><div class="orb">{escape(str(summary.get('market_regime', 'HALT')))}</div><div><strong>{escape(_number(summary.get('score'),1))} 分</strong><p>{escape(str(summary.get('summary','无可用结论')))}</p></div></div></section><section><h2>市场宽度与量能（沪深A股）</h2><div class="facts"><div class="fact"><span>上涨 / 下跌</span><strong>{int(summary.get('up_count') or 0)} / {int(summary.get('down_count') or 0)}</strong></div><div class="fact"><span>上涨比例</span><strong>{escape(_pct(summary.get('advancing_ratio')))}</strong></div><div class="fact"><span>封于涨停 / 跌停价</span><strong>{int(summary.get('limit_up_count') or 0)} / {int(summary.get('limit_down_count') or 0)}</strong></div><div class="fact"><span>沪深A股成交额</span><strong>{escape(_amount(summary.get('total_amount')))}</strong></div></div><p class="muted">涨跌停为逐股收盘价与有效涨跌停价核对结果，可能与资讯商公开池的入池口径不同。</p></section></div>
<div class="grid"><section><h2>主要依据</h2>{_list(reasons,'未记录触发原因')}</section><section><h2>质量与风险</h2><p>质量状态：{escape(str(quality.get('status','UNKNOWN')))} · 覆盖率 {_pct(quality.get('stock_coverage_ratio'))} · 置信度 {_pct(summary.get('confidence'))}</p>{_list(risks,'未记录额外风险')}</section></div>
<section><h2>行业轮动</h2><div class="table-wrap">{sector_table}</div></section>
<section><h2>策略执行关联</h2><div class="facts">{''.join(f'<div class="fact"><span>{escape(name)}</span><strong>{count}</strong></div>' for name,count in execution.items())}</div><p>5 日成交额基线：{escape(_amount(metrics.get('market_amount_5d')))} · 20 日成交额基线：{escape(_amount(metrics.get('market_amount_20d')))}</p></section>
<footer><span>JSON/CSV 与本页同目录 · 规则版本保存在数据库</span><span>免费数据与基线策略均不构成收益承诺</span></footer>
</div></body></html>"""
    path.write_text(html, encoding="utf-8")
    database.execute(
        "UPDATE market_daily_summaries SET report_path=?,updated_at=? WHERE trade_date=?",
        (str(path), iso_now(), day),
    )
    return path
