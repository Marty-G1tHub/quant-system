# 数据补全进度（第二轮，更新：2026-10-29 20:12 CST）

**当前：第二轮进行中（计划项 1–7），尚未完成。** 第一轮（截至 10-29 09:40 CST 全部完成）的记录保留在下方。

## 断点（被中断后从这里接）
- 最新提交：260e504（分支 grokbot/improve-0.4），proj 工作区无未提交改动。
- 计划项状态：1 ST 规则 ✅；2 PIT 回测 ✅；3 公司行为 ✅；4 universe 复核/涨跌停价/pct_change：✅（name_hist 完成后已于 11:41 重跑，staging 已更新）；5 涨停池/分红/停牌：✅（staging）；申万行业历史：无法双源确认时点，不写（遗留）；6 hist2010 校验 + 写主库：等抓取完成；7 遗留与文档：未开始。
- 后台进程（setsid；只有这 7 个属本任务，其余 python 进程属别的项目，不动）：
  - hist2010 日线抓取 6 个（tx/sina 各 3 分片，--shard i/3，tx --sleep 0.6，sina --n 0 --sleep 0.8，--symbols-from main --start 2010-01-01 --end 2023-10-08 --db ../staging/hist2010.sqlite，cwd=proj，日志 logs/hist2010/{tx,sina}_i.log）。11:44 用重建库重启。进度看 staging/hist2010.sqlite 的 xlog（task in sina/tx，ok+empty 合计到 7,903 即完成）。11:47：sina 3,992、tx 3,635 / 7,903。预计 13:20 CST 前后完成（tx 较慢）。
  - ftshare_fetch.py run --wait-quota --interval 1.0（单进程串行，11:40 续跑，日志 logs/ftshare/run.log；11:45 回填到 2026-02-10）。**不得并行再开任何 ftshare 请求**；它不阻塞第 6 项，写主库时以届时已覆盖的交易日为准。
  - 若进程消失（盒子重启等）：先对 staging/*.sqlite 做 quick_check；损坏则用 tmp/rebuild_hist2010.py 的办法（按表全扫描拷出、按数据重建 xlog）；然后用上面的同一参数重启，抓取可续跑。
- 已完成的小步骤（10:50 之后）：
  - 指数 2010~2023 两源抓取完成 → staging/idx2010.sqlite（新浪/腾讯，无 ftshare）。上证日期集合两源完全一致（3,341 日）；OHLC 冲突仅 399001/399006 的 2016-02-04 和 2016-02-29 共 4 行（不写）；深证成指/创业板指成交量口径不同 → 成交量置空。
  - round2_load.py 已在库副本 /workspace/stock-bot/tmp/dry.db 上干跑 migrate/corp/codes/limitpool/limits/universe：迁移到 14，公司行为 +50,015，代码变更 +251，涨停池 +1,290，涨跌停价 +119,884，pct_change 补 127,865 候选，universe 提案更新 180,722（limit_rule 变化 40）。
  - [10:57] 提交 03029c8（三个脚本）；后台 8 个本任务进程健康、无重复/卡死（hist2010 xlog 与 ftshare/name_hist 日志均在 1 分钟内有更新），未清理任何进程。
  - [10:58] round2_load 新增 rulefix（BaoStock 源 1,499 行 is_st=1 却标 MAIN → MAIN_ST），库副本干跑通过；提交。
  - [10:59] 申万行业历史第二来源：申万研究所官方 StockClassifyUse_stock.xls（akshare stock_industry_clf_hist_sw，补中间证书后完整校验 TLS）12929 条/5934 只，存 staging/raw/sw_clf_hist_swsresearch.csv。对比 ftshare sw_hist（去重 15693 条/5227 只）：ftshare 的 outDate 全为空，且 5219/5227 只股票在所有 inDate 上都只有一个现行申万2021一级（例：000001 在 1991 被标成银行，官方当时是旧口径 440101），说明它用现行行业回填历史，不是时点数据。官方 6 位行业码与 801xxx 一级的映射没有官方对照表。结论：无法双源确认时点行业，sector_membership_history 不写，记为遗留。
  - [11:39] [11:1x 事故] 盒子约 11:15 CST 重启，本任务后台进程全部中断（hist2010 6 个抓取、ftshare 逐日回填停在 2026-04-01、name_hist 已于重启前完成 696/696），name_hist 完成后的 PROGRESS 更新也随重启丢失。重启后复查：主库、ftshare.sqlite、name_hist.sqlite quick/integrity 均 ok；hist2010.sqlite 损坏（xlog 树 invalid page、xlog 与 tx_daily 索引条目数不符）。处理：按表全扫描把可读行拷到 staging/hist2010_rebuilt.sqlite，并核对 xlog ok 行数与数据表一致，不一致的删掉 xlog 让抓取器重抓（INSERT OR REPLACE，幂等）。原损坏文件保留不删。
  - [11:45] [11:41] name_hist 完成后重跑（只读 staging）：universe_recheck 复核 181,956 行，改 180,766；停牌两源确认 179,255 + ftshare 停牌且两源无K线 3，仍未知 2,698；ST 新浪简称史与 ftshare 一致：非 ST 21,874、ST 1,471；仍未知 157,934（新浪缺 155,966，两源不一致或边界日 1,968）。limit_pct_build 145 个交易日：PRE_CONFIRMED 735,114、PRE_MISMATCH 15,364、PRE_NO_PREV 107；LIMIT_CONFIRMED 690,095、LIMIT_MISMATCH 1,382、LIMIT_UNCHECKED 59,108（ST 未知，不写）。limit_pool_confirm 143 日：CONFIRMED 10,198、FT_ONLY_LIMIT_UNCHECKED 1,572（不写）；与东财封单额重叠 145 条，一致 138、不一致 7。日志 logs/round2/rerun_after_namehist.log。
  - [11:45] [11:45] hist2010 重建完成：可读行全部拷出（tx_daily 7,749,012、sina_daily 8,442,391、sina_hfq 57,229，新库 integrity ok），xlog 整表不可读，按数据重建：每只股票的数据与 xlog 在同一事务提交，所以有数据即代表该股已完整抓完 → tx ok 3,462、sina ok 3,856；无 hfq 的 2 只（002333、002509）标 sina_hfq failed，与重启前的 failed 2 一致。原 empty/failed 记录丢失，由抓取器重抓。已知现象：203 只新浪行数比腾讯少 5 行以上（如 000016 新浪只有 2022-05 之后），属新浪接口覆盖问题，缺的行只有单源，不写。损坏原件改名为 staging/hist2010.corrupt_20261029_1115.sqlite 保留。11:45 用重建库重启 6 个抓取进程（参数同前），ftshare 逐日回填 11:40 从断点续跑（单进程）。
  - [11:47] [11:47] 复查：6 个 hist2010 抓取（pid 19700/19701/19704/19705/19708/19709）与 ftshare 单进程（pid 17478）都在跑，无重复进程，也没有残留的 rebuild/重跑脚本进程；xlog 与 ftshare 日志都在 1 分钟内有更新。断点区已改成最新状态。
  - [13:38] 一次性续跑检查：盒子约 12:49 CST 又重启过（进程由快照恢复，库文件回到约 11:58 的状态，quick_check 未跑完，xlog 可正常读）。tx 3 个抓取正常推进；sina 3 个（旧 pid 19701/19705/19709）自 11:51 起卡在无超时的 socket 上，xlog 无新增 → 13:36 杀掉并用同一参数 setsid 重启（新 pid 28973/28975/28979），重启后约 45 只/分钟。13:37 进度：sina 4,270、tx 4,408 / 7,903；sina_hfq failed 2（002333、002509）。预计 tx 约 14:40、sina 约 15:00 CST 抓完；未完成则由每日 20:00「A股数据完善续跑」接手。注意：sina 路径请求缺超时，再卡住就同样重启（幂等续跑）。
  - [20:12] 每日续跑检查：盒子约 17:23 CST 又重启（进程由快照恢复）。hist2010 库 16:00 后、ftshare 18:34 后无写入：sina 分片 0/1 卡在 socket（wait_woken），sina 分片 2 旧进程 28979 也卡住，tx 3 个已退出（tx 实际已完成：ok 5,453 + empty 400 = 5,853 = 全部代码，旧注“7,903”有误），ftshare 卡在 poll。处理：quick_check hist2010/ftshare 均 ok；两个抓取脚本 main() 加 socket.setdefaulttimeout(60)（commit 1d9a14e）；杀掉卡死进程，同参数 setsid 重启 sina 3 分片与 ftshare 单进程（tx 重启后立即退出=已完成）。20:07 进度：sina ok 4,699 + empty 208 / 5,853，约 35 只/分钟，预计 20:40 CST 前后抓完。
  - [20:14] 接手第二轮收尾：sina 3 分片（pid 87821/87823/87825）在推进（20:10 进度 5,012/5,853，分片 1 剩约 400 只最慢），ftshare 单进程 87827 在跑（不等它）。新增 backfill_xcheck_fetch.py 子命令 `sina_klc`（对 sina_daily via=json 的代码单进程串行补抓 klc，xlog task=sina_klc，可续跑；klc 仍空/失败则保留 JSON 行不填值），retry 新增 --task/--keys 过滤（只重试 002333、002509 的 sina_hfq）。当前 via=json 272 只，其中 251 只腾讯有更早的数据。
- 下一步：等 hist2010 抓完（完成标准改为 sina、tx 的 ok+empty 各达到 5,853）。之后按顺序：① 对 via=json 的约 257 只股票用新浪 klc 单进程串行补抓（sleep≥0.8；它们 2010~2022 段只有腾讯单源）；② 对 sina_hfq failed 的 002333、002509 用 retry 单进程重试；③ setsid 跑 PYTHONPATH=src ../venv-linux/bin/python scripts/hist2010_validate.py，检查冲突与因子状态；④ 重新复制主库到 tmp/dry.db，round2_load 全步骤干跑；⑤ 新备份 backups/quant_system.<时间>.pre-round2.bak，记录 sha256 与 integrity_check；⑥ --apply 写主库，事后核查，跑 pytest，然后提交；⑦ 第 7 项：遗留清单、DATA_BACKFILL_2026-10.md、CHANGELOG、Page（canvas 6b7894c7…）、清理 /tmp 与 tmp/dry.db

# 第一轮记录（更新：2026-10-29 09:40 CST）

**第一轮：全部完成（09:40 CST）。**

## 阶段7 收尾（完成 10-29 09:40 CST）
- pytest 284 passed / 2 skipped；ruff（src/tests/补数脚本）通过；doctor exit 0；DAILY_PROXY 回测 exit 0。
- post_load_checks 的 `no such column: trade_date` 为临时检查脚本列名写错（corporate_action_bases 用 effective_date），指数代码格式也写错；用 scripts/backfill_post_checks.py 重跑（logs/post_checks_final.json）：integrity ok，OHLC/负量/重复/非交易日/universe 重复均 0。
- universe 状态未知以库内为准：181,279 行（st_known=0 且 halt_known=0，项目写入函数两者联动）；加载报告的 344,206/237,922 为写入前候选成员计数（含被过滤的未上市成员）。
- 11 条 ERROR（reference_data_gate 6、market_analysis_quality_gate 5，07-27~08-11）在写前备份已存在 → 历史事件，非补数引入。
- 提交：d85f90f（核查脚本）、046f290（报告 DATA_BACKFILL_2026-10.md + CHANGELOG）；Page 已加「数据补全」章节。
- 清理：删 staging 4 个库（4.6G）、/tmp probe*/ftp*/ftref.md、pre-load 备份残留 -shm/-wal、重复 dry_cleanup_*.json；两个 .bak 与 sidecar 保留，sha256 复核一致。磁盘已用 26,903,064,576 B → 22,040,338,432 B（释放约 4.86 GB）。

