# 0.3.2 未来函数与潜在漏洞专项审计

> 归档；现行说明见 [`docs/`](../../../docs/README.md)。原始 `coverage.xml` / `pytest.xml` / `bandit.json` / `pip_audit.json` 已从磁盘删除，数字留在下文。

审计时间：2026-07-29（Asia/Shanghai）  
审计对象：A 股尾盘选股系统 0.3.2  
审计范围：公开数据落库、特征、市场状态、候选评分、信号、风控、PaperBroker、日线代理回测、本地只读看板；QMT 仅审查安全门，不做券商环境验收。

## 技术结论

当前 Paper 模式的已知未来函数路径已清除：实时尾盘信号在 15:00 前不再读取当日完整日线；所有交易决策使用固定 `as_of_time`，快照和行业数据同时按源事件时间与本地获取时间截断；日线代理回测不再使用同一根日线的收盘信号和收盘成交。

本轮发现的高影响执行漏洞也已修复：PaperBroker 的查重、验资、订单、成交、持仓和现金变更进入同一 SQLite 即时事务；模拟成交价不会穿越保护限价；`NaN/Inf`、缺失源时间和未来时间戳不能绕过候选或执行门。

0.3.2 在当前审计边界内准入 Paper 继续运行，但**不批准进入 0.4，也不批准 QMT 实盘**。原因不是仍存在一个已确认的 Paper 未来函数，而是历史逐日股票池/ST/板块成分不完整、免费数据没有 SLA、QMT 环境与回调状态机未实测。任何“系统绝对不存在未知漏洞”结论都不可验证，本报告只声明本轮代码、测试、静态扫描和真实公开数据验收未再发现未处置的 Paper P0/P1 缺陷。

## 已修复问题及证据

| 编号 | 原风险 | 级别 | 0.3.2 处理 | 主要回归证据 |
|---|---|---:|---|---|
| FUT-01 | 14:25 特征可能读取当日完整日线 | P0 | 15:00 前日线/指数截止上一已完成交易日，并限制 `fetched_at <= as_of` | `test_daily_features_stop_at_last_completed_session`、`test_completed_daily_cutoff_never_uses_current_bar_before_close` |
| FUT-02 | 日线代理用 D 日完整 OHLCV 产生信号并在 D 日收盘成交 | P0 | 改为 D 收盘后信号、D+1 开盘入场、最早 D+2 开盘退出 | `test_backtest_signals_after_close_buys_next_open_and_sells_one_day_later` |
| FUT-03 | 次日高低收量可能影响开盘成交 | P0 | 待执行订单只读取开盘、前收和名称；修改 D+1 盘后字段不得改变成交 | `test_next_day_post_open_fields_cannot_change_pending_order_fill` |
| FUT-04 | 快照、信号、市场状态、账户或成交存在未来时间戳注入面 | P1 | 查询统一增加 `event_time/as_of_time/created_at/fetched_at <= evaluation_time` | 买入、卖出、风险、账户和 `test_temporal_integrity.py` 注入测试 |
| FUT-05 | 行业映射可能使用未来生效记录或事后获取记录 | P1 | 同时按 `effective_date` 和 `fetched_at` 截断 | `test_sector_mapping_uses_only_effective_and_observable_rows` |
| DATA-01 | 无效源时间被替换为当前时间，可能伪装成新鲜行情 | P1 | 无法解析时抛出 `DataQualityError`；落库前拒绝未来/越界记录 | `test_invalid_event_time_is_not_replaced_with_current_time`、未来源时间降级测试 |
| DATA-02 | `NaN/Inf` 关键价格在比较中可能绕过滤条件 | P1 | 关键价格必须是有限数值，事件时间和数据源必须存在 | `test_non_finite_critical_price_is_rejected`、`test_missing_source_event_time_is_rejected` |
| EXEC-01 | PaperBroker 查重、验资和入账非原子，并发时可能超用现金 | P1 | 全流程放入 `BEGIN IMMEDIATE` 事务 | `test_concurrent_orders_cannot_overspend_paper_cash` |
| EXEC-02 | 模拟滑点可能使买入成交价高于保护限价 | P1 | 滑点基于观察价，买价不高于限价、卖价不低于限价 | `test_fill_price_never_crosses_buy_protection_limit` |
| WEB-01 | 时间字段写入 `innerHTML` 未统一转义，且缺少浏览器安全头 | P2 | 时间统一 HTML 转义；增加 CSP、禁止嵌入、`nosniff`、API `no-store` | `test_dashboard_page_and_api` |

## 时点定义与适用范围

- 实时尾盘：决策时点是一次任务开始时固定的带 Asia/Shanghai 时区时间；不得在循环内用更晚时间重新扩大数据集。
- 日线/指数：14:25 只能使用上一已完成交易日；15:00 后才能使用当日完成日线。
- 盘中快照：`trade_date` 必须等于目标交易日，且 `event_time`、`fetched_at` 均不得晚于决策时点。
- 行业：映射不得晚于已完成日线截止日，映射和行业强度的获取时间不得晚于决策时点。
- 执行：买入只消费决策时点前创建的信号和市场状态；买卖、风险和 Paper 盯市均忽略未来快照。
- 回测：`lookahead_free=true` 只覆盖信号、入场、退出和组合估值时序；不代表输入股票池是完整的历史时点股票池。

