# 【归档】0.3 开发计划全文

> **SUPERSEDED / 归档**：0.3 已交付摘要与版本规则见 [`docs/ROADMAP.md`](../../../docs/ROADMAP.md)；能力边界见 [`docs/SYSTEM.md`](../../../docs/SYSTEM.md)。本页保留计划原文中的数据源表、迁移、验收门禁数字与优先级。

| 元数据 | 值 |
|---|---|
| 目标版本 | **0.3**（包 `0.3.0`） |
| 基线 | 0.2.0 |
| 原则 | 免费公开数据、无行情账号、Paper 优先、可解释、批处理退出、无未来数据 |
| 实施状态标注 | 2026-07-29：P0/P1 完成；真实盘中/收盘验收通过；补丁至 **0.3.5**（调度死锁恢复、交易规则、回测预热、时点门、进程隔离、Paper 默认 + 可插拔实盘扩展） |

目标能力：① 今日大盘实时分析；② 盘后分析（15:10+ HTML/JSON）。不改尾盘基线定位；不引入 ML；不宣称保证盈利。QMT 专属已移除，保留通用实盘扩展点。

## 数据源与账号边界

| 数据 | 首选 | 降级 | 账号 | 边界 |
|---|---|---|---|---|
| 指数实时 | 腾讯 | AKShare | 无 | 源端时间戳；GBK/GB18030 |
| 全市场快照 | AKShare | 腾讯分批 | 无 | 覆盖不足/过期禁「实时」结论 |
| 日历/基础/历史日线 | BaoStock + AKShare | 本地缓存 | 无 | BaoStock 匿名 login |
| 行业强度 | 腾讯成分本地聚合 | AKShare/东财增强 | 无 | 东财增强可失败 |
| 涨停/炸板/跌停 | AKShare/东财池 | 本地规则推导 | 无 | 源端交易日交叉校验 |
| 可选通达信 | mootdx | 腾讯 | 无 | 0.3 可选插件，非基础依赖 |

## 模块与迁移 003

计划新增：`analysis/models.py`、`market_realtime.py`、`market_eod.py`、`narrative.py`；`data/providers/tencent_provider.py`；`jobs/market_analysis.py`；`reporting/market_review.py`；`migrations/003_market_analysis.sql`。

| 表 | 要点 |
|---|---|
| `market_intraday_snapshots` | 时点汇总；唯一 `(trade_date, event_time, snapshot_version)`；UPSERT |
| `market_analysis_results` | REALTIME/EOD；环境分与分项、原因、质量、config_hash |
| `sector_rotation_snapshots` | 行业强度/排名/涨停/额变；主键含行业+事件时间 |
| `market_daily_summaries` | 盘后单日汇总、5/20 日基线、报告路径 |

## 运行与看板（计划要点）

CLI：`market-realtime`（含 `--as-of` / `--force-window` Paper 人工）；`market-eod`（`--date`）。默认交易时段约每 **10** 分钟 + 检查点 09:35 / 11:25 / 13:30 / 14:20 / 14:45。看板只读 DB；「今日大盘」「盘后分析」展示截止时间+来源+覆盖率。

报告产物：`reports/YYYY-MM-DD/market_review.html|json`、`market_intraday.csv`、`sector_rotation.csv`。

## 风控失败策略（门禁数字）

- 覆盖率低于 **95%**、核心指数不足 **5/5**、或源端时滞超过 **120** 秒 → 分析 `HALT`
- 盘中只用 `event_time <= as_of_time`；盘后不回填先前实时版本
- 幂等键 `(trade_date, as_of_bucket, analysis_version)`；实时分析不下单

## 0.3 发布必须同时满足

1. 核心指数 5/5；全市场有效股票覆盖 ≥ **95%**  
2. 最新实时源端延迟 ≤ **120** 秒；不足必须 HALT  
3. 同日重复运行不产生重复分析记录  
4. 至少一真实交易日 09:30–15:00 连续采集验收  
5. 15:10 盘后可生成 HTML/JSON/CSV 并可从看板打开  
6. AKShare 故障注入下腾讯降级成功；全源失败不生成错误结论  
7. Pytest / Ruff / Black / MyPy / SQLite integrity / Paper smoke 全过  
8. 基础安装与验收固定 PaperBroker；通用实盘扩展不被 smoke 调用  

## 实施优先级

| 优先级 | 交付 | 完成定义 |
|---|---|---|
| P0 | 迁移 003、标准化快照、质量门 | 可靠保存一时点并拒绝过期 |
| P0 | 实时分析器、CLI、锁、调度 | 批处理可重复；今日大盘可读最新 |
| P1 | 盘后分析器与复盘报告 | 收盘后完整 HTML/JSON/CSV |
| P1 | 行业轮动、涨停情绪、5/20 日基线 | 可解释 + fixture/故障测试 |
| P2 | 可选 mootdx、日内同时间量能基线 | 不影响基础安装，缺失降级 |

顺序：数据契约 → 实时引擎 → 看板 → 盘后 → 调度/故障注入 → 真实交易日验收。
