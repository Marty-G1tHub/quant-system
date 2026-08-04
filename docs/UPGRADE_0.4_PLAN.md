# 0.4 升级架构与实施计划

状态：开发前设计已冻结；Phase 1、Phase 2 已完成首轮实现，Phase 3 已完成数据契约、暂存采集、保守撮合与 ReplayBroker 的第一批基础设施。Phase 0 仅保存了开发前文件哈希，尚缺可执行的固定行情黄金 fixture，因此不能标记为完整完成。  
基线版本：0.3.10。开发版本遵循 `0.4.0.devN → 0.4.0rcN → 0.4.0`。  
原则：进场逻辑保持不变；先修执行一致性，再增加退出研究能力。

## 1. 目标架构

```text
Provider adapters
  -> Canonical market-data validator
  -> Point-in-time event store
  -> TailLimitStrategy（冻结现有进场逻辑）
  -> PositionAllocator
  -> RiskPolicy
  -> immutable Decision
  -> OrderStateMachine
  -> Broker adapter / ReplayBroker
  -> Trade, Position, Account reconciliation

Position + point-in-time market events
  -> ExitEngine
  -> one ExitDecision per position/time
  -> OrderStateMachine
```

计划新增或拆分的模块：

| 模块 | 职责 |
|---|---|
| `domain/market_data.py` | 统一行情字段、时点和验证结果模型 |
| `domain/decisions.py` | 不可变 EntryDecision、AllocationDecision、ExitDecision |
| `domain/orders.py` | 订单、成交、剩余量和状态枚举 |
| `data/validation.py` | 结构化 reason_code、价格刻度、规则、时序和公司行动校验 |
| `strategy/position_allocator.py` | RANK_PRIORITY/EQUAL_SCALE 共享仓位分配 |
| `strategy/exit_engine.py` | 统一退出优先级和无副作用决策 |
| `execution/order_state_machine.py` | 合法状态转换、幂等、恢复和事件追加 |
| `execution/fill_model.py` | Paper 与回放共享的保守撮合模型 |
| `execution/morning_exit.py` | plan、submit、check、fallback 四阶段编排 |
| `backtest/modes.py` | 强类型模式与禁止隐式降级 |
| `backtest/replay.py` | 按事件时间驱动共享策略/风控/撮合核心 |
| `backtest/experiments.py` | E0–E6、walk-forward、样本外和压力测试 |

Broker Adapter 只负责外部连接、提交、查询、撤单和回报映射，不拥有策略规则。QMT 配置、Doctor 和文档入口保留；未来可增加通达信等实盘适配器。

## 2. 配置设计

新增 `config/exit.yaml`：

```yaml
exit:
  mode: OPEN_AUCTION_BASELINE
  auction_plan_time: "09:10:00"
  auction_submit_time: "09:15:30"
  auction_result_time: "09:25:05"
  continuous_fallback_time: "09:30:05"
  max_exit_retries: 3
  max_exit_slippage_pct: 0.005
  max_holding_trading_days: 3
  unfilled_action: CANCEL_AND_REPRICE
  fixed_stop: {enabled: false, stop_loss_pct: 0.03}
  fixed_take_profit: {enabled: false, take_profit_pct: 0.05, exit_ratio: 1.0}
  partial_exit: {enabled: false, first_take_profit_pct: 0.03, first_exit_ratio: 0.5}
  trailing_stop: {enabled: false, activation_profit_pct: 0.03, trailing_drawdown_pct: 0.02}
```

`config/strategy.yaml` 仅在 `position` 下增加：

```yaml
allocation_mode: RANK_PRIORITY
```

现有进场阈值和权重不变。新增 `config/backtest.yaml`：

```yaml
mode: DAILY_PROXY
minute_interval: 1m
minimum_intraday_coverage_ratio: 0.99
participation_rate: 0.05
queue_model: CONSERVATIVE
allow_mode_fallback: false
result_root_by_mode: true
```

