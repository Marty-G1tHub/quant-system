# Changelog

## Unreleased - 0.4.0 development

### 2026-11～12 第二轮历史、双策略与仓库迁移（分支 grokbot/improve-0.4）
- **第二轮 hist2010 / universe2010**：在第一轮（约 2023-10-09～2026-10-27）之后，将日线、股票池、指数等主体覆盖延伸至 **2010-01-04～2026-10-27**。ST=ftshare 区间与新浪曾用名一致，停牌=两源日线或 ftshare 停牌名单，其余标未知。冻结前盘点：主库 51 表，`daily_bars` 约 1,402 万行；`minute_bars` 为空。详见 `reports/audit/v0.4.0-dev/BACKFILL_PROGRESS_2026-10.md`、`DATA_GAP_AUDIT_2026-10.md`。
- **迁移 013 / 014**：新增 `daily_price_limits`（涨跌停价）与 `security_code_changes`（代码变更）；与既有 012 公司行为一起，schema 现为 **001–014**。
- **双策略**：在默认 `tail_limit_relay_v1` 旁增加 `chip_absorption_tail_v1`（`config/app.yaml` 的 `strategy_id` 切换，配置 `config/strategy_chip_absorption.yaml`）。研究说明见 `docs/research/CHIP_ABSORPTION_TAIL_2026-11-02.md`。**尚未回测**。
- **incr_20261105 未完成**：2026-11-05 尝试把主库从 2026-10-28 补到当时已收盘日，validate 干跑后中断，主库仍停在 2026-10-27。状态与脚本见 `reports/audit/incr_20261105/STATUS.md`、`scripts/incr_20261105/`。其后项目冻结，未获明确恢复前不做补数/回测/策略实盘改动。
- **2026-12-03 冷启动交接补齐**：新增 [docs/HANDOFF.md](docs/HANDOFF.md)（场景 A 复用本机主库 / 场景 B 从零建库、例行子项完成情况、备份 sha256、无法入库边界）；归档 ftshare 注册调研与对标 Page 快照；将 `rebuild_hist2010.py` 收拢为可配置脚本；在 AGENTS.md 写明时间线、分钟线不晋级结论、申万行业时点不写库、双策略设计边界。
- **测试夹具**：`tests/unit/test_backtest_engine.py` 的 `_strategy()` 补上 `name: tail_limit_relay_v1`，与双策略注册表（未知名称不静默回退）对齐；不改策略计算逻辑。
- **2026-12-03 迁入 GitHub 私有仓库 `Marty-G1tHub/quant-system`**：新增 [AGENTS.md](AGENTS.md)；同步 README / SYSTEM / ARCHITECTURE / 本 Changelog；脚本默认路径改为 `QUANT_WORKSPACE_ROOT`（未设置时为仓库上一级，本机兼容原 `/workspace/stock-bot` 布局）；收拢交接文档与增量脚本副本。主库、staging、备份、venv、密钥仍不入库。默认分支 `grokbot/improve-0.4`，`master` 保留为 0.3.10 基线。