## 阶段5 写主库（完成 20:25 CST，logs/load_apply.log、backfill_load_report.json）
- 旧备份 sha256 复核一致 e432fada…ef59；新备份 backups/quant_system.20261028_201349.pre-load.bak（integrity ok，sha256 同为 e432fada…ef59，证明主库自 10-27 备份后未变）。
- cleanup --apply：成交量 手→股 18,050 行，复跑 0 行。backfill_load --apply 结果与干跑完全一致：daily_bars +3,937,478、index +3,943 修 6、HFQ_FACTOR +14,085、universe_daily +3,643,111、calendar +196、stock_basic +374。
- 写后主库：daily_bars 3,999,965 / index_bars 5,180 / corporate_action_bases 24,492 / universe_daily 3,992,496 / stock_basic 7,903 / trade_calendar 787 / data_quality_events 30；PRAGMA integrity_check ok。

## 阶段4 库副本干跑（完成 20:12 CST，logs/load_dryrun2.log、dry_load_report.json）
- cleanup：成交量 手→股 18,050 行（全 tencent 源），应用后再跑 0 行（幂等）；主板 ST 涨跌停价待修 0。
- load：calendar +196、stock_basic +374（BJ 353）、daily_bars +3,937,478（候选 3,999,865，跳过既有 62,387 且重叠差 0；B 股 2,659 行不在范围）、index +3,943 并修 6 行、HFQ_FACTOR +14,085（不写 870）、universe_daily +3,643,111。
- universe_daily 体量复核：674 个交易日（另 66 日库内已稠密跳过）× 每日 5,285–5,577 只（均值 5,405）= 3.64M，合理；与当日“有K线+停牌”数相比，2025-10 前少约 250 = 北交所旧 83/87/43 代码重复（已换 920 码），之后差 0–5。其中完整状态 3,461,832 行，停牌未知 344,206、ST 未知 237,922（标未知，不猜）。
- 写前审计：量单位可疑 10、超涨跌停跳变 345，抽查均为新股首日/次日、退市整理首日、除权日等真实行情（两源一致），不排除。

