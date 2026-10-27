# 数据限制 · 测速归档

字段级实测见 **[API_VERIFICATION.md](API_VERIFICATION.md)**（只追加）。

## 1. 限制披露

1. 免费接口无 SLA。  
2. BaoStock 无盘中行情；腾讯本地行业聚合 ≠ 官方指数；覆盖不足 → HALT。  
3. 长历史分钟不足 → 只能 `daily_proxy`。  
4. 新浪 5m：约 42 交易日、无独立 09:25、无可信历史 receive_time → 仅 staging；**不单独解锁** INTRADAY。  
5. AKShare 全市场快照无可靠源端时间：仅交易窗口备用。  
6. 当前列表回测历史 → 幸存者偏差（近 3 月 PIT 已部分缓解）。  
7. Paper 滑点/部成是近似。  
8. `lookahead_free` 只描述引擎时序。  
9. 旧 0.1「同日收盘成交」收益指标作废。  
10. 策略非投资建议；默认无真实账户连接。

### PIT（P1-4）

表拆分：`universe_daily` · `corporate_action_bases` · `sector_membership_history`。  
观察日：`update-universe-pit`（禁多日倒填）。缺失 ST/停牌/板块 → 原因码，不得用今天冒充。

```text
UNIVERSE_NOT_POINT_IN_TIME / HISTORICAL_ST_UNKNOWN / HISTORICAL_HALT_UNKNOWN
HISTORICAL_BOARD_UNKNOWN / CORPORATE_ACTION_BASE_MISSING / UNIVERSE_COVERAGE_INSUFFICIENT
UNIVERSE_FETCHED_AFTER_ASOF / SYMBOL_NOT_LISTED_ON_DATE / SYMBOL_DELISTED_ON_DATE
```

| 层 | 源 | 说明 |
|---|---|---|
| 上市/退市 | BaoStock `query_stock_basic` | 含退市代码 |
| 当日 ST/停牌 | 日线 `isST`/`tradestatus` | 无日线则 `st_known`/`halt_known=0` |
| 观察日 | 本地当日快照 | 禁倒填 |

```powershell
.\.venv\Scripts\python.exe -m quant_system backfill-universe-pit --start ... --end ... --dry-run
.\.venv\Scripts\python.exe scripts\backfill_universe_3m.py
```

本机参考（2026-08-05）：`2026-05-05`～`2026-08-05`，~65 开市日、~5217 标的、~33.8 万行 `baostock_membership_status_v1` → `reports/audit/v0.4.0-dev/BACKFILL_UNIVERSE_3M_2026-08-05.json`。

TailLimit：`filter_symbols_for_tail_limit`；冻结回放无当日 PIT → fail-closed；`historical_replay` 强制 PIT。

### 分钟晋级

```powershell
.\.venv\Scripts\python.exe -m quant_system promote-minute-data --dry-run
# 研究捷径（非生产真相）：
.\.venv\Scripts\python.exe -m quant_system promote-minute-data --allow-untrusted-receive --symbols 000001,600000
```

门禁：`raw_price`、可信 receive、14:25/14:30/次日退出覆盖、前收等；默认拒 `FETCH_TIME_NOT_ORIGINAL`。  
INTRADAY：`intraday_replay` + manifest + 关网；默认 `tail_limit`；≠ 全市场生产解锁。

### 大盘分析

腾讯可变更；在市表分母有同步误差；量能基线不足则降置信度；叙述无新闻预测。

## 2. 源分工

| 源 | 用途 |
|---|---|
| 腾讯 | 盘中快照、指数、全市场（源端时间） |
| BaoStock | 基础、行业、日历、日线备用、PIT |
| AKShare | 涨停池、增强、部分备用 |
| 新浪 5m | staging only |

## 3. 链路测速

`probe-apis` → `runtime/api_probe.json` + `reports/link_speed/{run_id|latest}/` + `history.jsonl`（只追加）。  
字段：`elapsed_ms`、`ok`、`total_elapsed_ms`、`success_rate`。描述可用性与时延，非 SLA。索引：`reports/link_speed/INDEX.md`。
