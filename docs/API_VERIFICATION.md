# 免费数据接口实测记录

> **维护规则**：结论与哈希留在本文。2026-09 整理后，`runtime/api_probes/` 旧 JSON 已从磁盘删除，下文路径仅作历史记录。限制见 [DATA.md](DATA.md)。

## 2026-08-05 历史 PIT 免费源选型（设计结论，非本机新探测）

用于 `backfill-universe-pit` 的免费源优先级（准确 > 覆盖）：

| 用途 | 选定源 | 接口 | 备注 |
|---|---|---|---|
| 在市成员（含退市） | BaoStock | `query_stock_basic` → ipoDate/outDate/status | 优于“仅当前 active 列表”倒填 |
| 当日 ST | BaoStock 日线 | `isST` | 经 `get_daily_status_flags` |
| 当日停牌 | BaoStock 日线 | `tradestatus`（0=停牌） | 同上 |
| 行业历史 | BaoStock industry(date) | 可选增强 | 分类偏静态，不单独宣称完整成分史 |
| 指数历史成分 | 未选 | — | 全 A 池不应用指数成分冒充 |

新浪/腾讯不提供可追溯全 A 成员历史；AKShare 指数成分多为最新或有限历史，**不作为本阶段 PIT 主源**。

## 2026-08-04 链路质量测速报告（自动归档）

执行：`python -m quant_system probe-apis`。每个端点现记录 `elapsed_ms`，并自动写入：

- `reports/link_speed/{run_id}/speed_report.html|json|latency_chart.png|history_trend.png`
- `reports/link_speed/latest/`
- `reports/link_speed/history.jsonl`、`history_trend.png`

### 第 1 次（`2026-08-04T181305_0800_cf25d6fbce15`）

| Provider | 结果 | 备注 |
|---|---|---|
| BaoStock | 全部成功 | 最慢 `get_sector_mapping` ≈ 37.9 s |
| 腾讯 | 全部成功 | 快照/指数约 0.18–0.19 s |
| AKShare | 失败 | 当时 `mini-racer` 安装残缺，`import akshare` 失败 |

汇总：success 9 / fail 5 / skip 1，成功率 60%，总耗时 62.8 s。

### 第 2 次（`2026-08-04T225420_0800_92bc46b93c40`，修复 mini-racer 后）

| Provider | 结果 | 备注 |
|---|---|---|
| BaoStock | 全部成功 | 最慢 `get_sector_mapping` ≈ 58.4 s（5203 行） |
| 腾讯 | 全部成功 | 快照/指数约 0.19–0.20 s |
| AKShare | 部分成功 | health/日历/涨停池成功；`get_daily_bars` 与 `get_sector_strength` 远端 `RemoteDisconnected` |

汇总：success 12 / fail 2 / skip 1，成功率 **80%**，总耗时 83.2 s。  
`mini-racer==0.14.1` 已强制重装并通过 `from py_mini_racer import MiniRacer`。

测速归档约定见 [DATA.md](DATA.md) 第 3 节。

## 2026-08-04 分钟行情专项复验（0.4 第三阶段）

本次只做最小探测，没有批量请求，也没有使用任何证券账户。结论是：当前本机网络下尚无通过生产门禁的免费历史分钟 OHLCV 数据源，因此 `INTRADAY_REALISTIC` 继续 fail-closed，绝不自动降级为 `DAILY_PROXY`。

