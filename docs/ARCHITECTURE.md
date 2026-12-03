# 架构 · 模块 · 数据字典

## 1. 假设

- Linux 或 Windows 10/11；Python 3.12–3.13；任务仅在配置窗口启动  
- **腾讯**：带源端时间戳的盘中/指数/全市场  
- **BaoStock**：基础、行业、日历、历史日线备用  
- **AKShare**：涨停池/增强/备用；全市场快照无可靠源端时间 → 盘外拒绝冒充实时  
- 质量门失败 → **HALT**；默认 Paper；行情 Provider 与 Broker **分离**

## 2. 数据流

```text
公开接口 → ProviderManager（限速/超时隔离）→ 标准化/质量门 → SQLite/WAL
  → 大盘分析 / Copilot(只读) → 特征 → Regime → Strategy（默认 TailLimit，可切换筹码承接）→ Allocator
  → 风控 → Broker → 订单状态机 → 对账/报告/备份
```

## 3. 时点

1. 每次决策唯一 `as_of_time`。  
2. 快照：`event_time ≤ as_of` 且 `fetched_at ≤ as_of`。  
3. 15:00 前的日线/指数：截止上一已完成交易日。  
4. 行业映射：`effective_date` + `fetched_at`。  
5. 无效时间戳不得改写成“现在”。  

| 场景 | 规则 |
|---|---|
| 14:25 决策 | 仅 `event_time` 且 `receive_time` ≤ 14:25 |
| 决策后才收到的已结束 K | **不可见** |
| 14:30 委托 | 不得用 `event_time == 14:30` 结束栏成交 |
| 14:30 后首根可用 5m | 通常 14:35（`event_time > submitted_at`） |

实现：`data/visibility.py`、`backtest/fill_model.py`。

### 回放冻结

禁止：外部网络、实时 Provider、可变缓存、未冻结视图。  
链路：已校验数据 → `ReplayManifest`(+hash) → 关网回放 → 只读快照。

| 哈希 | 状态 |
|---|---|
| `replay_manifest_hash` | 已实现 |
| `event_stream_hash` | 接口已备 |
| `entry_signal_hash` | 仅黄金 fixture |

## 4. 模块（`src/quant_system/`）

| 包 | 职责 | 禁止 |
|---|---|---|
| `data` | Provider、分钟、PIT、探测 | 策略/下单 |
| `database` | SQLite、迁移 | 业务决策 |
| `features` | 纯特征 | 副作用 I/O |
| `strategy` | 选股/分配/退出决策/规则/Regime | 直接下单 |
| `risk` | 风控、Kill | 拉行情 |
| `broker` | Paper/Replay/External | 行情冒充下单 |
| `execution` | 状态机、早盘退出 | 改策略分 |
| `jobs` | 批任务、时间窗 | 静默吞错 |
| `analysis` / `copilot` | 大盘 / 只读认知 | 交易执行 |
| `backtest` | 代理、模式、成交、覆盖门 | 隐式降级 |
| `reporting` / `monitoring` / `web` / `cli` | 报告/Doctor/看板/CLI | 非 Paper 交易 |

策略由 `config/app.yaml` 的 `strategy_id` 选择：默认 `tail_limit_relay_v1`，可选 `chip_absorption_tail_v1`（尚未回测）。未知 id 直接报错。

日线代理时序：**D 收盘后信号 → D+1 开盘买 → 最早 D+2 开盘卖**。

行业强度：BaoStock 映射 + 腾讯个股 → 本地聚合 → `sectors`（`tencent_local_aggregate`，非官方指数）。

## 5. 数据库

- Schema 以 `migrations/` 为准（001–**014**）  
- 主库文件在本地 `data/quant_system.db`，**不进入 Git**。冻结前盘点：51 张表；日线等覆盖 2010-01-04～2026-10-27（`daily_bars` 约 1,402 万行）；`minute_bars` 为空。  
- 行情 UPSERT；信号/订单/成交/风控/任务追加或状态更新，不先删后建  
- 补数只写两源一致的真实数据，禁止插值；写主库前干跑 + 备份 + sha256 + integrity_check  

| Ver | 主题 |
|---|---|
| 001–003 | 账本行情 / 行业质量 / 市场分析 |
| 004–005 | Copilot + 后验 |
| 006–008 | 回测 runs / 订单事件 / 退出计划 |
| 009–010 | 分钟回放校验 / 分钟暂存 |
| 011 | PIT：`universe_daily` / `corporate_action_bases` / `sector_membership_history` |
| 012 | 公司行为事件 `corporate_action_events` 与模拟盘入账台账 |
| 013 | 涨跌停价 `daily_price_limits` |
| 014 | 证券代码变更 `security_code_changes` |

| 表/主题 | 要点 |
|---|---|
| `daily_bars` | 成交与涨跌停：`raw_price=1`；两源交叉入库 |
| `intraday_snapshots` | `event_time`/`fetched_at` 新鲜度 |
| `signals`/`orders`/`trades` | 意图 / 状态机 / 不可变成交 |
| `positions.sellable_quantity` | T+1 |
| `minute_bar_staging` → `minute_bars` | RAW → VALID（晋级后）；当前生产表为空 |
| `universe_daily` 等 | PIT 成员/ST/停牌/公司行动/行业区间（已随日线延伸至 2010） |
| `daily_price_limits` / `security_code_changes` | 涨跌停价与代码变更（013/014） |

## 6. 分钟晋级

```text
源 → minute_bar_staging(RAW) → promote-minute-data → minute_bars(VALID)
```

默认拒 `FETCH_TIME_NOT_ORIGINAL`。未晋级禁止委托与生产级 INTRADAY。  
VALID 后：`intraday_replay` + ReplayManifest + 可选 `tail_limit`（14:25→14:30）。历史 PIT：`backfill-universe-pit`（BaoStock）。

## 7. 风险对策（摘要）

免费源限流→契约+探测；盘中延迟→HALT；成分缺失→幸存者披露+P1-4；除权混用→原/复权分离；涨跌停排队→保守成交；委托不确定→幂等+查询恢复。