### 2026-10 对标改进（分支 grokbot/improve-0.4，详见 reports/audit/v0.4.0-dev/RESEARCH_AND_CHANGES_2026-10.md）
- **规则修正**：主板 ST 涨跌幅自 2026-07-06 起由 5% 改为 10%（上证发〔2026〕41号，可配置 `main_st_ratio_after_reform` / `main_st_reform_date`）；689 开头的科创板 CDR 归入科创板 20%；ST 识别改为名称前缀匹配，避免名称含 ST 字样的误判。
- **成交量单位**：腾讯行情主板/创业板为"手"、科创板为"股"，统一换算为"股"；新增 `normalize_volume_to_shares` 自校准（amount/(volume×price)≈100 判为手）与只读体检 `scripts/audit_daily_bars.py`。历史 18,050 行"手"口径行已于 2026-10-28 写库前备份后迁移为"股"（复跑 0 行）。
- **风控**：单日亏损/回撤熔断只拦买入，不再拦截止损卖出；卖出不受"最低委托金额"限制；允许一次性清仓零股（数量==可卖数量），买入门槛不变。
- **回测 DAILY_PROXY**：停牌/零成交不成交（买卖均是）；按上一交易日成交量×参与率(默认 5%，`participation_rate`)限制单笔数量，卖出支持部分成交并按比例分摊买入费用，输出 `capacity_limited.csv`；日内买入额/成交额累计后接入风控；修正年化期数少算 1 天。
- **统计可信度**：新增 `backtest/stats.py`（Wilson 区间、PSR、DSR、最小样本长度、样本量告警），metrics.json 增加 `win_rate_ci95` / `probabilistic_sharpe_ratio` / `sample_warnings`。
- **订单状态机**：已报/已确认/撤单中可进入 RECONCILIATION_ERROR，补 ACKNOWLEDGED→CANCELLED，新增状态表不变量测试。
- **工程**：`FileLock` 的 Windows ctypes 改为惰性导入，Linux 下可直接跑测试；network 测试默认跳过（`--run-network` / `QUANT_RUN_NETWORK=1` 启用）；新增 ubuntu+windows CI；忽略 `.pytest_quant_test/`、`data/research_ws/`。
- **数据补全（详见 reports/audit/v0.4.0-dev/DATA_BACKFILL_2026-10.md）**：新浪+腾讯两源交叉、ftshare/库内既有行第三源反证，只写两源一致数据。daily_bars 62,487→3,999,965（5,683 只，2023-10-09~2026-10-27）、index_bars +3,943（修 6 行污染/手口径）、HFQ 因子 +14,085、universe_daily +3,643,111、stock_basic +374、trade_calendar +196；成交额/换手率两源不一致置空，状态未知标 unknown。写前备份 sha256 校验；新增 scripts/backfill_* 与 backfill_post_checks.py。
- **ST 硬规则（Marty 2026-10-29）**：`exclude_st` 默认 true（strategy/risk/paper 三处）。ST、*ST、名称含"退"、退市整理期都算 ST，**状态未知也按 ST 处理**。在策略选股、RiskEngine 下单前（查 universe_daily 时点行→stock_basic）、PaperBroker 下单校验、回测信号日与 D+1 成交日各拦一次，只拦买入；持仓变 ST 后可以卖、不能加仓。新增 `strategy/st_rule.py`。
- **回测接入时点股票池（PIT）**：DAILY_PROXY 回测从 universe_daily 读取当日在市、停牌、ST 状态，包括已退市股票。行缺失、ST 未知、停牌状态未知都排除并计数；整日缺池时不选股（fail-closed）。`point_in_time_universe` 和 `survivorship_bias` 改为按真实覆盖率计算，并输出 `pit_*` 计数。不传 universe 时仍如实标 false/true。新增 `backtest/pit_universe.py`。
- **除权除息调整持仓**：新增迁移 012（`corporate_action_events` 事件表、`corporate_action_applications` 模拟盘入账台账）与 `data/corporate_actions.py`。只有两源一致（status=CONFIRMED）的事件才调整：送转按 floor 增加股数（零碎股舍去并记录），现金红利扣差别化红利税（≤1 月 20%、1 月~1 年 10%、>1 年 0；送股按面值计税）后进现金，总成本扣减到账现金；未确认事件只告警。DAILY_PROXY 回测在除权日开盘前处理，用除权参考价算涨跌停，输出 `corporate_actions_applied.csv` / `corporate_action_warnings.csv` 与 `corporate_action_*` 计数；PaperBroker `apply_corporate_actions()` 幂等入账（sync_account 开头自动调用），未确认写 data_quality_events。事件表要等两源确认数据写库后才生效。
- **ftshare 接入（带 key）**：`scripts/ftshare_client.py`（从环境变量或 600 权限文件读 key，日志 URL/header 脱敏，串行 1 次/秒，429 退避）与 `scripts/ftshare_fetch.py`（ST 历史、停牌、涨跌停价、涨停池、申万行业历史、分红、代码变更 → staging）。ftshare 只算一个来源。
- 测试（除权除息）：324 passed / 2 skipped；ruff 通过。
- 测试（ST+PIT）：311 passed / 2 skipped；ruff 通过。
- 测试（补数后）：284 passed / 2 skipped；ruff 通过；doctor exit 0；DAILY_PROXY 回测 exit 0。
- 测试：Linux 下 279 passed / 2 skipped（改进前 Linux 无法收集运行）；ruff check 通过。

