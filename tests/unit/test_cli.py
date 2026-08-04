from datetime import date

from quant_system.cli import parser


def test_backtest_cli_accepts_explicit_date_window() -> None:
    args = parser().parse_args(
        [
            "backtest",
            "--start",
            "2026-04-29",
            "--end",
            "2026-07-28",
            "--mode",
            "DAILY_PROXY",
        ]
    )

    assert args.command == "backtest"
    assert date.fromisoformat(args.start) == date(2026, 4, 29)
    assert date.fromisoformat(args.end) == date(2026, 7, 28)
    assert args.mode == "DAILY_PROXY"