## 阶段3 收紧规则全量重跑 validate（完成 19:52 CST，logs/validate_full.json；首轮存 validate_full.round1.json）
- 日线：两源都有 4,002,966；confirmed 4,002,524；冲突 437（成交量不一致）；conflict_third(ftshare 反证) 5；single_sina 118,223（不写）。
- 成交额来源（confirmed 内）：sina=tencent 3,959,120；tencent=ftshare 1,588；置空 41,816（单源 41,771 + 两源不一致 45）。
- 换手率：sina=tencent 3,744,108；tencent=ftshare 1,572；置空 256,844。
- 第三源：库内重叠 62,387 行 close/volume 差 0；ft 重叠 230,418 行差 0。
- 停牌：推断 7,865 个股日；baostock 重叠 338,301 行 both 826 / only_baostock 0 / only_mine 0（首轮 47 个 only_baostock 日已全部消解：新浪 0 量占位 20 行视为无成交，退市尾段东财确认 541 日）；单源有 K 线的 118,203 日标“停牌未知”。
- ST：与 baostock isST 338,301 行一致率 100%；深交所简称变更不一致 2 只 179 日 → 该部分 ST 标未知。
- 因子：confirmed_em 9,908、confirmed_ft 4,177（写）；不写合计 870 = unconfirmed 511 + em 比例不一致 289 + price_consistent_only 67 + conflict_ft 3。
- 指数：5,920 行全部 ≥2 源 confirmed（三源全一致 5,912）；库内 000001.SH 2025-08-01 收盘 12.28 污染、2026-08-11 五指数量按“手”需修。

