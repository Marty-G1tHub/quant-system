## 总体判断

这份审计建议**方向正确，约 8/10**。最有价值的不是外部项目名单，而是再次确认了你现有路线的三个重点：

1. 历史逐日股票池与幸存者偏差；
2. 分钟数据的时点可见性；
3. Paper、Replay、回测之间的确定性一致性。

它适合作为**外部对标备忘录**，不应直接当成开发规格书，更不适合照着外部项目改架构。报告自身也明确主张借鉴数据时点、回放一致性和成交保守性，而不是更换整个系统或引入 AI 荐股主链路。

---

# 一、可以直接采纳的部分

## 1. P1-4 历史逐日股票池，优先级最高

报告建议构建逐日、可版本化的 point-in-time 股票池，并要求回测不能使用当前在市列表倒推历史，这是完全正确的。

这正好对应你现有路线图中的 P1-4。项目目前已经明确披露：

* 历史股票池尚未重建；
* 当前股票列表回测存在幸存者偏差；
* 在该问题解决前不能把回测描述成历史无偏结果。

但建议不要马上按报告中的示例，一口气把所有字段塞进一张 `universe_daily` 表。应先确定数据粒度。

### 推荐拆成三类数据

**逐日股票池状态：**

```text
trade_date
symbol
is_listed
is_tradable
is_st
is_suspended
board
list_date
delist_date
limit_rule_version
source
effective_at
fetched_at
record_hash
```

**公司行动基准：**

```text
symbol
effective_date
action_type
raw_prev_close
adjustment_factor
source
fetched_at
record_hash
```

**历史行业归属：**

```text
symbol
sector_id
effective_from
effective_to
source
fetched_at
record_hash
```

不要把行业、公司行动、股票可交易状态强行合成一张超宽表。它们的更新频率、来源和有效期不同。

### 必须先写的验收测试

* 某股票上市日期晚于回测日时，不能进入股票池；
* 已退市股票在退市前仍可按历史状态出现，退市后排除；
* 缺少某日 ST、停牌或上市状态时，不得默认使用当前状态；
* 回测日期早于数据 `fetched_at` 时，不得读取该记录；
* 股票池不完整时标记 `survivorship_bias=true` 或直接阻断“可比收益”报告；
* 禁止读取当前 `stock_basic` 后倒填全部历史日期。

---

## 2. P1-3 回放期禁止外部数据变化

报告提出“预载数据、回放期间零数据 I/O”，核心思想值得采纳，但需要改写得更精确。

不必机械地禁止所有磁盘 I/O，真正应该禁止的是：

> **回放开始后，不得访问外部网络、实时 Provider、可变化缓存或未冻结数据库视图。**

合理实现方式可以是：

```text
已校验 minute_bars
→ 建立 immutable replay manifest
→ 计算输入哈希
→ 启动 Replay
→ 回放期间 Provider 网络调用全部抛错
→ 只能读取该 manifest 指定的数据快照
```

本地 SQLite 只读快照、预载内存或冻结后的临时数据库都可以。关键不是“完全没有 I/O”，而是输入在整个回放期间不可变化。

这与项目现有架构中固定 `as_of_time`、限制 `event_time` 和 `fetched_at` 的原则一致。

---

## 3. 加强分钟事件可见性测试

报告提出的两条规则应该直接转化为测试：

* 14:25 决策只能看到决策时刻之前已经结束、且已经接收的数据；
* 14:30 委托不能使用 14:30 才结束的 K 线。

你现有文档其实已经比报告更严格：

* `event_time ≤ as_of`
* `fetched_at ≤ as_of`
* 14:30 委托不能把 14:30 结束 K 当作已经可用的数据。

所以这里不是增加新规则，而是增加自动化测试。

建议至少加入四个 fixture：

```text
decision_1425_receive_before.json
decision_1425_receive_after.json
execution_1430_bar_ending_1430.json
execution_1430_first_usable_1435.json
```

预期结果：

| 场景                        | 结果       |
| ------------------------- | -------- |
| 14:25 前已经接收               | 可见       |
| K 线已结束但 14:25 后才接收        | 不可见      |
| 14:30 委托使用 14:30 结束栏      | 拒绝       |
| 14:30 委托后使用 14:35 结束栏模拟成交 | 允许进入成交模型 |

