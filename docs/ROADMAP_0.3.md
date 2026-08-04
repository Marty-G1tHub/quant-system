# 0.3 开发计划：今日大盘实时分析与盘后分析

目标版本：**0.3**（Python 包版本 `0.3.0`）  
基线版本：0.2.0  
交付原则：公开免费数据、无需行情账号、Paper 优先、可解释、批处理退出、无未来数据。

实施状态（2026-07-29，Asia/Shanghai）：P0/P1 代码、数据库、CLI、看板、报告、调度脚本和自动化测试均已完成；真实盘中与真实收盘验收均通过。当前补丁版本为 `0.3.5`，补充调度死锁恢复、完整交易规则、回测预热、时点门、数据源进程隔离，以及默认 Paper、可插拔外部实盘的安全边界。审计资料位于 `reports/audit/`。

## 1. 版本目标

0.3 在现有“尾盘选股 + 模拟交易 + 日报”上新增两个完整能力：

1. **今日大盘实时分析**：交易时段按配置抓取指数与全市场快照，计算涨跌家数、成交额、涨跌停情绪、行业扩散、指数趋势和风险状态，并在管理看板展示最新时点及日内变化。
2. **盘后分析**：15:10 后固化收盘数据，复盘指数、市场宽度、量能、行业轮动、涨停生态、策略候选、订单成交和账户风险，输出 HTML/JSON 报告。

0.3 不改变当前尾盘策略的“基线验证”定位，不引入机器学习预测，不宣称分析能保证盈利。QMT 专属通道已移除，但保留通用实盘扩展点；在具体券商接口完成专项验收前维持 Paper 默认。

## 2. 数据源与免费账号要求

| 数据 | 首选 | 降级 | 账号要求 | 使用边界 |
|---|---|---|---|---|
| 指数实时行情 | 腾讯公开行情 | AKShare 对应公开接口 | 无 | 使用源端时间戳，GBK/GB18030 解码 |
| 全市场股票快照 | AKShare | 腾讯分批行情 | 无 | 覆盖不足或过期时禁止产出“实时”结论 |
| 交易日历/股票基础/历史日线 | BaoStock + AKShare | 本地最近成功缓存 | 无 | BaoStock 匿名登录，不需要个人账户 |
| 行业强度 | 腾讯成分股本地聚合 | AKShare/东财行业增强 | 无 | 东财只作增强，限速并允许失败 |
| 涨停/炸板/跌停情绪 | AKShare/东财公开池 | 本地快照按交易规则推导 | 无 | 源端交易日必须交叉校验 |
| 可选通达信行情 | mootdx | 腾讯 | 无 | 作为 0.3 可选插件，不成为基础安装依赖 |

基础功能不需要付费套餐、证券账户、Cookie 或 API Key。若未来增加 iWenCai 研报语义搜索，才需要单独的 API Key；该能力不在 0.3 范围。

## 3. 新模块边界

```text
providers / normalized snapshots
            │
            ├── MarketRealtimeAnalyzer ──> market_intraday_snapshots
            │          │                  market_analysis_results
            │          └──> dashboard “今日大盘”
            │
            └── MarketEodAnalyzer ───────> market_daily_summaries
                       │                  sector_rotation_snapshots
                       └──> reports/YYYY-MM-DD/market_review.html|json
```

计划新增：

- `src/quant_system/analysis/models.py`
- `src/quant_system/analysis/market_realtime.py`
- `src/quant_system/analysis/market_eod.py`
- `src/quant_system/analysis/narrative.py`
- `src/quant_system/data/providers/tencent_provider.py`
- `src/quant_system/jobs/market_analysis.py`
- `src/quant_system/reporting/market_review.py`
- `migrations/003_market_analysis.sql`

现有 `MarketRegime`、行业本地聚合、交易日历、ProviderManager、报告和 Web 看板继续复用，不复制第二套指标逻辑。

## 4. 数据库迁移 003

### `market_intraday_snapshots`

每个采集时点一行市场汇总：`trade_date`、`event_time`、主要指数价格/涨幅、上涨/下跌/平盘家数、涨跌中位数、涨停/炸板/跌停数、全市场成交额、预计全天成交额、行情覆盖率、数据源、源端时间、抓取时间、质量状态。唯一键为 `(trade_date, event_time, snapshot_version)`，重复任务使用 UPSERT，不删除历史。

### `market_analysis_results`

保存 `REALTIME` 或 `EOD` 分析结果：市场状态、0–100 环境分、量能分、宽度分、情绪分、趋势分、触发原因、风险警告、输入截止时间、数据质量、配置哈希和分析版本。

### `sector_rotation_snapshots`

保存行业时点强度、排名、上涨比例、涨停数、成交额变化和日内排名变化。主键包含行业与事件时间。

### `market_daily_summaries`

盘后固化单日汇总、相对 5 日/20 日基线、分析结论、限制说明和报告路径。关键历史表只追加或幂等更新同一分析版本。

## 5. 今日大盘实时分析

### 指标

- 上证指数、深证成指、创业板指、沪深 300、中证 1000 的涨幅、日内高低、相对 MA20、短期趋势。
- 全市场上涨/下跌/平盘家数、上涨比例、涨跌幅中位数、创新高/新低数量。
- 涨停、炸板、跌停数量，炸板率、最高连板和昨日涨停晋级率。
- 全市场成交额、相同时间点可比量能、预计全天成交额与 5 日均值比。
- 行业涨幅排名、行业上涨比例、涨停扩散和日内排名变化。
- 市场波动率、指数振幅、市场宽度背离、数据覆盖率和新鲜度。