## 阶段2 全量交叉校验（首轮完成 ≈20:18 CST，logs/validate_full.json）
- 日线：sina 4,121,189 行、tx 4,002,966；两源均有 4,002,966；confirmed 4,002,529；冲突 437（全为成交量不一致，127 只，多为北交所 920 代码与上市首日）；single_sina 118,223（118,208 为北交所旧 83/87/43 代码 JSON，历史已由 920 代码两源确认）。
- 第三源：库内重叠 62,387 行 close/volume 差 0；ft 重叠 230,423 行 close 差 0，但 5 行北交所 ft 量/额与新浪=腾讯矛盾。
- 停牌：首轮 only_baostock 47 日复查：3 日为新浪 0 量占位行，44 日为已退市股最后 K 线后至终止上市前的停牌（东财 tfp 均覆盖）→ 推断缺口而非冲突。
- 因子：发现 ft 比例未参与匹配的漏洞（3 事件比例不一致仍被判 confirmed_ft）。
### 规则收紧（宁缺毋滥，已改 backfill_validate.py / backfill_load.py，含单测）
- (a) 成交额：klc 新浪金额须与腾讯一致才写，否则置空；JSON 回退行仅当腾讯=ftshare 时写 ft 金额，否则置空（不再单源写腾讯金额）。
- (b) 换手率：新浪与腾讯换手率（新补抓）一致才写，否则置空。
- (c) 新浪=腾讯但 ftshare 收盘/量矛盾 → conflict_third，排除。
- (d) 因子：ft 比例须一致（否则 conflict_ft）；东财须除权日+理论比例都一致才 confirmed_em；price_consistent_only 不再写库。
- (e) 停牌：新浪 0 量占位行视为无成交；已退市股最后 K 线后、终止上市日前两源均无且东财停牌事件覆盖 → 停牌。
- 试跑：停牌 7,865 日，baostock 重叠 338,301 行 both 826 / only_baostock 0 / only_mine 0；因子 confirmed_em 9,908、confirmed_ft 4,177、conflict_ft 3、em 比例不一致 289、不写合计 870。

