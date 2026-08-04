from __future__ import annotations

import argparse
import json
import sys
import threading
import webbrowser
from datetime import date
from pathlib import Path
from typing import Any

from quant_system.exceptions import QuantSystemError
from quant_system.jobs.context import build_context
from quant_system.jobs.tasks import run_named_job, smoke_test
from quant_system.monitoring.doctor import format_doctor, run_doctor
from quant_system.monitoring.logging import configure_logging
from quant_system.settings import load_settings

PRIMARY_COMMANDS = (
    "init-db",
    "update-calendar",
    "update-history",
    "update-minute-data",
    "update-snapshot",
    "update-reference-data",
    "market-realtime",
    "market-eod",
    "copilot",
    "copilot-review",
    "generate-signals",
    "execute-buy",
    "execute-sell",
    "plan-exits",
    "submit-exit-auction",
    "check-exit-auction",
    "fallback-exit",
    "reconcile",
    "eod",
    "backtest",
    "report",
    "backup",
)
SCHEDULE_ALIASES = ("morning-sync", "morning-reconcile", "close-update")
COMMANDS = (*PRIMARY_COMMANDS, *SCHEDULE_ALIASES)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(
        prog="python -m quant_system", description="A 股低频量化交易系统"
    )
    value.add_argument("--root", type=Path, help="项目根目录；默认自动发现")
    sub = value.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="只读自检，绝不下单")
    doctor.add_argument("--offline", action="store_true", help="跳过联网数据源检查")
    for command in PRIMARY_COMMANDS:
        child = sub.add_parser(command)
        child.add_argument("--force-window", action="store_true", help="仅供人工 Paper 模拟验证")
        if command in {"report", "market-eod", "copilot", "copilot-review"}:
            child.add_argument("--date", help="指定交易日 YYYY-MM-DD；默认自动选择")
        if command == "backtest":
            child.add_argument("--start", help="回测起始交易日 YYYY-MM-DD")
            child.add_argument("--end", help="回测结束交易日 YYYY-MM-DD")
            child.add_argument(
                "--mode",
                choices=("DAILY_PROXY", "INTRADAY_REALISTIC"),
                help="覆盖 config/backtest.yaml；真实盘中数据不合格时明确失败",
            )
        if command == "market-realtime":
            child.add_argument("--as-of", choices=("latest",), default="latest")
        if command == "update-minute-data":
            child.add_argument("--symbols", help="逗号分隔股票代码；默认持仓和最近候选")
            child.add_argument("--days", type=int, help="请求最近自然日，默认读取 data.yaml")
    run_job = sub.add_parser("run-job")
    run_job.add_argument("--name", required=True, choices=COMMANDS)
    run_job.add_argument("--force-window", action="store_true")
    run_job.add_argument("--date", help="report/market-eod/copilot/copilot-review 可指定日期")
    smoke = sub.add_parser("smoke-test", help="真实公开数据 + PaperBroker 端到端验证")
    smoke.add_argument("--date", default="latest")
    api_probe = sub.add_parser("probe-apis", help="执行最小数据接口探测")
    api_probe.add_argument("--output", type=Path, default=Path("runtime/api_probe.json"))
    web = sub.add_parser("web", help="启动仅限本机访问的管理看板")
    web.add_argument("--host", help="监听地址；默认读取 config/app.yaml")
    web.add_argument("--port", type=int, help="监听端口；默认读取 config/app.yaml")
    web.add_argument("--open", action="store_true", help="启动后打开默认浏览器")
    reset = sub.add_parser("reset-paper", help="备份后清空模拟交易账本并恢复初始资金")
    reset.add_argument("--confirm", required=True, help="必须填写 RESET-PAPER")
    return value


def _print(result: Any) -> None:
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        settings = load_settings(args.root)
        configure_logging(
            settings.resolve(settings.app.paths.logs),
            str(settings.logging.get("level", "INFO")),
            int(settings.logging.get("retention_days", 30)),
        )
        context = build_context(settings)
        if args.command == "doctor":
            print(format_doctor(run_doctor(context, online=not args.offline)))
            return 0
        if args.command == "smoke-test":
            _print(smoke_test(context, args.date))
            return 0
        if args.command == "probe-apis":
            from quant_system.data.api_probe import run_probe

            _print(run_probe(settings.resolve(args.output)))
            return 0
        if args.command == "web":
            import uvicorn

            from quant_system.web import create_app

            host = args.host or settings.app.web.host
            port = args.port or settings.app.web.port
            if host not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("管理看板默认只允许绑定本机回环地址")
            if args.open:
                threading.Timer(1.0, webbrowser.open, args=(f"http://127.0.0.1:{port}",)).start()
            uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
            return 0
        if args.command == "reset-paper":
            from quant_system.broker.reset import reset_paper_account

            _print(reset_paper_account(context, args.confirm))
            return 0
        name = args.name if args.command == "run-job" else args.command
        raw_date = getattr(args, "date", None)
        if raw_date == "latest":
            if name not in {"market-eod", "copilot", "copilot-review"}:
                raise ValueError("--date latest 仅适用于 market-eod、copilot 或 copilot-review")
            report_date = None
        else:
            report_date = date.fromisoformat(raw_date) if raw_date else None
        if report_date and name not in {"report", "market-eod", "copilot", "copilot-review"}:
            raise ValueError("--date 仅适用于 report、market-eod、copilot 或 copilot-review 任务")
        backtest_start = (
            date.fromisoformat(args.start)
            if name == "backtest" and getattr(args, "start", None)
            else None
        )
        backtest_end = (
            date.fromisoformat(args.end)
            if name == "backtest" and getattr(args, "end", None)
            else None
        )
        backtest_mode = (
            str(args.mode) if name == "backtest" and getattr(args, "mode", None) else None
        )
        minute_symbols = (
            [item.strip() for item in str(args.symbols).split(",") if item.strip()]
            if name == "update-minute-data" and getattr(args, "symbols", None)
            else None
        )
        minute_days = (
            int(args.days)
            if name == "update-minute-data" and getattr(args, "days", None) is not None
            else None
        )
        _print(
            run_named_job(
                context,
                name,
                bool(args.force_window),
                report_date,
                backtest_start,
                backtest_end,
                backtest_mode,
                minute_symbols,
                minute_days,
            )
        )
        return 0
    except (QuantSystemError, ValueError, RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
