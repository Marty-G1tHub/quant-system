class QuantSystemError(RuntimeError):
    """系统可预期异常基类。"""


class ConfigurationError(QuantSystemError):
    """配置非法。"""


class DataProviderError(QuantSystemError):
    """数据源不可用或返回异常。"""


class DataQualityError(DataProviderError):
    """数据不完整、过期或字段变化。"""


class RiskRejectedError(QuantSystemError):
    """风控拒绝交易。"""


class LiveTradingSafetyError(QuantSystemError):
    """通用实盘安全门未满足或实盘适配器不可用。"""


class JobWindowError(QuantSystemError):
    """任务已错过允许执行窗口。"""


class BacktestCapabilityError(QuantSystemError):
    """Requested backtest mode cannot run with the available point-in-time data."""


class OrderStateError(QuantSystemError):
    """订单状态转换、数量或恢复约束不合法。"""