## 阶段1 重试 failed/empty（完成 ≈20:10 CST）
- 新增 `backfill_xcheck_fetch.py retry`（每只最多 3 次退避；仍失败/为空保留状态、note 记录，不填值）。日志 logs/xc_retry.log。
- sina failed 3 → 全部成功（002435.SZ 177 行、835985.BJ 485、839946.BJ 485，均 JSON 回退；并补抓 hfq 因子 12/5/5 行）。
- sina empty 26、tx empty 34、sina_hfq failed 27 重试后仍为空/失败 → **标为缺失**，涉及 43 只（两源均空 23 只，多为 2024 年北交所改 920 代码前的旧 83/87 代码，以及 000022/000043/600849/601313 等已换股吸收的旧代码）。
- 现状：sina ok 5938/empty 26；sina_hfq failed 27（"sina hfq factor not available"/接口返回非法）；tx ok 5930/empty 34。


## 状态一览
- 主库 data/quant_system.db：**尚未修改**（mtime 10-06；daily_bars 62,487 / index_bars 1,237 / corporate_action_bases 10,407 / universe_daily 349,385 / stock_basic 7,529 / trade_calendar 591 / data_quality_events 21）。
- 备份：backups/quant_system.20261027_164722.pre-backfill.bak，sha256 e432fada3b9ac846fda73884698f904f66ea402b94c9454c822681b5eeb1ef59（写库前需再校验并再做一次新备份）。
- （已结束）sina 日线交叉校验 3 分片（PID 1385175-77，setsid，写 staging/xcheck.sqlite，WAL+timeout60）。
  进度：`cd /workspace/stock-bot/proj && ../venv-linux/bin/python scripts/backfill_xcheck_fetch.py progress`
  18:14：sina 3989/≈5964 只（约 43 只/分钟，预计 ≈19:00 完成）。tx 已完成（5930 ok + 34 empty）。

## 数据源
- ft_*（staging/ft_backfill.sqlite）= ftshare（market.ft.tech）匿名接口：ft_daily 236,965 行/42 日，ft_adj 893,103/164 日，ft_st 2,046/922 只。额度 429 不绕过，未注册 API key（需 Marty 批准）。
- 日线交叉：新浪（股）+腾讯（手，按 amount/(量×价) 判定）；第三源：库内 baostock/tencent 重叠行 + ft 快照。
- 复权：新浪 hfq 阶跃事件，对 ft adj 与东财 fhps 除权日验证。ST：ft_st，对库内 baostock isST 与深交所简称变更验证。停牌：两源均无 K 线推断，对东财 tfp、库内 tradestatus 验证。指数：新浪/腾讯/ft 三源。