### 文档与环境
- docs 精简为 7 份必读 + 索引；历史全文在 reports/audit/；根 README 改为快速入口。
- 2026-08-11：损坏 Codex 基座 .venv 用本机 Python 3.12 重建；启动脚本增加 venv 探活。
- 第一性清理：删除旧库副本（约 10 份）、历史日报/回测产物、过期日志、provider 缓存、0.1 作废回测数据与旧扫描转储。工作库 `data/quant_system.db` 保留。磁盘只留 `backups/quant_system_2026-08-11_151503.db`。审计结论文档保留。

### 审计与执行一致性
- 第三轮：历史 generate_signals 不写 live loss_pause_until；连亏/胜率/max_holdings 按 as_of；evaluate_order 支持 trade_date/quote_price；INTRADAY 分配器对齐 risk 最低下单额；日线回测传入 market_value/持仓数；看板任意进行中任务 409 互斥。
- 第二轮：Replay T+1 全持仓按日解锁；日终 cancel_all；execute_buy 对齐 snapshot_trade_date；fills 只计真实成交；INTRADAY input_symbols 用 VALID 分钟标的。
- 全项：INTRADAY 跨日单账户；写 backtest_runs；历史信号 quote_date；当日无 PIT 自动写观察日（失败 fail-closed）；run-job 补齐 flag；删回测先库后目录。
- Bug：空 IN ()、smoke PIT/force_neutral、回测详情超 50 条、坏 metrics_json、PIT 回填闭包。

### 数据 / PIT / 分钟
- 清理不可信分钟（staging 3938 等）；CLEANUP_UNTRUSTED_MINUTE.json。PIT/日线/Paper 未动。
- promote-minute-data：默认拒 FETCH_TIME_NOT_ORIGINAL；--allow-untrusted-receive 仅研究。
- 3 个月全市场 PIT：约 2026-05-05～08-05、65 开市日、约 5.2k 标的、约 33.8 万行 baostock_membership_status_v1；backfill_universe_3m.py。
- universe_daily 门禁接入 TailLimit；backfill-universe-pit（BaoStock 成员+ST/停牌）；观察日 update-universe-pit。
- 冻结 INTRADAY：intraday_replay + ReplayManifest + 关网；entry_decision TailLimit 14:25→14:30；无 VALID fail-closed 不降级 DAILY_PROXY。

### 0.4 基建（仍不宣称正式解锁）
- GPT 审计落地：011 PIT 表、ReplayManifest、可见性、EXTERNAL_BENCHMARK；entry_signal_hash 仅 fixture。
- 黄金进场样本；probe-apis→reports/link_speed/；分钟对象/FillModel/ReplayBroker/覆盖门；新浪 5m→staging。
- Paper/Replay 不利 tick 取整与预占；DAILY_PROXY/INTRADAY_REALISTIC 模式隔离；Allocator；007 订单事件；ExitEngine（默认关）；Kill 三分；包版本保持 0.3.10。

## 0.3.10 - 2026-08-02

- 新增网页区间回测工作台、持久化回测记录、资金曲线和逐笔持仓收益展示。
- 新增 `reset-paper --confirm RESET-PAPER`，在线备份后安全清空 Paper 交易账本并恢复 100 万元初始资金。
- 回测继续使用无穿越日线代理：D 日收盘后选股、D+1 开盘入场、最早 D+2 开盘退出。

## 0.3.9 - 2026-08-02

- 补齐 Trading Copilot 的复盘审计闭环：用原认知日之后首个完整交易日统一口径评估可证伪情景，输出 `SUPPORTED`、`INVALIDATED` 或 `INCONCLUSIVE`。
- 自动反馈只追加到 `copilot_feedback`，保存评估版本、观测交易日、原始变化量、经验、结果哈希和唯一约束；原认知输入哈希、证据和报告不会被未来数据回写。
- 新增 `python -m quant_system copilot-review --date latest`，每日 `eod` 自动校准所有已满足后验窗口且尚未复盘的认知记录。
- 管理看板新增“后验复盘与假设校准”区域和安全白名单按钮；反馈仍固定执行权限 `NONE`，不会创建信号、订单或成交。

## 0.3.8 - 2026-08-02

