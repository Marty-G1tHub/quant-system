# 【归档】系统全貌快照（文档合并前）

> **SUPERSEDED**：长篇说明已并入现行 docs。请读 [`docs/SYSTEM.md`](../../../docs/SYSTEM.md)、[`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md)、[`docs/TRADING.md`](../../../docs/TRADING.md)、[`docs/DATA.md`](../../../docs/DATA.md)、[`docs/ROADMAP.md`](../../../docs/ROADMAP.md)；索引 [`docs/README.md`](../../../docs/README.md)。  
> 本页只保留 **2026-08-04** 审计时点的结论表、数字与路径，不作现行规格。

| 元数据 | 值 |
|---|---|
| 文档日期 | 2026-08-04 |
| 包版本 | `0.3.10` |
| 开发轨 | `0.4.0-dev`（未发 0.4 正式版） |
| 配置哈希（审计时） | `c4742b94a17bc3cf` |

## 当时结论

| 项 | 状态 |
|---|---|
| 本地开发 / 离线自检 / Paper | **可以** |
| 稳定发布版本 | **0.3.10** |
| 0.4 正式就绪 | **否** |
| `INTRADAY_REALISTIC` | **否**（fail-closed；规范 `minute_bars=0`） |
| 默认实盘 | **否**（`broker.mode=paper`，`live_trading=false`） |
| QuantSystem 计划任务 | **默认否** |
| 宣称稳定盈利 / 实盘就绪 | **禁止** |
| 历史股票池无幸存者偏差 | **否**（已披露） |
| Git | 可有本地基线；**无远端、不自动 push** |

### 质量基线（接手审计时）

- Pytest：203+（后续约 207–213，以本机为准）
- Black / Ruff / MyPy strict：通过
- Bandit 高危：0
- Schema：10；WAL；integrity ok
- Paper 初始现金/权益：1,000,000

## 环境快照

| 项 | 约定 |
|---|---|
| OS | Windows 10/11 |
| Python | 3.12–3.13（实测 **3.12.13**） |
| venv | `.venv` |
| 时区 | `Asia/Shanghai` |
| 入口 | `python -m quant_system …` |
| Web | `http://127.0.0.1:8765`（不监听局域网） |

路径（`config/app.yaml`）：`database_path=data/quant_system.db`；`paths.runtime/logs/reports/backups`；`paths.cache=data/cache`。

## 配置摘要（审计时）

**策略 `strategy.yaml`**：`tail_limit_relay_v1`；`max_candidates=3`；`minimum_score=60.0`；`minimum_amount=1e8`；`near_limit_ratio=0.985`；`minimum_listing_days=60`；`exclude_bse=true`；权重 market15 / trend15 / price_action25 / liquidity20 / sector15 / quality10；仓位 `RANK_PRIORITY` 目标 30%，日新增上限见 risk **60%**，中性乘数 **0.5**。

**风控**：最大回撤停机、连续亏损暂停、低胜率降持仓；日订单/换手/亏损上限；单日新增暴露 **60%**；数据最大年龄 **180s**；对账不一致可 HALT。

**日程窗（示意）**：plan_exits 09:10–09:15；submit_exit_auction 09:15:30–09:20；check_exit_auction 09:25:05–09:29:59；fallback_exit 09:30:05–10:00；update_snapshot 14:20–14:32；generate_signals 14:25–14:38；execute_buy 14:30–14:45；market_eod / eod / backup 盘后。

**config 文件集**：`app/broker/strategy/risk/data/schedule/exit/backtest/trading_rules/market/copilot/logging.yaml`。`config_hash` = 整套配置 JSON 的 SHA-256 前 16 位。

## 数据 / DB（当时）

| 源 | 用途要点 |
|---|---|
| 腾讯 | 盘中快照、五大指数、全市场批量 |
| BaoStock | 基础、行业、日历、日线备用 |
| AKShare | 涨停池、日历/日线备用、板块增强 |
| 新浪 5 分钟 | → **仅 staging**；深度约 **42** 日；**不解锁** INTRADAY |

- 迁移：`migrations/001_*.sql` … `010_minute_staging.sql`；**schema_version=10**（追加式）
- 分钟状态机：staging `RAW_UNVALIDATED` → 校验后 `minute_bars`；当时常见 **`minute_bars` 0 行**
- 测速：`python -m quant_system probe-apis` → `runtime/api_probe.json`、`reports/link_speed/`
- 备份：`python -m quant_system backup` → `backups/quant_system_*.db`

迁移主题速查：001 账本/行情/信号订单；002 行业质量；003 市场分析；004–005 Copilot；006 回测；007 决策/订单事件；008 退出；009 分钟回放/校验/Replay；010 分钟暂存。

## 模块 / 不变量（要点，现行细节见 docs）

包边界：`data/` `database/` `features/` `strategy/` `risk/` `broker/` `execution/` `jobs/` `analysis/` `copilot/` `backtest/` `reporting/` `monitoring/` `web/` `cli.py`。

不变量摘要：固定 `as_of_time`；15:00 前日线只读上一完成日；委托/涨跌停用**原始价**；Provider≠Broker；提交≠成交；不确定→UNKNOWN；幂等 client ID；RISK_OFF/HALT/Kill/过期阻开仓；INTRADAY 不足禁止降为 `DAILY_PROXY`。

**进场**：`TailLimitStrategy`；黄金样本 `tests/fixtures/entry_golden/v1.json` + `tests/unit/test_entry_golden.py`（冻结 `entry_signal_hash`）。  
**退出**：默认 `OPEN_AUCTION_BASELINE`；四阶段 09:10 / 09:15:30 / 09:25:05 / 09:30:05；可选止盈止损默认关。  
**Kill**：`KILL_NEW_ENTRIES` / `REDUCE_ONLY` / `KILL_ALL_ORDERS`；锁文件 `runtime/live_trading.lock`、`runtime/KILL_SWITCH`。  
**回测**：`DAILY_PROXY` 可用（D 收盘后信号→D+1 开盘买→最早 D+2 开盘卖，`daily_proxy=true`）；`INTRADAY_REALISTIC` 未解锁（例：`INTRADAY_CANONICAL_DATA_UNAVAILABLE`）。  
**Copilot**：只读；`advisory_only=1`，`execution_authority=NONE`。

订单主路径：`CREATED → RISK_CHECKED → SUBMITTED → ACKNOWLEDGED → PARTIALLY_FILLED → FILLED`；终止含 REJECTED/CANCELED/EXPIRED/SUSPENDED/LIMIT_*/DATA_BLOCKED/RECONCILIATION_ERROR/UNKNOWN。

## 0.4 阻断（当时编号）

| ID | 内容 |
|---|---|
| P1-3 | 规范分钟、竞价事件、公司行动、覆盖率/时点门未过 |
| P1-4 | 历史逐日股票池不完整（幸存者偏差） |
| P1-5 | E0–E6、walk-forward、样本外、压力、真分钟 E2E 未完成 |
| 运维 | 计划任务未注册；实盘适配器未配置 |

已完成基础（当时列）：模式隔离、Allocator、ExitEngine、四阶段、订单事件、分钟对象/校验、Fill、Replay、Paper/Replay 一致性、新浪→staging、Kill 分级、进场黄金、链路测速归档。

## 已知限制（必须保留）

1. 免费源无 SLA。  
2. 分钟深度/receive_time 不足 → 不能宣称真实分钟回测可用。  
3. 无完整订单簿 → 成交为保守近似。  
4. 幸存者偏差。  
5. Paper≠实盘撮合。  
6. Copilot/策略非投资建议。  
7. `pip-audit` 网络超时则不能宣称依赖零漏洞。

## 当时文档路径对照（已合并）

旧名如 `SYSTEM_OVERVIEW` / `HANDOFF` / `LIMITATIONS` / `LINK_SPEED_REPORTS` / `UPGRADE_0.4_PLAN` / `USER_GUIDE` / `LIVE_TRADING_SETUP` / `TRADING_COPILOT` / `DATA_DICTIONARY` 等 → 现以 `docs/README.md` 七份 + 本审计目录为准。证据目录：`reports/audit/v0.4.0-dev/*`。