## 已完成阶段与校验（部分数据，sina 约 1000 只时的结果，全量后重跑）
- 日线：sina∩tx 726,178 行，OHLC≤0.005 且量差≤max(200股,1%) 全部 confirmed，冲突 0（冲突率 0.0%）；金额一致性 718,028 行 0 差异；库内重叠 32,192 行 close 差 0、volume 差 0（其中 3,667 行为腾讯“手”口径，清洗后消除）；ft 重叠 41,505 行 close/volume/amount 差异率 0.0%。
- ST：ft_st 与库内 baostock isST 338,301 行一致率 100%（区间含端点）。
- 复权因子：ft 比值匹配 600/600；东财除权日命中 98.7%；价格一致性 100%；confirmed_em 1658、confirmed_ft 742、price_consistent_only 9、unconfirmed 15（unconfirmed 不写）。
- 指数：5,920 行三源 confirmed；发现 000001.SH 2025-08-01 收盘污染 1 行；2026-08-11 五个指数成交量按“手”入库 5 行（待修）；其余 248 行成交量差异仅标记不覆盖（399006 口径偏移）。
- 停牌：推断 1,516 个股日；库内 baostock 停牌 136 中命中 116，only_mine=0，only_baostock=20（待用全量数据复查）。
- 清洗（在库副本上干跑+应用验证，幂等）：(b) 成交量 手→股 18,050 行（全为 tencent 源，应用后再跑 0 行）；(a) 主板 ST 07-06 后涨跌停价：intraday_snapshots 主板 ST 7,223 行全部已是 10%，待修 0 行；universe_daily 仅存规则名 MAIN_ST（比例运行时按日期算）；candidates/signals 3 行非 ST。
- 加载器干跑（库副本，partial 数据）：calendar +196、stock_basic +374、daily_bars +693,986（跳过既有 32,192）、HFQ_FACTOR +2,409、index +3,943 并修 6 行、universe_daily 3.64M 行（体量待复核）。

## 已提交（grokbot/improve-0.4，到 0a48f88，历史已重写；当前 HEAD f4bc776）
backup_db_snapshot、backfill_ftshare、backfill_xcheck_fetch、backfill_universe、backfill_events、backfill_index、backfill_validate、backfill_load、cleanup_daily_volume_units、tests/unit/test_backfill_scripts.py。

## 下一步
1. 等 sina 完成 → 重试 failed/empty（002435.SZ 等）→ `backfill_validate.py --stage all`（setsid，PYTHONPATH=src）→ 复查 20 个 only_baostock 停牌日。
2. 先在库副本跑 cleanup + load 干跑，复核 universe_daily 体量（3.6M 行是否合理）。
3. 校验通过后：新备份+sha256+integrity → cleanup --apply → backfill_load --apply → pytest/ruff/doctor/DAILY_PROXY 回测。
4. 报告 md、CHANGELOG、Page「数据补全」；清理 staging 与 /tmp 临时文件。

---
# 第二轮：完善数据、提升精度（2026-10-29 起，CST）
规则：只用公开、免费、稳定的真实数据源，两源一致才写，不插值；先写 staging，干跑通过后才动主库，动主库前先做新备份并记录 sha256 和 integrity_check；setsid 跑长任务；不碰 /workspace/quant-bot。
git 历史已重写（Binance 已移除）。旧→新哈希：1526b72→f4bc776，205795f→046f290，65c6144→d85f90f，1518512→1ddcb6f，2526428→0a48f88，2dde884→bf79399。CHANGELOG 和报告里没有旧哈希，只有本文件里的已修正。

## 10:00 盘点完成 → logs/DATA_GAP_AUDIT.md（data_gap_audit.json）
- 全部表都只覆盖 2023-10-09 之后，腾讯 2009 年以来的历史没有入库。
- 2023 年及以前退市的股票全部没有日线，存在幸存者偏差。
- pct_change 有 3.94M 行为空；没有每日涨跌停价；涨停池只有 8 天；分钟线为 0；没有历史行业归属；没有分红送转明细。
- universe 状态未知约 18.1 万行。

