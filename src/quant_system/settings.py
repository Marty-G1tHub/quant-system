from __future__ import annotations

import hashlib
import json
import os
from datetime import time
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from quant_system.exceptions import ConfigurationError


class PathsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    runtime: Path = Path("runtime")
    logs: Path = Path("logs")
    reports: Path = Path("reports")
    backups: Path = Path("backups")
    cache: Path = Path("data/cache")


class WebSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = "127.0.0.1"
    port: Annotated[int, Field(ge=1024, le=65535)] = 8765
    auto_refresh_seconds: Annotated[int, Field(ge=5, le=3600)] = 30


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_name: str = "quant_system"
    timezone: str = "Asia/Shanghai"
    database_path: Path = Path("data/quant_system.db")
    strategy_id: str = "tail_limit_relay_v1"
    initial_cash: float = Field(1_000_000.0, gt=0)
    live_trading: bool = False
    lock_stale_after_seconds: Annotated[int, Field(gt=0)] = 21_600
    web: WebSettings = WebSettings()
    paths: PathsSettings = PathsSettings()


class DataSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary_provider: str
    fallback_providers: list[str]
    request_timeout_seconds: Annotated[float, Field(gt=0)]
    max_retries: Annotated[int, Field(gt=0, le=10)]
    retry_base_seconds: Annotated[float, Field(ge=0)]
    minimum_request_interval_seconds: Annotated[float, Field(ge=0)]
    cache_ttl_seconds: Annotated[int, Field(ge=0)]
    snapshot_max_age_seconds: Annotated[int, Field(gt=0)]
    history_start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    history_batch_size: Annotated[int, Field(gt=0)]
    history_provider_order: list[str]
    candidate_snapshot_provider_order: list[str]
    index_symbols: list[str]
    smoke_symbols: list[str]
    cross_source_sample_size: Annotated[int, Field(ge=0)]
    allow_empty_limit_up_pool: bool
    sector_mapping_min_coverage: Annotated[float, Field(ge=0, le=1)]
    sector_mapping_max_age_days: Annotated[int, Field(gt=0)]
    sector_quote_min_coverage: Annotated[float, Field(ge=0, le=1)]
    sector_min_constituents: Annotated[int, Field(gt=0)]
    sector_strength_timeout_seconds: Annotated[float, Field(gt=0)]
    sector_strength_max_age_seconds: Annotated[int, Field(gt=0)]
    reference_data_timeout_seconds: Annotated[float, Field(gt=0)]
    market_snapshot_timeout_seconds: Annotated[float, Field(gt=0)]
    minute_provider_order: list[str] = ["sina_minute"]
    minute_interval: Literal["1m", "5m"] = "5m"
    minute_max_symbols_per_run: Annotated[int, Field(gt=0, le=100)] = 20
    minute_history_days: Annotated[int, Field(gt=0, le=120)] = 70
    minute_request_timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 20.0

    @model_validator(mode="after")
    def validate_provider_names(self) -> DataSettings:
        supported = {"akshare", "baostock", "tencent"}
        configured = {
            self.primary_provider,
            *self.fallback_providers,
            *self.history_provider_order,
            *self.candidate_snapshot_provider_order,
        }
        unknown = configured.difference(supported)
        if unknown:
            raise ValueError(f"存在不支持的数据源: {sorted(unknown)}")
        if self.primary_provider in self.fallback_providers:
            raise ValueError("primary_provider 不得同时出现在 fallback_providers")
        if not self.history_provider_order or not self.candidate_snapshot_provider_order:
            raise ValueError("历史和候选快照数据源顺序不得为空")
        minute_supported = {"sina_minute"}
        unknown_minute = set(self.minute_provider_order).difference(minute_supported)
        if unknown_minute:
            raise ValueError(f"存在不支持的分钟数据源: {sorted(unknown_minute)}")
        if not self.minute_provider_order:
            raise ValueError("minute_provider_order 不得为空")
        return self


class StrategyWeightsSettings(BaseModel):
    """权重按策略自定义；未知键允许保留，便于多策略并存。"""
    model_config = ConfigDict(extra="allow")
    market: Annotated[float, Field(ge=0)] = 0.0
    quality: Annotated[float, Field(ge=0)] = 0.0


class PositionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allocation_mode: Literal["RANK_PRIORITY", "EQUAL_SCALE"] = "RANK_PRIORITY"
    max_holdings: Annotated[int, Field(gt=0)]
    per_symbol_target: Annotated[float, Field(gt=0, le=1)]
    per_symbol_absolute_max: Annotated[float, Field(gt=0, le=1)]
    max_total_exposure: Annotated[float, Field(gt=0, le=1)]
    min_cash_ratio: Annotated[float, Field(ge=0, lt=1)]
    neutral_multiplier: Annotated[float, Field(ge=0, le=1)]
    risk_off_multiplier: Annotated[float, Field(ge=0, le=1)]

    @model_validator(mode="after")
    def validate_position_limits(self) -> PositionSettings:
        if self.per_symbol_target > self.per_symbol_absolute_max:
            raise ValueError("per_symbol_target 不得超过 per_symbol_absolute_max")
        if self.max_total_exposure + self.min_cash_ratio > 1 + 1e-12:
            raise ValueError("max_total_exposure 与 min_cash_ratio 合计不得超过 1")
        return self


class StrategySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    mode: Literal["realtime", "daily_proxy", "research"]
    daily_proxy: bool
    max_candidates: Annotated[int, Field(gt=0)]
    minimum_score: Annotated[float, Field(ge=0, le=100)]
    exclude_bse: bool
    # ST 硬规则：ST/*ST/退市整理/状态未知 一律不买（默认 true）
    exclude_st: bool = True
    minimum_listing_days: Annotated[int, Field(ge=0)]
    backtest_warmup_trading_days: Annotated[int, Field(ge=20, le=500)] = 120
    minimum_amount: Annotated[float, Field(ge=0)]
    # 涨停接力专用（筹码承接策略可忽略）
    near_limit_ratio: Annotated[float, Field(gt=0, le=1)] = 0.985
    one_word_max_turnover: Annotated[float, Field(ge=0)] = 0.5
    max_consecutive_limit_ups: Annotated[int, Field(ge=0)] = 5
    # 筹码承接专用（涨停接力可忽略）
    min_return_60d: float = -0.25
    max_amplitude_10d: Annotated[float, Field(gt=0)] = 0.18
    min_chip_loss_ratio: Annotated[float, Field(ge=0, le=1)] = 0.55
    max_abs_dist_to_peak: Annotated[float, Field(ge=0)] = 0.08
    max_vwap_flat_std: Annotated[float, Field(ge=0)] = 0.02
    min_close_vs_open: Annotated[float, Field(gt=0, le=1.5)] = 0.995
    support_cost_haircut: Annotated[float, Field(gt=0, le=1)] = 0.98
    max_intraday_break_support: Annotated[float, Field(gt=0, le=1)] = 0.97
    min_tail_volume_ratio: Annotated[float, Field(ge=0)] = 0.8
    tail_start_hour: Annotated[int, Field(ge=0, le=23)] = 14
    tail_start_minute: Annotated[int, Field(ge=0, le=59)] = 30
    weights: StrategyWeightsSettings
    position: PositionSettings


class RiskSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_drawdown_halt: Annotated[float, Field(gt=0, le=1)]
    consecutive_loss_days: Annotated[int, Field(gt=0)]
    loss_pause_days: Annotated[int, Field(ge=0)]
    low_win_rate: Annotated[float, Field(ge=0, le=1)]
    win_rate_lookback_days: Annotated[int, Field(gt=0)]
    win_rate_min_days: Annotated[int, Field(gt=0)]
    low_win_rate_max_holdings: Annotated[int, Field(gt=0)]
    max_daily_orders: Annotated[int, Field(gt=0)]
    max_daily_turnover_ratio: Annotated[float, Field(gt=0)]
    max_daily_loss_ratio: Annotated[float, Field(gt=0, le=1)]
    max_new_exposure_ratio: Annotated[float, Field(gt=0, le=1)]
    max_slippage_ratio: Annotated[float, Field(ge=0)]
    max_chase_ratio: Annotated[float, Field(ge=0)]
    minimum_order_value: Annotated[float, Field(gt=0)]
    minimum_available_cash: Annotated[float, Field(ge=0)]
    data_max_age_seconds: Annotated[int, Field(gt=0)]
    reconcile_mismatch_halt: bool
    exclude_st: bool = True

    @model_validator(mode="after")
    def validate_win_rate_window(self) -> RiskSettings:
        if self.win_rate_min_days > self.win_rate_lookback_days:
            raise ValueError("win_rate_min_days 不得超过 win_rate_lookback_days")
        return self


class PaperSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commission_rate: Annotated[float, Field(ge=0)]
    minimum_commission: Annotated[float, Field(ge=0)]
    stamp_tax_rate_sell: Annotated[float, Field(ge=0)]
    transfer_fee_rate: Annotated[float, Field(ge=0)]
    slippage_rate: Annotated[float, Field(ge=0)]
    partial_fill_ratio: Annotated[float, Field(ge=0, le=1)]
    reject_buy_at_limit: bool
    reject_sell_at_limit: bool
    exclude_st: bool = True


class LiveAdapterSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    adapter_module: str = ""
    adapter_factory: str = "create_broker"
    account_id: str = ""
    client_executable: Path | None = None
    client_process_name: str = ""
    require_client_process: bool = True
    connect_timeout_seconds: Annotated[float, Field(gt=0)] = 30.0
    reconnect_attempts: Annotated[int, Field(ge=0, le=20)] = 3


class BrokerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["paper", "live"]
    paper: PaperSettings
    live: LiveAdapterSettings = Field(default_factory=LiveAdapterSettings)


class BacktestSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["DAILY_PROXY", "INTRADAY_REALISTIC"] = "DAILY_PROXY"
    minute_interval: Literal["1m", "5m"] = "1m"
    minimum_intraday_coverage_ratio: Annotated[float, Field(gt=0, le=1)] = 0.99
    participation_rate: Annotated[float, Field(gt=0, le=1)] = 0.05
    queue_model: Literal["CONSERVATIVE"] = "CONSERVATIVE"
    allow_mode_fallback: Literal[False] = False
    result_root_by_mode: Literal[True] = True


class FixedStopSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    stop_loss_pct: Annotated[float, Field(gt=0, lt=1)] = 0.03


class FixedTakeProfitSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    take_profit_pct: Annotated[float, Field(gt=0)] = 0.05
    exit_ratio: Annotated[float, Field(gt=0, le=1)] = 1.0


class PartialExitSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    first_take_profit_pct: Annotated[float, Field(gt=0)] = 0.03
    first_exit_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.50


class TrailingStopSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    activation_profit_pct: Annotated[float, Field(gt=0)] = 0.03
    trailing_drawdown_pct: Annotated[float, Field(gt=0, lt=1)] = 0.02


class ExitSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal[
        "OPEN_AUCTION_BASELINE",
        "FIXED_STOP",
        "FIXED_TAKE_PROFIT",
        "TRAILING_STOP",
        "PARTIAL_EXIT",
        "TIME_EXIT",
    ] = "OPEN_AUCTION_BASELINE"
    auction_plan_time: str = Field(pattern=r"^\d{2}:\d{2}:\d{2}$")
    auction_submit_time: str = Field(pattern=r"^\d{2}:\d{2}:\d{2}$")
    auction_result_time: str = Field(pattern=r"^\d{2}:\d{2}:\d{2}$")
    continuous_fallback_time: str = Field(pattern=r"^\d{2}:\d{2}:\d{2}$")
    max_exit_retries: Annotated[int, Field(ge=0, le=20)] = 3
    max_exit_slippage_pct: Annotated[float, Field(ge=0, lt=1)] = 0.005
    max_holding_trading_days: Annotated[int, Field(ge=1)] = 3
    unfilled_action: Literal["CANCEL_AND_REPRICE", "KEEP", "MANUAL"]
    fixed_stop: FixedStopSettings = FixedStopSettings()
    fixed_take_profit: FixedTakeProfitSettings = FixedTakeProfitSettings()
    partial_exit: PartialExitSettings = PartialExitSettings()
    trailing_stop: TrailingStopSettings = TrailingStopSettings()

    @model_validator(mode="after")
    def validate_exit_times(self) -> ExitSettings:
        values = [
            time.fromisoformat(self.auction_plan_time),
            time.fromisoformat(self.auction_submit_time),
            time.fromisoformat(self.auction_result_time),
            time.fromisoformat(self.continuous_fallback_time),
        ]
        if values != sorted(values):
            raise ValueError("退出任务时间必须按 plan、submit、result、fallback 递增")
        return self


class JobWindowSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time: str = Field(pattern=r"^\d{2}:\d{2}(?::\d{2})?$")
    latest: str = Field(pattern=r"^\d{2}:\d{2}(?::\d{2})?$")
    retry_minutes: Annotated[int, Field(gt=0)]
    interval_minutes: Annotated[int | None, Field(gt=0)] = None


class ScheduleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str
    jobs: dict[str, JobWindowSettings]
    allow_sleep_after_jobs: bool

    @model_validator(mode="after")
    def validate_required_jobs(self) -> ScheduleSettings:
        required = {
            "plan_exits",
            "submit_exit_auction",
            "check_exit_auction",
            "fallback_exit",
            "update_snapshot",
            "generate_signals",
            "execute_buy",
            "close_update",
            "eod",
        }
        missing = sorted(required - self.jobs.keys())
        if missing:
            raise ValueError("缺少必要调度任务: " + ", ".join(missing))
        return self


class LoggingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    retention_days: Annotated[int, Field(gt=0)]
    format: str = Field(min_length=1)
    files: list[str]


class CoreIndexSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market_code: str = Field(pattern=r"^(sh|sz|bj)\d{6}$")
    symbol: str = Field(pattern=r"^\d{6}$")
    name: str = Field(min_length=1)


class MarketWeightsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trend: Annotated[float, Field(ge=0)] = 25.0
    breadth: Annotated[float, Field(ge=0)] = 25.0
    liquidity: Annotated[float, Field(ge=0)] = 15.0
    sentiment: Annotated[float, Field(ge=0)] = 20.0
    sector: Annotated[float, Field(ge=0)] = 15.0


class MarketAnalysisSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_version: str = "market_v1"
    core_indices: list[CoreIndexSettings]
    market_snapshot_provider_order: list[str] = ["akshare", "tencent"]
    minimum_stock_coverage: Annotated[float, Field(gt=0, le=1)] = 0.95
    minimum_core_index_count: Annotated[int, Field(gt=0)] = 5
    max_quote_lag_seconds: Annotated[int, Field(gt=0)] = 120
    flat_epsilon_pct: Annotated[float, Field(ge=0)] = 0.01
    sector_top_n: Annotated[int, Field(gt=0, le=50)] = 10
    sector_min_constituents: Annotated[int, Field(gt=0)] = 3
    history_lookback_days: Annotated[int, Field(ge=5, le=250)] = 20
    realtime_sessions: list[str] = ["09:30-11:30", "13:00-15:00"]
    key_checkpoints: list[str] = ["09:35", "11:25", "13:30", "14:20", "14:45"]
    eod_minimum_quote_time: str = Field(default="14:55", pattern=r"^\d{2}:\d{2}$")
    risk_on_score: Annotated[float, Field(ge=0, le=100)] = 65.0
    risk_off_score: Annotated[float, Field(ge=0, le=100)] = 40.0
    weights: MarketWeightsSettings = MarketWeightsSettings()


class CopilotSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    engine_name: str = Field(min_length=1)
    engine_version: str = Field(min_length=1)
    advisory_only: Literal[True] = True
    execution_authority: Literal["NONE"] = "NONE"
    requires_human_confirmation: Literal[True] = True
    minimum_evidence_trust: Annotated[float, Field(ge=0, le=1)] = 0.70
    memory_trade_days: Annotated[int, Field(ge=1, le=250)] = 20
    max_hypotheses: Annotated[int, Field(ge=1, le=3)] = 3


class TradingRulesSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tick_size: Annotated[float, Field(gt=0)] = 0.01
    main_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.10
    main_st_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.05
    main_st_ratio_after_reform: Annotated[float, Field(gt=0, lt=1)] = 0.10
    main_st_reform_date: str = Field(default="2026-07-06", pattern=r"^\d{4}-\d{2}-\d{2}$")
    chinext_ratio_before_reform: Annotated[float, Field(gt=0, lt=1)] = 0.10
    chinext_ratio_after_reform: Annotated[float, Field(gt=0, lt=1)] = 0.20
    star_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.20
    bse_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.30
    chinext_reform_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    main_registration_effective_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    star_no_limit_days: Annotated[int, Field(ge=0)] = 5
    chinext_no_limit_days: Annotated[int, Field(ge=0)] = 5
    main_registration_no_limit_days: Annotated[int, Field(ge=0)] = 5
    bse_no_limit_days: Annotated[int, Field(ge=0)] = 1
    legacy_ipo_first_day_upper_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.44
    legacy_ipo_first_day_lower_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.36


