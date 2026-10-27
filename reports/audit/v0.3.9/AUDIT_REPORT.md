# 0.3.9 审计报告

> 归档；现行说明见 [`docs/`](../../../docs/README.md)。

审计日期：2026-08-02（Asia/Shanghai）  
结论：通过。Trading Copilot 的后验校准闭环已实现，未扩大交易权限。

## 本轮变更

- 新增 SQLite 迁移 5，为 `copilot_feedback` 增加评估类型、评估版本、观测交易日、结果状态和结果哈希，并对自动复盘建立幂等唯一索引。
- 新增下一完整交易日自动复盘：只使用原认知日之后首个 `is_complete=1` 的盘后摘要。
- 三类情景输出 `SUPPORTED`、`INVALIDATED` 或 `INCONCLUSIVE`，保存原始变化量和确定性判定原因。
- 新增 `copilot-review` CLI、EOD 自动复盘和管理看板白名单按钮。
- 原始认知记录、输入哈希和报告保持不变；反馈为追加记录，不会生成信号、订单或成交。

## 时间完整性与权限检查

- 认知当日没有下一完整交易日时，复盘函数明确拒绝提前生成后验结论。
- 2026-08-02 为周末；本机执行 `copilot-review --date latest` 的截止日为 2026-07-31，返回 `reviews=[]`，没有把周末或未来数据伪装成结果。
- 自动反馈结果固定记录 `execution_authority=NONE`。
- 集成测试确认复盘前后 `signals=0`、`orders=0`，同一认知和观测日重复运行只有一条反馈。

## 实际验收

- `pytest`：147 项通过。
- Ruff：通过。
- Black：100 个文件格式检查通过。
- MyPy：62 个源码文件严格检查通过。
- JavaScript `node --check`：通过。
- SQLite：主库成功升级到 schema migration 5，WAL 与可写检查正常。
- Doctor 离线自检：Python 3.12.13、Windows 11、PAPER、`LIVE_TRADING=false`、KILL_SWITCH 未触发、Copilot 执行权限 `NONE`。
- 浏览器验收：本地面板版本 0.3.9；后验校准区正常渲染；控制台 error/warn 为 0。

## 已知且符合当前决策的状态

- Windows 常驻任务尚未注册；用户此前明确要求暂不注册。
- 唤醒计时器检查需要管理员权限，当前未提升权限，因此 Doctor 只报告状态，不修改系统。
- 2026-07-31 是现有最新完整交易日，尚无下一交易日可用于真实后验校准；首条真实反馈应在下一交易日盘后产生。
- 当前认知引擎仍为确定性 Copilot，不接入外部大模型，不宣称预测准确率或稳定盈利。
