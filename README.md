# A 股低频自动量化交易系统

**包 `0.3.10` · 开发轨 `0.4.0-dev` · 默认 Paper · 非投资建议**

完整文档：**[docs/README.md](docs/README.md)**（先读 [docs/SYSTEM.md](docs/SYSTEM.md)）。变更：[CHANGELOG.md](CHANGELOG.md)。审计归档：[reports/audit/README.md](reports/audit/README.md)。

本机 Windows 批处理：公开行情入库与质量门 → 14:25 尾盘涨停接力基线 → PaperBroker（T+1）→ 日线代理回测与本地看板（`127.0.0.1:8765`）。`INTRADAY_REALISTIC` **未生产解锁**。无内置已验收实盘委托；行情 TCP ≠ 下单。

## 安装与验证

```powershell
cd C:\AI\量化-A股尾盘选股
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install.ps1
# 建议指定本机 Python，避免工具链临时 runtime：
# .\scripts\install.ps1 -Python "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
.\.venv\Scripts\python.exe -m quant_system probe-apis
.\.venv\Scripts\python.exe -m quant_system smoke-test --date latest
.\.venv\Scripts\python.exe -m quant_system doctor --offline
```

## 看板

```powershell
.\scripts\start_dashboard.ps1
.\scripts\create_shortcut.ps1    # 桌面「A股尾盘选股系统.lnk」
.\scripts\status_dashboard.ps1
.\scripts\stop_dashboard.ps1
```

日报入口：`http://127.0.0.1:8765/report/YYYY-MM-DD`。命令与排障：[docs/GUIDE.md](docs/GUIDE.md)。

```powershell
.\.venv\Scripts\python.exe -m quant_system reset-paper --confirm RESET-PAPER
.\.venv\Scripts\python.exe -m quant_system backtest --mode DAILY_PROXY --start 2026-05-01 --end 2026-08-03
.\scripts\register_tasks.ps1     # 需明确授权；默认不注册
```

## 质量

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
```

限制与接口证据：[docs/DATA.md](docs/DATA.md)、[docs/API_VERIFICATION.md](docs/API_VERIFICATION.md)。规则与实盘：[docs/TRADING.md](docs/TRADING.md)。