- 按六层 AI Trading 思路新增只读 Trading Copilot：从已通过质量门的市场分析、行业轮动、账户状态和近期市场记忆生成结构化证据与可证伪情景。
- Copilot 数据库硬约束为 `advisory_only=1`、`execution_authority=NONE`、`requires_human_confirmation=1`；认知层不能生成、提交或修改委托，确定性策略、风控、账户权限和 Broker 仍掌握执行权。
- 新增 `copilot_reasoning_runs`、`intelligence_evidence`、`copilot_feedback`，保存输入哈希、配置哈希、来源、可信度、确认条件、失效条件、限制和报告路径。
- 新增 `python -m quant_system copilot --date YYYY-MM-DD`、每日复盘自动认知循环、白名单看板按钮和“认知 Copilot”页面。
- 2026-07-31 首次认知报告使用 6 类证据、3 个市场情景，状态 `OPPORTUNITY_WATCH`，执行权限 `NONE`。

## 0.3.7 - 2026-08-02

- 盘后分析在保存市场快照的同时，将已验证的非停牌收盘 OHLCV 幂等写入不复权 `daily_bars`，并将核心指数收盘行情幂等写入 `index_bars`，修复盘后快照完整但日线缺失的问题。
- 补齐 2026-07-31 的沪深 A 股收盘快照、核心指数历史、行业轮动和盘后报告；重算后股票覆盖率 100%、核心指数 5/5，数据质量为 GOOD。
- 新增盘后日线持久化集成测试，验证重复执行不会产生重复股票或指数日线。

## 0.3.6 - 2026-07-29

- 修复“今日大盘”在收盘后仍把上午 10:04 快照显示为当前行情的问题；实时分析与快照按 `market_snapshot_id` 成对读取，已完成交易日自动使用 15:00 盘后汇总，跨午夜、周末和节假日也不会退回上午快照。
- 即使当天没有任何盘中 REALTIME 快照，只要盘后 EOD 完整，今日大盘页也会自动显示盘后汇总，不再显示“无数据”。
- 桌面快捷方式默认名称改为 `A股尾盘选股系统.lnk`，避免与本机已有、指向其他量化引擎的 `量化.lnk` 混淆；Windows PowerShell 5.1 启动链和周末安全路径已实机复验。
- 删除盘中累计成交额与前一日全天成交额直接比较的错误口径；只有具备同口径 5 日基线时才显示预计全天量能变化，否则显示基线不足。
- 新增沪深 A 股平均涨跌幅，明确样本范围为沪深在市股票，不再把 5202 只沪深样本称为“全市场”。
- 修复腾讯无涨跌停阶段的 `-1` 哨兵值误判，并使用实时证券名称辅助本地规则；一档价差不再误计为封于涨跌停价。
- 涨跌停卡片明确为逐股价格状态口径，提示它与资讯商公开涨跌停池的纳入规则可能不同。

## 0.3.5 - 2026-07-29

- 修复桌面快捷方式在 Windows PowerShell 5.1 下因无 BOM 中文源码解析失败而静默退出；启动链路改为 ASCII 安全，网页在健康检查通过后立即打开，Python stderr 按真实退出码记录。
- 纠正 0.3.4 对“取消 QMT”的范围理解：QMT/xtquant 专属实现继续移除，但恢复通用实盘配置、外部 Broker 扩展点、启动脚本、Doctor 检查和文档入口。
- 新增 `ExternalLiveBroker` 延迟加载网关；真实适配器必须是独立安装的 `Broker` 工厂，未配置或类型不符时失败关闭，不虚构通达信委托 API。
- 实盘买入需要模式、应用开关、适配器开关、环境确认、账户一致、确认锁、客户端进程和 KILL_SWITCH 八类检查同时通过；卖出保留熔断下的必要平仓通道。
- 明确 mootdx/通达信公开 TCP 是行情能力，不是券商委托能力；未来实盘必须对接具体券商正式授权接口并专项验收。
- 管理看板继续只开放 Paper 交易按钮；默认安装、smoke-test 和全部自动验收不会访问真实账户。

## 0.3.4 - 2026-07-29