## 10:00 ftshare 注册调研 → logs/FTSHARE_SIGNUP.md
- 注册方式：手机号加短信登录，没有邮箱注册和注册 API。有免费版；额度没有公开。
- key 的存放位置：/workspace/stock-bot/secrets/ftshare_api_key（目录 700、文件 600，在仓库之外）。

## 09:59 后台任务：2010-01-01 ~ 2023-10-08 历史日线（含退市股）→ staging/hist2010.sqlite
- 命令：`scripts/backfill_xcheck_fetch.py {tx|sina} --symbols-from main --start 2010-01-01 --end 2023-10-08 --shard i/3`，tx 用 --sleep 0.6，sina 用 --sleep 0.8。
- 共 6 个进程，用 setsid 后台运行，日志在 logs/hist2010/。代码集合为 5,853 只（stock_basic 中的股票，含 2010 年起退市的股票）。
- 腾讯按 4 年一段分段抓取；新浪 klc 同时抓 hfq 因子。
- 续跑方法：同一命令重跑即可，xlog 会跳过已完成的。查看进度：`backfill_xcheck_fetch.py progress --db ../staging/hist2010.sqlite`。
- 预计新浪约 2.5 小时、腾讯约 3.5 小时（10:00 实测约 40 和 30 只/分钟）。

## 待办（按价值排序）
1. ST 硬规则：exclude_st 默认为 true，状态未知按 ST 处理；已有持仓可卖不可加。需在候选/信号、PIT 回测、PaperBroker 三处实现，并写单测。
2. PIT universe 回测：未知状态保守排除并计数；point_in_time_universe 和 survivorship_bias 两项指标要如实反映；写单测。
3. 公司行为调整持仓（PaperBroker 和回测）：只用两源确认的事件，未确认的事件只告警；写单测。
4. ST/停牌未知 18.1 万行的复核；每日涨跌停价按规则计算并用收盘价交叉验证；补 pct_change。
5. 涨停池历史：东财池按 qdate 校验，测回溯深度；分红送转两源确认。
6. hist2010 抓完后：校验 → 补日历/universe/ST/复权 → 干跑 → 备份 → 写入。
7. 第一轮遗留项：437 行冲突、BJ 旧代码映射、870 条未确认复权事件、43 只缺数据、399006 成交量口径。
8. 分钟线方案；最后更新报告、CHANGELOG 和 Page，并清理临时文件。

## 2026-10-29 10:08 CST 第二轮 项1+2 完成
- commit 951973e：ST 硬规则（策略/风控/PaperBroker/回测，测试 test_st_hard_rule.py）与 PIT 回测（test_backtest_pit_universe.py）。311 passed / 2 skipped。
- 下一步：ftshare 客户端（key 从 env/文件读取、日志脱敏）→ 查额度 → 限速 → 接口落 staging。

## 2026-10-29 10:20 CST 第二轮 项3 完成（commit 1895b63）
- 除权除息：迁移 012 + data/corporate_actions.py + 回测/PaperBroker 接入 + 13 个单测；324 passed / 2 skipped。
- ftshare：key 只从 env/secrets(600, 在仓库外) 读；日志脱敏；已核对 key 不在仓库与日志。
- 额度：key 调 ftai.chat/api/v1/subscription 返回 401，需手机短信网页登录（只有 Marty 能做，https://ftai.chat/me/profile）。
  决定：串行单进程 1.0 s/次，429 指数退避，连续 429 每 30 分钟探测；响应头无限额字段。
- 后台：ftshare_fetch（st 完成 159 批 2589 行，codechg 完成）；hist2010 sina 916 / tx 757 批 ok。
- 下一步：EM fhps 抓取（第二源）→ 分红两源确认脚本（staging）；然后项4。

