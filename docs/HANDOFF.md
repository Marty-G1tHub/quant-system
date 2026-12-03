# 新 Agent 冷启动交接

本文回答：若 Stock Bot 被删除、新 Agent 对历史聊天为零记忆，**仅凭 GitHub 仓库 `Marty-G1tHub/quant-system`（默认分支 `grokbot/improve-0.4`）能否接手此前全部研究与工作**。

结论分两层：

- **研究、决策、代码、配置、补数规则、策略设计、未完成项与复现步骤：可以。** 都在本仓库（本文 + [AGENTS.md](../AGENTS.md) + `docs/` + `reports/audit/` + `scripts/`）。
- **8.5GB 主库、staging 暂存库、写前备份、ftshare 密钥：不能也不应进入 GitHub。** 若共享电脑上这些文件还在，按「场景 A」复用；若换全新机器，按「场景 B」从零重建（需要时间、公开数据源，以及自行申请的 `FTSHARE_API_KEY`）。没有主库就不能立刻接着 2026-10-27 的数据做增量或回测，但可以读懂全部工作并按脚本重做。

先读 [AGENTS.md](../AGENTS.md)，再读本文。项目自 **2026-11-05** 起冻结，未获用户明确恢复前不要补数、跑回测或改策略计算逻辑。

## 1. 关键时间线

| 时间（Asia/Shanghai） | 事件 |
|---|---|
| 2026-08-04 | `master` 基线（包 0.3.10 / 0.4.0-dev 交接） |
| 2026-10-27～10-29 | 对标改进 + **第一轮**两源交叉补数（日线约 6.2 万 → 400 万行，2023-10-09～2026-10-27） |
| 2026-10-29 | 用户优先补数、**暂停策略回测**。完成 ST 硬规则、PIT 回测接入、除权对持仓；开始 hist2010、ftshare 注册调研；例行「A股数据完善续跑」在此前后安排 |
| 2026-10-30 | **第二轮** hist2010 / universe2010 写入主库，覆盖延伸到 2010-01-04 |
| 2026-11-02 | 新增 `chip_absorption_tail_v1`（用户截图的订单流/筹码逻辑）；**明确不跑回测** |
| 2026-11-05 | 增量补数 `incr_20261105` 启动后中断；**项目冻结**；例行任务暂停。主库仍停在 2026-10-27 |

## 2. 例行任务「A股数据完善续跑」各子项

例行本身是 Bot 侧调度（已暂停），不是 GitHub 仓库里的 workflow。目标与完成情况如下。

| 子项 | 状态 | 证据 / 说明 |
|---|---|---|
| 数据缺口盘点 | **已完成**（2026-10-29） | `reports/audit/v0.4.0-dev/DATA_GAP_AUDIT_2026-10.md` |
| 两源确认补齐（2023-10 起至 2026-10-27） | **已完成**（第一轮） | `DATA_BACKFILL_2026-10.md` |
| 向前扩展历史（含退市股，至 2010-01-04） | **已完成**（第二轮 10-30） | `BACKFILL_PROGRESS_2026-10.md`；主库覆盖 2010-01-04～2026-10-27 |
| 涨跌停价历史 | **已入库至 2026-10-27** | 迁移 013；脚本 `limit_pct_build.py` 等。10-28 起窗口未完成 |
| 涨停池历史 | **staging 已确认，主库有部分** | `limit_pool_confirm.py`；增量窗口未完成 |
| 分钟线调研与采集 | **调研完成，不晋级主库** | `scripts/minute_collect.py`：免费 5 分钟线（新浪约 2 个月、腾讯约 7 个交易日）高低价常不一致，**无法两源确认，只留 staging，不用于回测成交**。主库 `minute_bars` 为空；`INTRADAY_REALISTIC` 未解锁 |
| 回测接入 PIT universe | **已完成**（2026-10-29） | `src/quant_system/backtest/pit_universe.py` |
| 除权复权对持仓（Paper + 回测） | **已完成**（2026-10-29） | 迁移 012；仅两源 `CONFIRMED` 事件才调整 |
| ftshare（`market.ft.tech`）API key | **已对接，密钥不在仓库** | 注册调研：`FTSHARE_SIGNUP_2026-10-29.md`。免费版可用日线/ST/涨跌停/停牌/分红/代码变更等；历史分钟属付费。无 key 则 403 |
| 申万行业历史时点 | **不写主库**（遗留决策） | 仅有 ftshare 与申万研究所表，无法双源确认时点；原始对照表在本机 `staging/raw/sw_clf_hist_swsresearch.csv`，不入库 |
| 补到 2026-10-28 之后最新收盘 | **未完成** | `reports/audit/incr_20261105/STATUS.md`、`scripts/incr_20261105/` |
| 筹码策略回测 | **未做** | 见下节 |
| 例行续跑本身 | **已暂停**（随 11-05 冻结） | 恢复须用户明确授权 |

第一轮仍标缺失、未写入主库的细节（北交所旧代码、未确认复权事件、399006 量口径只记 DQ 等）见 `DATA_BACKFILL_2026-10.md` 与缺口审计，不要事后插值补上。