配置模型使用 Pydantic 严格校验：比例范围、退出比例、重试次数、时间顺序、模式枚举和秒级时间。任意可选退出开启但所需分钟数据不足时拒绝运行。

## 3. 数据契约和数据库迁移

迁移按追加式设计，不删除历史流水。计划迁移版本从 `007` 开始：

### 007：决策和订单审计

- `strategy_decisions`：decision_id、策略、方向、symbol、decision_time、market_data_hash、config_hash、rule_version、status、reason_code；
- `allocation_decisions`：原始目标、风控缩放、现金缩放、整手后数量、未分配资金和原因；
- `order_events`：client_order_id、sequence、from_state、to_state、event_time、broker_order_id、filled/remaining、reason_code、payload_hash；
- 为 `orders` 增加 decision_id、remaining_quantity、acknowledged_at、attempt_no、quote_event_time、quote_receive_time、rule_version、config_hash。

### 008：退出状态

- `exit_plans`：持仓、可卖量、模式、计划时间、状态、规则和配置哈希；
- `exit_decisions`：触发类型、优先级、数量、参考价、最高可交易价、净收益估计、reason_code；
- `exit_attempts`：竞价/连续竞价阶段、尝试次数、订单关联、剩余量和下一动作；
- 持仓扩展：highest_tradable_price、holding_trading_days、exit_state、last_exit_attempt_at。

### 009：分钟数据与质量

- `minute_bars`：symbol、event_time、receive_time、OHLCV、amount、raw_price、source、suspension_status、limit prices、validation_status；
- `market_data_validations`：validation_id、symbol、decision_time、reason_code、severity、source、details_json；
- `corporate_action_bases`：交易日、前收基准、行动类型、公告/获取时间和来源；
- 唯一索引阻止同源同代码同时点重复，保留跨源记录用于一致性抽查。

### 010：回测和实验

- 扩展 `backtest_runs`：mode、data_granularity、experiment_id、entry_signal_hash、train/validation/test 区间、config_hash、rule_version；
- `experiment_runs` 与 `experiment_metrics`：E0–E6、市场状态/年份/板块分层、参数与压力场景；
- 结果目录固定为 `reports/backtest/{mode}/{run_id}`，禁止不同模式共用目录。

规范行情对象必须包含：symbol、exchange、board、trade_date、event_time、receive_time、source、previous_close、raw_price、adjusted_price、theoretical_limit_up/down、price_tick、suspension_status、listing_days、stale_seconds、validation_status。异常返回结构化 `reason_code`，不以布尔值或空表代替。

## 4. ExitEngine 设计

ExitEngine 是纯决策函数，不直接下单。输入为持仓、可卖量、当前及历史已发生行情、账户风险状态、交易规则、配置和决策时间；输出唯一 ExitDecision 或明确的无动作 reason_code。

固定优先级：

1. 交易限制：T+1、停牌、价格限制、可卖量和数据有效性；
2. 强制风控：人工减仓、账户风险、最大持有期限；
3. FIXED_STOP；
4. FIXED_TAKE_PROFIT / PARTIAL_EXIT；
5. TRAILING_STOP；
6. TIME_EXIT / OPEN_AUCTION_BASELINE。

同一 `position_id + decision_time` 只能存在一个有效决策。理论触价不等于成交；订单仍须经过状态机和 FillModel。最高可交易价逐事件更新，不能从未来 bar 回填。因停牌或跌停未卖出的持仓继续估值并在下一有效时点重试。

## 5. PositionAllocator 设计

输入：按分数排序的候选、账户权益/现金/现有持仓、MarketRegime 和所有仓位上限。输出逐候选 AllocationDecision。

优先级严格为：HALT/RISK_OFF/Kill Switch → 可用现金和最低现金 → 单日新增仓位 → 总仓位 → 单股绝对上限 → 单股目标 → 100 股整手。