class Settings(BaseModel):
    root: Path
    app: AppSettings
    data: dict[str, Any]
    strategy: dict[str, Any]
    risk: dict[str, Any]
    broker: dict[str, Any]
    backtest: BacktestSettings
    exit: ExitSettings
    schedule: dict[str, Any]
    logging: dict[str, Any]
    market: MarketAnalysisSettings
    copilot: CopilotSettings
    trading_rules: dict[str, Any]

    def resolve(self, value: Path) -> Path:
        return value if value.is_absolute() else (self.root / value).resolve()

    @property
    def database_path(self) -> Path:
        return self.resolve(self.app.database_path)

    @property
    def config_hash(self) -> str:
        payload = self.model_dump(mode="json", exclude={"root"})
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    def ensure_directories(self) -> None:
        for path in (
            self.database_path.parent,
            self.resolve(self.app.paths.runtime),
            self.resolve(self.app.paths.logs),
            self.resolve(self.app.paths.reports),
            self.resolve(self.app.paths.backups),
            self.resolve(self.app.paths.cache),
        ):
            path.mkdir(parents=True, exist_ok=True)


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigurationError(f"缺少配置文件: {path}")
    value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(value, dict):
        raise ConfigurationError(f"配置顶层必须为对象: {path}")
    return value


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def find_project_root(start: Path | None = None) -> Path:
    cursor = (start or Path.cwd()).resolve()
    for candidate in (cursor, *cursor.parents):
        if (candidate / "config" / "app.yaml").exists() and (candidate / "pyproject.toml").exists():
            return candidate
    raise ConfigurationError("找不到项目根目录（需要 pyproject.toml 和 config/app.yaml）")


def load_settings(root: Path | None = None, overrides: dict[str, Any] | None = None) -> Settings:
    project_root = (root or find_project_root()).resolve()
    _load_dotenv(project_root / ".env")
    names = (
        "app",
        "data",
        "strategy",
        "risk",
        "broker",
        "backtest",
        "exit",
        "schedule",
        "logging",
        "market",
        "copilot",
        "trading_rules",
    )
    raw = {name: _read_yaml(project_root / "config" / f"{name}.yaml") for name in names}
    strategy_id = str(raw.get("app", {}).get("strategy_id") or "")
    chip_path = project_root / "config" / "strategy_chip_absorption.yaml"
    if strategy_id == "chip_absorption_tail_v1" and chip_path.is_file():
        raw["strategy"] = _read_yaml(chip_path)
    live_env = os.getenv("QUANT_LIVE_TRADING")
    if live_env is not None:
        normalized = live_env.strip().lower()
        if normalized not in {"true", "false", "1", "0", "yes", "no"}:
            raise ConfigurationError("QUANT_LIVE_TRADING 必须为 true/false、1/0 或 yes/no")
        raw["app"]["live_trading"] = normalized in {"true", "1", "yes"}
    live_config = raw["broker"].setdefault("live", {})
    for env_name, config_name in (
        ("QUANT_LIVE_ADAPTER_MODULE", "adapter_module"),
        ("QUANT_LIVE_ADAPTER_FACTORY", "adapter_factory"),
        ("QUANT_LIVE_CLIENT_EXECUTABLE", "client_executable"),
        ("QUANT_LIVE_PROCESS_NAME", "client_process_name"),
    ):
        env_value = os.getenv(env_name)
        if env_value is not None and env_value.strip():
            live_config[config_name] = env_value.strip()
    for key, value in (overrides or {}).items():
        section, _, item = key.partition(".")
        if section not in raw or not item:
            raise ConfigurationError(f"无效命令行覆盖项: {key}")
        raw[section][item] = value
    try:
        raw["data"] = DataSettings.model_validate(raw["data"]).model_dump()
        raw["strategy"] = StrategySettings.model_validate(raw["strategy"]).model_dump()
        raw["risk"] = RiskSettings.model_validate(raw["risk"]).model_dump()
        raw["trading_rules"] = TradingRulesSettings.model_validate(
            raw["trading_rules"]
        ).model_dump()
        raw["broker"] = BrokerSettings.model_validate(raw["broker"]).model_dump()
        raw["backtest"] = BacktestSettings.model_validate(raw["backtest"]).model_dump()
        raw["exit"] = ExitSettings.model_validate(raw["exit"]).model_dump()
        raw["schedule"] = ScheduleSettings.model_validate(raw["schedule"]).model_dump(
            exclude_none=True
        )
        raw["logging"] = LoggingSettings.model_validate(raw["logging"]).model_dump()
        settings = Settings.model_validate({"root": project_root, **raw})
    except ValidationError as exc:
        raise ConfigurationError(f"配置校验失败:\n{exc}") from exc
    settings.ensure_directories()
    return settings