## 3. 双策略（背景、边界、现状）

用 `config/app.yaml` 的 `strategy_id` 切换；未知名称**直接报错，不静默回退**。

### `tail_limit_relay_v1`（默认）

- 配置：`config/strategy.yaml`。实现：`src/quant_system/strategy/tail_limit.py`。
- 场景：14:25 前后对接近涨停的强势股打分接力，Paper 在 14:30 买，T+1 卖。
- 硬过滤：ST/*ST/退市整理/状态未知、默认排除北交所、上市天数、成交额、近涨停比例等。
- 风险画像：追高、一字板买不到。`DAILY_PROXY` 回测可用，但冻结期间不要跑。

### `chip_absorption_tail_v1`（2026-11-02 新增）

- 配置：`config/strategy_chip_absorption.yaml`。实现：`chip_absorption_tail.py`。完整研究：`docs/research/CHIP_ABSORPTION_TAIL_2026-11-02.md`（根据用户订单流截图整理：VWAP 走平、密集筹码支撑、套牢盘枯竭、尾盘站稳；公开日线没有 Level-2，筹码是 30 日成交量剖面代理）。
- 场景：大跌后底部承接，14:30 后才视为尾盘确认。与涨停接力**并行注册**，默认不替换。
- 设计边界：**一律不允许自动实盘下单**（无 Level-2 大单验证）；不编造真实筹码或订单流；同样适用 ST 硬排除。
- 现状：**尚未回测**。用户截图原件约 2.5MB，未提交 GitHub；文字分析已完整进仓库，截图不是复现所必需。

## 4. 两种接手场景

### 场景 A：只删除 Stock Bot，仍在同一台共享电脑

先检查这些路径是否还在（原始布局，`QUANT_WORKSPACE_ROOT=/workspace/stock-bot`，仓库在其下 `proj/`）：

| 路径 | 约体积 | 用途 |
|---|---|---|
| `/workspace/stock-bot/proj/data/quant_system.db` | **8.5GB** | 现行主库。覆盖 2010-01-04～2026-10-27，51 表，`daily_bars` 约 1402 万行 |
| `/workspace/stock-bot/backups/` | **12GB** | 写前快照（见下表 sha256） |
| `/workspace/stock-bot/proj/backups/quant_system_2026-08-11_151503.db` | 220MB | 更早的 8 月恢复点 |
| `/workspace/stock-bot/staging/` | **8.5GB** | 交叉校验与历史暂存（见下） |
| `/workspace/stock-bot/secrets/ftshare_api_key` | 很小 | ftshare 密钥（文件应 600；**不要打开传播**） |
| `/workspace/stock-bot/venv-linux/` | 392MB | 本机 Linux 环境（可能无 pip 模块，测试用 `PYTHONPATH=src ../venv-linux/bin/python -m pytest`） |
| `/workspace/stock-bot/logs/` | 约 3MB | 运行日志；研究报告已复制进仓库 |
| `/workspace/stock-bot/tmpdb/` | 220MB | 旧主库副本，不必当现行真相 |

若主库还在：设置 `QUANT_WORKSPACE_ROOT`，不要重新全量抓数；冻结未解除前只做只读核验（`doctor --offline`、索引查询）。增量从 2026-10-28 起用 `scripts/incr_20261105/`，须先干跑 + 备份。

写前备份 sha256（用于核验本地文件，文件本身不在 GitHub）：

| 备份 | sha256 |
|---|---|
| `quant_system.20261027_164722.pre-backfill.bak`（220MB，第一轮写前） | `e432fada3b9ac846fda73884698f904f66ea402b94c9454c822681b5eeb1ef59` |
| `quant_system.20261028_201349.pre-load.bak`（220MB） | 同上 |
| `quant_system.20261030_205718.pre-round2.bak`（2.2GB） | `cca69bd63fdec1b14be8817d1abfe4a0f6ca4452b1d92b456e10a1822d807069` |
| `quant_system.20261105_133550.pre-incr-20261105.bak`（8.5GB，与冻结前主库对应） | `4802a4f81cffa4b4283702f7cfd0e7cf26cb57b84302c4c80c34d0b32dbab546` |

本机 staging 常见文件（均不入库）：`xcheck.sqlite`、`ftshare.sqlite`、`hist2010.sqlite`、`hist2010_final.sqlite`、`price_limits.sqlite`、`corporate_actions.sqlite`、`universe_recheck.sqlite`、`limit_pool.sqlite`、`minute.sqlite`、`name_hist.sqlite`、`idx2010.sqlite`、`em_fhps.sqlite`、`code_changes.sqlite`、`final.sqlite`，以及 `staging/raw/` 下的北交所公告摘录和申万行业对照 CSV。staging 若损坏，可用 `scripts/rebuild_hist2010.py` 按表扫描恢复后再续跑抓取（只写 staging）。

### 场景 B：全新机器，只克隆本仓库，没有 8.5GB 主库

无法「拷贝」历史库。可以按本仓库脚本**从零重建**同等口径的库（耗时长，且依赖源站可用性与 ftshare 额度）。顺序：

1. Python 3.12 或 3.13：`python -m venv .venv && pip install -e ".[dev]"`。
2. 建工作区目录：`mkdir -p "$QUANT_WORKSPACE_ROOT"/{staging,logs,backups,secrets}`，仓库克隆在工作区下的 `proj/` 或把 `QUANT_WORKSPACE_ROOT` 指到数据目录。
3. **自行**在 https://ftai.chat/login 用手机号注册，到账号中心复制 API Key，写入 `FTSHARE_API_KEY` 或 `secrets/ftshare_api_key`（600）。不要把 key 提交进 Git。详见 `reports/audit/v0.4.0-dev/FTSHARE_SIGNUP_2026-10-29.md`。无 key 时 ST 历史、涨跌停价、停牌名单等第三源会缺，只能做有限的新浪/腾讯交叉。
4. 初始化空库：在仓库根执行 `PYTHONPATH=src python -m quant_system doctor --offline`（或等效方式让 `Database.initialize` 跑完 `migrations/001`～`014`）。得到空的 `data/quant_system.db`（此文件永不提交）。
5. **日历与基础信息**：交易所日历、证券名单（含退市）写入 `trade_calendar` / `stock_basic`（`scripts/backfill_load.py` 的日历/基础步骤，以及相关抓取脚本）。
6. **历史日线与指数（两源交叉，不插值）**  
   - 2010-01-01～2023-10-08：`scripts/backfill_xcheck_fetch.py`（或 hist2010 流程）写入 `staging/hist2010.sqlite`，用 `hist2010_validate.py` 校验，再 `round2_load.py` 先干跑后 `--apply`。  
   - 2023-10-09 至目标截止日：`backfill_xcheck_fetch.py` → `backfill_validate.py` → `backfill_load.py`（先无 `--apply`）。  
   指数：`backfill_index.py`。ftshare 第三源：`ftshare_fetch.py`（必须单进程串行，间隔 ≥1s，遇 429 退避，禁止并行第二路 ftshare）。
7. **ST / 停牌 / 复权 / 股票池**：`universe_recheck.py`、`sina_name_hist_fetch.py`、`round2_load.py` 的 `universe` / `universe2010` / `corp` 等步骤。状态对不上就标未知，不要猜。
8. **涨跌停价、代码变更、涨停池**：`limit_pct_build.py`、`code_change_confirm.py`、`limit_pool_confirm.py`，确认后再入库。
9. 每一步写主库前：`scripts/backup_db_snapshot.py`，核对 sha256 与 `integrity_check`。写后 `backfill_post_checks.py`、`pytest`。
10. 若要接到「今天」：在冻结解除后，用 `scripts/incr_20261105/` 的方法按日期窗口增量（先改窗口参数并干跑）。

损坏的 hist2010 暂存库不要直接丢：`scripts/rebuild_hist2010.py`。

## 5. 物理上无法（也不应）进入 GitHub 的东西

| 对象 | 原因 |
|---|---|
| `proj/data/quant_system.db`（8.5GB） | 超过 GitHub 合理体积；活数据，且 `.gitignore` 已排除 |
| `/workspace/stock-bot/backups/`（12GB）及 `proj/backups/*.db` | 同上；sha256 已抄在本文 |
| `/workspace/stock-bot/staging/`（8.5GB） | 暂存 SQLite 与原始 CSV/PDF |
| `secrets/ftshare_api_key` | 密钥 |
| `venv-linux/`、本机证书、`tmp/ft_sw.pkl`、`tmpdb/` | 环境与缓存 |
| 本聊天记录、Bot 记忆、暂停的 Routine 定义 | 不属于 git；调度意图已写在本文第 1–2 节 |
| 用户上传的 7z / 分卷压缩包（约 156MB + 分卷，2026-10-27） | 当时的改进快照/工作区压缩包，源码已在本 git 历史中 |
| 用户 2026-11-02 策略截图（约 2.5MB PNG） | 分析全文已在 `docs/research/CHIP_ABSORPTION_TAIL_2026-11-02.md` |
| 与 `changes.patch` 相同的附件补丁 | 已在 git 历史 |

运行日志（`logs/*.json`、`*.log`）是抓取过程痕迹，不是独立研究结论；结论已进入 `BACKFILL_PROGRESS`、`DATA_GAP_AUDIT`、`DATA_BACKFILL` 与本文。未把数 MB 的明细 JSON 提交进仓库。

`/workspace/stock-bot/skill-export/` 是从本项目实践抽出来的通用 Bot Skill，不是本仓库运行所必需。

## 6. 建议阅读顺序

1. [AGENTS.md](../AGENTS.md)  
2. 本文  
3. `docs/SYSTEM.md`、`docs/ARCHITECTURE.md`、`CHANGELOG.md`  
4. `docs/research/CHIP_ABSORPTION_TAIL_2026-11-02.md`（若动筹码策略）  
5. `reports/audit/v0.4.0-dev/` 下补数与对标报告、Page 归档、ftshare 调研  
6. `reports/audit/incr_20261105/STATUS.md`（若续补 10-28 之后）  
