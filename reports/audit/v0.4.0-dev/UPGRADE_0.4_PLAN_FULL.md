# 【归档】0.4 升级计划全文

> **SUPERSEDED / 归档**：现行阶段状态与门禁见 [`docs/ROADMAP.md`](../../../docs/ROADMAP.md)；系统边界见 [`docs/SYSTEM.md`](../../../docs/SYSTEM.md)。本页保留设计冻结时的模块表、配置样例、迁移清单、Phase 门禁与 2026-08-04 进度数字。

| 元数据 | 值 |
|---|---|
| 基线版本 | 0.3.10 |
| 版本序列 | `0.4.0.devN → 0.4.0rcN → 0.4.0` |
| 原则 | 进场逻辑不变；先执行一致性，再退出研究 |
| 归档时状态 | Phase 1–2 首轮完成；Phase 3 数据契约/暂存/Fill/Replay 基建完成；Phase 0 黄金 fixture 已补 |

黄金样本：`tests/fixtures/entry_golden/v1.json` + `tests/unit/test_entry_golden.py`（候选/分项/排序/拒绝码/`entry_signal_hash`）。

## 1. 目标架构（冻结）

```text
Provider → Canonical validator → PIT event store
  → TailLimitStrategy（冻结）→ PositionAllocator → RiskPolicy
  → immutable Decision → OrderStateMachine → Broker/Replay
  → Trade/Position/Account reconciliation
Position + PIT events → ExitEngine → ExitDecision → OrderStateMachine
```

| 模块 | 职责 |
|---|---|
| `domain/market_data.py` | 统一行情字段、时点、验证模型 |
| `domain/decisions.py` | 不可变 Entry/Allocation/ExitDecision |
| `domain/orders.py` | 订单、成交、剩余量、状态枚举 |
| `data/validation.py` | reason_code、刻度、规则、时序、公司行动 |
| `strategy/position_allocator.py` | RANK_PRIORITY / EQUAL_SCALE |
| `strategy/exit_engine.py` | 退出优先级、无副作用决策 |
| `execution/order_state_machine.py` | 状态转换、幂等、恢复、事件追加 |
| `execution/fill_model.py` | Paper/回放共享保守撮合 |
| `execution/morning_exit.py` | plan/submit/check/fallback |
| `backtest/modes.py` | 强类型模式、禁止隐式降级 |
| `backtest/replay.py` | 事件时间驱动共享核心 |
| `backtest/experiments.py` | E0–E6、walk-forward、样本外、压力 |

Broker Adapter 只做连接/提交/查询/撤单/回报映射。QMT 入口保留；未来可加通达信等实盘适配器（专项验收）。

## 2. 配置样例（设计值）

`config/exit.yaml`：`mode=OPEN_AUCTION_BASELINE`；`auction_plan_time=09:10:00`；`auction_submit_time=09:15:30`；`auction_result_time=09:25:05`；`continuous_fallback_time=09:30:05`；`max_exit_retries=3`；`max_exit_slippage_pct=0.005`；`max_holding_trading_days=3`；`unfilled_action=CANCEL_AND_REPRICE`；fixed_stop/take_profit/partial/trailing 均 `enabled: false`（示例阈值 0.03/0.05/0.03/0.02 等）。

`strategy.yaml` position：`allocation_mode: RANK_PRIORITY`（进场阈值/权重不变）。

`backtest.yaml`：`mode=DAILY_PROXY`；`minute_interval=1m`；`minimum_intraday_coverage_ratio=0.99`；`participation_rate=0.05`；`queue_model=CONSERVATIVE`；`allow_mode_fallback=false`；`result_root_by_mode=true`。

Pydantic 严格校验；可选退出开启但分钟数据不足时拒绝运行。

## 3. 迁移计划（007 起，追加式）

| 版本 | 内容要点 |
|---|---|
| **007** | `strategy_decisions` / `allocation_decisions` / `order_events`；orders 增 decision_id、remaining_quantity、acknowledged_at、attempt_no、quote_*、rule_version、config_hash |
| **008** | `exit_plans` / `exit_decisions` / `exit_attempts`；持仓扩展 highest_tradable_price、holding_trading_days、exit_state、last_exit_attempt_at |
| **009** | `minute_bars` / `market_data_validations` / `corporate_action_bases`；同源同时点唯一索引 |
| **010** | 扩展 `backtest_runs`（mode、granularity、experiment_id、entry_signal_hash、区间、hash）；`experiment_runs`/`experiment_metrics`；结果目录 `reports/backtest/{mode}/{run_id}` |

