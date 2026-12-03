# 文档目录（唯一入口）

**包 `0.3.10` · 开发轨 `0.4.0-dev` · 默认 Paper · 非投资建议**

新 Agent / 协作者先读仓库根目录 [AGENTS.md](../AGENTS.md)，再读 [HANDOFF.md](HANDOFF.md)（两种接手场景、例行任务完成情况、从零建库、无法入库的重资产）。现行默认分支：`grokbot/improve-0.4`。

## 必读

| # | 文档 | 内容 |
|:---:|---|---|
| 1 | [SYSTEM.md](SYSTEM.md) | 能做什么 / 不能宣称什么 / 安全边界 / 交接快照 |
| 2 | [GUIDE.md](GUIDE.md) | 安装、看板、命令、任务、排障 |
| 3 | [ARCHITECTURE.md](ARCHITECTURE.md) | 模块、时点、表语义、分钟晋级 |
| 4 | [TRADING.md](TRADING.md) | 规则、风控、Kill、Broker、实盘、Copilot |
| 5 | [DATA.md](DATA.md) | 限制披露、PIT、测速归档约定 |
| 6 | [API_VERIFICATION.md](API_VERIFICATION.md) | 接口实测证据（**只追加**） |
| 7 | [ROADMAP.md](ROADMAP.md) | 版本规则、0.3 已交付、0.4 门禁 |
| — | [HANDOFF.md](HANDOFF.md) | 冷启动交接（非「必读 7 份」的能力说明书，但是新 Agent 的接手入口） |

历史全文与审计报告：[`reports/audit/README.md`](../reports/audit/README.md)。根 [`README.md`](../README.md) 为快速入口；变更记录：[`CHANGELOG.md`](../CHANGELOG.md)。GPT 审计短入口：[`GPT审计.md`](../GPT审计.md)（全文在 audit 归档）。

## 维护契约

| 变更 | 同步更新 |
|---|---|
| 能力 / 默认 / 安全边界 | `SYSTEM.md` |
| CLI / 脚本 / 安装 | `GUIDE.md` |
| 模块 / 时点 / 表 / 迁移 | `ARCHITECTURE.md` |
| 规则 / 风控 / Broker / Copilot | `TRADING.md` |
| 数据限制 / 测速约定 | `DATA.md` |
| 接口字段实测 | **追加** `API_VERIFICATION.md` |
| 版本 / 0.4 阶段 | `ROADMAP.md` + `CHANGELOG.md` |

原则：docs 必读仍为上表 7 份 + 本索引；研究材料放在 `docs/research/`（如筹码策略说明）；审计证据只追加不抹除（含 `reports/audit/incr_20261105/` 与 v0.4.0-dev 补数过程稿）。未达标前禁止写“稳定盈利 / 实盘就绪 / INTRADAY 生产可用”；快照数字标注日期并以本机当次命令为准。仓库根 `AGENTS.md` 为 Agent 入口，变更时与 SYSTEM / CHANGELOG 同步。
