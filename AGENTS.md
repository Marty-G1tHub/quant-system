# Agent 指南

面向通过 GitHub MCP（或 git clone）拉取本仓库后继续工作的 Agent。先读本文，再改代码。

包 `0.3.10` · 开发轨 `0.4.0-dev` · 默认 Paper · **非投资建议**。完整文档见 [docs/README.md](docs/README.md)。冷启动接手（含两种场景、例行任务状态、从零建库顺序、无法入库的重资产）见 [docs/HANDOFF.md](docs/HANDOFF.md)。

## 1. 定位与当前状态

本项目是 A 股低频量化系统：公开免费行情入库与质量门 → 尾盘选股 → 默认 PaperBroker（T+1）→ 日线代理回测与本机看板（`127.0.0.1:8765`）。`INTRADAY_REALISTIC` **未生产解锁**。无内置已验收实盘委托；行情接口 ≠ 下单接口。

**自 2026-11-05 起项目冻结。** 未获用户明确恢复前，不要做补数、回测跑批或策略实盘相关改动。文档、工程整理、测试与本仓库维护除外。

| 分支 | 含义 |
|---|---|
| `grokbot/improve-0.4` | **现行默认分支**（本说明与当前代码以此为准） |
| `master` | 2026-08-04 的 0.3.10 / 0.4.0-dev 交接基线，不要在其上继续开发 |

## 2. 目录地图：仓库内 vs 仓库外

GitHub 上的 `quant-system` 对应本机的 `proj/`（源码根）。下列本地数据 **不在 GitHub 仓库中**，克隆后不会自动出现：

| 本地路径（原始工作区布局） | 内容 | 入库？ |
|---|---|---|
| `proj/data/quant_system.db` | 主库，约 8.5GB、51 张表 | **禁止** |
| `<workspace>/staging/` | 交叉校验与历史暂存 SQLite | **禁止** |
| `<workspace>/backups/`、`proj/backups/` | 写库前快照 | **禁止** |
| `<workspace>/venv-linux/` | Linux 虚拟环境 | **禁止** |
| `<workspace>/secrets/` | 第三方 key（如 ftshare） | **禁止** |
| `proj/logs/`、`proj/runtime/` | 运行时日志与锁 | **禁止** |

仓库内主要模块：`src/quant_system/`（系统代码）、`tests/`、`config/`、`migrations/`（001–014）、`scripts/`（补数与运维，只写 staging 或显式 `--apply` 才写主库）、`docs/`、`reports/audit/`（审计与交接证据）。

原始工作区中，仓库是 `<workspace>/proj/` 的子目录，`staging` / `logs` / `backups` / `secrets` 与 `proj` 同级。克隆到其他位置时，设置环境变量 `QUANT_WORKSPACE_ROOT` 指向该数据工作区；未设置时默认为仓库根目录的上一级（在原始机器上即为 `/workspace/stock-bot`）。

不要触碰其他机器人的目录（例如 `/workspace/quant-bot`）。不要把任何文件写到工作区根目录之外的共享位置。

## 3. 业务与数据红线

- **ST 硬排除（默认）**：ST、*ST、退市整理期、名称含「退」、以及 **ST 状态未知**，一律不买；已有持仓变 ST 可以卖、不能加仓。实现见 `src/quant_system/strategy/st_rule.py`，`exclude_st` 默认 `true`。
- **只用公开免费真实数据源**。新浪 + 腾讯两源交叉验证；ftshare 或库内既有行仅作第三源反证，只算一个来源。
- **严禁造数或插值**。两源不一致则置空或排除并记录；缺口必须标为缺失，不得编造、填充或「补齐」价格。
- **写主库前**：先干跑（无 `--apply`）→ 备份（`scripts/backup_db_snapshot.py`）→ 记录 sha256 → `integrity_check`。默认不写库。
- 默认 `live_trading: false`，`broker.mode=paper`。不要创建 `runtime/live_trading.lock`，除非用户明确授权实盘。
- 不宣称稳定盈利、实盘就绪或 `INTRADAY_REALISTIC` 生产可用。

## 4. 数据覆盖快照（冻结前盘点，主库未再更新）

- Schema 以 `migrations/` **001–014** 为准，主库 **51** 张表。
- 日线 / 股票池 / 指数等主体覆盖：**2010-01-04 ～ 2026-10-27**。
- `daily_bars` 约 **1,402 万** 行；`minute_bars` **为空**（分钟线未晋级生产）。
- 2026-11-05 曾启动把主库补到 2026-10-28 之后的增量（`incr_20261105`），**未完成**，主库仍停在 2026-10-27。状态与脚本见 `reports/audit/incr_20261105/STATUS.md` 与 `scripts/incr_20261105/`。
- 更完整的补数过程与缺口说明：`reports/audit/v0.4.0-dev/DATA_BACKFILL_2026-10.md`（第一轮至 2023-10 起）、`BACKFILL_PROGRESS_2026-10.md`、`DATA_GAP_AUDIT_2026-10.md`。

## 5. 双策略

在 `config/app.yaml` 中用 `strategy_id` 切换，**未知名称直接报错，不静默回退**（`src/quant_system/strategy/registry.py`）。

| `strategy_id` | 配置 | 说明 |
|---|---|---|
| `tail_limit_relay_v1` | `config/strategy.yaml` | **默认**：尾盘涨停接力 |
| `chip_absorption_tail_v1` | `config/strategy_chip_absorption.yaml` | 底部筹码承接 + 尾盘确认；**尚未回测** |

