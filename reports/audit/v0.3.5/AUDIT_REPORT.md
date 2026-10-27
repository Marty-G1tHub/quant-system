# 0.3.5 实盘扩展框架纠正审计报告

> 归档；现行说明见 [`docs/`](../../../docs/README.md)。

审计日期：2026-07-29（Asia/Shanghai）  
默认运行模式：PaperBroker  
QMT 状态：专属适配器与 xtquant 依赖已移除  
通用实盘状态：配置、网关、安全门、Doctor、脚本和文档入口已恢复；未安装真实券商适配器

## 需求纠正

0.3.4 将“当前不通过 QMT 交易”错误解释为“永久删除所有实盘能力”。0.3.5 纠正为：

- 不恢复 QMT/xtquant 专属实现。
- 保留未来对接通达信或其他券商客户端的通用 Broker 扩展点。
- 行情 Provider 与交易 Broker 分离；mootdx/通达信公开 TCP 只按行情能力使用。
- 未配置具体券商授权适配器时必须失败关闭，不能虚构交易 API。

## 实施与安全检查

1. `config/app.yaml` 恢复 `live_trading: false`，`config/broker.yaml` 恢复 `paper/live` 双模式及通用适配器配置；默认值不具备实盘条件。
2. `.env.example` 恢复实盘开关、人工确认、账户复核、适配器和客户端进程变量。
3. 新增 `ExternalLiveBroker` 延迟加载网关。工厂必须返回完整 `Broker` 实例，连接后 `health_check.account_id` 必须与配置一致。
4. 买入每次发送前重新检查模式、应用开关、适配器开关、环境确认、配置/环境账户一致、确认锁、适配器模块、客户端进程和 KILL_SWITCH。
5. KILL_SWITCH 禁止买入，但保留只读连接、查询、撤单、对账和必要卖出。
6. 管理页面能显示 LIVE 警告，但页面交易按钮继续只允许 Paper，避免浏览器误触实盘。
7. Doctor 在默认模式报告所有实盘准备条件，不导入未配置适配器、不发送委托，也不泄露完整账户 ID。
8. 新增通用 `scripts/start_live_client_and_wait.ps1`；它只启动/等待用户指定客户端，不创建确认锁、不发送委托。
9. 新增 `docs/LIVE_TRADING_SETUP.md`，明确适配器工厂契约、专项验收步骤、启停顺序和安全门。

## 验收证据

- Pytest：139 项通过。
- Ruff：通过。
- Black：93 个文件通过。
- MyPy：56 个源文件通过。
- PowerShell：`start_live_client_and_wait.ps1` 语法解析通过。
- Editable 安装：`quant-system 0.3.5` 安装成功，运行时版本输出 `0.3.5`。
- 离线 Doctor：Windows、Python、SQLite 和 PaperBroker 正常；模式为 `PAPER`，`live_trading=false`，实盘确认/账户/适配器/确认锁均未满足，未发生真实账户访问。
- 测试覆盖：安全门缺失拒绝、Paper/Live 混用拒绝、错误账户拒绝、适配器延迟加载、KILL_SWITCH 阻止买入、熔断下允许连接和卖出、Doctor 不导入未配置模块、页面 LIVE 模式禁用交易按钮。

## 保留限制

- 当前仓库仍没有可发送真实委托的通达信或券商适配器，因此不能用于真实下单。
- “通达信软件接口”必须进一步确定具体券商、客户端版本、授权 API、账户权限和回调协议；不同券商即使使用相似客户端，也不能假定交易接口一致。
- 通用网关不能替代适配器自身的券商订单查询、回报订阅、幂等恢复、断线重连和 UNKNOWN 状态处理；这些是未来适配器专项验收的强制项。
- 默认 smoke-test、管理页面和当前自动验收仍固定使用 PaperBroker，不访问真实账户。
