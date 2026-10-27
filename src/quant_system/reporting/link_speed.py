"""链路质量测速报告：将 probe-apis 结果归档为 JSON / HTML / 图表。

约定目录：
  reports/link_speed/{run_id}/
    speed_report.json
    speed_report.html
    latency_chart.png
  reports/link_speed/latest/   # 最近一次副本
  reports/link_speed/history.jsonl
"""

from __future__ import annotations

import hashlib
import json
import shutil
from html import escape
from pathlib import Path
from typing import Any

from quant_system.clock import iso_now

PROVIDERS = ("akshare", "baostock", "tencent")


def _endpoint_name(item: dict[str, Any]) -> str:
    name = item.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    provider = item.get("provider")
    if isinstance(provider, str) and provider.strip():
        return f"{provider.strip()}.health"
    return "unknown"


def collect_endpoint_rows(probe_result: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for provider in PROVIDERS:
        items = probe_result.get(provider)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            elapsed = item.get("elapsed_ms")
            rows.append(
                {
                    "provider": provider,
                    "endpoint": _endpoint_name(item),
                    "ok": item.get("ok"),
                    "skipped": bool(item.get("skipped")),
                    "elapsed_ms": None if elapsed is None else float(elapsed),
                    "rows": item.get("rows"),
                    "error_type": item.get("error_type"),
                    "error": item.get("error"),
                    "reason": item.get("reason"),
                }
            )
    return rows


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    timed = [row for row in rows if row.get("elapsed_ms") is not None]
    success = [row for row in rows if row.get("ok") is True]
    failed = [row for row in rows if row.get("ok") is False]
    skipped = [row for row in rows if row.get("skipped")]
    total_ms = sum(float(row["elapsed_ms"]) for row in timed)
    slowest = max(timed, key=lambda row: float(row["elapsed_ms"]), default=None)
    fastest = min(timed, key=lambda row: float(row["elapsed_ms"]), default=None)
    return {
        "endpoint_count": len(rows),
        "timed_count": len(timed),
        "success_count": len(success),
        "failed_count": len(failed),
        "skipped_count": len(skipped),
        "total_elapsed_ms": round(total_ms, 2),
        "avg_elapsed_ms": round(total_ms / len(timed), 2) if timed else None,
        "slowest": slowest,
        "fastest": fastest,
        "success_rate": round(len(success) / len(rows), 4) if rows else None,
    }


def _status_label(row: dict[str, Any]) -> str:
    if row.get("skipped"):
        return "SKIPPED"
    if row.get("ok") is True:
        return "OK"
    if row.get("ok") is False:
        return "FAIL"
    return "UNKNOWN"


def _status_color(status: str) -> str:
    return {
        "OK": "#1f7a4d",
        "FAIL": "#b42318",
        "SKIPPED": "#8a6d1d",
        "UNKNOWN": "#667085",
    }.get(status, "#667085")


def _run_id(probe_result: dict[str, Any]) -> str:
    verified = str(probe_result.get("verified_at") or iso_now())
    stamp = verified.replace(":", "").replace("+", "_")
    digest = str(probe_result.get("probe_payload_sha256") or "nopayload")[:12]
    return f"{stamp}_{digest}"


def _load_history(history_path: Path) -> list[dict[str, Any]]:
    if not history_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in history_path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            item = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _write_history_trend_chart(path: Path, history: list[dict[str, Any]]) -> bool:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if len(history) < 1:
        return False
    labels = [str(item.get("run_id", "?"))[-20:] for item in history]
    totals = [float(item.get("total_elapsed_ms") or 0.0) for item in history]
    rates = [
        None if item.get("success_rate") is None else 100.0 * float(item["success_rate"])
        for item in history
    ]
    fig, ax1 = plt.subplots(figsize=(10, 4.2))
    x = list(range(len(labels)))
    ax1.plot(x, totals, marker="o", color="#175cd3", label="total_elapsed_ms")
    ax1.set_ylabel("total_elapsed_ms", color="#175cd3")
    ax1.tick_params(axis="y", labelcolor="#175cd3")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, rotation=25, ha="right", fontsize=8)
    ax1.grid(True, linestyle="--", alpha=0.35)
    if any(rate is not None for rate in rates):
        ax2 = ax1.twinx()
        ax2.plot(
            x,
            [0.0 if rate is None else rate for rate in rates],
            marker="s",
            color="#1f7a4d",
            label="success_rate_%",
        )
        ax2.set_ylabel("success_rate %", color="#1f7a4d")
        ax2.tick_params(axis="y", labelcolor="#1f7a4d")
        ax2.set_ylim(0, 105)
    ax1.set_title("Link probe history trend")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return True


