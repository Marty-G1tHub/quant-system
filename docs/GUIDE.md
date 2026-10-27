# 安装 · 使用 · 排障

## 1. 安装（Windows）

1. 64 位 Python **3.12–3.13**（加入 PATH）。优先用本机安装路径，避免工具链临时 runtime。  
2. 项目根：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install.ps1
# 若需指定解释器：
.\scripts\install.ps1 -Python "C:\Users\<你>\AppData\Local\Programs\Python\Python312\python.exe"
```

3. 首次联网：`probe-apis` → `update-history` → `smoke-test --date latest`。  
4. **Paper 跑通后再考虑**注册计划任务（需明确授权）。

## 2. 看板

```powershell
.\scripts\start_dashboard.ps1          # 后台 + 浏览器
.\scripts\status_dashboard.ps1
.\scripts\stop_dashboard.ps1
.\scripts\start_dashboard.ps1 -Foreground
.\scripts\create_shortcut.ps1          # 桌面「A股尾盘选股系统.lnk」
```

- 仅 `http://127.0.0.1:8765`；幂等启动；交易按钮**仅 Paper**  
- 日报：`http://127.0.0.1:8765/report/YYYY-MM-DD`（勿直接 `file:///`）  
- 日志：`logs/dashboard_日期.log`、`dashboard_error_日期.log`、`launcher_日期.log`  
- 状态：`runtime/dashboard.json`  

快捷方式：交易日且早于下午截止（默认 14:20）可注册**当日剩余**一次性任务；仅实时时段刷大盘。任务路径 `\QuantSystem\`；卸载 `unregister_today_tasks.ps1`。

## 3. 常用命令

```powershell
.\.venv\Scripts\python.exe -m quant_system doctor --offline
.\.venv\Scripts\python.exe -m quant_system update-calendar
.\.venv\Scripts\python.exe -m quant_system update-reference-data
.\.venv\Scripts\python.exe -m quant_system update-universe-pit --date YYYY-MM-DD
.\.venv\Scripts\python.exe -m quant_system update-snapshot
.\.venv\Scripts\python.exe -m quant_system update-minute-data --symbols 600000,000001 --days 70
.\.venv\Scripts\python.exe -m quant_system promote-minute-data --dry-run
.\.venv\Scripts\python.exe -m quant_system backfill-universe-pit --start 2025-01-02 --end 2025-01-10 --symbols 600000 --dry-run
.\.venv\Scripts\python.exe -m quant_system generate-signals
.\.venv\Scripts\python.exe -m quant_system execute-buy
.\.venv\Scripts\python.exe -m quant_system plan-exits   # 另：submit/check/fallback-exit
.\.venv\Scripts\python.exe -m quant_system market-eod --date latest
.\.venv\Scripts\python.exe -m quant_system eod
.\.venv\Scripts\python.exe -m quant_system backup
.\.venv\Scripts\python.exe -m quant_system backtest --mode DAILY_PROXY --start 2026-05-01 --end 2026-08-03
.\.venv\Scripts\python.exe -m quant_system backtest --mode INTRADAY_REALISTIC --start 2026-08-03 --end 2026-08-03
.\.venv\Scripts\python.exe -m quant_system reset-paper --confirm RESET-PAPER
.\.venv\Scripts\python.exe -m quant_system probe-apis
```

任务校验交易日与时间窗；勿滥用 `--force-window`。

## 4. 计划任务（可选）

```powershell
.\scripts\register_tasks.ps1
.\scripts\check_wake_timers.ps1    # 常需管理员
.\scripts\unregister_tasks.ps1 -Confirm:$false
```

卸载任务不删库。错过窗口安全跳过。

## 5. 熔断文件（`runtime/`）

| 文件 | 效果 |
|---|---|
| `KILL_NEW_ENTRIES` / 旧 `KILL_SWITCH` | 禁新开仓 |
| `REDUCE_ONLY` | 只减仓 |
| `KILL_ALL_ORDERS` | 停全部自动委托 |
| `live_trading.lock` | 实盘确认锁（默认不应存在） |

## 6. 排障

| 现象 | 处理 |
|---|---|
| 快捷方式/看板无反应 | `logs/dashboard_error_*.log`；常见为 `.venv` 基座 Python 已删 → `install.ps1` |
| 8765 连不上 | `status_dashboard.ps1` + 上述 error 日志 |
| 日报空白 `file:///` | 改走看板 `/report/...` |
| AKShare/BaoStock 异常 | `data_quality_events`、`logs/data.log`、`probe-apis` |
| 任务跳过/不唤醒 | `schedule.yaml`、`job_runs`、`check_wake_timers.ps1` |
| 数据库锁 | 避免重复任务；已 WAL |
| Broker 配错 | 恢复 `mode: paper`、`live_trading: false` |

看板读法：顶部应为 PAPER；候选≠信号≠委托≠成交；`HALT` 为质量门；Copilot 不能下单。边界见 [SYSTEM.md](SYSTEM.md)。