- `RANK_PRIORITY`：逐只分配到目标仓位，达到新增仓位上限即停止。空仓、30% 目标、60% 新增上限时最多分配前两只；
- `EQUAL_SCALE`：先按候选数等比例缩放总预算，再逐只按整手向下取整；取整余款不二次突破优先级约束。

每条结果保留 requested_weight、risk_scaled_weight、cash_scaled_weight、rounded_quantity、allocated_value、unallocated_cash、reason_codes。生成信号和回测必须调用同一实现。

## 6. 订单状态机

主路径：`CREATED → RISK_CHECKED → SUBMITTED → ACKNOWLEDGED → PARTIALLY_FILLED → FILLED`。

终止/阻塞状态：REJECTED、CANCELED、EXPIRED、SUSPENDED、LIMIT_UP_BLOCKED、LIMIT_DOWN_BLOCKED、DATA_BLOCKED、RECONCILIATION_ERROR。兼容读取旧状态 `CANCELLED` 和 `UNKNOWN`，写入时采用新规范；无法确认提交结果时进入待查询恢复分支，不生成新有效订单。

约束：

- decision_id 对应一次不可变策略决策；client_order_id 对应一次逻辑订单；
- `(decision_id, symbol, side, purpose)` 建唯一约束；
- 所有转换先写追加事件，再原子更新订单快照；
- 部分成交只对 remaining_quantity 继续处理；
- 启动恢复先查本地未终态订单，再向 Broker 查询，禁止盲目重发；
- 资金、持仓、订单、成交对账失败进入 RECONCILIATION_ERROR；
- `KILL_NEW_ENTRIES` 和 `REDUCE_ONLY` 允许卖出；只有 `KILL_ALL_ORDERS` 阻止自动卖出，并触发最高级告警。

## 7. 回测模式修复

### INTRADAY_REALISTIC

这是与 Paper 对齐的主要验证模式：T 日 14:25 冻结信号输入，T 日 14:30 后尝试买入，T+1 竞价/连续竞价退出。ReplayBroker 与 PaperBroker 共用 OrderStateMachine、FillModel、费用、T+1、PositionAllocator 和 ExitEngine。分钟成交以委托价、OHLCV、委托时间、参与率、停牌和涨跌停状态判断；不确定时判未成交。

如果目标日期没有足够分钟数据、receive_time 不可信或公司行动基准缺失，任务失败并返回 reason_code，绝不自动降级成日线代理。

### DAILY_PROXY

保留当前保守时序：D 收盘后信号、D+1 开盘买、最早 D+2 开盘卖。重命名和隔离现有引擎，所有输出继续带 `daily_proxy=true`，且 UI 不提供与真实盘中模式合并的收益汇总。

## 8. 分阶段编码清单和门禁

### Phase 0：冻结基线

- 保存配置/策略哈希与固定行情黄金样本；
- 比较候选、排序、分项分数、总分和拒绝原因；
- 运行当前全量测试，保存结果。

门禁：黄金样本可重复，现有测试全绿。

### Phase 1：模式隔离与仓位分配

- 增加强类型 BacktestMode，当前引擎只允许 `DAILY_PROXY`；
- INTRADAY_REALISTIC 暂以明确能力检查拒绝缺少分钟数据的请求；
- 实现 PositionAllocator，接入信号生成和回测；
- 增加仓位优先级测试。

门禁：进场黄金样本零差异；三只 30% 不再生成 90% 当日新增仓位。

### Phase 2：订单事件与早盘基线退出

- 执行 007/008 迁移；
- 实现状态机与恢复；
- 拆成 09:10 plan、09:15 submit、09:25 check、09:30 fallback 任务；
- 实现 OPEN_AUCTION_BASELINE，兼容旧 `execute-sell` 为编排入口；
- 更新 Windows 独立任务脚本。

门禁：提交不等于成交；重启不重复下单；部分成交只处理剩余量。

