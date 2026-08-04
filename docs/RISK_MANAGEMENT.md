# 风险管理

单笔：整手、最低金额、现金安全线、报价新鲜度、重复订单和禁止追价。账户：持仓/仓位、持仓估值新鲜度、单日订单数、成交额、亏损、回撤。系统：数据源、数据库可写、账户对账、连续亏损和分级 Kill Switch。实盘额外要求配置与环境双确认、外部适配器、客户端进程、账户 ID 一致和 `live_trading.lock`；任一条件失败即拒绝。

阈值均在 `config/risk.yaml` 和 `config/strategy.yaml`。RISK_ON 正常仓位，NEUTRAL 减半，RISK_OFF/HALT 禁止买入。`KILL_NEW_ENTRIES`、`REDUCE_ONLY` 和旧 `KILL_SWITCH` 禁止买入但允许正常减仓；只有 `KILL_ALL_ORDERS` 禁止全部自动委托。查询、撤单和对账始终保留。
