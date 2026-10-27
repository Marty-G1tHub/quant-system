# 版本与路线图

## 1. 版本规则

- 功能线 `0.1→0.2→0.3→0.4`；稳定包 **`0.3.10`**；0.4 开发可用 `0.4.0.devN` / `rcN`  
- **完整 0.4 验收前不把稳定包改为 0.4.0**  
- 唯一来源：`src/quant_system/__init__.py` ≡ `pyproject.toml`  

发布门禁：CHANGELOG · Pytest/Ruff/Black/MyPy · 迁移可重复 · Paper E2E · 实盘默认关 · 审计证据。历史 `1.x` 内部号已归并废弃。

## 2. 0.3 已交付

至 **0.3.10**：大盘实时/盘后 · 尾盘选股+Paper+日报+看板 · 无穿越日线代理 · Copilot 只读与后验 · 规则配置化 · 实盘扩展点（无 QMT 专属）· 回测工作台 · `reset-paper`。  
全文：`reports/audit/v0.3/ROADMAP_0.3_FULL.md`。

## 3. 0.4（受控）

原则：进场逻辑冻结；先执行一致性；数据不够 fail-closed。

| Phase | 内容 | 状态 |
|---|---|---|
| 0 | 基线 + 进场黄金 fixture | 黄金已加 |
| 1 | 模式隔离 + Allocator | 首轮完成 |
| 2 | 订单事件 + 早盘四阶段 | 首轮完成 |
| 3 | 分钟契约、Fill、Replay | 基建+staging；**未解锁 INTRADAY** |
| 4 | 可选止盈止损（默认关） | 引擎在 |
| 5 | E0–E6 / walk-forward / 压力 | **未完成** |
| 6 | rc1 | **未开始** |

仍阻断：可信 receive_time 与规范分钟覆盖 · 更长 PIT/板块史 · E0–E6 与真分钟 E2E。

全文：`reports/audit/v0.4.0-dev/UPGRADE_0.4_PLAN_FULL.md`。  
对标：`EXTERNAL_BENCHMARK_2026-08-04.md`（PIT 优先、回放冻结、可见性、manifest→event hash；walk-forward 仅稳检不自动调参；AI Agent 不进主路径）。

`entry_signal_hash`：fixture 已有；实验 runner 门禁未接。

建议顺序：回归 → 填 PIT → Replay/可见性/晋级 → 共享策略一致 → E0–E6 → 再 rc1。

## 4. 变更记录

| 日期 | 说明 |
|---|---|
| 2026-08-04 | GPT 审计落地：011 PIT、ReplayManifest、可见性；EXTERNAL_BENCHMARK |
| 2026-08-05 | 观察日 PIT；INTRADAY 强制 manifest+关网；promote；骨架→tail_limit；BaoStock backfill；3 月 ~33.8 万行；universe 门禁 |
| 2026-08-05+ | 多轮 bug 审计：多日单账户、T+1 全持仓解锁、日终 cancel、历史 trade_date/风控 as_of、看板互斥等 |
| 2026-08-11 | 本机 Python3.12 重建损坏 `.venv`；文档体系精简维护 |

细节见根 `CHANGELOG.md` Unreleased。
