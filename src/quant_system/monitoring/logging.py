from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for name in ("run_id", "strategy_id", "order_id", "source"):
            if not hasattr(record, name):
                setattr(record, name, "-")
        return True


def configure_logging(log_dir: Path, level: str = "INFO", retention_days: int = 30) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s run_id=%(run_id)s strategy_id=%(strategy_id)s "
        "order_id=%(order_id)s source=%(source)s %(message)s"
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.addFilter(ContextFilter())
    root.addHandler(console)
    for name in ("system", "data", "strategy", "broker", "risk", "audit", "error"):
        handler = TimedRotatingFileHandler(
            log_dir / f"{name}.log", when="midnight", backupCount=retention_days, encoding="utf-8"
        )
        handler.setFormatter(formatter)
        handler.addFilter(ContextFilter())
        logging.getLogger(name).addHandler(handler)
        logging.getLogger(name).setLevel(root.level)
