# 交易规则 · 风控 · 实盘 · Copilot

## 1. A 股规则

`strategy/trading_rules.py` + `config/trading_rules.yaml`。

| 情形 | 要点 |
|---|---|
| 主板 / 风险警示 | ~10% / ~5% |
| 创业板(含301) / 科创板 / 北交所 | ~20% / ~20% / ~30% |
| 注册制沪深新股前 5 **交易日**；北交所首日 | 无涨跌幅限制 |
| 旧制首日 | 上 44% / 下 36% |
| 最小变动 | 默认 0.01，`ROUND_HALF_UP` |

上市日龄用**交易日历**。成交与涨跌停：**原始未复权价**。  
Paper：整手、T+1、资金/可卖、停牌、涨跌停、佣金/印花税/过户费、滑点、部成。

## 2. 进场 / 退出

**进场** `TailLimitStrategy`：近涨停、成交额、日龄、排除 ST/北交所等；评分 + `minimum_score` + `max_candidates`；`PositionAllocator`（默认 `RANK_PRIORITY`，日新增上限见 risk **60%**，最低下单额对齐 risk **¥2000**）。黄金样本：`tests/fixtures/entry_golden/v1.json`。非盈利承诺。

**退出**：`ExitEngine` 纯决策；可选止盈止损**默认关**；默认 `OPEN_AUCTION_BASELINE`。四阶段：`plan-exits` → `submit-exit-auction` → `check-exit-auction` → `fallback-exit`。`execute-sell` 只分派当前合法阶段。

## 3. 风控与 Kill

`config/risk.yaml`：单笔（整手、最低额、现金线、新鲜度、禁追价）· 账户（仓位、日单、成交额、日亏、回撤）· 系统（数据源、DB、连亏、Kill）· 实盘多重确认。

Regime：`RISK_ON` 正常；`NEUTRAL` 减半；`RISK_OFF`/`HALT` 禁买。

| 开关 | 买 | 卖/减仓 | 查询 |
|---|---|---|---|
| `KILL_NEW_ENTRIES` / 旧 `KILL_SWITCH` | 禁 | 允许 | 允许 |
| `REDUCE_ONLY` | 禁 | 允许减 | 允许 |
| `KILL_ALL_ORDERS` | 禁 | 禁自动 | 允许 |

历史/smoke：`generate_signals(..., historical_replay=True)` **不写** live `loss_pause_until`；`evaluate_order` 用 `trade_date`/`quote_price`。

## 4. 订单与 Broker

主路径：`CREATED → RISK_CHECKED → SUBMITTED → ACKNOWLEDGED → PARTIALLY_FILLED → FILLED`（另有 REJECTED/CANCELED/LIMIT_*_BLOCKED 等）。

| Broker | 用途 |
|---|---|
| Paper | 默认；竞价提交≠成交；资金/可卖预占；账本 `trade_date` 为 wall-clock |
| Replay | 事件时钟；INTRADAY |
| ExternalLive | 延迟加载；未配置 fail-closed |

不确定是否提交：**先查后动**。

## 5. 实盘扩展（默认关）

必须保持：`live_trading: false`，`broker.mode: paper`，`live.enabled: false`。  
无内置已验收 QMT；mootdx/通达信 TCP ≠ 委托。须券商正式授权接口。

适配器：`create_broker(*, database, settings) -> Broker`；`health_check` 含一致 `account_id`。  
启用前：隔离账户全链路测 → Pytest/Doctor/对账 → 填 live 配置与双确认 → 客户端登录后**人工**建 `runtime/live_trading.lock` → Doctor readiness 全 true。  
页面按钮**永远只 Paper**。停用：Kill → 撤单对账 → 删锁 → 回 paper。

```powershell
.\scripts\start_live_client_and_wait.ps1 -ExecutablePath "..." -ProcessName "..."
```

## 6. Copilot（只读）

库约束：`execution_authority=NONE`；不引用 Broker。  
CLI：`copilot` / `copilot-review`；后验只追加 `copilot_feedback`。确定性引擎，非外部 LLM 实盘脑。
