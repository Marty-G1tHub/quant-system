# 数据字典

`daily_bars` 的 `raw_price=1,adjustment=raw` 用于成交和涨跌停；复权序列必须写不同 `adjustment`。`intraday_snapshots.event_time/fetched_at` 用于新鲜度判断。`features.feature_json` 保存信号时点特征快照。`signals`、`orders`、`trades` 分别是意图、委托状态机、不可变成交。`positions.sellable_quantity` 实施 T+1。`market_regimes.reasons_json` 和 `risk_events.details_json` 保存可审计原因。

`stock_sector_mapping` 保存带 `effective_date/data_source/fetched_at` 的股票行业归属历史；取数时只使用每只股票最新生效日。`sectors.constituent_count/quote_coverage/aggregation_method` 披露本地行业聚合的成分数量、行情覆盖率和计算口径。`data_source=tencent_local_aggregate` 表示基于腾讯个股行情的中位数代理，不是官方行业指数。

0.3 市场分析表：`market_intraday_snapshots` 每个采集时点保存五大指数、涨跌家数、量能、涨跌停、覆盖率、最大时滞和分来源状态；`market_analysis_results` 保存 REALTIME/EOD 的状态、五分项指标、原因、风险和数据质量；`sector_rotation_snapshots` 保存行业时点排名、上涨比例、涨停扩散和覆盖率；`market_daily_summaries` 固化每个交易日的盘后结论与报告路径。时点表使用唯一键 UPSERT，不删除日内历史。

0.3.9 认知审计表：`copilot_reasoning_runs` 保存市场认知立场、引擎版本、输入/配置哈希、可证伪假设、建议与禁止动作、限制和报告路径；`intelligence_evidence` 保存每条结构化证据的来源表、来源记录、数据源、可信度、新鲜度和内容哈希；`copilot_feedback` 追加保存后验结果、复盘经验和可选人工评分。自动反馈额外记录 `review_type`、`evaluation_version`、客观观测交易日、支持/证伪状态与结果哈希，同一认知、观测日和评估版本只能写入一次。Copilot 记录的执行权限由 CHECK 约束永久固定为 `NONE`。

全表定义、主键、外键和索引见 `migrations/`。