- 修复 Windows PowerShell 5.1 将 Python stderr 日志误判为任务失败的问题，并按真实退出码返回；遗留锁会验证 PID，已死亡进程的 RUNNING 任务会保留证据后标记失败并自动恢复。
- 交易任务同时校验最早和最晚执行时间，禁止 09:25/14:30 之前提前执行。
- 新增配置驱动的交易规则表，覆盖 301 创业板、风险警示板块差异、新股无涨跌幅阶段、北交所首日和旧制首日 44%/36% 规则；连板特征改用逐股理论涨停价。
- 回测增加 120 个交易日预热，上市日龄改由交易日历计算；收益与交易统计仍从用户指定起始日开始。
- 指数、基础资料和板块查询统一执行 as-of 截止；持仓行情缺失或过期时禁止新增仓位。
- 数据源调用改为可终止的独立进程，超时后不会遗留后台请求；今日任务注册失败会回滚已创建任务。
- 当时按错误理解移除了 QMT/xtquant 及全部实盘入口；其中通用入口已由 0.3.5 恢复，QMT 专属实现仍保持移除。

## 0.3.3 - 2026-07-29

- 管理看板改为白色主视觉，统一轻量边框、留白和 A 股红涨绿跌配色。
- “今日大盘”和“盘后分析”的命令提示改为可执行按钮，并新增任务控制面板。
- 页面任务采用后端白名单、同源令牌和重复运行保护，拒绝任意命令与跨站触发。
- 页面交易操作只允许 PaperBroker，且不提供强制时间窗选项；实盘模式自动禁用。
- 增加任务运行状态、成功/失败反馈以及完成后自动刷新。
- 新增桌面快捷方式 `scripts/create_shortcut.ps1`：一键启动看板、按交易日建立当日剩余一次性任务，并在实时交易时段刷新大盘。
- 新增 `launch_quant_system.ps1`、`register_today_tasks.ps1` 和 `unregister_today_tasks.ps1`；普通用户使用 Interactive 任务令牌，管理员可使用 S4U，任务注册失败不再误报成功。

## 0.3.2 - 2026-07-29

- 清除尾盘实时信号的日线穿越风险：14:25 只读取上一已完成交易日的日线与指数数据，快照、行业映射、行业强度、市场状态、账户快照、信号、订单和成交均按 `as_of/event_time/fetched_at` 截断。
- 重写 `daily_proxy` 回测时序：D 日收盘后生成代理信号，D+1 开盘仅使用开盘时可见字段尝试买入，最早 D+2 开盘卖出；新增未来行追加、次日盘后字段扰动和时间戳注入测试。
- 数据落库增加日期窗口和可观察时间校验；拒绝未来快照、越界日线/指数/涨停池以及无法解析的源端事件时间，不再用当前时间掩盖无效时间戳。
- 修复 PaperBroker 并发查重、验资和入账非原子问题；订单在 `BEGIN IMMEDIATE` 事务内串行处理，模拟滑点以观察价计算且绝不穿越保护限价。
- 候选评分拒绝 `NaN/Inf` 关键价格、缺失事件时间和缺失数据源，防止异常数值绕过过滤。
- 本地管理看板增加 CSP、禁止嵌入、禁止 MIME 猜测、API 禁止缓存，并修复时间字段 HTML 转义。
- 回测 CLI 新增 `--start/--end`，输出实际样本范围、行数、股票数和工件目录；三个月无穿越代理回测为 61 个交易日、6,828 行、114 只股票、0 笔成交、3 条未成交。
- 123 项测试、Ruff、Black、MyPy、Bandit 高危扫描及锁定依赖 `pip-audit` 均通过；QMT 仍未专项验收并保持禁用，不进入 0.4。

## 0.3.1 - 2026-07-29

- 管理面板改为幂等隐藏后台进程，新增 PID/启动时间防误杀校验以及 `status_dashboard.ps1`、`stop_dashboard.ps1`。
- 运维脚本控制台文本改为 ASCII，兼容 Windows PowerShell 5.1 对无 BOM UTF-8 脚本的读取行为。
- 修复 `eod` 复用已存在盘后摘要时返回 `market_analysis: null`；现在返回完整质量、覆盖率、指数和报告信息。
- 不再复用 `is_complete=0` 的盘后摘要；失败关闭结果可在数据恢复后安全重建。
- 修复 `market_review.json` 内 `summary.report_path` 为空，与 SQLite/HTML 不一致的问题。
- AKShare 快照新增交易日与交易窗口安全门，禁止把盘外最近收盘缓存写成当日实时行情；夜间 API 探测改为显式跳过该项。
- 14:20/15:02 全市场快照改为腾讯带源端时间戳行情优先，按目标交易日和有效价格执行覆盖率质量门；失败后才降级 AKShare 并记录质量事件。
- 候选快照逐源执行日期/价格覆盖率校验，主源返回旧交易日缓存时可审计地切换备用源。
- `data.yaml` 的通用数据源顺序现已实际接入 ProviderManager，未知数据源在配置加载时拒绝；非实时参考数据增加短 TTL JSON 本地缓存，实时行情禁止缓存降级。
- SQLite 迁移 SQL 与 `schema_migrations` 版本登记合并到同一事务，消除极端中断后的半登记状态。
- 不注册或修改 Windows 任务计划；Paper 与实盘安全配置保持不变。