---

## 4. 事件流指纹值得采用

报告建议从单一信号哈希扩展到整个 Replay 的 payload fingerprint，这一方向有价值。

建议先做两层，不要一开始设计过度复杂：

### 输入清单哈希

```text
replay_manifest_hash
```

覆盖：

* 回测模式；
* 日期区间；
* 股票池版本；
* 分钟数据记录哈希；
* 公司行动版本；
* 配置哈希；
* 软件版本；
  -迁移版本。

### 事件流哈希

```text
event_stream_hash
```

对排序后的以下事件计算：

```text
DecisionCreated
RiskChecked
OrderSubmitted
OrderAcknowledged
PartialFill
Fill
Cancel
Reject
PositionChanged
```

这样才能证明：

> 相同代码、配置和输入数据，得到相同事件序列。

后续再考虑增加：

```text
decision_hash
fill_result_hash
report_hash
```

---

# 二、需要修改后才能采纳的部分

## 1. 不要新建 `docs/EXTERNAL_REFERENCES.md`

报告建议将外部对标写成：

```text
docs/EXTERNAL_REFERENCES.md
```



这与项目现有文档维护契约直接冲突。项目明确要求：

* `docs/` 只保留既定 7 份文档和索引；
* 新主题优先并入现有文件；
* 审计证据放到 `reports/audit/`，避免文档继续碎片化。

正确做法是：

```text
reports/audit/v0.4.0-dev/
  EXTERNAL_BENCHMARK_2026-08-04.md
```

然后只在以下位置加入简短摘要：

* `ROADMAP.md`：记录 P1-3、P1-4 的外部对标结论；
* `ARCHITECTURE.md`：加入 Replay 冻结输入和哈希原则；
* `DATA.md`：加入历史股票池和分钟 receive_time 限制；
* `CHANGELOG.md`：实际代码落地后再记录。

这是本报告中最明确的一处需要修正的建议。

---

## 2. `entry_signal_hash` 是否已经存在，需要查代码

报告写道：

> “你们已有：`entry_signal_hash` 不一致则整组失败。”



但从你上传的项目文档中，目前只能明确确认：

* 有进场黄金 fixture；
* 有整套配置哈希；
* 有审计和可重复性设计。

`TRADING.md` 明确提到的是：

```text
tests/fixtures/entry_golden/v1.json
```



`SYSTEM.md` 提到的是整套配置哈希。

因此，不能仅凭这份审计就认定 `entry_signal_hash` 已经在数据库、回测和实验门禁中实现。

应检查：

```text
migrations/
signals 表
backtest runs 表
experiment runner
黄金 fixture 测试
```

若不存在，再正式增加；若只是变量名不同，则统一文档术语。

---

## 3. BaoStock 字段只能作为线索，不能直接解决 P1-4

报告提到 BaoStock 已有：

```text
outDate
status
isST
```

并认为可以据此推进历史股票池。

这个判断只能算“数据线索”，不能当作已经找到可靠数据源。

原因是：

* 当前 `status` 不一定等于历史某一天的上市状态；
* 当前 `isST` 不能自动还原历史 ST 变更区间；
* `outDate` 可以辅助退市边界，但不能还原全部停牌、风险警示和规则切换；
* 当前行业映射也不能直接倒推历史行业归属。

因此需要逐字段标注：

| 字段          | 可否直接用于历史 PIT       |
| ----------- | ------------------ |
| `ipoDate`   | 基本可以，但要验证历史更名和重新上市 |
| `outDate`   | 可作为退市边界线索          |
| 当前 `status` | 不可直接回填历史           |
| 当前 `isST`   | 不可直接回填历史           |
| 当前行业        | 不可直接回填过去日期         |
| 当前板块代码      | 需结合历史规则版本          |

缺失字段必须明确标记为 unknown，不能自行推断。

---

## 4. Walk-forward 应借框架，不借自动择优逻辑

报告对这一点判断正确：可以参考实验目录、子区间报告和稳定性指标，但不能自动选收益最高参数。

对你这个项目，walk-forward 应用于：

* 检查固定进场语义在不同区间是否崩溃；
* 检查执行规则、费用和撮合模型是否稳定；
* 检查不同市场 Regime 下的敏感性；
* 识别数据错误和时点穿越。

