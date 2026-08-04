# Trading Copilot

## 定位

0.3.9 将 `AI Agent.MD` 的六层思想落为一个透明、可解释、可限制的交易 Copilot。当前版本优先建设市场认知和复盘审计，不把自然语言模型放进真实资金执行链。

Copilot 的执行权限固定为 `NONE`。它只能读取已通过系统质量门的结构化数据，输出证据、假设、确认条件、失效条件和建议调用的确定性规则。信号生成、仓位计算、T+1、交易窗口、KILL_SWITCH、账户权限、风控和 Broker 状态机保持原有唯一执行权。

## 六层映射

1. 数据情报层：`ProviderManager`、标准化行情、数据质量事件和 `intelligence_evidence`。行情优先腾讯；BaoStock/AKShare承担基础资料、历史和公开池备用。东财只用于低频独有数据并受限速与超时隔离。
2. 市场认知层：`quant_system.copilot.engine` 将 MarketRegime、市场宽度、趋势量能、涨跌停情绪、行业扩散、账户状态和近期市场记忆组织成可审计结论。
3. 策略决策层：Copilot 只能建议“调用哪类既有规则”，不能修改策略阈值、仓位上限或下单参数。
4. 交易执行层：仍由 `execution`、`risk` 和 `broker` 完成；Copilot 模块不引用 Broker，也没有下单接口。
5. 账户权限层：数据库约束强制 `advisory_only=1`、`execution_authority='NONE'`、`requires_human_confirmation=1`。
6. 复盘审计层：每次认知循环保存输入哈希、配置哈希、证据来源、可信度、假设、失效条件、限制和报告；`copilot_feedback` 为后续人工评分和结果校准保留不可覆盖的追加记录。

## 使用

```powershell
python -m quant_system copilot --date 2026-07-31
python -m quant_system copilot-review --date latest
```

报告生成在：

- `reports/YYYY-MM-DD/copilot.html`
- `reports/YYYY-MM-DD/copilot.json`

管理看板打开“认知 Copilot”，或点击“生成认知报告”。完整每日 `eod` 任务会在盘后市场数据固化后自动运行 Copilot。

从第二个完整交易日开始，`copilot-review` 会用认知日之后首个已完成交易日的统一口径盘后摘要，判断原有三个情景是 `SUPPORTED`、`INVALIDATED` 还是 `INCONCLUSIVE`。结果只追加到 `copilot_feedback`，不会覆盖原始认知，也不会转成信号或委托。每日 `eod` 会自动校准所有满足条件且尚未复盘的历史认知。

## 输出解释

- `stance`：`OPPORTUNITY_WATCH`、`WAIT`、`DEFENSIVE` 或 `SYSTEM_HALT`。
- `support_score`：启发式证据支持强度，不是统计概率。
- `confirmation`：情景继续成立需要看到的条件。
- `invalidation`：证明情景失效的条件。
- `rule_response`：失效或确认后应调用的确定性系统动作，不是委托指令。
- `input_hash`：结构化输入快照的 SHA-256，可用于审计同一次判断是否使用相同证据。

## 数据投毒与未来函数边界

- 当前认知引擎不读取网页、公告、新闻或用户文本，因此外部文本不能注入系统指令。
- 所有数据库输入按目标交易日和 `as_of_time` 截止；晚于认知时点的数据不会进入该次判断。
- 历史市场记忆只读取目标交易日及以前的完整盘后摘要。
- 后验复盘明确使用下一完整交易日，原认知输入哈希和原报告永不回写，避免把复盘结果伪装成当时已知信息。
- 证据低于 `minimum_evidence_trust` 时结果进入 `SYSTEM_HALT`，而不是用猜测补齐。
- 将来接入外部 LLM 时，也只能消费这份结构化证据包并返回受 schema 校验的建议；不得获得 Broker、账户凭据或任务执行工具。

## 当前限制

当前引擎是确定性认知引擎，不使用外部大模型，也不宣称预测价格或稳定盈利。这样做是为了先验证证据结构、权限隔离、审计和反馈闭环。新闻、公告、题材与资金流等非结构化情报，应在独立可信度、时点和提示注入防护完成后再接入。