def _render_html(
    report: dict[str, Any],
    *,
    include_latency_chart: bool,
    include_history_chart: bool,
) -> str:
    summary = report["summary"]
    rows = report["endpoints"]
    max_ms = max((float(row["elapsed_ms"] or 0.0) for row in rows), default=1.0) or 1.0
    bar_rows: list[str] = []
    for row in rows:
        status = _status_label(row)
        elapsed = row.get("elapsed_ms")
        width = 0.0 if elapsed is None else min(100.0, 100.0 * float(elapsed) / max_ms)
        bar_rows.append(
            "<tr>"
            f"<td>{escape(str(row['provider']))}</td>"
            f"<td>{escape(str(row['endpoint']))}</td>"
            f"<td><span class='badge' style='background:{_status_color(status)}'>"
            f"{escape(status)}</span></td>"
            f"<td class='num'>{'' if elapsed is None else f'{float(elapsed):.1f}'}</td>"
            f"<td class='num'>{'' if row.get('rows') is None else escape(str(row['rows']))}</td>"
            "<td class='bar-cell'>"
            f"<div class='bar' style='width:{width:.1f}%;background:{_status_color(status)}'></div>"
            "</td>"
            f"<td class='msg'>{escape(str(row.get('error') or row.get('reason') or ''))}</td>"
            "</tr>"
        )
    slowest = summary.get("slowest") or {}
    fastest = summary.get("fastest") or {}
    latency_img = (
        "<h2>端点时延图</h2><p><img src='latency_chart.png' alt='latency chart' "
        "style='max-width:100%;border:1px solid #e4e7ec;border-radius:8px;background:#fff;'/></p>"
        if include_latency_chart
        else ""
    )
    history_img = (
        "<h2>历史趋势</h2><p><img src='history_trend.png' alt='history trend' "
        "style='max-width:100%;border:1px solid #e4e7ec;border-radius:8px;background:#fff;'/></p>"
        if include_history_chart
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <title>链路测速报告 {escape(str(report['run_id']))}</title>
  <style>
    body {{ font-family: "Segoe UI", "Microsoft YaHei", sans-serif; margin: 24px; color: #101828; background: #f8fafc; }}
    h1,h2 {{ margin: 0 0 12px; }}
    .meta, .card p {{ color: #475467; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin: 16px 0 24px; }}
    .card {{ background: #fff; border: 1px solid #e4e7ec; border-radius: 10px; padding: 14px; }}
    .card strong {{ display: block; font-size: 1.4rem; margin-top: 6px; }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e4e7ec; }}
    th, td {{ padding: 10px 12px; border-bottom: 1px solid #eef2f6; text-align: left; vertical-align: middle; }}
    th {{ background: #f2f4f7; font-size: 0.9rem; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
    .bar-cell {{ width: 28%; }}
    .bar {{ height: 12px; border-radius: 999px; min-width: 2px; }}
    .badge {{ color: #fff; border-radius: 999px; padding: 2px 8px; font-size: 0.8rem; }}
    .msg {{ color: #667085; font-size: 0.85rem; max-width: 280px; word-break: break-all; }}
    .note {{ margin-top: 18px; color: #667085; font-size: 0.9rem; }}
  </style>
</head>
<body>
  <h1>数据链路质量测速报告</h1>
  <p class="meta">
    run_id=<code>{escape(str(report['run_id']))}</code>
    · verified_at={escape(str(report.get('verified_at') or ''))}
    · market_data_date={escape(str(report.get('market_data_date') or ''))}
    · payload_sha256={escape(str(report.get('probe_payload_sha256') or '')[:16])}…
  </p>
  <div class="cards">
    <div class="card">总耗时(ms)<strong>{summary.get('total_elapsed_ms')}</strong></div>
    <div class="card">平均耗时(ms)<strong>{summary.get('avg_elapsed_ms')}</strong></div>
    <div class="card">成功/失败/跳过<strong>{summary.get('success_count')}/{summary.get('failed_count')}/{summary.get('skipped_count')}</strong></div>
    <div class="card">成功率<strong>{'' if summary.get('success_rate') is None else f"{100*float(summary['success_rate']):.1f}%"}</strong></div>
  </div>
  <h2>端点时延</h2>
  <table>
    <thead>
      <tr><th>Provider</th><th>Endpoint</th><th>状态</th><th>耗时 ms</th><th>行数</th><th>相对时延</th><th>说明</th></tr>
    </thead>
    <tbody>
      {''.join(bar_rows)}
    </tbody>
  </table>
  {latency_img}
  {history_img}
  <p class="note">
    最慢：{escape(str(slowest.get('provider','')))}.{escape(str(slowest.get('endpoint','')))}
    ({'' if slowest.get('elapsed_ms') is None else f"{float(slowest['elapsed_ms']):.1f} ms"})
    · 最快：{escape(str(fastest.get('provider','')))}.{escape(str(fastest.get('endpoint','')))}
    ({'' if fastest.get('elapsed_ms') is None else f"{float(fastest['elapsed_ms']):.1f} ms"})
    · 本报告由 probe-apis 自动生成；不构成交易建议，也不证明行情源 SLA。
  </p>
</body>
</html>
"""


def _write_latency_chart(path: Path, rows: list[dict[str, Any]]) -> bool:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    timed = [row for row in rows if row.get("elapsed_ms") is not None]
    if not timed:
        return False
    labels = [f"{row['provider']}:{row['endpoint']}" for row in timed]
    values = [float(row["elapsed_ms"]) for row in timed]
    colors = [_status_color(_status_label(row)) for row in timed]
    height = max(3.5, 0.35 * len(labels) + 1.5)
    fig, ax = plt.subplots(figsize=(11, height))
    y = list(range(len(labels)))
    ax.barh(y, values, color=colors)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("elapsed_ms")
    ax.set_title("Link probe latency by endpoint")
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return True


def write_link_speed_report(
    probe_result: dict[str, Any],
    reports_root: Path,
) -> dict[str, Any]:
    """Write one archived speed report and refresh reports/link_speed/latest."""

    root = Path(reports_root)
    root.mkdir(parents=True, exist_ok=True)
    rows = collect_endpoint_rows(probe_result)
    summary = summarize_rows(rows)
    run_id = _run_id(probe_result)
    run_dir = root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "report_type": "link_speed",
        "schema_version": 1,
        "run_id": run_id,
        "generated_at": iso_now(),
        "verified_at": probe_result.get("verified_at"),
        "market_data_date": probe_result.get("market_data_date"),
        "environment": probe_result.get("environment"),
        "probe_payload_sha256": probe_result.get("probe_payload_sha256"),
        "evidence_archive": probe_result.get("evidence_archive"),
        "summary": summary,
        "endpoints": rows,
    }
    history_path = root / "history.jsonl"
    prior_history = _load_history(history_path)
    history_line = {
        "run_id": run_id,
        "generated_at": report["generated_at"],
        "verified_at": report["verified_at"],
        "market_data_date": report["market_data_date"],
        "total_elapsed_ms": summary["total_elapsed_ms"],
        "avg_elapsed_ms": summary["avg_elapsed_ms"],
        "success_count": summary["success_count"],
        "failed_count": summary["failed_count"],
        "skipped_count": summary["skipped_count"],
        "success_rate": summary["success_rate"],
        "report_dir": str(run_dir.resolve()),
        "probe_payload_sha256": report["probe_payload_sha256"],
    }
    # Avoid duplicate history rows when regenerating the same run_id.
    if not prior_history or prior_history[-1].get("run_id") != run_id:
        with history_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(history_line, ensure_ascii=False, default=str) + "\n")
        history_rows = [*prior_history, history_line]
    else:
        history_rows = [*prior_history[:-1], history_line]
        history_path.write_text(
            "".join(
                json.dumps(item, ensure_ascii=False, default=str) + "\n" for item in history_rows
            ),
            encoding="utf-8",
        )

    chart_file = run_dir / "latency_chart.png"
    chart_path: str | None = None
    include_latency_chart = _write_latency_chart(chart_file, rows)
    if include_latency_chart:
        chart_path = str(chart_file.resolve())

    history_chart_file = run_dir / "history_trend.png"
    history_chart_path: str | None = None
    include_history_chart = _write_history_trend_chart(history_chart_file, history_rows)
    if include_history_chart:
        history_chart_path = str(history_chart_file.resolve())
        shutil.copy2(history_chart_file, root / "history_trend.png")

    raw = json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n"
    report["report_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    json_path = run_dir / "speed_report.json"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    html_path = run_dir / "speed_report.html"
    html_path.write_text(
        _render_html(
            report,
            include_latency_chart=include_latency_chart,
            include_history_chart=include_history_chart,
        ),
        encoding="utf-8",
    )

    latest_dir = root / "latest"
    if latest_dir.exists():
        shutil.rmtree(latest_dir)
    shutil.copytree(run_dir, latest_dir)

    index_path = root / "INDEX.md"
    index_path.write_text(
        "\n".join(
            [
                "# 链路测速报告归档",
                "",
                "每次 `python -m quant_system probe-apis` 自动生成：",
                "",
                "- `reports/link_speed/{run_id}/speed_report.json`",
                "- `reports/link_speed/{run_id}/speed_report.html`",
                "- `reports/link_speed/{run_id}/latency_chart.png`",
                "- `reports/link_speed/{run_id}/history_trend.png`",
                "- `reports/link_speed/latest/` 最近一次副本",
                "- `reports/link_speed/history.jsonl` 历史汇总（追加）",
                "- `reports/link_speed/history_trend.png` 全局趋势图",
                "",
                f"最近一次：`{run_id}` · total_ms={summary['total_elapsed_ms']} · "
                f"ok/fail/skip={summary['success_count']}/{summary['failed_count']}/{summary['skipped_count']}",
                "",
                "打开最新 HTML：`reports/link_speed/latest/speed_report.html`",
                "",
            ]
        ),
        encoding="utf-8",
    )

    return {
        "run_id": run_id,
        "report_dir": str(run_dir.resolve()),
        "json_path": str(json_path.resolve()),
        "html_path": str(html_path.resolve()),
        "chart_path": chart_path,
        "history_chart_path": history_chart_path,
        "latest_dir": str(latest_dir.resolve()),
        "history_path": str(history_path.resolve()),
        "summary": summary,
    }
