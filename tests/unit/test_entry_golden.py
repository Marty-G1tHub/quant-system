"""Executable entry golden sample (Phase 0 / P1-2).

Freezes TailLimitStrategy filter outcomes, score components, ranking, rejection
codes and entry_signal_hash on fixed market inputs. Repeated runs must match
byte-for-byte on the hash payload. This is an engineering regression gate, not
a claim of strategy profitability or live readiness.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from quant_system.constants import MarketRegime
from quant_system.settings import load_settings
from quant_system.strategy.tail_limit import Candidate, TailLimitStrategy

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "entry_golden" / "v1.json"
SNAPSHOT_COLUMNS = [
    "symbol",
    "name",
    "price",
    "prev_close",
    "high",
    "low",
    "amount",
    "turnover",
    "pct_change",
    "is_suspended",
    "event_time",
    "data_source",
    "limit_up",
]
FEATURE_COLUMNS = [
    "symbol",
    "return_20d",
    "ma20",
    "volatility20",
    "max_drawdown20",
    "gap",
    "consecutive_limit_ups",
    "listing_trading_days",
    "list_date",
    "status",
    "is_st",
    "sector_change_pct",
]


def _load_fixture() -> dict[str, Any]:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise AssertionError("entry golden fixture must be a JSON object")
    return payload


def _strategy_config() -> dict[str, Any]:
    settings = load_settings()
    config = copy.deepcopy(settings.strategy)
    config["trading_rules"] = copy.deepcopy(settings.trading_rules)
    return config


def _build_frames(fixture: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    decision_time = str(fixture["decision_time"])
    data_source = str(fixture["data_source"])
    snapshots: list[dict[str, Any]] = []
    features: list[dict[str, Any]] = []
    for row in fixture["universe"]:
        event_time = row.get("event_time", decision_time)
        snapshot = {column: row.get(column) for column in SNAPSHOT_COLUMNS}
        snapshot["event_time"] = event_time
        snapshot["data_source"] = data_source
        snapshots.append(snapshot)
        features.append({column: row.get(column) for column in FEATURE_COLUMNS})
    return pd.DataFrame(snapshots), pd.DataFrame(features)


def _candidate_payload(candidate: Candidate) -> dict[str, Any]:
    return {
        "symbol": candidate.symbol,
        "name": candidate.name,
        "total_score": candidate.total_score,
        "scores": candidate.scores,
        "reasons": candidate.reasons,
        "warnings": candidate.warnings,
        "theoretical_limit": candidate.theoretical_limit,
        "current_price": candidate.current_price,
        "recommended_position": candidate.recommended_position,
        "auto_order_allowed": candidate.auto_order_allowed,
        "data_time": candidate.data_time,
        "data_source": candidate.data_source,
    }


def _entry_signal_hash(
    *,
    fixture: dict[str, Any],
    candidates: list[Candidate],
    regime: MarketRegime,
    strategy_config: dict[str, Any],
) -> str:
    payload = {
        "fixture_id": fixture["fixture_id"],
        "as_of_date": fixture["as_of_date"],
        "decision_time": fixture["decision_time"],
        "regime": regime.value,
        "strategy_name": strategy_config["name"],
        "weights": strategy_config["weights"],
        "minimum_score": strategy_config["minimum_score"],
        "max_candidates": strategy_config["max_candidates"],
        "candidates": [_candidate_payload(item) for item in candidates],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _assert_frozen_strategy_matches_production(
    fixture: dict[str, Any], strategy_config: dict[str, Any]
) -> None:
    frozen = fixture["frozen_strategy"]
    assert strategy_config["name"] == frozen["name"]
    assert strategy_config["max_candidates"] == frozen["max_candidates"]
    assert strategy_config["minimum_score"] == frozen["minimum_score"]
    assert strategy_config["exclude_bse"] == frozen["exclude_bse"]
    assert strategy_config["minimum_listing_days"] == frozen["minimum_listing_days"]
    assert strategy_config["minimum_amount"] == frozen["minimum_amount"]
    assert strategy_config["near_limit_ratio"] == frozen["near_limit_ratio"]
    assert strategy_config["one_word_max_turnover"] == frozen["one_word_max_turnover"]
    assert strategy_config["max_consecutive_limit_ups"] == frozen["max_consecutive_limit_ups"]
    assert strategy_config["weights"] == frozen["weights"]
    for key, value in frozen["position"].items():
        assert strategy_config["position"][key] == value


def _reject_code_for_row(
    strategy: TailLimitStrategy,
    row: dict[str, Any],
    *,
    decision_time: str,
    data_source: str,
    as_of: date,
    minimum_score: float,
) -> str | None:
    """Map a non-selected row to a stable reject code without changing strategy logic."""

    merged = {
        **row,
        "event_time": row.get("event_time", decision_time),
        "data_source": data_source,
    }
    symbol = str(merged.get("symbol", ""))
    name = str(merged.get("name", ""))
    if (
        not symbol
        or "ST" in name.upper()
        or "退" in name
        or bool(merged.get("is_st") or False)
        or str(merged.get("status") or "active").lower() != "active"
    ):
        return "ST_OR_DELIST_NAME"
    listing_days = merged.get("listing_trading_days")
    if listing_days is None or pd.isna(listing_days):
        return "MISSING_LISTING_DAYS"
    if int(listing_days) < int(strategy.config.get("minimum_listing_days", 60)):
        return "MINIMUM_LISTING_DAYS"
    if strategy.config.get("exclude_bse", True) and symbol.startswith(("8", "4", "92")):
        return "EXCLUDE_BSE"
    data_time = merged.get("event_time")
    data_source_value = merged.get("data_source")
    if not isinstance(data_time, str) or not data_time.strip():
        return "MISSING_EVENT_TIME"
    if not isinstance(data_source_value, str) or not data_source_value.strip():
        return "MISSING_DATA_SOURCE"
    price = float(merged.get("price") or 0.0)
    previous = float(merged.get("prev_close") or 0.0)
    amount = float(merged.get("amount") or 0.0)
    if price <= 0 or previous <= 0 or int(float(merged.get("is_suspended") or 0)):
        return "SUSPENDED" if int(float(merged.get("is_suspended") or 0)) else "INVALID_PRICE"
    if amount < float(strategy.config["minimum_amount"]):
        return "MINIMUM_AMOUNT"
    scored = strategy._score(merged, MarketRegime.NEUTRAL, set(), as_of)
    if scored is None:
        # Near-limit / limit-rule / one-word paths return None after basic gates.
        theoretical = float(merged.get("limit_up") or 0.0)
        if theoretical > 0 and price / theoretical < float(strategy.config["near_limit_ratio"]):
            high = float(merged.get("high") or price)
            if high / theoretical < 0.995:
                return "NOT_NEAR_LIMIT"
        return "FILTERED_BY_SCORE_RULES"
    if scored.total_score < minimum_score:
        return "BELOW_MINIMUM_SCORE"
    return None


def test_production_strategy_config_matches_frozen_entry_baseline() -> None:
    fixture = _load_fixture()
    strategy_config = _strategy_config()
    _assert_frozen_strategy_matches_production(fixture, strategy_config)


def test_entry_golden_ranking_scores_reasons_and_hash_are_deterministic() -> None:
    fixture = _load_fixture()
    strategy_config = _strategy_config()
    snapshots, features = _build_frames(fixture)
    as_of = date.fromisoformat(str(fixture["as_of_date"]))
    strategy = TailLimitStrategy(strategy_config)

    first = strategy.select(snapshots, features, MarketRegime.NEUTRAL, as_of_date=as_of)
    second = strategy.select(snapshots, features, MarketRegime.NEUTRAL, as_of_date=as_of)
    expected = fixture["expected_neutral"]

    assert [item.symbol for item in first] == expected["ranked_symbols"]
    assert [item.symbol for item in second] == expected["ranked_symbols"]
    assert [_candidate_payload(item) for item in first] == expected["candidates"]
    assert [_candidate_payload(item) for item in second] == [
        _candidate_payload(item) for item in first
    ]

    first_hash = _entry_signal_hash(
        fixture=fixture,
        candidates=first,
        regime=MarketRegime.NEUTRAL,
        strategy_config=strategy_config,
    )
    second_hash = _entry_signal_hash(
        fixture=fixture,
        candidates=second,
        regime=MarketRegime.NEUTRAL,
        strategy_config=strategy_config,
    )
    assert first_hash == expected["entry_signal_hash"]
    assert second_hash == first_hash


def test_entry_golden_rejections_have_stable_reason_codes() -> None:
    fixture = _load_fixture()
    strategy_config = _strategy_config()
    snapshots, features = _build_frames(fixture)
    as_of = date.fromisoformat(str(fixture["as_of_date"]))
    strategy = TailLimitStrategy(strategy_config)
    selected = {
        item.symbol
        for item in strategy.select(snapshots, features, MarketRegime.NEUTRAL, as_of_date=as_of)
    }

    expected_rejections = {
        item["symbol"]: item["reject_code"] for item in fixture["expected_rejections"]
    }
    for row in fixture["universe"]:
        symbol = str(row["symbol"])
        if row["expect"] == "PASS":
            assert symbol in selected
            continue
        assert symbol not in selected
        code = _reject_code_for_row(
            strategy,
            row,
            decision_time=str(fixture["decision_time"]),
            data_source=str(fixture["data_source"]),
            as_of=as_of,
            minimum_score=float(strategy_config["minimum_score"]),
        )
        assert code == expected_rejections[symbol]

    # Soft-warning stock is scored but rejected by minimum_score, with warnings retained.
    soft = next(item for item in fixture["universe"] if item["symbol"] == "300001")
    scored = strategy._score(
        {
            **soft,
            "event_time": fixture["decision_time"],
            "data_source": fixture["data_source"],
        },
        MarketRegime.NEUTRAL,
        set(),
        as_of,
    )
    assert scored is not None
    assert scored.total_score == pytest.approx(soft["scored_total_if_not_filtered"])
    assert scored.warnings == soft["expected_warnings"]
    assert scored.auto_order_allowed is False


def test_entry_golden_regime_matrix() -> None:
    fixture = _load_fixture()
    strategy_config = _strategy_config()
    snapshots, features = _build_frames(fixture)
    as_of = date.fromisoformat(str(fixture["as_of_date"]))
    strategy = TailLimitStrategy(strategy_config)

    risk_on = strategy.select(snapshots, features, MarketRegime.RISK_ON, as_of_date=as_of)
    assert [item.symbol for item in risk_on] == fixture["expected_risk_on"]["ranked_symbols"]
    assert [item.total_score for item in risk_on] == fixture["expected_risk_on"]["total_scores"]
    assert all(
        item.recommended_position == fixture["expected_risk_on"]["recommended_position"]
        for item in risk_on
    )

    risk_off = strategy.select(snapshots, features, MarketRegime.RISK_OFF, as_of_date=as_of)
    halt = strategy.select(snapshots, features, MarketRegime.HALT, as_of_date=as_of)
    assert risk_off == []
    assert halt == []
