# A 股低频自动量化交易系统

**包 `0.3.10` · 开发轨 `0.4.0-dev` · 默认 Paper · 非投资建议**

**Agent / 新协作者先读 [AGENTS.md](AGENTS.md)**（分支约定、仓库内外边界、数据红线、双策略、Linux/Windows 命令）。

现行默认分支：`grokbot/improve-0.4`。`master` 是 2026-08-04 的 0.3.10 基线。完整文档：[docs/README.md](docs/README.md)（先读 [docs/SYSTEM.md](docs/SYSTEM.md)）。变更：[CHANGELOG.md](CHANGELOG.md)。审计归档：[reports/audit/README.md](reports/audit/README.md)。

公开行情入库与质量门 → 默认 14:25 尾盘涨停接力（也可切换筹码承接策略）→ PaperBroker（T+1）→ 日线代理回测与本地看板（`127.0.0.1:8765`）。`INTRADAY_REALISTIC` **未生产解锁**。无内置已验收实盘委托；行情 TCP ≠ 下单。

**主库、staging、备份、虚拟环境和密钥都不在本 Git 仓库中。** 克隆后只有源码与配置模板；约 8.5GB 的 `data/quant_system.db` 需在本地工作区另行放置。详见 AGENTS.md。

自 2026-11-05 起项目冻结，未获用户明确恢复前不进行补数、回测跑批或策略实盘改动。

## 策略

在 `config/app.yaml` 中设置 `strategy_id`：

- `tail_limit_relay_v1`（默认）：尾盘涨停接力，配置 `config/strategy.yaml`
- `chip_absorption_tail_v1`：底部筹码承接 + 尾盘确认，配置 `config/strategy_chip_absorption.yaml`（尚未回测）

## 安装与测试

Python 3.12 或 3.13。

### Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
python -m ruff check src tests
python -m quant_system doctor --offline
```

在原始工作区也可使用已有环境：`../venv-linux/bin/python`（同上各命令）。数据工作区与仓库不是同一目录时，设置 `QUANT_WORKSPACE_ROOT`。

### Windows

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install.ps1
# 建议指定本机 Python，避免工具链临时 runtime：
# .\scripts\install.ps1 -Python "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m quant_system doctor --offline
.\.venv\Scripts\python.exe -m quant_system probe-apis
.\.venv\Scripts\python.exe -m quant_system smoke-test --date latest
```

## 看板（Windows 脚本；Linux 可用模块命令）

```powershell
.\scripts\start_dashboard.ps1
.\scripts\create_shortcut.ps1    # 桌面「A股尾盘选股系统.lnk」
.\scripts\status_dashboard.ps1
.\scripts\stop_dashboard.ps1
```

Linux：`python -m quant_system web`。日报入口：`http://127.0.0.1:8765/report/YYYY-MM-DD`。命令与排障：[docs/GUIDE.md](docs/GUIDE.md)。

```powershell
.\.venv\Scripts\python.exe -m quant_system reset-paper --confirm RESET-PAPER
.\.venv\Scripts\python.exe -m quant_system backtest --mode DAILY_PROXY --start 2026-05-01 --end 2026-08-03
.\scripts\register_tasks.ps1     # 需明确授权；默认不注册
```

限制与接口证据：[docs/DATA.md](docs/DATA.md)、[docs/API_VERIFICATION.md](docs/API_VERIFICATION.md)。规则与实盘：[docs/TRADING.md](docs/TRADING.md)。