暂时不应用于：

* 自动搜索最优评分权重；
* 自动扩大策略复杂度；
* 根据样本外表现直接推荐实盘；
* 反复调参直到回测好看。

因为 0.4 当前原则仍然是冻结进场逻辑，优先解决执行一致性和数据门。

---

# 三、不应采纳的部分

以下内容只适合做竞品观察，不能进入当前主路径：

* LLM 或多 Agent 替换 `TailLimitStrategy`；
* 为对标某个项目而重写成 QUANTAXIS、VeighNa、Qlib 或其他框架；
* 缺分钟数据时自动降级，却继续标记为 `INTRADAY_REALISTIC`；
* 把 mootdx、腾讯或 AKShare 行情接口当成委托通道；
* 直接复制外部项目的 Sharpe、CAGR、stability score 作为策略评级；
* 仅凭 README 或社交媒体热度判断工程质量。

报告本身也明确列出了这些禁止项。

---

# 四、推荐的实际落地顺序

## 第一批：只改设计和测试，不动策略

### PR 1：外部对标归档与规格修正

内容：

```text
reports/audit/v0.4.0-dev/EXTERNAL_BENCHMARK_2026-08-04.md
ROADMAP.md 简要同步
ARCHITECTURE.md 增加冻结回放输入原则
DATA.md 增加 PIT 数据缺失规则
```

不新增 `docs/EXTERNAL_REFERENCES.md`。

---

### PR 2：P1-4 数据契约与迁移设计

先交付：

* 表设计；
* 字段来源矩阵；
* 时间语义；
* 缺失值规则；
* 数据质量原因码；
* 迁移草案；
* fixture 和测试用例。

此阶段不要立刻宣称消除了幸存者偏差。

建议原因码：

```text
UNIVERSE_NOT_POINT_IN_TIME
HISTORICAL_ST_UNKNOWN
HISTORICAL_HALT_UNKNOWN
HISTORICAL_BOARD_UNKNOWN
CORPORATE_ACTION_BASE_MISSING
UNIVERSE_COVERAGE_INSUFFICIENT
```

---

### PR 3：P1-3 Replay 冻结输入

交付：

* replay manifest；
* 回放期间网络 Provider 禁用；
* 不可变数据快照；
* `replay_manifest_hash`；
* `event_stream_hash`；
* 14:25/14:30 可见性测试；
* Paper/Replay 一致性 fixture。

---

## 第二批：数据真正可用后再解锁

### PR 4：分钟数据晋级

只有满足以下条件，数据才能从：

```text
minute_bar_staging
```

晋级到：

```text
minute_bars
```

要求：

* 原始价格；
* 公司行动检查；
* bar 起止时间明确；
* receive_time 可信；
* 14:25、14:30 后执行点、次日退出点覆盖；
* 数据源和记录哈希完整；
* 无重复、倒序或未来时间；
* 覆盖率达到门槛。

任何条件不满足，继续 fail-closed。

---

## 第三批：最后做 E0–E6

等 P1-3 和 P1-4 过门后，再参考 Qlib 或其他项目的：

* walk-forward 目录结构；
* 样本内、样本外分割；
* 压力情景；
* 成本敏感性；
* 子区间稳定性；
* 报告模板。

但保持：

```text
不自动调进场权重
不自动选最高收益参数
不修改黄金进场语义
```

---

# 最终取舍

这份建议中，真正值得吸收的大约是：

| 部分                | 处理                  |
| ----------------- | ------------------- |
| PIT 历史股票池         | 立即进入 P1-4           |
| 分钟可见性测试           | 立即进入 P1-3           |
| Replay 冻结输入       | 立即采纳                |
| 事件流哈希             | 采纳，分阶段实现            |
| walk-forward 报告结构 | P1-3/P1-4 完成后采纳     |
| 外部 Broker/模块边界    | 只作对照                |
| AI Agent          | 不进入主路径              |
| 推倒重写              | 不采纳                 |
| 新建外部参考 docs       | 改为 `reports/audit/` |
| 外部项目宣传结论          | 必须源码和测试复核           |

一句话概括：

> **把这份报告当作 P1-3、P1-4 的“验收条件来源”，而不是代码或架构改造清单；优先借鉴测试方法、时间契约和确定性证据，不借策略、不换框架。**