## 0.3.0 - 2026-07-28

- 新增“今日大盘”实时分析：腾讯五大指数、全市场股票快照、市场宽度、量能、涨跌停情绪、本地行业扩散及可解释五分项评分。
- 新增“盘后分析”：固化每日市场摘要、行业轮动、5/20 日历史基线、HTML/JSON/CSV 复盘工件，并关联候选、信号、委托、成交和风控流水。
- 新增 SQLite schema v3 四张市场分析表，分析与时点数据使用唯一键 UPSERT，保留日内历史且支持重复任务安全执行。
- 新增 `market-realtime` 与 `market-eod` CLI、Windows 交易时段每 10 分钟独立触发任务，以及管理看板“今日大盘”“盘后分析”页面。
- 腾讯适配器新增显式交易所前缀的五大指数接口和覆盖率驱动的全市场批量接口；5/5 指数、95% 股票覆盖率和 120 秒时滞质量门失败时强制 `HALT`。
- QMT 继续保持未启用；`LIVE_TRADING=false` 与 PaperBroker 默认安全策略不变。

## 0.2.0 - 2026-07-28

- 新增 BaoStock 全市场证监会行业映射，5,202 只在市股票实测覆盖率 100%，并保留申万分类文件备用适配。
- 新增腾讯全市场行情本地行业聚合，以成分股涨跌幅中位数计算 77 个有效行业的强度、涨跌家数、涨停家数和行情覆盖率；东财行业板块降级为可选增强源。
- 修复 BaoStock 基础信息把指数、基金误标为股票的问题；旧记录保留并改标为 `non_stock/inactive`。
- 修复 BaoStock `000001` 被误取为深市股票而非上证指数的问题。
- 新增行业映射/行业行情新鲜度质量门、缓存降级、专用全量查询超时和 SQLite schema v2。
- 修复盘前涨停池可能把源端缓存误标为当日数据的问题；盘前 smoke/API 探测自动选择上一交易日。
- 实测东财行业接口断连时参考数据任务仍成功；smoke 执行只消费本次信号 ID，缺失买入快照时显式风控拒绝；58 项测试与 Ruff、Black、MyPy 全部通过。
- 统一版本单一来源为 `0.2.0`；FastAPI、健康接口和管理看板不再使用独立硬编码版本。
- 新增 0.2 技术审计证据与报告工件，以及以“今日大盘实时分析、盘后分析”为核心的 0.3 开发计划。

## 0.1.1 - 2026-07-27

- 修复调度任务连字符/下划线不一致导致的买卖最晚时间旁路；关键窗口缺失或无效时默认拒绝。
- 重写日线代理回测为 T+1 事件驱动组合账本，按交易日计算净值、年化、Sharpe 和回撤，并输出未成交与风控拒绝。
- 将 `broker.mode` 接入 Broker 工厂；Paper/QMT 配置冲突立即失败，QMT 保持延迟导入和多重实盘安全门。
- 接入单票/总仓位、持仓数量、日新增、日成交额、日亏损、最大回撤、追价、滑点和可卖数量风控。
- 新增股票基础信息、指数、行业及映射更新任务和全市场历史分批更新；关键维表不完整时信号进入 HALT。
- 修复 Doctor 的 MiniQMT 进程误判、非交易日任务状态和数据接口超时；API 探测结果按哈希归档。

## 0.1.0 - 2026-07-22

- 首次可运行版本：公开数据、SQLite、特征、信号、PaperBroker、回测、报告、Doctor、Windows 任务计划和可选 QMT 适配器。
- 数据接口实测基于 AKShare 1.18.74 与 BaoStock 0.9.3。