| 数据源 | 实际调用 | 参数与本机签名 | 实际结果 | 当前处理 |
|---|---|---|---|---|
| AKShare 1.18.74 / 东方财富底层 | `stock_zh_a_hist_min_em()` | 本机签名：`symbol,start_date,end_date,period,adjust`；`period` 文档可选 1/5/15/30/60 分钟 | 对 `000001`、最近两日、1 分钟、原始价发起一次请求，源端以 `RemoteDisconnected` 主动断开；没有收到 DataFrame，因此本次不能声称任何实际返回字段 | 不作为唯一分钟源；错误必须上抛，不能用日线代替 |
| mootdx 0.11.7 / 通达信 TCP | `Quotes.factory(...).bars(symbol,frequency=8,offset=...)` | `frequency=8` 为 1 分钟；探测十个候选 TCP 7709 服务器 | 十个地址均可完成 TCP 握手，但行情协议调用全部返回 `TdxFunctionCallError`，没有收到 OHLCV；仅为探测临时安装，随后已从项目虚拟环境卸载 | 暂不加入 requirements 和生产 Provider；待重新发现并验证有效服务器后再接入 |
| 腾讯行情 | `TencentProvider.get_market_snapshot()` | 指定股票列表，返回带源端 `event_time` 的累计快照 | 已在既有复验中稳定返回；它是时点快照，不是可回补三个月的完整分钟 K 线 | 继续用于盘中快照和从今天起逐次积累，不伪装成历史分钟线 |
| 新浪财经 | `CN_MarketDataService.getKLineData` / `SinaMinuteProvider.get_minute_bars()` | `symbol=sh600000,scale=5,ma=no,datalen=1970` | 2026-08-04 实测返回 `day,open,high,low,close,volume,amount`；1,969 根、42 个交易日，最早 2026-06-05 11:05，最新 2026-08-04 11:05；包含 14:25/14:30，不含 09:25 | 作为近期分钟 OHLCV 受限源；只写 `RAW_UNVALIDATED` 暂存表，不能直接用于交易或真实模式回测 |

无需账号/Cookie/API Key（未启用的 i问财除外，与基础行情无关）。分钟表保存 event_time/receive_time、原始价、涨跌停、停牌、校验状态与源哈希；覆盖门要求同标的同日具备 14:25 决策、14:30 后执行、次日退出点，否则终止真实分钟回测。

新浪：时间为 K 线结束时刻；14:30 单最早用 14:35 栏；无源端发布时间→`FETCH_TIME_NOT_ORIGINAL`；深度约 42 交易日；无独立 09:25 → **不单独解锁** INTRADAY。

基线探测：2026-07-22；Win11；Py3.12.13；AKShare 1.18.74；BaoStock 00.9.30；`probe-apis`→`runtime/api_probe.json`。缺字段抛 `DataQualityError`，不静默空表。