## 2026-10-29 10:33 CST 第二轮 项4/7 进行中
- 6ee1ba9：迁移 013 daily_price_limits、014 security_code_changes；scripts/universe_recheck.py、limit_pct_build.py、code_change_confirm.py（只写 staging）。
- 北交所新旧代码：ftshare bse-mapping 248 对 vs 国金证券转载北交所第二批对照表 PDF 242 + 4 家券商公告首批 6 只 → 248/248 一致；生效日 2025-05-06（6 只）/2025-10-09（242 只），ftshare 时间线 246 只同日。非北交所 5 条代码变更只有 ftshare 一源 → UNCONFIRMED。原始文件在 staging/raw（含 sha256）。
- 分钟线：scripts/minute_collect.py（未排程）。实测腾讯 5m 高低价常与新浪不一致（300750 几乎全不一致），免费分钟线无法两源确认 → 只留 staging。
- universe 未知行 181,956：其中 179,255 行当天有两源日线且量>0，可确认未停牌；ST 等 name_hist 完成后跑。

## 2026-10-29 10:50 CST 第二轮 项4/5 进展
- ftshare stk-limit / limit-list / suspension-list 载荷已从 staging 原始库离线核对字段（不新增请求）：stk-limit 为 list[{ts_code, pre_close, up_limit, down_limit, trade_date}]，limit-list 为 list[{symbol, status(limit_up/normal/limit_down), ready, first_limit_up_time, limit_up_break_count, limit_up_seal_value…}]。
- 涨跌停价重建（staging/price_limits.sqlite，25 个交易日 2026-09-23~10-27）：PRE_CONFIRMED 127,865；LIMIT_CONFIRMED 119,884；LIMIT_MISMATCH 2（301139、002731 退市整理期首日，ftshare 无涨跌停，记录不写）；PRE_MISMATCH 19（多为北交所 920 代码，pct 留空）；LIMIT_UNCHECKED 8,014（ST 未知，待 name_hist 完成后复跑）。
- 规则修正（8450ff2，两源：交易所/公司公告 + ftshare）：302 代码段属创业板（300114→302132 中航成飞，深交所披露公告）；未股改 S 股 ±5%（上证发〔2014〕3号 + 每经 2026-07-04 报道 + ftshare），2026-07-06 后仍 5%。单测 +2，全量 326 passed / 2 skipped。
- 代码变更：601313→601360、000043→001914、300114→302132 以实施公告为第二来源 → CONFIRMED（共 251）；600849→601607（日期不一致且为换股吸收合并）、000022→001872（日期差 1 天）保持 UNCONFIRMED。
- 涨停池（81878d7，staging/limit_pool.sqlite）：23 天，两源 CONFIRMED 1,290，冲突 0，ft 有而 ST 未知未核 8；连板数可知 1,190。
- 分红送转复跑（ftshare div 2005-06~2026-10 完成 + 东财 fhps 完成）：CONFIRMED 50,015（含 6 个现金不一致但东财与 HFQ 因子一致）；FT_ONLY 2,775、EM_ONLY 1,053、CASH_MISMATCH 28、TRANSFER_MISMATCH 2 不确认。东财 Q1/Q3 期 TypeError 为该期无数据（接口 result=null），非抓取失败。
- 后台：name_hist 约 416/696；ftshare 逐日任务每日约 10 次请求、1 req/s 串行，回溯到 2010 需 30 小时以上，写主库时以届时覆盖的交易日为准，其余继续后台抓取；hist2010 继续。

## 2026-10-31 20:10 CST routine 巡检
- 主库第二轮入库已于 10-31 00:47 完成（logs/round2/round2_apply_chain.log）：daily_bars 14,022,416，universe_daily 15,156,985，daily_price_limits 690,095，integrity ok，sha256 dc3ffc14…f0dd。
- 新浪曾用名 --all 抓取（ST 第二来源）在 18:22 卡死（硬超时未生效），20:06 已杀掉并用 venv-linux 重启，断点续跑；进度约 1,845/7,903（ok 1,008 / empty 708 / failed 129，旧代码多为 KeyError:0 页面无数据）。
- 待办：曾用名抓完后复跑 universe2010 ST 复核；报告/CHANGELOG/Page「数据补全」收尾。
