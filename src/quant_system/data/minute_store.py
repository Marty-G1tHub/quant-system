from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict
from datetime import datetime

from quant_system.clock import iso_now
from quant_system.data.market_point import MarketDataPoint, ValidationResult
from quant_system.database import Database
from quant_system.exceptions import DataQualityError


class MinuteBarStore:
    def __init__(self, database: Database) -> None:
        self.database = database

    def insert(
        self,
        point: MarketDataPoint,
        validation: ValidationResult,
        *,
        decision_time: datetime | None = None,
        source_record_id: str | None = None,
    ) -> int:
        """Append one immutable source event and its validation audit record."""

        payload = asdict(point)
        payload.update(
            {
                "trade_date": point.trade_date.isoformat(),
                "event_time": point.event_time.isoformat(),
                "receive_time": point.receive_time.isoformat(),
                "session_phase": point.session_phase.value,
            }
        )
        reasons_json = json.dumps(validation.reason_codes, ensure_ascii=False)
        try:
            with self.database.transaction() as connection:
                cursor = connection.execute(
                    "INSERT INTO minute_bars(symbol,exchange,board,trade_date,event_time,"
                    "receive_time,interval_seconds,session_phase,open,high,low,close,volume,amount,turnover,"
                    "previous_close,raw_price,adjusted_price,theoretical_limit_up,"
                    "theoretical_limit_down,price_tick,suspension_status,listing_days,"
                    "stale_seconds,validation_status,validation_codes_json,source,"
                    "source_record_id,fetched_at,timezone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                    "?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        point.symbol,
                        point.exchange,
                        point.board,
                        point.trade_date.isoformat(),
                        point.event_time.isoformat(),
                        point.receive_time.isoformat(),
                        point.interval_seconds,
                        point.session_phase.value,
                        point.open,
                        point.high,
                        point.low,
                        point.close,
                        point.volume,
                        point.amount,
                        point.turnover,
                        point.previous_close,
                        int(point.raw_price),
                        point.adjusted_price,
                        point.theoretical_limit_up,
                        point.theoretical_limit_down,
                        point.price_tick,
                        point.suspension_status,
                        point.listing_days,
                        point.stale_seconds,
                        validation.status.value,
                        reasons_json,
                        point.source,
                        source_record_id,
                        iso_now(),
                        "Asia/Shanghai",
                    ),
                )
                connection.execute(
                    "INSERT INTO market_data_validations(validation_id,symbol,trade_date,event_time,"
                    "receive_time,decision_time,source,status,reason_codes_json,market_data_hash,"
                    "payload_json,created_at,timezone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid.uuid4().hex,
                        point.symbol,
                        point.trade_date.isoformat(),
                        point.event_time.isoformat(),
                        point.receive_time.isoformat(),
                        decision_time.isoformat() if decision_time else None,
                        point.source,
                        validation.status.value,
                        reasons_json,
                        point.market_data_hash,
                        json.dumps(payload, ensure_ascii=False, sort_keys=True),
                        iso_now(),
                        "Asia/Shanghai",
                    ),
                )
                if cursor.lastrowid is None:
                    raise DataQualityError("MINUTE_BAR_INSERT_WITHOUT_ROW_ID")
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise DataQualityError(
                f"DUPLICATE_MARKET_EVENT:{point.symbol}:{point.event_time.isoformat()}:{point.source}"
            ) from exc