| 数据源 | 函数 | 用途/参数 | 实际字段（节选） | 时效 | 失败备用 |
|---|---|---|---|---|---|
| AKShare | `tool_trade_date_hist_sina()` | 交易日历，无参数 | `trade_date`；8797 行 | 历史/盘后 | BaoStock `query_trade_dates` |
| AKShare | `stock_zh_a_spot_em()` | 全 A 股快照，无参数 | 序号、代码、名称、最新价、涨跌幅、成交量、成交额、振幅、最高、最低、今开、昨收、量比、换手率、市盈率-动态、市净率、总市值、流通市值 | 仅交易窗口内备用；返回字段没有源端时间戳，盘外拒绝冒充实时 | 腾讯逐股批量行情为主源；两者均失败则 HALT |
| AKShare | `stock_zh_a_hist(symbol,period,start_date,end_date,adjust)` | 个股日线 | 日期、股票代码、开盘、收盘、最高、最低、成交量、成交额、振幅、涨跌幅、涨跌额、换手率 | 历史/盘后；测试 15 行 | BaoStock 日线 |
| AKShare | `stock_zt_pool_em(date)` | 当日涨停池，`YYYYMMDD` | 序号、代码、名称、涨跌幅、最新价、成交额、流通市值、总市值、换手率、封板资金、首次封板时间、最后封板时间、炸板次数、涨停统计、连板数、所属行业；测试 47 行 | 盘中/盘后 | 快照按本地交易规则筛选，但降级结果需标记 |
| AKShare | `stock_board_industry_name_em()` | 东财行业强度增强 | 排名、板块名称、板块代码、最新价、涨跌额、涨跌幅、总市值、换手率、上涨家数、下跌家数、领涨股票 | 盘中/源端延时 | BaoStock 行业映射 + 腾讯个股行情本地聚合；增强失败只告警 |
| BaoStock | `query_trade_dates(start_date,end_date)` | 交易日历 | `calendar_date,is_trading_day`；测试 21 行 | 历史 | AKShare 主源 |
| BaoStock | `query_stock_basic(code)` | 股票基础信息 | `code,code_name,ipoDate,outDate,type,status`；测试 1 行 | 日级 | AKShare 股票列表（上市日可能缺失） |
| BaoStock | `query_stock_industry(code,date)` | 当前股票行业归属 | `updateDate,code,code_name,industry,industryClassification`；2026-07-28 实测 5,202 条有效在市股票映射 | 日级/静态分类 | AKShare 申万行业分类文件；两者失败时使用已验证本地缓存，否则 HALT |
| BaoStock | `query_history_k_data_plus(code,fields,start_date,end_date,frequency,adjustflag)` | 日线备用 | `date,code,open,high,low,close,preclose,volume,amount,adjustflag,turn,tradestatus,pctChg,isST`；测试 15 行 | 历史/盘后 | AKShare 主源 |
| 腾讯行情 | `GET https://qt.gtimg.cn/q=sz002208,...` | 指定代码快照，市场前缀加 6 位代码；每批最多 60 只 | `~` 分隔：名称、代码、最新价、昨收、今开、成交量、行情时间、涨跌幅、最高、最低、成交额、换手率等；2026-07-26 实测 3/3 返回 | 盘中实时/休市时为最近收盘 | AKShare `stock_zh_a_spot_em()`；仅在已知候选代码时降级 |
| 腾讯行情 + 本地聚合 | `TencentProvider.get_sector_strength(mapping)` | 行业强度代理 | 行业代码、名称、成分涨跌幅中位数、上涨/下跌/涨停家数、成分数、行情覆盖率、聚合方法；实测 77 个有效行业 | 随个股行情时点 | 东财行业板块增强；覆盖不足则 HALT |

注意：BaoStock `login`/`logout` 成对匿名调用。AKShare 全市场快照约 68s、无源端时间戳→仅交易日 09:25–11:35 / 12:55–15:10 备用，其余跳过。东财涨停/行业须限速（默认≥0.5s）。腾讯 GB18030 + 源端时间戳，休市缓存不伪装实时；历史 smoke 用 `simulation_as_of`，永远 Paper。

## 2026-07-27 复验

原始证据：`runtime/api_probe.json`；归档：`runtime/api_probes/2026-07-27T225744_0800_7dccfb3fc818.json`；探测载荷 SHA-256：`7dccfb3fc818963751c1b9f135e69deaa982d789607d3832ecda30fcf4ab8291`。

- AKShare 1.18.74：交易日历与当日涨停池成功；全市场快照、个股日线和行业强度本次被远端断开，失败已原样归档。
- BaoStock 00.9.30：交易日历、个股日线成功，并在参考数据任务中成功提供 7,305 条证券基础记录及三大指数各 238 条历史数据。
- 腾讯行情：2/2 指定代码快照成功，源端时间戳为当日收盘后最近行情。
- 本段为 0.1.1 历史状态；0.2.0 已加入 BaoStock 行业映射和腾讯本地行业聚合，最新结论见下节。

## 2026-07-28 复验（v0.2.0）

原始证据：`runtime/api_probe.json`；归档：`runtime/api_probes/2026-07-28T001507_0800_50efe1568c1d.json`；探测载荷 SHA-256：`50efe1568c1daf35f19aff3ba65cd748cb62eba70d1e85533f919f7b31187a2d`。盘前运行，`market_data_date=2026-07-27`，没有把 7 月 28 日尚未开盘的数据标为当日数据。