- `tail_limit_relay_v1`：14:25 前后接近涨停的强势股接力，Paper 14:30 买、T+1 卖。风险是追高与一字板买不到。
- `chip_absorption_tail_v1`：根据用户 2026-11-02 订单流截图实现的**底部筹码承接 + 尾盘确认**。日线结构过滤（深回撤、振幅收窄）→ 30 日成交量剖面代理（密集峰、套牢比）→ VWAP 走平 → 14:30 后站稳。公开数据没有 Level-2，**不允许自动实盘下单**，不编造真实筹码。完整说明：`docs/research/CHIP_ABSORPTION_TAIL_2026-11-02.md`。截图原件未进 GitHub，文字分析已完整。

两套策略并行注册，默认不替换涨停接力。冻结期间不要跑回测或改策略计算逻辑，除非用户明确要求。

## 6. 运行与测试

Python **3.12 或 3.13**（`pyproject.toml`：`>=3.12,<3.14`）。依赖：`pip install -e ".[dev]"`。

**Linux（本机工作区）**

```bash
cd <repo>   # 本机为 /workspace/stock-bot/proj
# 已有环境：
../venv-linux/bin/python -m pip install -e ".[dev]"
PYTHONPATH=src ../venv-linux/bin/python -m pytest
PYTHONPATH=src ../venv-linux/bin/python -m ruff check src tests
PYTHONPATH=src ../venv-linux/bin/python -m quant_system doctor --offline
PYTHONPATH=src ../venv-linux/bin/python -m quant_system --help
# 任务示例（冻结期间不要跑补数/回测，除非已恢复）：
# ../venv-linux/bin/python -m quant_system run-job --name <job>
```

没有 `venv-linux` 时，用 Python 3.12/3.13 自建虚拟环境后同样安装。网络冒烟测试默认跳过；需要时加 `--run-network` 或 `QUANT_RUN_NETWORK=1`。

**Windows**

```powershell
.\scripts\install.ps1
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m quant_system doctor --offline
```

更完整的 Windows 看板与任务命令见 [docs/GUIDE.md](docs/GUIDE.md)。

**路径环境变量**

| 变量 | 作用 |
|---|---|
| `QUANT_WORKSPACE_ROOT` | 数据工作区根目录（`staging` / `logs` / `backups` / `secrets` 的父目录） |
| `FTSHARE_API_KEY` | ftshare 密钥（优先，不要写入仓库） |
| `FTSHARE_API_KEY_FILE` | 密钥文件路径；都未设时回退 `<workspace>/secrets/ftshare_api_key` |

解析实现：`src/quant_system/workspace_paths.py`。

## 7. 时间线、例行任务与接手场景

更完整的表格、备份 sha256、staging 清单和从零建库步骤见 [docs/HANDOFF.md](docs/HANDOFF.md)。

**时间线（Asia/Shanghai）：** 2026-10-27～29 对标改进与第一轮补数（日线至 2023-10-09～2026-10-27）→ **10-29 暂停策略回测、优先补数**（ST 硬规则、PIT 回测、除权持仓、启动 hist2010 与 ftshare 调研）→ 10-30 第二轮历史写入、覆盖到 2010-01-04 → **11-02 新增筹码吸收策略且不跑回测** → **11-05 增量中断、项目冻结、例行「A股数据完善续跑」暂停**。主库仍停在 2026-10-27。

**例行子项：** 缺口盘点、两源补齐、2010 起含退市股的历史扩展、涨跌停价/涨停池（至 10-27）、PIT 回测、除权对持仓、ftshare 对接均为已完成或已入库到冻结点。分钟线已调研：**免费 5 分钟两源高低价常不一致，只留 staging，不晋级、不用于回测成交**。申万行业历史时点因无法双源确认**不写主库**。10-28 之后增量与筹码策略回测**未完成**。

**场景 A（同一台共享电脑，只删 Bot）：** 先找 `/workspace/stock-bot/proj/data/quant_system.db`（8.5GB）、`/workspace/stock-bot/backups/`、`staging/`、`secrets/ftshare_api_key`。还在就复用，不要全量重抓。设置 `QUANT_WORKSPACE_ROOT=/workspace/stock-bot`。

**场景 B（新机器只克隆本仓库）：** 自建 venv → 建 staging/logs/backups/secrets → 自行申请 `FTSHARE_API_KEY`（见 `reports/audit/v0.4.0-dev/FTSHARE_SIGNUP_2026-10-29.md`）→ `migrations/001`–`014` 初始化空库 → 日历/基础信息 → 2010–2023 与 2023 至今两段日线/指数两源交叉（`backfill_xcheck_fetch` / `hist2010_validate` / `backfill_validate` / `round2_load` / `backfill_load`，先干跑再备份再 `--apply`）→ ST/停牌/复权/股票池 → 涨跌停价与代码变更。禁止插值。无本地主库就不能立刻接着 10-27 做增量，但可以按脚本重建。

GitHub **不会**包含主库、备份、staging 或密钥；聊天记录也不在仓库里。研究结论与复现步骤在仓库中。

## 8. 协作与提交


- 行为或数据约定变更时，同步更新 `AGENTS.md` / `docs/` 对应页与 `CHANGELOG.md`。
- 提交前在仓库根跑通 `pytest`（及尽可能 `ruff check src tests`）。
- **严禁提交**：主库与任何 `.db` / sidecar、`staging/`、`backups/`、`venv`、`.env`、密钥、运行日志。`.gitignore` 已覆盖常见项，提交前仍须检查暂存区。
- 不要改写已推送的历史，不要 force push。
- 默认分支是 `grokbot/improve-0.4`。
