# GPT 审计取舍（入口）

完整评审原文已归档：[`reports/audit/v0.4.0-dev/GPT_AUDIT_REVIEW_FULL.md`](reports/audit/v0.4.0-dev/GPT_AUDIT_REVIEW_FULL.md)。

**已落地结论摘要**（勿当开发规格书全文）：[`reports/audit/v0.4.0-dev/EXTERNAL_BENCHMARK_2026-08-04.md`](reports/audit/v0.4.0-dev/EXTERNAL_BENCHMARK_2026-08-04.md)

| 采纳 | 不采纳 |
|---|---|
| P1-4 PIT 三表拆分；禁当前列表倒填 | LLM/多 Agent 替换 TailLimit |
| 回放冻结网络 Provider + ReplayManifest | 换 QUANTAXIS/VeighNa/Qlib |
| 14:25/14:30 可见性自动化测试 | 缺分钟仍标 INTRADAY_REALISTIC |
| manifest_hash → event_stream_hash | 行情 TCP 当委托 |
| walk-forward 仅稳检，不自动调参 | 外部收益数字当策略评级 |

现行实现与门禁：[`docs/ROADMAP.md`](docs/ROADMAP.md)、[`docs/DATA.md`](docs/DATA.md)、[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。