### Phase 3：数据契约与真实盘中回放

- 执行 009 迁移并实现分钟数据契约、校验和覆盖率门禁；
- 实现保守 FillModel 与 ReplayBroker；
- Paper/Replay 同一事件流一致性测试；
- 完成除权除息和行情时点测试。

门禁：相同输入的决策、委托、成交、持仓和现金逐事件一致。

### Phase 4：可选退出能力

- 依次加入 FIXED_STOP、FIXED_TAKE_PROFIT、TRAILING_STOP、PARTIAL_EXIT、TIME_EXIT；
- 每项默认关闭且独立测试；
- 完成 Kill Switch 分级和卖出降级路径。

门禁：全部关闭时 E0 和原基线进场信号完全一致；禁止超卖、未来最高价和触价即成交。

### Phase 5：实验和报告

- 执行 010 迁移；
- E0–E6 只替换退出配置，锁定相同 entry_signal_hash；
- 时间顺序 train/validation/test、walk-forward、样本外、市场状态/年份/板块分层；
- 费用、滑点、参与率和成交概率压力测试；
- 输出交易、策略、数据三层指标。

门禁：任何实验若 entry_signal_hash 不一致则整组失败；不以最高收益选取正式参数。

### Phase 6：候选版本验收

- 完成附件列出的 24 类自动化测试；
- 真实历史分钟数据回放；
- 生成一次历史回放报告和 E0–E6 对比报告；
- 更新用户文档、限制、Doctor、面板和任务脚本。

门禁：14 项验收标准全部有机器可检查证据后才发布 `0.4.0rc1`。

## 9. 测试覆盖映射

必须覆盖：交易规则/板块/除权除息；100 股、60% 新增、90% 总仓、10% 现金、中性减半；RISK_OFF/HALT/三级 Kill Switch；T+1；集合竞价提交和结果、兜底、部分成交、涨跌停和停牌；幂等和重启恢复；行情陈旧、备用源、未来数据；费用税费滑点；同一行情 Paper/Replay 一致性。

另外新增属性测试：任何状态序列不得出现负现金、负持仓、超卖、已终态逆转、filled_quantity 大于 quantity，以及同一决策出现两个有效卖单。

## 10. 已知限制

- 免费公开分钟数据的历史深度、稳定性和 receive_time 可追溯性可能不足；在验证前只能运行 DAILY_PROXY 或本地逐日积累的分钟回放；
- 免费行情不能重建真实交易所订单簿和封单队列，FillModel 只能保守近似；
- 当前历史股票池仍可能含幸存者偏差；
- 公司行动、停复牌和历史规则数据若不完整，将阻止相应日期的真实模式回放；
- Paper 与未来实盘可共享决策核心，但券商撮合、网络延迟和委托回报仍会造成不可消除差异；
- 参数实验只用于研究退出分布，不证明未来盈利能力。

## 11. 下一步

Phase 3 第一批基础设施已经完成：迁移 009 增加分钟事件、校验审计、回放订单和成交表；新增统一行情对象、结构化时点完整性校验、保守 FillModel、T+1 ReplayBroker 和覆盖门。2026-08-04 的 AKShare/mootdx 最小真实探测均未取得非空分钟 OHLCV，证据见 `docs/API_VERIFICATION.md`，所以 `INTRADAY_REALISTIC` 仍保持 fail-closed。

已接入经过实测的新浪受限分钟 Provider，并以 `RAW_UNVALIDATED` 状态幂等保存近期 5 分钟数据；Paper/Replay 同事件流的成交价、费用、持仓和现金一致性测试已经完成。由于历史源端接收时间、公司行动基准和独立 09:25 集合竞价事件仍缺失，真实模式保持 fail-closed。

下一批工作是建立“14:20/14:25 全市场历史快照 + 候选分钟执行事件”的完整回放输入，补齐公司行动和集合竞价事件后再接通共享进场策略。不会修改现有选股权重。