### 可解释输出

分析器按配置权重生成：

- `RISK_ON / NEUTRAL / RISK_OFF / HALT`。
- 趋势、宽度、量能、情绪、行业扩散五个分项及总分。
- 3–6 条确定性结论，例如“指数上涨但上涨家数不足 40%，存在权重股拉动背离”。
- 明确风险提示、数据截止时间、数据源和是否允许尾盘策略继续评估。

叙述由规则模板生成，不调用大语言模型，不把新闻情绪直接变成交易指令。

### 运行方式

新增 CLI：

```powershell
python -m quant_system market-realtime
python -m quant_system market-realtime --as-of latest
python -m quant_system market-realtime --force-window  # 仅 Paper 人工验收
```

Windows 任务计划按批处理启动后退出。默认在交易时段每 10 分钟采集，另保留 09:35、11:25、13:30、14:20、14:45 五个关键检查点；频率、时段和迟到窗口全部放入 `config/schedule.yaml`。Web 刷新只读数据库，不在浏览器请求中抓全市场行情。

## 6. 盘后分析

新增 CLI：

```powershell
python -m quant_system market-eod
python -m quant_system market-eod --date latest
```

盘后任务完成：

1. 校验 15:00 收盘数据和全市场覆盖率。
2. 对比上一交易日、5 日和 20 日基线。
3. 复盘指数表现、市场宽度、量能、行业轮动和涨停生态。
4. 关联当日候选、信号、委托、成交、风控和账户权益。
5. 生成 `reports/YYYY-MM-DD/market_review.html`、`market_review.json`、`market_intraday.csv`、`sector_rotation.csv`。
6. 将摘要嵌入现有量化日报，不覆盖原候选和交易流水文件。

## 7. 管理看板改造

新增两个只读导航页：

- **今日大盘**：五大指数、市场宽度、成交额、涨跌停情绪、行业排名、日内分析时间线、数据新鲜度和风险状态。
- **盘后分析**：当日结论、5/20 日比较、行业轮动、涨停生态、策略执行复盘和下一交易日观察项。

所有卡片显示“数据截止时间 + 来源 + 覆盖率”。非交易日、盘前、午休和盘后使用不同状态文案，禁止把昨日缓存显示为今日实时行情。

## 8. 风控和失败策略

- 交易时段全市场快照覆盖率低于 95%、核心指数不足 5/5 或源端时间延迟超过 120 秒时，分析状态为 `HALT`，不输出看多/看空结论。
- AKShare 失败后切腾讯；行业外部接口失败后使用本地聚合；所有源失败则写 `data_quality_events` 并通知。
- 盘中分析只使用 `event_time <= as_of_time` 的记录；盘后数据不得回填到先前实时分析版本。
- 同一 `(trade_date, as_of_bucket, analysis_version)` 幂等，不重复插入相同结果。
- 实时分析不直接下单，只向现有信号任务提供可审计的 MarketRegime 输入。

## 9. 测试与验收门禁

### 单元与集成测试

- 指数、市场宽度、炸板率、量能同比和行业排名的确定性 fixture 测试。
- 盘前缓存、午休、收盘后、跨日、源端时钟倒退和缺字段测试。
- AKShare 超时、腾讯部分返回、双源不一致、覆盖不足和所有源失败测试。
- 数据库迁移、幂等重跑、并发文件锁、Web API 和报告文件测试。
- 复用 MarketRegime 时不引入未来数据的边界测试。

### 0.3 发布必须同时满足

1. 交易时段核心指数覆盖 5/5，全市场有效股票覆盖至少 95%。
2. 最新实时分析源端延迟不超过 120 秒；不足时必须 HALT。
3. 同一天重复运行不产生重复分析记录。
4. 至少完成一个真实交易日 09:30–15:00 的连续采集验收。
5. 15:10 盘后报告可生成 HTML/JSON/CSV，并能从看板打开。
6. AKShare 故障注入下腾讯降级成功；全部源失败时不生成错误结论。
7. Pytest、Ruff、Black、MyPy、SQLite integrity 和 Paper smoke 全部通过。
8. 基础安装和全部验收固定使用 PaperBroker，不要求券商账户或付费数据；通用实盘扩展不会被 smoke-test 调用。

## 10. 实施优先级

| 优先级 | 交付 | 完成定义 |
|---|---|---|
| P0 | 迁移 003、标准化指数/市场快照、质量门 | 能可靠保存一个时点并拒绝过期数据 |
| P0 | 实时分析器、CLI、任务锁和 Windows 调度 | 可重复批处理，今日大盘页面读到最新分析 |
| P1 | 盘后分析器和市场复盘报告 | 收盘后生成完整 HTML/JSON/CSV |
| P1 | 行业轮动、涨停情绪、5/20 日基线 | 指标可解释且有 fixture 与故障测试 |
| P2 | 可选 mootdx 适配器、日内同时间量能基线 | 不影响基础安装，缺失时自动降级 |

开发顺序为：数据库与数据契约 → 实时引擎 → 看板 → 盘后引擎与报告 → 调度与故障注入 → 真实交易日验收。每一阶段保持 Paper 模式可运行。
