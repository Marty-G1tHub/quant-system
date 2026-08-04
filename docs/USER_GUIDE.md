# 用户指南

## 1. 启动管理看板

执行 `scripts\start_dashboard.ps1`。脚本默认以隐藏后台进程运行并打开浏览器，重复执行不会创建第二实例；服务只绑定 `127.0.0.1`，默认地址为 `http://127.0.0.1:8765`。需要前台调试时使用 `scripts\start_dashboard.ps1 -Foreground`。

看板页面包括总览、今日大盘、盘后分析、选股与持仓、信号与成交、任务与风控、系统日志。日期筛选影响市场分析、候选、信号、委托、成交和风控流水；持仓始终展示当前 PaperBroker 同步结果。页面指标直接来自 SQLite 表，并在卡片或面板中标明来源。

管理看板故意不提供下单按钮。买卖仍由带时间窗、文件锁、交易日检查和审计记录的独立批处理任务执行，避免浏览器误触发委托。

查看或关闭看板请使用专用脚本：

```powershell
.\scripts\status_dashboard.ps1
.\scripts\stop_dashboard.ps1
```

停止脚本会同时校验 PID 和进程启动时间，避免误停其他正在执行交易任务的 Python 进程。

## 2. 首次使用

在项目目录依次执行：

```powershell
.\.venv\Scripts\python.exe -m quant_system init-db
.\.venv\Scripts\python.exe -m quant_system update-calendar
.\.venv\Scripts\python.exe -m quant_system probe-apis
.\.venv\Scripts\python.exe -m quant_system doctor
.\.venv\Scripts\python.exe -m quant_system smoke-test --date latest
```

`smoke-test` 使用真实公开数据，但交易端固定为 PaperBroker。完成后在看板选择对应日期，检查候选、信号、委托和成交数量是否一致。

## 3. 快捷方式一键启动

在项目目录运行一次：

```powershell
.\scripts\create_shortcut.ps1
```

桌面会出现 `A股尾盘选股系统.lnk`。双击它会自动完成以下动作：

1. 启动本地看板并打开 `http://127.0.0.1:8765`。
2. 更新交易日历并判断当天是否为交易日。
3. 若是交易日且当前时间早于配置中的 `schedule.jobs.update_snapshot.time`（默认 14:20），创建当日剩余的一次性任务。
4. 若当前落在 `config/market.yaml` 的实时交易时段，立即执行一次 `market-realtime`；其他时段只打开页面，不把缓存标记为实时。

快捷方式默认创建的是 PaperBroker 流程。普通权限下任务的 `LogonType` 为 `Interactive`，需要用户登录后运行；管理员运行快捷方式可使用 S4U，支持“用户未登录时运行”。当日任务清单保存在 `runtime/today_tasks.json`，启动状态保存在 `runtime/launcher_state.json`。查看/卸载快捷方式创建的任务：

```powershell
Get-ScheduledTask -TaskPath "\QuantSystem\"
.\scripts\unregister_today_tasks.ps1
```

任务注册失败会直接返回错误，不会写入伪成功清单；请查看 `logs\launcher_YYYY-MM-DD.log`。自动任务并不会绕过交易窗口：错过买入或卖出时间时，任务会安全跳过而不是追单。

按明确区间执行日线代理回测：

```powershell
.\.venv\Scripts\python.exe -m quant_system backtest --start 2026-04-29 --end 2026-07-28
```

命令会返回工件目录、实际输入起止日、行数和股票数。只有输出同时标记 `daily_proxy=true`、`lookahead_free=true`、`point_in_time_universe=false` 时，才是当前 0.3.2 口径；它验证时序和账本，不等同 14:25 策略收益评估。

## 4. 看板页面说明

- **总览**：账户权益、可用资金、股票仓位、市场状态、数据源和最新时间。先确认顶部显示 `PAPER`，再检查数据新鲜度。
- **今日大盘**：展示五大指数、涨跌家数、成交额、涨跌停、行业轮动、源端时滞和质量门。数据缺失时点击“生成今日大盘”；非盘中任务会安全跳过，昨日缓存不会显示成今日实时行情。
- **盘后分析**：收盘后点击“生成盘后分析”，查看收盘结论、5/20 日基线、行业强弱、数据限制，并可打开独立盘后报告。
- **认知 Copilot**：展示结构化证据、可信度、市场假设、确认与失效条件。它只读且执行权限为 `NONE`，不能生成或发送委托。
- **任务与风控**：集中提供自检、模拟验收、行情更新、认知报告、选股、PaperBroker 买卖、对账、复盘、报告和备份按钮。页面不接受任意命令；交易按钮在 LIVE 模式自动禁用，且不会提供强制跳过时间窗的选项。
- **选股与持仓**：持仓是当前账户状态；候选是所选交易日的策略输出。风险提示不等同于硬拒绝，是否允许下单以“自动下单”列为准。
- **信号与成交**：信号是策略意图，委托是发送给 Broker 的请求，成交是最终流水。三者数量不一定相同，拒单、部分成交或未成交均属可能状态。
- **任务与风控**：查看任务成功、失败、耗时以及每笔下单前风控结果。失败任务必须先查日志，不要盲目补单。
- **系统日志**：按 system、data、strategy、broker、risk、audit、error 分类读取末尾日志。
- **使用说明**：看板内置的简明操作流程。

