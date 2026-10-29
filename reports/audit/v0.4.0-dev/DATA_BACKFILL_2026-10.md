# 数据补全报告（2026-10-27 ~ 10-29，分支 grokbot/improve-0.4）

原则：只用公开、免费、真实接口；**两源一致才写库**，不一致/单源一律置空或标“未知”，不插值、不编造。写库前做了在线备份并校验 integrity 与 sha256。所有抓取均经 box 自身网络（用户电脑离线，未经用户电脑）。

## 1. 数据源与实测结论
| 数据 | 主源 | 校验源 | 实测结论 |
|---|---|---|---|
| 日线 OHLCV | 新浪 K 线（股） | 腾讯 K 线（主板/创业板为“手”，按 amount/(量×价)≈100 判定后换算为股） | 两源重叠 4,002,966 行，confirmed 4,002,524，冲突 437（全部为成交量，0.0109%） |
| 第三源反证 | ftshare（market.ft.tech 匿名接口，即 staging 中的 ft_* 表）+ 库内既有 baostock/tencent 行 | — | ft 重叠 230,418 行 close/量/额差异率 0；库内重叠 62,387 行 close、量差 0；ft 反证剔除 5 行 |
| 成交额/换手率 | 新浪 | 腾讯（换手率另行补抓），JSON 回退行用 ftshare | 两源一致才写，否则 NULL |
| 停牌 | 两源均无 K 线推断 | 东财停复牌（tfp）、库内 baostock tradestatus | 推断 7,865 个股日；与 baostock 338,301 行重叠 both 826 / only_baostock 0 / only_mine 0 |
| ST | ftshare ST 区间（含端点） | 库内 baostock isST、深交所简称变更 | 与 baostock 一致率 100%（338,301 行）；深交所简称不一致 2 只 179 日 → 标未知 |
| 后复权因子事件 | 新浪 hfq 阶跃 | ftshare adj 比例、东财分红送转除权日+理论比例 | ft 窗口内匹配 4,180/4,181；东财除权日命中 96.1%；价格一致性 100% |
| 指数日线 | 新浪 | 腾讯、ftshare | 5,920 行 ≥2 源 confirmed，三源全一致 5,912 |

BaoStock 在本轮不可用（未作为新数据源，仅用库内既有 baostock 行做校验）。ftshare 遇 429 额度限制未绕过，**未注册 API key（是否注册由 Marty 决定）**。

## 2. 写入量（主库 data/quant_system.db）
| 表 | 写前 | 写后 | 变化 |
|---|---|---|---|
| daily_bars | 62,487 | 3,999,965 | +3,937,478（跳过既有 62,387 行，且与新数据差 0；B 股 2,659 行不在范围） |
| index_bars | 1,237 | 5,180 | +3,943，修 6 行 |
| corporate_action_bases | 10,407 | 24,492 | +14,085（HFQ_FACTOR，源 sina_hfq_xchecked_v1） |
| universe_daily | 349,385 | 3,992,496 | +3,643,111（源 public_exchange_lists_st_halt_v1，674 个交易日；另 66 日库内已稠密跳过） |
| stock_basic | 7,529 | 7,903 | +374（BJ 353 / SZ 12 / SH 9） |
| trade_calendar | 591 | 787 | +196（2023-10-09 ~ 2026-12-31） |
| data_quality_events | 21 | 30 | +9（清洗/修复/加载留痕） |

覆盖：日线 5,683 只、2023-10-09 ~ 2026-10-27，中位数 740 行/只；7 个指数（000001/000016/000300/000852/000905/399001/399006）各 740 行。

清洗：
- 成交量 手→股 18,050 行（全为 tencent 源），复跑 0 行（幂等）。
- 主板 ST 2026-07-06 后涨跌停价：intraday_snapshots 7,223 行已是 10%，修改 0 行。
- 指数修复：000001 2025-08-01 收盘 12.28（污染）→ 3,559.952（三源一致）；2026-08-11 五个指数成交量按“手”入库 → 已换算为股。