## 自动化与真实数据验收

| 验收项 | 结果 | 证据 |
|---|---:|---|
| Pytest | 123/123 通过，0 failure、0 error、0 skip | `pytest.xml` |
| 行覆盖率 | 77.25% | `coverage.xml` |
| Ruff | 通过 | 0 issue |
| Black | 通过 | 90 个文件无需重排 |
| MyPy strict | 通过 | 56 个源文件 0 issue |
| 版本一致性 | 通过 | 源码、editable 包元数据、运行中面板均为 0.3.2 |
| pip-audit | 53 个解析依赖，0 个已知漏洞 | `pip_audit.json` |
| Bandit | 0 High | `bandit.json` |
| 真实公开数据 smoke | 成功，Paper、`live_account_modified=false` | 2026-07-29 01:46 运行；市场数据日 2026-07-28 |
| 当前库未来记录抽查 | 5 项均为 0 | 日线未来日、快照未来事件/获取、未来信号、未来成交 |

Bandit 报告中的 22 个 Medium 均为低置信度 B608：动态部分只生成固定数量的 `?` 占位符、固定白名单表名或二选一比较运算符，值仍通过 SQLite 参数绑定。2 个 Low 是 Doctor 使用不带 shell 的固定 `tasklist/schtasks/powercfg` 参数列表。人工复核未发现外部输入能够进入 SQL 标识符或 shell 命令；因此不按可利用漏洞计入，但原始扫描结果完整保留。

覆盖率不是“无漏洞证明”。当前关键纯逻辑覆盖率为：特征 97%、回测 91%、PaperBroker 94%、风险 87%、策略 86%、Web 88%；总计 77.25%。QMT 仅 41%，与用户暂不上线 QMT 的现实一致，也是继续禁止实盘的证据。

## 三个月无穿越代理回测

命令：

```powershell
.\.venv\Scripts\python.exe -m quant_system backtest --start 2026-04-29 --end 2026-07-28
```

样本为 61 个交易日、6,828 行、114 只股票。结果为 0 笔成交、3 条未成交、总收益 0、最大回撤 0。3 条未成交均是最后一个样本日产生信号但没有下一交易日开盘数据，原因码为 `NO_OPEN_QUOTE`；引擎没有用最后一日收盘价强行成交，这正是无穿越门生效的预期结果。

该结果不能用于评价策略盈利能力。输出明确记录：`daily_proxy=true`、`lookahead_free=true`、`entry_uses_next_open_only=true`、`point_in_time_universe=false`、`survivorship_bias=true`、`future_adjustment_factor_used=false`。旧 0.1 报告中的同日收盘代理成交结果已失效。

## 尚未消除但已封闭的风险

1. QMT 账户、回调、重连、券商委托 ID、断线后 UNKNOWN 恢复没有真实环境证据。配置继续保持 `mode=paper`、`qmt.enabled=false`、`LIVE_TRADING=false`。
2. 本地历史库没有完整逐日成分股、历史 ST 状态、退市整理状态、逐日行业成分和源端盘口队列，因此代理回测存在幸存者偏差和成交误差。
3. AKShare、BaoStock、腾讯免费接口无商业 SLA，字段、限流和可用性可能变化。系统的处理是失败关闭或降级并留证，不是保证数据永远可用。
4. 自动化覆盖率 77.25%，外部供应商和 QMT 分支受环境限制。核心 Paper 时序有注入与扰动测试，但无法穷举所有未知输入和操作系统故障。
5. Windows 任务计划按用户要求暂不注册；Doctor 显示任务不存在、唤醒计时器需要管理员权限。这不影响手工任务验收，但不能视为调度验收完成。

## 准入判断与下一步

- Paper 0.3.2：**准入继续影子运行**。
- 14:25 实时策略：只有覆盖率、时滞、指数、行业和参考数据质量门全部通过时才准入；否则 HALT/空仓。
- 三个月结果：**只通过引擎时序验收，不通过收益有效性验收**。
- QMT：**不准入**。
- 0.4：**暂不进入**。建议先完成至少 5 个真实交易日的 14:20–14:45 连续影子记录，统计源端时滞、候选稳定性、降级次数和所有 HALT 原因；随后再做一次同口径复审。

## 证据清单

- `reports/audit/v0.3.2/pytest.xml`
- `reports/audit/v0.3.2/coverage.xml`
- `reports/audit/v0.3.2/pip_audit.json`
- `reports/audit/v0.3.2/bandit.json`
- `reports/backtest/20260729_014711_2026-04-29_2026-07-28/metrics.json`
- `reports/backtest/20260729_014711_2026-04-29_2026-07-28/equity.csv`
- `reports/backtest/20260729_014711_2026-04-29_2026-07-28/unfilled.csv`
