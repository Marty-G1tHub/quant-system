# 项目交接说明

交接基线：`0.3.10`，0.4 功能处于受控开发状态。审计时间：2026-08-04 15:33（Asia/Shanghai）。

## 1. 当前结论

- 可以继续开发、运行离线检查、日线代理回测和 Paper 模拟流程。
- 不能发布为 0.4，不能启用真实交易，也不能把 `INTRADAY_REALISTIC` 标记为可用。
- 默认经验证为 `broker.mode=paper`、`LIVE_TRADING=false`，没有实盘确认锁、没有 KILL_SWITCH，账户为全新 100 万模拟账户。
- 当前没有注册 QuantSystem Windows 计划任务，这是用户此前明确选择的运行状态，不是安装失败。
- 2026-08-04 尚未完成全市场日线、快照和大盘盘后更新；数据库中这些数据最新为 2026-08-03。

## 2. 工作区与环境

项目根目录：`C:\AI\量化-A股尾盘选股`

```powershell
Set-Location 'C:\AI\量化-A股尾盘选股'
.\.venv\Scripts\Activate.ps1
python --version
python -m quant_system doctor --offline
```

已验证虚拟环境为 Python 3.12.13。依赖由 `pyproject.toml` 和 `requirements.txt` 固定；`pip check` 通过。

已于 2026-08-04 建立**本地 Git 基线**（无远端、未 push）。证据见 `reports/audit/v0.4.0-dev/GIT_BASELINE_2026-08-04.md`。连接私有远端或 push 前必须再次获得用户明确授权。数据库恢复仍以 `backups/` 中的 SQLite 备份为准，活跃库不入库。

## 3. 当前可运行能力

```powershell
# 只读自检
python -m quant_system doctor --offline

# 启动本地面板（只绑定 127.0.0.1）
.\scripts\start_dashboard.ps1

# 日线代理回测；结果必须按 daily_proxy=true 解读
python -m quant_system backtest --mode DAILY_PROXY --start 2026-05-01 --end 2026-08-03

# 查看所有命令
python -m quant_system --help
```

`INTRADAY_REALISTIC` 当前会明确失败，示例原因码为 `INTRADAY_CANONICAL_DATA_UNAVAILABLE`。这是正确的失败关闭行为，禁止通过自动降级绕过。

## 4. 数据库与恢复点

- 主库：`data\quant_system.db`
- 当前 schema：10
- SQLite：WAL，`integrity_check=ok`，无外键违规
- 最新可恢复备份：`backups\quant_system_2026-08-04_153219.db`
- 备份 SHA-256：`05fe34c4d4c39c6d6ce4d9b493d040c6b79149abe9294c76c079cfb2236b42fc`
- 备份已验证：schema 10、`integrity_check=ok`

恢复前必须停止面板和所有任务，并先复制当前数据库及 WAL/SHM 文件。不要直接覆盖运行中的 SQLite 数据库。

## 5. 账本与数据状态

| 项目 | 状态 |
|---|---:|
| Paper 现金/权益 | ¥1,000,000 / ¥1,000,000 |
| 订单/成交/持仓 | 0 / 0 / 0 |
| 信号/候选 | 0 / 0 |
| 日线 | 28,356 行，最新 2026-08-03 |
| 分时快照 | 98,962 行，最新 2026-08-03 |
| 分钟暂存 | 3,938 行，2 只股票，42 个交易日 |
| 规范有效分钟线 | 0 行 |

分钟暂存来自经字段验证的新浪 5 分钟接口，但缺历史源端接收时间、公司行动基准和独立 09:25 集合竞价事件，只能作为 `RAW_UNVALIDATED` 证据，不能用于真实委托或真实盘中回测。

## 6. 必须保留的安全边界

- 不得修改 Paper 默认模式或创建 `runtime\live_trading.lock`。
- 行情接口不等于交易接口；通达信行情能力不能直接作为券商下单能力。
- `INTRADAY_REALISTIC` 数据不足时必须失败，不得隐式切到 `DAILY_PROXY`。
- 原始价用于成交和涨跌停，复权价只用于趋势特征。
- 14:25 决策不能读取其后的事件或接收时间；14:30 委托不能使用 14:30 结束 K 线成交。
- 不注册计划任务，除非用户再次明确授权；注册脚本已经保留。
- 不把策略描述为稳定盈利或实盘就绪。

## 7. 最高优先级待办

1. 建立 Git 基线和可执行进场黄金 fixture。旧 `BASELINE_MANIFEST.json` 只能证明若干文件曾有某个哈希，不能证明当前策略输出与开发前完全一致。
2. 完成历史逐日股票池、公司行动基准、停复牌/规则版本和 09:25 集合竞价事件的数据契约。
3. 建立 14:20/14:25 全市场历史时点快照与候选分钟事件，写入通过校验的 `minute_bars`；当前规范表为 0 行。
4. 完成 Phase 3 端到端共享策略回放，再实现 Phase 4 可选退出能力；所有新增退出规则继续默认关闭。
5. 建设 E0–E6、walk-forward、样本外和压力测试；完成后才可进入 0.4 候选版验收。
6. 在网络稳定时重新执行依赖漏洞审计。本次 Bandit 高危扫描通过，但 `pip-audit` 查询在 60 秒内两次超时，不能声明依赖漏洞为零。

## 8. 交接验收命令

```powershell
Set-Location 'C:\AI\量化-A股尾盘选股'
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m black --check src tests
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m mypy src
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m bandit -r src -q -lll
.\.venv\Scripts\python.exe -m quant_system doctor --offline
```

2026-08-04 实际结果：203 tests passed，覆盖率 80%，Black/Ruff/MyPy/Bandit/pip check 均通过，16 个 PowerShell 文件均可被 PowerShell 解析器解析。

## 9. 证据入口

- 审计报告：`reports\audit\v0.4.0-dev\HANDOFF_AUDIT_2026-08-04.md`
- 机器可读证据：`reports\audit\v0.4.0-dev\HANDOFF_EVIDENCE_2026-08-04.json`
- 0.4 计划：`docs\UPGRADE_0.4_PLAN.md`
- 数据接口实测：`docs\API_VERIFICATION.md`
- 限制披露：`docs\LIMITATIONS.md`
- 实盘扩展安全说明：`docs\LIVE_TRADING_SETUP.md`

