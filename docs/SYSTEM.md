# 系统全貌

包：**0.3.10** · 开发轨：**0.4.0-dev** · 维护：2026-12-03（数据快照与冻结自 2026-11-05）

Linux / Windows 本机 **A 股低频量化工程验证系统**：免费行情入库 + 质量门 → 默认 14:25 `TailLimitStrategy`（可切换 `chip_absorption_tail_v1`）→ 默认 **PaperBroker**（T+1）→ `DAILY_PROXY` 可用；**INTRADAY_REALISTIC 未生产解锁**（fail-closed）。本地看板仅 `127.0.0.1`。只读 Copilot。可选计划任务默认不注册。

**不是**投顾；**不**承诺盈利；**无**内置已验收实盘券商委托。

Agent 入口：[AGENTS.md](../AGENTS.md)；冷启动交接：[HANDOFF.md](HANDOFF.md)。现行分支：`grokbot/improve-0.4`。

## 1. 当前结论

| 项 | 状态 |
|---|---|
| Paper / Doctor / 日线代理回测 / 看板 | 可用（冻结期间不跑回测/补数，除非用户恢复） |
| 发布 0.4.0 | **否** |
| `INTRADAY_REALISTIC` 生产解锁 | **否**（有 VALID 分钟时可跑 TailLimit 事件流骨架） |
| 默认实盘 | **否**（`broker.mode=paper`，`live_trading=false`） |
| QuantSystem 计划任务 | **默认不注册** |
| 历史股票池 PIT | `universe_daily` 已随日线覆盖 **2010-01-04～2026-10-27**（两源交叉 + 未知标 unknown） |
| 第二策略 `chip_absorption_tail_v1` | 已实现并可切换；**尚未回测** |
| `entry_signal_hash` | 仅黄金 fixture；实验门禁未接库 |
| 分钟晋级 | `promote-minute-data`；默认拒 `FETCH_TIME_NOT_ORIGINAL`；主库 `minute_bars` 为空 |
| 稳定包版本 | `0.3.10` |
| 项目冻结 | **是**（2026-11-05 起；未获明确恢复前不做补数/回测/策略实盘改动） |

### 安全边界

1. 默认 Paper；勿随意建 `runtime/live_trading.lock`。  
2. 行情接口 ≠ 交易接口。  
3. INTRADAY 数据不足必须失败，**禁止**隐式降为 DAILY_PROXY。  
4. 成交/涨跌停用原始价；复权只做趋势特征。  
5. 14:25 不得读未来；14:30 委托不得用 14:30 结束 K 伪装可得。  
6. 提交 ≠ 成交；不确定则查询恢复，禁止盲重发。  
7. 不宣称稳定盈利 / 实盘就绪。  
8. 不注册计划任务，除非用户明确授权。  
9. **ST / *ST / 退市整理 / 状态未知默认硬排除**，只拦买入；持仓变 ST 可卖不可加。  
10. 只用公开免费真实数据；两源交叉；**禁止造数或插值**，缺口标缺失。  
11. 写主库前必须干跑 + 备份 + sha256 + `integrity_check`。

## 2. 目录与入口

GitHub 仓库根即本项目源码根（本机历史上为 `proj/`）。**主库、staging、备份、venv、secrets 不在 Git 仓库中。**

```text
src/quant_system/  tests/  config/  migrations/001–014
scripts/  docs/  reports/audit/
data/            # 仅 .keep；quant_system.db 在本地，约 8.5GB
```

本地工作区（仓库外，通过 `QUANT_WORKSPACE_ROOT`，默认仓库上一级）：`staging/`、`logs/`、`backups/`、`secrets/`、`venv-linux/`。

```bash
# Linux
python -m quant_system doctor --offline
python -m quant_system --help
```

```powershell
.\.venv\Scripts\python.exe -m quant_system doctor --offline
.\.venv\Scripts\python.exe -m quant_system --help
```

若 Windows 快捷方式静默失败：检查 `.venv` 是否仍指向已删除的基座 Python；用本机 Python 3.12 重跑 `scripts\install.ps1`。详见 [GUIDE.md](GUIDE.md)。

## 3. 能力地图

| 能力 | 状态 |
|---|---|
| 日历 / 基础 / 行业映射（BaoStock） | 可用 |
| 盘中快照 / 五大指数（腾讯） | 可用 |
| 涨停池等（AKShare） | 可用（源端不稳定） |
| 今日大盘 / 盘后 | 可用 |
| 14:25 选股 + 14:30 Paper 买 | 可用（默认涨停接力） |
| 筹码承接尾盘策略 | 已接入注册表；尚未回测 |
| T+1 早盘四阶段卖 | 可用 |
| DAILY_PROXY | 可用 |
| INTRADAY_REALISTIC | 未解锁；VALID 时可事件流 |
| 新浪 5m → staging | 受限 |
| Copilot（权限 NONE） | 可用 |
| ExternalLiveBroker | 默认关 |
| 链路测速 / 进场黄金样本 | 可用 |

