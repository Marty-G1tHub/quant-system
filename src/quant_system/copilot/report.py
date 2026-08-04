from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from quant_system.copilot.models import CopilotReasoning


def _list(items: list[str], class_name: str = "") -> str:
    cls = f' class="{class_name}"' if class_name else ""
    return f"<ul{cls}>" + "".join(f"<li>{html.escape(item)}</li>" for item in items) + "</ul>"


def generate_copilot_report(reasoning: CopilotReasoning, report_root: Path) -> Path:
    """Write a standalone advisory HTML and machine-readable JSON report."""

    folder = report_root / reasoning.trade_date
    folder.mkdir(parents=True, exist_ok=True)
    json_path = folder / "copilot.json"
    payload = reasoning.model_dump(mode="json")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    evidence_html = "".join(
        "<article class='card'><header><strong>"
        + html.escape(item.title)
        + "</strong><span>可信度 "
        + f"{item.trust_score:.0%}"
        + "</span></header><p>"
        + html.escape(json.dumps(item.value, ensure_ascii=False, default=str))
        + "</p><footer>"
        + html.escape(f"{item.source_table} · {item.data_source} · {item.freshness_status}")
        + "</footer></article>"
        for item in reasoning.evidence
    )
    hypothesis_html = "".join(
        "<article class='scenario'><header><h3>"
        + html.escape(item.name)
        + "</h3><b>证据支持 "
        + f"{item.support_score:.0%}"
        + "</b></header><div class='cols'><section><h4>确认条件</h4>"
        + _list(item.confirmation)
        + "</section><section><h4>失效条件</h4>"
        + _list(item.invalidation, "warn")
        + "</section><section><h4>规则响应</h4>"
        + _list(item.rule_response)
        + "</section></div></article>"
        for item in reasoning.hypotheses
    )
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(reasoning.trade_date)} Trading Copilot</title><style>
:root{{--bg:#f5f7fa;--panel:#fff;--line:#e2e7ee;--text:#172033;--muted:#68778c;--blue:#215eea;--amber:#a86810;}}
*{{box-sizing:border-box}}body{{margin:0;color:var(--text);background:var(--bg);font:14px/1.65 "Microsoft YaHei UI","Segoe UI",sans-serif}}
main{{max-width:1180px;margin:auto;padding:36px 24px}}header.hero{{display:flex;justify-content:space-between;gap:20px;padding:26px;border:1px solid var(--line);border-radius:14px;background:#fff}}
h1,h2,h3,h4,p{{margin-top:0}}.eyebrow{{color:#8190a5;font:11px Consolas;letter-spacing:.14em}}.badge{{padding:7px 10px;border-radius:999px;color:#174dc9;background:#eef3ff;font:11px Consolas}}
.notice{{margin:14px 0;padding:14px;border-left:3px solid var(--amber);background:#fff9ee}}.grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}}
.card,.scenario,.panel{{margin-top:14px;padding:18px;border:1px solid var(--line);border-radius:12px;background:#fff}}.card header,.scenario header{{display:flex;justify-content:space-between;gap:12px}}.card p{{color:#526176;overflow-wrap:anywhere}}.card footer{{color:var(--muted);font:10px Consolas}}
.scenario b{{color:var(--blue)}}.cols{{display:grid;grid-template-columns:repeat(3,1fr);gap:15px}}ul{{margin:0;padding-left:20px}}li{{margin:5px 0}}.warn{{color:#8b5b15}}code{{word-break:break-all;color:#617087}}
@media(max-width:760px){{.grid,.cols{{grid-template-columns:1fr}}header.hero{{display:block}}}}
</style></head><body><main>
<header class="hero"><div><p class="eyebrow">AUDITABLE MARKET REASONING</p><h1>Trading Copilot · {html.escape(reasoning.trade_date)}</h1><p>{html.escape(reasoning.summary)}</p></div><div><span class="badge">{html.escape(reasoning.stance)}</span><p>状态 {html.escape(reasoning.market_regime)}<br>置信度 {reasoning.confidence:.0%}<br>截止 {html.escape(reasoning.as_of_time)}</p></div></header>
<div class="notice"><strong>执行权限：NONE</strong>。本报告只辅助认知与复盘，不能直接或间接发送委托；任何资金动作必须经过确定性策略、风险引擎、账户权限和人工确认。</div>
<section class="panel"><h2>建议动作</h2>{_list(reasoning.recommended_actions)}<h2>禁止动作</h2>{_list(reasoning.prohibited_actions, "warn")}</section>
<h2>证据账本</h2><div class="grid">{evidence_html}</div>
<h2>可证伪情景</h2>{hypothesis_html}
<section class="panel"><h2>限制披露</h2>{_list(reasoning.limitations)}<p><code>engine={html.escape(reasoning.engine_version)} · input_hash={html.escape(reasoning.input_hash)}</code></p></section>
</main></body></html>"""
    path = folder / "copilot.html"
    path.write_text(document, encoding="utf-8")
    return path


def decode_reasoning_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode persisted JSON columns for the dashboard API."""

    value = dict(row)
    for column in (
        "evidence_json",
        "hypotheses_json",
        "recommended_actions_json",
        "prohibited_actions_json",
        "limitations_json",
    ):
        raw = value.get(column)
        if isinstance(raw, str):
            value[column.removesuffix("_json")] = json.loads(raw)
    return value