## 5. 打开量化日报

必须先启动管理看板，再点击顶部“打开日报”。正确地址类似：

```text
http://127.0.0.1:8765/report/2026-07-26
```

不要在应用内浏览器直接打开 `C:\...\report.html` 或 `file:///C:/.../report.html`；应用内浏览器可能阻止本地文件页面，表现为空白。报告本体仍保存在 `reports\YYYY-MM-DD\report.html`，也可用系统浏览器打开。

若按钮不可用，先生成日报：

```powershell
.\.venv\Scripts\python.exe -m quant_system report --date 2026-07-26
```

省略 `--date` 时生成当天日报。

## 6. 交易日手工流程（PaperBroker）

正常情况下使用 Windows 任务计划，不需要手工执行。调试时可按时间顺序运行：

```powershell
# 下午数据与买入流程
.\.venv\Scripts\python.exe -m quant_system update-snapshot
.\.venv\Scripts\python.exe -m quant_system update-reference-data
.\.venv\Scripts\python.exe -m quant_system market-realtime
.\.venv\Scripts\python.exe -m quant_system generate-signals
.\.venv\Scripts\python.exe -m quant_system execute-buy

# 收盘后
.\.venv\Scripts\python.exe -m quant_system reconcile
.\.venv\Scripts\python.exe -m quant_system market-eod --date latest
.\.venv\Scripts\python.exe -m quant_system eod
.\.venv\Scripts\python.exe -m quant_system backup

# 下一交易日上午退出
.\.venv\Scripts\python.exe -m quant_system plan-exits
.\.venv\Scripts\python.exe -m quant_system submit-exit-auction
.\.venv\Scripts\python.exe -m quant_system check-exit-auction
.\.venv\Scripts\python.exe -m quant_system fallback-exit
.\.venv\Scripts\python.exe -m quant_system reconcile
```

这些任务会检查交易日以及配置中的最早、最晚时间窗。不要为了补单随意使用 `--force-window`。

## 7. 自动任务计划

用管理员 PowerShell 执行一次：

```powershell
.\scripts\register_tasks.ps1
.\scripts\check_wake_timers.ps1
```

查看任务：`Get-ScheduledTask -TaskPath "\QuantSystem\"`。卸载任务不会删除数据库：`.\scripts\unregister_tasks.ps1 -Confirm:$false`。

## 8. 风险控制与熔断

日常无需常驻进程。上午任务同步账户、执行 T+1 卖出并对账；交易时段的 `MarketRealtime` 按配置每 10 分钟独立启动后退出；下午更新快照、生成信号、执行模拟买入，15:10 固化大盘盘后分析，之后生成量化日报和备份。每个任务有文件锁、`job_runs.run_id`、时间窗和安全重试。

实时质量状态：`GOOD` 可用于分析；`DEGRADED` 表示历史或行业分项不足；`HALT` 表示股票覆盖低于 95%、核心指数不足 5/5、盘中最大时滞超过 120 秒或全部来源失败。`HALT` 时不输出可执行方向，也不会触发下单。

查看状态：`python -m quant_system doctor`。人工控制文件：`runtime\KILL_NEW_ENTRIES` 禁止新增仓位；`runtime\REDUCE_ONLY` 只允许减仓；`runtime\KILL_ALL_ORDERS` 停止全部自动委托但仍允许查询和对账。旧 `runtime\KILL_SWITCH` 继续等价于禁止新增仓位。恢复前先确认风险原因，再删除对应文件。

同日重跑不会重复下单：客户端幂等 ID 是 `trade_date:strategy:symbol:side:signal_version`，数据库有唯一约束。

## 9. 交易模式

默认模式为 PaperBroker，页面交易按钮也只允许模拟执行。项目保留通用外部实盘适配器、安全配置、Doctor 检查和客户端启动脚本；QMT 专属实现不再提供。未来通过通达信或其他软件交易时，必须先取得具体券商授权的交易 API/客户端，再按 [LIVE_TRADING_SETUP.md](LIVE_TRADING_SETUP.md) 实现和专项验收适配器。仅安装 mootdx 或连接通达信行情服务器不具备下单能力。
