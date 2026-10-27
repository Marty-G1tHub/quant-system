# 系统全貌

包：**0.3.10** · 开发轨：**0.4.0-dev** · 维护：2026-08-11

Windows 本机 **A 股低频「尾盘涨停接力」工程验证系统**：免费行情入库 + 质量门 → 14:25 `TailLimitStrategy` → 默认 **PaperBroker**（T+1）→ `DAILY_PROXY` 可用；**INTRADAY_REALISTIC 未生产解锁**（fail-closed）。本地看板仅 `127.0.0.1`。只读 Copilot。可选计划任务默认不注册。

**不是**投顾；**不**承诺盈利；**无**内置已验收实盘券商委托。

## 1. 当前结论

| 项 | 状态 |
|---|---|
| Paper / Doctor / 日线代理回测 / 看板 | 可用 |
| 发布 0.4.0 | **否** |
| `INTRADAY_REALISTIC` 生产解锁 | **否**（有 VALID 分钟时可跑 TailLimit 事件流骨架） |
| 默认实盘 | **否**（`broker.mode=paper`，`live_trading=false`） |
| QuantSystem 计划任务 | **默认不注册** |
| 历史股票池 PIT | 近 3 个月 BaoStock 成员+ST/停牌已回填；更长区间/板块史仍缺 |
| `entry_signal_hash` | 仅黄金 fixture；实验门禁未接库 |
| 分钟晋级 | `promote-minute-data`；默认拒 `FETCH_TIME_NOT_ORIGINAL` |
| 稳定包版本 | `0.3.10` |

### 安全边界

1. 默认 Paper；勿随意建 `runtime/live_trading.lock`。  
2. 行情接口 ≠ 交易接口。  
3. INTRADAY 数据不足必须失败，**禁止**隐式降为 DAILY_PROXY。  
4. 成交/涨跌停用原始价；复权只做趋势特征。  
5. 14:25 不得读未来；14:30 委托不得用 14:30 结束 K 伪装可得。  
6. 提交 ≠ 成交；不确定则查询恢复，禁止盲重发。  
7. 不宣称稳定盈利 / 实盘就绪。  
8. 不注册计划任务，除非用户明确授权。

## 2. 目录与入口

```text
src/quant_system/  tests/  config/  migrations/001–011
scripts/  data/  runtime/  logs/  backups/  reports/  docs/
```

| 类别 | 处理 |
|---|---|
| 源码 / config / migrations / docs / `reports/audit` 结论 | **保留** |
| `data/quant_system.db` | **当前工作库**（日线、快照、PIT）。不是旧副本 |
| `backups/` | **只留最新一份**恢复点 |
| 日报、回测产物、`data/cache`、过期日志 | 可再生成；旧的已清 |

```powershell
.\.venv\Scripts\python.exe -m quant_system doctor --offline
.\.venv\Scripts\python.exe -m quant_system --help
```

若快捷方式静默失败：检查 `.venv` 是否仍指向已删除的基座 Python；用本机 Python 3.12 重跑 `scripts\install.ps1`。详见 [GUIDE.md](GUIDE.md)。

## 3. 能力地图

| 能力 | 状态 |
|---|---|
| 日历 / 基础 / 行业映射（BaoStock） | 可用 |
| 盘中快照 / 五大指数（腾讯） | 可用 |
| 涨停池等（AKShare） | 可用（源端不稳定） |
| 今日大盘 / 盘后 | 可用 |
| 14:25 选股 + 14:30 Paper 买 | 可用 |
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
  → 特征 → Regime → TailLimit → Allocator → 风控
  → Broker → 状态机 → 账本/报告
```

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

- 主库 `data/quant_system.db` · schema 以 migrations 为准（含 **011** PIT）· WAL  
- 恢复：停面板/任务；备份 DB+WAL+SHM  

### 交接参考（2026-08-04，文件已不在磁盘）

当时备份 SHA-256：`05fe34c4d4c39c6d6ce4d9b493d040c6b79149abe9294c76c079cfb2236b42fc`。  
该 `.db` 已在后续整理中删除。数字与结论仍见 `reports/audit/v0.4.0-dev/HANDOFF_2026-08-04.md`。

当前磁盘只留一份恢复点：`backups/quant_system_2026-08-11_151503.db`。  
工作库 `data/quant_system.db` 仍含日线（约 2025-08 起）、盘中快照与 PIT，供现行回测与 Paper 使用。

### 后续关键数据节点

| 日期 | 事件 |
|---|---|
| 2026-08-05 | 3 个月 PIT ~33.8 万行；见 `BACKFILL_UNIVERSE_3M_2026-08-05.json` |
| 2026-08-05 | 清理不可信分钟；`CLEANUP_UNTRUSTED_MINUTE.json` |
| 2026-08-11 | 损坏 Codex 基座 `.venv` 用本机 Python3.12 重建；看板 8765 恢复 |

## 7. 0.4 阻断

| ID | 内容 |
|---|---|
| P1-3 | 规范分钟、竞价、公司行动、可信 receive_time |
| P1-4 | 更长区间 PIT / 板块史 |
| P1-5 | E0–E6、walk-forward、样本外、真分钟 E2E |

计划：[ROADMAP.md](ROADMAP.md)；全文归档 `reports/audit/v0.4.0-dev/UPGRADE_0.4_PLAN_FULL.md`。

## 8. 验收

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m quant_system doctor --offline
```

相关：[GUIDE](GUIDE.md) · [ARCHITECTURE](ARCHITECTURE.md) · [TRADING](TRADING.md) · [DATA](DATA.md) · [API_VERIFICATION](API_VERIFICATION.md) · [ROADMAP](ROADMAP.md)
