# 外部对标备忘录（2026-08-04）

> 性质：**验收条件与方法参考**，不是开发规格书，不据此推倒重写架构。  
> 来源：外部对标检索 + [`GPT_AUDIT_REVIEW_FULL.md`](GPT_AUDIT_REVIEW_FULL.md) 取舍结论（根目录 `GPT审计.md` 为短入口）。  
> 不新增 `docs/EXTERNAL_REFERENCES.md`（符合 docs 维护契约）。

## 总体判断

约 8/10 方向正确。最有价值的是再次确认三条主线：

1. **P1-4** 历史逐日股票池与幸存者偏差  
2. **P1-3** 分钟数据时点可见性  
3. Paper / Replay / 回测的**确定性一致性**

可借鉴：时点契约、回放冻结输入、保守成交、测试方法。  
不借鉴：AI 荐股主路径、换框架、缺数据隐式降级、行情当委托。

## 已采纳（进入实现）

| 项 | 处理 |
|---|---|
| PIT 三表拆分（股票池 / 公司行动 / 行业） | 迁移 `011` + `universe_pit` 模块 |
| 缺失不得用当前状态回填 | 原因码 + 测试 |
| 回放期禁止外部 Provider 网络 | `ReplayManifest` + FrozenProvider |
| `replay_manifest_hash` / `event_stream_hash` | 分阶段；manifest 先落地 |
| 14:25 决策可见性 / 14:30 bar 可用性 | 自动化测试 + FillModel 严格化 |
| walk-forward 只作稳定性/数据错误检测 | 文档锁定；**P1-3/P1-4 后**再做 |

## 明确不采纳

- LLM / 多 Agent 替换 `TailLimitStrategy`  
- 重写为 QUANTAXIS / VeighNa / Qlib  
- 缺分钟仍标 `INTRADAY_REALISTIC`  
- mootdx/腾讯/AKShare 当委托通道  
- 外部 README 收益数字当策略评级  
- 新建碎片 `docs/EXTERNAL_REFERENCES.md`

## 术语澄清：`entry_signal_hash`

| 位置 | 状态 |
|---|---|
| `tests/fixtures/entry_golden/v1.json` + `test_entry_golden.py` | **已有**（进场语义黄金哈希） |
| `backtest_runs` / 实验 runner / E0–E6 门禁 | **尚未**实现“哈希不一致则整组失败” |
| 计划（0.4 Phase 5） | 实验锁定同一 `entry_signal_hash` |

文档不得写成“实验门禁已落地”；仅可写“进场黄金样本已冻结哈希”。

## BaoStock 字段 PIT 可用性矩阵

| 字段 | 可否直接用于历史 PIT |
|---|---|
| `ipoDate` / list_date | 基本可用，需验证更名/再上市 |
| `outDate` | 退市边界**线索** |
| 当前 `status` | **不可**回填历史日 |
| 当前 `isST` | **不可**回填历史日 |
| 当前行业映射 | **不可**倒推任意历史日 |
| 当前板块代码 | 需结合历史规则版本 |

缺失必须标记 unknown / 原因码，禁止静默推断。

## 参考项目（只读对照）

- TraderHarness：时点掩码、回放指纹思想（不引入 Agent）  
- china-astock-quant：T+1/Paper 边界与 walk-forward 目录结构（不借自动择优）  
- Hikyuu / Qlib：部件与实验编排（不换内核）  

## 落地批次

1. 本文档 + ROADMAP/ARCHITECTURE/DATA 同步（本批次）  
2. P1-4 契约与迁移 + 测试（本批次）  
3. Replay 冻结 + 可见性测试（本批次）  
4. 数据晋级 minute_bars（后续，门禁全过后）  
5. E0–E6（P1-3/P1-4 后）  
