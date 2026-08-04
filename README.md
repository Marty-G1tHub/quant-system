# A 股低频自动量化交易系统

> 当前版本：0.3.10。管理面板新增“策略回测”：可选择开始/结束日期，运行选股、模拟买卖并查看每笔持仓收益。回测为 `daily_proxy=true`，不会修改 PaperBroker 模拟账户。

重置模拟账户前系统会自动备份数据库；此命令仅允许 PAPER 模式，并要求显式确认：

```powershell
.\.venv\Scripts\python.exe -m quant_system reset-paper --confirm RESET-PAPER
```

清理过期任务、历史交易报告和可重建开发缓存（脚本会先归档历史文件）：

```powershell
.\scripts\cleanup_workspace.ps1 -ConfirmCleanup CLEANUP-WORKSPACE-20260802
```

该清理脚本只允许在项目根目录执行，并保留行情数据库、数据缓存、虚拟环境、当前回测和数据库恢复备份。

Windows 10/11 本地批处理系统：AKShare 公开数据、BaoStock 静态基础/行业映射与历史备用、腾讯源端时间戳实时行情、SQLite/WAL、今日大盘与盘后分析、可解释尾盘涨停接力基线、PaperBroker、日线代理回测、HTML 报告和 Windows 任务计划。默认使用 PaperBroker；保留失败关闭的外部实盘适配器入口，QMT 专属实现已移除。策略仅用于工程验证，不承诺盈利。

当前版本：**0.3**（Python 包版本 `0.3.10`）。项目按 `0.1 → 0.2 → 0.3` 递增功能版本；兼容、安全和界面优化使用补丁号。完整规则见 [VERSIONING.md](docs/VERSIONING.md)，0.3 的设计与验收边界见 [ROADMAP_0.3.md](docs/ROADMAP_0.3.md)。

行业链路不再依赖东财单点：BaoStock 提供股票到证监会行业的静态映射，腾讯个股行情在本地聚合行业涨跌中位数、涨跌家数和涨停家数。东财行业板块只用于增强和交叉核验；它失败时会记录告警，但只要本地聚合覆盖率达标，系统仍可继续生成可审计评分。

## 从零安装（PowerShell）

本项目优先使用本机可用的稳定 Python；当前实测为 Python 3.12.13，支持范围为 3.12–3.13。

```powershell
cd C:\AI\量化-A股尾盘选股
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install.ps1
Copy-Item .env.example .env -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m quant_system init-db
.\.venv\Scripts\python.exe -m quant_system update-calendar
.\.venv\Scripts\python.exe -m quant_system probe-apis
.\.venv\Scripts\python.exe -m quant_system update-reference-data --force-window
.\.venv\Scripts\python.exe -m quant_system update-history
.\.venv\Scripts\python.exe -m quant_system doctor
```

## 端到端模拟验证

```powershell
.\.venv\Scripts\python.exe -m quant_system smoke-test --date latest
```

它会获取真实公开数据、写 SQLite、计算特征、生成候选/信号、执行 PaperBroker、生成成交（若公开行情及可交易性允许）和 HTML 报告，绝不连接真实账户。若严格过滤后没有合格标的，系统保持空仓，这是正确行为。

## 本地管理看板

```powershell
.\scripts\start_dashboard.ps1
.\scripts\status_dashboard.ps1
.\scripts\stop_dashboard.ps1
```

一键启动看板并按交易日建立当日剩余任务：

```powershell
.\scripts\create_shortcut.ps1
```

脚本会在桌面创建 `A股尾盘选股系统.lnk`。以后双击快捷方式即可启动本地看板；网页会在看板健康检查通过后立即打开，数据刷新和当日调度继续在隐藏启动器中处理。如果当天是交易日且早于配置的下午任务截止时间（默认 14:20），系统会更新交易日历、建立当日剩余的一次性 Windows 任务，并且只在当前处于实时交易时段时刷新实时行情。午休、盘前和盘后不会拿缓存冒充实时行情。已经错过的卖出/买入窗口不会盲目补单，具体时间窗仍由配置和任务本身再次校验。