## 3. 入库后核查（scripts/backfill_post_checks.py，logs/post_checks_final.json）
- integrity_check ok；daily_bars OHLC 违规 0、负量/负额 0、主键重复 0、非交易日 K 线 0；universe 重复 0；HFQ 因子 ≤0 为 0；指数 OHLC 违规 0。
- 写前审计 345 个超涨跌停跳变、10 个量单位可疑：抽查均为新股首日/次日、退市整理首日、除权日等真实行情（两源一致），保留。
- pytest：284 passed / 2 skipped；ruff（src、tests、补数脚本）通过；doctor exit 0（paper 模式，live_trading=false）。
- DAILY_PROXY 回测（2026-05-01 ~ 08-03，输入 1,002,749 行 / 5,558 只）exit 0：总收益 1.26%、Sharpe 2.16、最大回撤 −0.12%、3 笔交易，样本量告警。输出 reports/backtest/daily_proxy/20261028_202752_2026-05-01_2026-08-03。

### 质量门 ERROR 复核
data_quality_events 中 11 条 ERROR（reference_data_gate 6、market_analysis_quality_gate 5，2026-07-27 ~ 08-11 产生，内容如“板块行情为空”“所有市场数据源均无可用数据”）**在 10-27 写前备份中已全部存在**，属历史运行事件，与补数无关。本轮新增 9 条：info/INFO 2、WARN 7（6 条 index_bar_repair、1 条 index_volume_definition_diff）。

post_load_checks.log 中的 `no such column: trade_date` 是临时检查脚本对 corporate_action_bases（列名为 effective_date）写错列名，且指数代码格式写错（库内不带 .SH 后缀）；已用正式脚本 backfill_post_checks.py 重跑，数据无问题。

## 4. 缺失 / 未知（未填值）
- **成交额 NULL 38,874 行、换手率 NULL 249,711 行**（新写入行中，两源不一致或仅单源）。
- **日线冲突 437 行 + ft 反证 5 行**未写；**single_sina 118,223 行**未写（主要为北交所改 920 代码前的旧 83/87/43 代码，历史已由 920 代码两源确认）。
- **43 只缺失**：重试 3 次仍为空/失败（两源均空 23 只，多为北交所旧代码及 000022/000043/600849/601313 等已换股吸收的旧代码）；sina_hfq 失败 27 只。
- **复权事件 870 个未写**：unconfirmed 511、东财比例不一致 289、仅价格一致 67、与 ft 冲突 3。
- **universe_daily 状态未知 181,279 行**（st_known=0 且 halt_known=0；项目写入函数在任一状态未知时两者一并标未知）。加载报告中的 344,206 / 237,922 为写入前按候选成员计数（含当日未上市、被写入函数过滤的成员），以库内 181,279 为准。
- 指数 399006 有 248 行成交量口径偏移，仅标记（DQ 事件），未覆盖。
- 停牌推断对东财停牌事件覆盖率 60.7%（东财事件不全，不作为否证）。

## 5. 遗留限制
1. 回测仍输出 point_in_time_universe=false / survivorship_bias=true：universe_daily 已补，但回测尚未接入 PIT 成员。
2. B 股不在范围；北交所旧代码历史以 920 代码为准。
3. ftshare 匿名额度受限，未注册 API key（需 Marty 批准）；BaoStock 不可用。
4. 量价差异 0.005 / max(200 股,1%) 阈值内视为一致，入库值取新浪。

## 6. 备份与可回滚
- backups/quant_system.20261027_164722.pre-backfill.bak
- backups/quant_system.20261028_201349.pre-load.bak
- 两者 sha256 均为 e432fada3b9ac846fda73884698f904f66ea402b94c9454c822681b5eeb1ef59（证明写前主库未变），integrity ok；sidecar .sha256 同目录。
- 回滚：停服务后用任一 .bak 覆盖 data/quant_system.db。

## 7. 脚本（scripts/）
backup_db_snapshot、backfill_ftshare、backfill_xcheck_fetch（含 retry）、backfill_universe、backfill_events、backfill_index、backfill_validate、backfill_load、cleanup_daily_volume_units、backfill_post_checks；单测 tests/unit/test_backfill_scripts.py。

## 8. 清理与磁盘
- 已删除 staging 中间库（dryrun.db、final.sqlite、ft_backfill.sqlite、xcheck.sqlite，合计约 4.6G）、/tmp 探测脚本与 ftshare 探测文件、pre-load 备份残留 -shm/-wal、重复的干跑明细 json。重新校验需重新抓取。
- 两个备份与 sha256 sidecar 保留，清理后 sha256 复核一致。
- 磁盘已用：26,903,064,576 B → 22,040,338,432 B（释放约 4.86 GB），剩余约 107G。
