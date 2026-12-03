# 增量补数状态 2026-11-05

## 目标
补齐主库 `data/quant_system.db`：2026-10-28 ~ 最新已收盘日（源端未出则到 11-04）的
trade_calendar / daily_bars(raw) / universe_daily / index_bars / daily_price_limits / limit_up_records。

## 当前基线（查询时）
- daily_bars / universe_daily / index_bars / daily_price_limits / limit_up_records：max=2026-10-27，窗口内 0 行
- trade_calendar：已到 2026-12-31（含窗口 7 个开市日）
- stock_basic active stock：5580
- 写前备份：`/workspace/stock-bot/backups/quant_system.20261105_133550.pre-incr-20261105.bak`（已存在，sha256 见 sidecar）

## Staging 已有（前次中断留下，可续跑）
- xcheck.sqlite：tx_daily / sina_daily 已覆盖 10-28~11-04（约 5570 / 5134 只/日）
- idx_sina / idx_tx：7 指数 × 6 日
- ftshare：stklimit / susp / limitlist_* 已到 20261104
- uni_lists：5945 行

## 11-05
腾讯日K按日查询未返回 2026-11-05 K 线（收盘后源端可能尚未发布）；本轮以 **2026-11-04** 为截止日。

## 步骤
1. [ ] 干跑 validate（apply_incr.py 无 --apply）
2. [ ] 写库 bars+index（apply_incr.py --apply）
3. [ ] universe_daily 窗口
4. [ ] daily_price_limits 窗口（staging→主库）
5. [ ] limit_up_records 窗口
6. [ ] post_checks + 覆盖统计
7. [ ] 最终报告

## 进度日志
- 2026-11-05 15:20+08：接手续跑；确认主库仍停在 10-27；沿用既有备份与 staging。

- 2026-11-05 15:17+08：启动 validate 干跑（apply_incr.py，无 --apply）