普通用户创建的任务使用 `Interactive` 登录令牌，只在当前 Windows 用户登录时运行。若需要“未登录也运行”的 S4U 任务，请右键快捷方式选择“以管理员身份运行”一次，或在管理员 PowerShell 中运行 `scripts\launch_quant_system.ps1`；这不会改变模拟盘默认设置。查看当日任务可执行 `Get-ScheduledTask -TaskPath "\QuantSystem\"`，卸载由快捷方式创建的当日任务使用 `scripts\unregister_today_tasks.ps1`。

启动脚本会把看板作为隐藏后台进程运行并打开 `http://127.0.0.1:8765`；重复执行不会创建第二实例。状态文件位于 `runtime/dashboard.json`，标准输出和错误日志位于 `logs/dashboard_日期.log` 与 `logs/dashboard_error_日期.log`。看板直接读取本地 SQLite，提供“今日大盘”“盘后分析”、账户、选股、成交、风控、日志和白名单任务按钮。页面交易按钮只允许 PaperBroker；CLI 在显式实盘配置下可使用外部适配器，但仍受安全门、时间窗、T+1、数据质量和风险配置约束。服务不会监听局域网地址。端口和自动刷新周期可在 `config/app.yaml` 的 `web` 段修改。

日报请从看板顶部“打开日报”进入。不要把本地 `report.html` 文件路径直接交给应用内浏览器；正确入口是 `http://127.0.0.1:8765/report/YYYY-MM-DD`。完整操作流程见 [USER_GUIDE.md](docs/USER_GUIDE.md)。

最小回测与定时任务：

```powershell
.\.venv\Scripts\python.exe -m quant_system backtest
.\scripts\register_tasks.ps1
.\scripts\check_wake_timers.ps1
```

查看 `logs\`、`data\quant_system.db`、`reports\YYYY-MM-DD\report.html`。卸载任务计划不会删除数据：

```powershell
.\scripts\unregister_tasks.ps1 -Confirm:$false
```

## CLI

```text
python -m quant_system doctor
python -m quant_system init-db
python -m quant_system update-calendar
python -m quant_system update-history
python -m quant_system update-minute-data --symbols 600000,000001 --days 70
python -m quant_system update-snapshot
python -m quant_system update-reference-data
python -m quant_system market-realtime
python -m quant_system market-eod --date latest
python -m quant_system copilot --date 2026-07-31
python -m quant_system copilot-review --date latest
python -m quant_system generate-signals
python -m quant_system execute-buy
python -m quant_system plan-exits
python -m quant_system submit-exit-auction
python -m quant_system check-exit-auction
python -m quant_system fallback-exit
python -m quant_system execute-sell
python -m quant_system reconcile
python -m quant_system eod
python -m quant_system backtest
python -m quant_system report
python -m quant_system backup
python -m quant_system run-job --name JOB_NAME
python -m quant_system web --open
```

`copilot` 是只读交易认知助手：它从已通过质量门的本地结构化数据生成证据账本、可证伪市场假设、确认/失效条件和建议调用的规则。数据库硬约束固定 `advisory_only=true`、`execution_authority=NONE`、`requires_human_confirmation=true`，因此不能生成或发送委托。详见 [TRADING_COPILOT.md](docs/TRADING_COPILOT.md)。

卖出采用四阶段状态机：09:10 生成计划、09:15:30 提交集合竞价委托、09:25:05 查询结果、09:30:05 后对剩余数量执行有限次数兜底。`execute-sell` 只是按当前时刻分派合法阶段的兼容入口，不会补发已经错过的集合竞价单。交易命令同时执行配置中的最早和最晚时间窗口。`--force-window` 仅限人工 PaperBroker 验证。

## 交易模式

首次安装固定为 `broker.mode=paper`、`live_trading=false`。项目保留通用 `ExternalLiveBroker`、实盘配置、Doctor 检查、客户端启动脚本和确认锁，但不内置任何未经验证的券商委托实现。未来接入通达信或其他客户端时，必须使用具体券商正式授权的交易接口；mootdx/通达信行情 TCP 只能提供行情，不能冒充委托接口。完整接入和安全门见 [LIVE_TRADING_SETUP.md](docs/LIVE_TRADING_SETUP.md)。

## 测试与质量

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\black.exe --check src tests
.\.venv\Scripts\mypy.exe src
```

免费接口、历史分钟线、幸存者偏差和成交模拟限制见 [LIMITATIONS.md](docs/LIMITATIONS.md)。
