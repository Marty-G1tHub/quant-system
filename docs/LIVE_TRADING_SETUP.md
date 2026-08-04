# 外部实盘适配器接入

## 当前边界

系统默认且首次安装必须保持：

```yaml
# config/app.yaml
live_trading: false

# config/broker.yaml
mode: paper
live:
  enabled: false
```

QMT/xtquant 专属实现已移除，但通用 `ExternalLiveBroker`、实盘配置、Doctor 检查、客户端启动脚本和确认锁均保留。当前仓库没有内置任何可发送真实委托的券商适配器。

mootdx 或通达信公开 TCP 可用于行情、K 线、盘口、财务快照和 F10 数据。它不是券商委托接口。真实交易必须使用开户券商正式授权、账户有权限使用的客户端或 API；不得通过模拟点击、网页 RPA、行情协议或未经验证的第三方私有协议下单。

## 适配器契约

另建一个可安装 Python 包，导出配置的工厂函数，例如：

```python
def create_broker(*, database: Database, settings: dict[str, Any]) -> Broker:
    ...
```

返回对象必须实现 `quant_system.broker.base.Broker` 的全部方法。`health_check()` 必须至少返回：

```python
{"ok": True, "account_id": "与 config/broker.yaml 完全一致的账户 ID"}
```

适配器自身还必须实现委托幂等、券商委托 ID 持久化、回报订阅、断线重连、重连后查询、UNKNOWN 状态恢复、撤单和账户同步。网络异常或无法确认是否已提交时，必须先查询券商，禁止重发。

## 启用前专项验收

1. 在隔离的模拟/测试账户完成连接、查询、委托、部分成交、撤单、拒单、断线和重启恢复测试。
2. 验证 100 股整手、T+1、涨跌停、停牌、可卖数量、手续费和账户 ID。
3. 运行全套 Pytest、Doctor、对账和最小金额真实委托演练，并人工核对券商客户端流水。
4. 将适配器模块、工厂、客户端路径、进程名和账户 ID 填入 `config/broker.yaml` 的 `live` 段，然后设置 `mode: live`、`live.enabled: true`。
5. 在 `.env` 设置 `QUANT_LIVE_TRADING=true`、`QUANT_LIVE_CONFIRM=YES`、`QUANT_LIVE_ACCOUNT_ID=与配置相同`。
6. 确认客户端已登录正确账户后，人工创建空文件 `runtime/live_trading.lock`。
7. 运行 `python -m quant_system doctor --offline`，逐项确认 `live_adapter.readiness.conditions` 全部为 `true`，再进行交易窗口内验收。

可用以下通用脚本启动并等待客户端进程；它不会创建确认锁，也不会下单：

```powershell
.\scripts\start_live_client_and_wait.ps1 `
  -ExecutablePath "C:\券商客户端\client.exe" `
  -ProcessName "client.exe"
```

## 安全门

买入前会重新检查：`broker.mode=live`、`app.live_trading=true`、`live.enabled=true`、环境确认、配置/环境账户 ID 一致、适配器与工厂已配置、客户端进程（如要求）、`runtime/live_trading.lock` 存在且没有任何禁止新增仓位的 Kill Switch。任一失败均抛出明确错误。

`KILL_NEW_ENTRIES`、`REDUCE_ONLY` 或旧 `KILL_SWITCH` 存在时禁止买入，但保留查询、撤单、对账和必要卖出通道；`KILL_ALL_ORDERS` 停止全部自动委托。页面交易按钮始终只支持 Paper，避免浏览器误触实盘。

停用时先创建 `KILL_SWITCH`、撤销未成交委托并对账，然后删除 `live_trading.lock`，将 `.env` 的两个实盘开关恢复为 `false/NO`，最后把 `broker.mode` 和 `live.enabled` 恢复为 `paper/false`。