规范行情对象必含：symbol、exchange、board、trade_date、event_time、receive_time、source、previous_close、raw/adjusted_price、theoretical_limit_*、price_tick、suspension_status、listing_days、stale_seconds、validation_status。异常用结构化 `reason_code`。

## 4–6. Exit / Allocator / 状态机（门禁级摘要）

**Exit 优先级**：交易限制 → 强制风控 → FIXED_STOP → TAKE_PROFIT/PARTIAL → TRAILING → TIME/OPEN_AUCTION。同一 `position_id+decision_time` 仅一有效决策；触价≠成交；最高价逐事件更新。

**Allocator**：HALT/RISK_OFF/Kill → 现金/最低现金 → 日新增 → 总仓 → 单股上限 → 目标 → **100 股整手**。空仓+30% 目标+60% 日新增上限时 `RANK_PRIORITY` 最多前两只。

**订单主路径**：`CREATED → RISK_CHECKED → SUBMITTED → ACKNOWLEDGED → PARTIALLY_FILLED → FILLED`。终止：REJECTED/CANCELED/EXPIRED/SUSPENDED/LIMIT_*_BLOCKED/DATA_BLOCKED/RECONCILIATION_ERROR；兼容旧 `CANCELLED`/`UNKNOWN`。`(decision_id, symbol, side, purpose)` 唯一；先写事件再更新快照；`KILL_ALL_ORDERS` 才阻自动卖。

## 7. 回测模式

- **INTRADAY_REALISTIC**：T 14:25 冻结 → T 14:30+ 买 → T+1 竞价/连续退出；与 Paper 共享状态机/Fill/费用/T+1/Allocator/Exit；数据不足 **fail-closed**，禁止降级。
- **DAILY_PROXY**：D 收盘后信号、D+1 开盘买、最早 D+2 开盘卖；输出 `daily_proxy=true`；UI 不与真实模式合并收益。

## 8. Phase 与门禁

| Phase | 内容 | 门禁 |
|---|---|---|
| 0 冻结基线 | 配置/策略哈希 + 黄金样本；全量测试存档 | 样本可重复，测试全绿 |
| 1 模式+分配 | BacktestMode；INTRADAY 能力检查拒绝；Allocator | 黄金零差异；三只 30% 不再生成 90% 日新增 |
| 2 订单+早盘 | 007/008；四阶段；OPEN_AUCTION；旧 execute-sell 兼容 | 提交≠成交；重启不重复；部分成交只处理剩余 |
| 3 数据+回放 | 009；Fill+Replay；Paper/Replay 一致；除权/时点测试 | 决策/委托/成交/持仓/现金逐事件一致 |
| 4 可选退出 | STOP/TP/TRAILING/PARTIAL/TIME；Kill 分级 | 全关时 E0=原基线；禁超卖/未来最高价/触价即成 |
| 5 实验 | 010；E0–E6 锁同一 entry_signal_hash；WF/OOS/分层/压力 | hash 不一致整组失败；不以最高收益选参 |
| 6 rc1 | 附件 **24** 类测试；真分钟回放；E0–E6 报告；文档/Doctor/面板/脚本 | **14** 项验收有机器证据后才发 `0.4.0rc1` |

## 9–10. 测试映射与限制

必测：板块/除权；100 股、60% 新增、90% 总仓、10% 现金、中性减半；RISK_OFF/HALT/三级 Kill；T+1；竞价与兜底/部分成交/涨跌停/停牌；幂等恢复；陈旧/备用/未来数据；费用滑点；Paper/Replay 一致。属性：负现金/负持仓/超卖/终态逆转/filled>qty/双有效卖单均不得出现。

限制：免费分钟深度/receive_time 可能不足；无真实订单簿；幸存者偏差；公司行动/停复牌不全则阻真实回放；Paper≠实盘；实验不证明盈利。

## 11. 2026-08-04 进度快照（原文数字）

- Phase 3 第一批：迁移 009（分钟事件、校验、回放订单/成交）；统一行情对象；时点校验；保守 Fill；T+1 Replay；覆盖门。
- 当日 AKShare/mootdx 最小探测 **未取得非空分钟 OHLCV**（见 `docs/API_VERIFICATION.md`）→ `INTRADAY_REALISTIC` 保持 fail-closed。
- 新浪受限分钟 → `RAW_UNVALIDATED` 幂等入库；Paper/Replay 同事件流一致性测试已完成。
- 仍缺：历史源端接收时间、公司行动基准、独立 09:25 竞价事件。
- 下一批意图：14:20/14:25 全市场历史快照 + 候选分钟执行事件；**不改选股权重**。