```text
公开接口 → ProviderManager → 质量门 → SQLite
  → 分析 / Copilot(只读)
  → 特征 → Regime → Strategy（tail_limit 或 chip_absorption）→ Allocator → 风控
  → Broker → 状态机 → 账本/报告
```

切换：`config/app.yaml` 的 `strategy_id`。详见 AGENTS.md 与 `docs/research/CHIP_ABSORPTION_TAIL_2026-11-02.md`。

## 4. 交易日时序（Paper）

| 时间 | 任务 |
|---|---|
| 09:10 / 09:15:30 / 09:25:05 / 09:30:05 | plan / submit / check / fallback 退出 |
| 盘中 | market-realtime |
| 14:20 / 14:25 / 14:30 | snapshot / signals / buy |
| 15:10+ | market-eod / eod / report / backup |

错过窗口不追单。`config/schedule.yaml`。

## 5. 回测模式

| 模式 | 含义 | 状态 |
|---|---|---|
| `DAILY_PROXY` | D 信号→D+1 买→最早 D+2 卖；`daily_proxy=true` | 可用 |
| `INTRADAY_REALISTIC` | 14:25/14:30/T+1 分钟回放 | 无 VALID 则失败；有则 TailLimit 事件流 |

`lookahead_free=true` 只指引擎时序，不指股票池完整。

## 6. 库与交接快照

- 主库本地路径 `data/quant_system.db`（**不入库**）· schema 以 `migrations/` 为准（**001–014**）· WAL  
- 恢复：停面板/任务；备份 DB+WAL+SHM  
- 写库前：干跑、备份、sha256、`integrity_check`

### 覆盖快照（冻结前盘点，主库未再更新）

- **51** 张表；主体行情与股票池：**2010-01-04 ～ 2026-10-27**
- `daily_bars` 约 **1,402 万** 行；`minute_bars` 为空
- 2026-11-05 增量补数（拟补 2026-10-28 起）**未完成**，见 `reports/audit/incr_20261105/STATUS.md`

第一轮补数（约 2023-10-09 起至 2026-10-27）见 `reports/audit/v0.4.0-dev/DATA_BACKFILL_2026-10.md`；第二轮 hist2010（2010～2023-10-08）过程见同目录 `BACKFILL_PROGRESS_2026-10.md`、`DATA_GAP_AUDIT_2026-10.md`。

### 交接参考（2026-08-04，文件已不在磁盘）

当时备份 SHA-256：`05fe34c4d4c39c6d6ce4d9b493d040c6b79149abe9294c76c079cfb2236b42fc`。  
该 `.db` 已在后续整理中删除。数字与结论仍见 `reports/audit/v0.4.0-dev/HANDOFF_2026-08-04.md`。

本机另有 2026-08-11 及 2026-10/11 写库前备份，均在仓库外的 `backups/`，不要提交。

### 后续关键数据节点

| 日期 | 事件 |
|---|---|
| 2026-08-05 | 3 个月 PIT ~33.8 万行；见 `BACKFILL_UNIVERSE_3M_2026-08-05.json` |
| 2026-08-05 | 清理不可信分钟；`CLEANUP_UNTRUSTED_MINUTE.json` |
| 2026-08-11 | 损坏 Codex 基座 `.venv` 用本机 Python3.12 重建；看板 8765 恢复 |
| 2026-10 | 第一轮两源交叉补数至 2026-10-27（约 400 万行日线） |
| 2026-10-29 | ST 硬规则默认生效 |
| 2026-10-30 | 第二轮 hist2010 / universe2010 入库，覆盖延伸到 2010-01-04 |
| 2026-11-02 | 新增 `chip_absorption_tail_v1`（未回测） |
| 2026-11-05 | 增量补数中断；项目冻结；主库仍停在 2026-10-27 |

## 7. 0.4 阻断

| ID | 内容 |
|---|---|
| P1-3 | 规范分钟、竞价、公司行动、可信 receive_time |
| P1-4 | 更长区间 PIT / 板块史（日线 PIT 已延伸至 2010；板块史等仍可能不足） |
| P1-5 | E0–E6、walk-forward、样本外、真分钟 E2E |
| — | `incr_20261105` 未完成；冻结解除前需先补齐 2026-10-28 之后的已收盘数据 |

计划：[ROADMAP.md](ROADMAP.md)；全文归档 `reports/audit/v0.4.0-dev/UPGRADE_0.4_PLAN_FULL.md`。

## 8. 验收

```bash
python -m pip check
python -m ruff check src tests
python -m pytest
python -m quant_system doctor --offline
```

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m quant_system doctor --offline
```

相关：[GUIDE](GUIDE.md) · [ARCHITECTURE](ARCHITECTURE.md) · [TRADING](TRADING.md) · [DATA](DATA.md) · [API_VERIFICATION](API_VERIFICATION.md) · [ROADMAP](ROADMAP.md) · [AGENTS.md](../AGENTS.md)
