# 故障排查

## 点击日报后空白

检查地址栏。如果地址以 `file:///` 开头，说明打开的是本地文件；应用内浏览器可能禁止显示。先运行 `scripts\start_dashboard.ps1`，再从 `http://127.0.0.1:8765` 顶部点击“打开日报”。正确日报地址以 `http://127.0.0.1:8765/report/` 开头。

如果 `http://127.0.0.1:8765` 无法连接，先运行 `scripts\status_dashboard.ps1`，再检查 `logs/dashboard_error_YYYY-MM-DD.log`。`start_dashboard.ps1` 从 0.3.1 起使用后台 PID 文件并支持幂等重启，不需要保留 PowerShell 窗口。

如果 HTTP 页面仍不可用，执行：

```powershell
.\.venv\Scripts\python.exe -m quant_system report
Invoke-WebRequest http://127.0.0.1:8765/api/health
```

第一条重新生成当日日报，第二条应返回 HTTP 200。随后查看 `logs\error.log` 和看板服务所在 PowerShell 窗口。

- AKShare 字段变化：查看 `data_quality_events`、`logs/data.log` 和 `data/cache/provider_failure_*.json`；先运行 `probe-apis`，不要把空表当正常。
- BaoStock 登录失败：检查网络、系统时间和防火墙；它不能替代盘中快照。
- 任务未唤醒：管理员 PowerShell 运行 `scripts/check_wake_timers.ps1`，确认电源计划允许唤醒计时器。
- 任务被跳过：检查 `config/schedule.yaml` 最晚时间和 `job_runs`；交易任务不会盲目补单。
- 数据库锁：确认没有重复任务；WAL 和 30 秒 busy timeout 已启用。
- Broker 配置失败：日常使用恢复 `broker.mode: paper` 与 `live_trading: false`。实盘模式会逐项报告缺失的适配器、环境确认、账户一致性、客户端进程或 `live_trading.lock`；不要用行情接口替代券商交易适配器。