- AKShare 1.18.74：交易日历和 2026-07-27 涨停池成功；全市场快照、个股日线、东财行业强度仍被远端断开，失败原样保留。
- BaoStock 00.9.30：匿名会话成功；股票基础信息 5,539 条，其中在市股票 5,202 条；有效行业映射 5,202 条；交易日历和个股日线成功。
- 腾讯行情：2/2 最小探测成功；真实参考数据任务对 5,202 只在市股票聚合出 77 个满足最小成分数的行业，行业内行情覆盖率最小值、平均值和最大值均为 100%。
- 真实故障注入来自本次自然发生的东财断连：`update-reference-data` 仍以 `SUCCESS` 结束，写入 5,202 条映射和 77 条本地行业强度；东财失败作为 `external_sector_enrichment` 警告写入 `data_quality_events`。
- 2026-07-27 涨停候选共 110 只，110 只具有行业映射且 110 只具有 `tencent_local_aggregate` 行业强度；行业质量门可通过。

## 2026-07-28 复验（v0.3.0 大盘分析接口）

实测函数与用途：

| 数据源 | Python 函数 | 输入 | 实际标准字段 | 时效与备用 |
|---|---|---|---|---|
| 腾讯行情 | `TencentProvider.get_market_index_snapshot()` | `sh000001, sz399001, sz399006, sh000300, sh000852` | `market_code,symbol,name,price,prev_close,open,high,low,volume,amount,pct_change,event_time,trade_date,data_source,fetched_at` | 源端时间戳实时/最近收盘；五大指数必须 5/5，失败时分析 HALT，不用历史日线冒充实时 |
| 腾讯行情 | `TencentProvider.get_market_snapshot(symbols)` | 本地 `stock_basic` 的 5,202 只在市股票；每批 60 只 | `symbol,name,price,prev_close,open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,is_suspended,event_time,trade_date,data_source,fetched_at` | 盘中源端时间戳；AKShare 全市场快照为备用，覆盖低于 95% 或盘中时滞超过 120 秒时 HALT |

09:10 盘前最小探测：五大指数 5/5 返回；全市场请求 5,202/5,202 返回，耗时 18.68 秒。返回记录同时包含上一交易日收盘时间和当日盘前更新时间，验证了适配器必须按 `trade_date` 与目标交易日过滤，不能把最近缓存统一改写成当天。接口无需账号、Cookie、验证码、证券账户或 API Key。完整盘中验收结果记录在 `reports/audit/v0.3/ACCEPTANCE.md`。

## 2026-07-29 复验（v0.3.1）

原始证据：`runtime/api_probe.json`；归档：`runtime/api_probes/2026-07-29T005411_0800_ddf4dd1a9ace.json`；探测载荷 SHA-256：`ddf4dd1a9ace6ad4c01641268a3b5b71592c45bca632fc0e0be23f22749505dd`。`market_data_date=2026-07-28`。

- AKShare 1.18.74：健康检查 8,797 行、日历 15 行、个股日线 14 行、涨停池 61 行、板块强度 496 行，全部成功。00:54 的实时快照按新安全规则显示 `skipped=true`，未把上一收盘缓存标成 7 月 29 日实时行情。
- BaoStock 00.9.30：匿名会话成功；日历 21 行、股票基础信息 5,539 行、有效行业映射 5,202 行、日线 14 行，全部成功。
- 腾讯行情：健康检查、2 只候选快照、5 只跨板块样本快照、五大指数 5/5 全部成功；源端日期均为 2026-07-28。
- 当前生产分工是腾讯负责带源端时间戳的实时行情，BaoStock 负责基础资料、行业映射及历史备用，AKShare 负责涨停池、板块增强和日线备用。任何单源都没有可用性 SLA，多源质量门是免费方案成立的必要条件。
- 14:20/15:02 全市场任务从 `stock_basic` 读取在市代码后调用腾讯批量行情，按目标交易日、正价格和最低 95% 覆盖率验收；腾讯失败才调用 AKShare。日历、基础资料和历史行情允许读取短 TTL 本地 JSON 缓存，实时快照明确禁止缓存。
- mootdx/通达信 TCP 行情可作为后续第四适配器，增强分钟线和行情冗余；在完成服务器探测、字段校验、超时和故障注入前，不替换当前已验收主链路。
