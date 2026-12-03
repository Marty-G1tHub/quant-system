# 审计归档索引

> **现行运维/系统说明以 [`docs/README.md`](../../docs/README.md) 为准**（SYSTEM / GUIDE / ARCHITECTURE / TRADING / DATA / API_VERIFICATION / ROADMAP）。  
> 本目录仅保留历史审计证据、门禁数字与哈希；长篇叙事已压缩为归档短页，**不覆盖、不抹除**结论表与路径。

包稳定版参考：`0.3.10` · 开发轨：`0.4.0-dev`（以源码/`docs/` 当次为准）。

## 目录一览

| 目录 | 用途 |
|---|---|
| [v0.1/](v0.1/) | 早期整改与已废止回测口径 |
| [v0.2/](v0.2/) | 0.2.0 技术审计证据 |
| [v0.3/](v0.3/) | 0.3 大盘/盘后能力验收与计划全文归档 |
| [v0.3.1/](v0.3.1/)–[v0.3.9/](v0.3.9/) | 0.3.x 补丁审计（缺 0.3.3 / 0.3.7 / 0.3.8 目录） |
| [v0.4.0-dev/](v0.4.0-dev/) | 0.4 开发前审计、交接、Git 基线、升级计划与 2026-10/11 补数过程归档 |
| [incr_20261105/](incr_20261105/) | 2026-11-05 增量补数（未完成，主库仍停在 2026-10-27） |

链路测速产物见 [`reports/link_speed/INDEX.md`](../link_speed/INDEX.md)；约定见 `docs/DATA.md`。

---

### v0.1/

| 文件 | 一句话用途 |
|---|---|
| [SUPERSEDED_BY_0.3.2.md](v0.1/SUPERSEDED_BY_0.3.2.md) | 声明 0.1 同日收盘代理回测口径作废 |
| [REMEDIATION_1.0.1.md](v0.1/REMEDIATION_1.0.1.md) | 2026-07-27 整改关闭项与配置哈希 |
| [REMEDIATION_STATUS_2026-07-28.md](v0.1/REMEDIATION_STATUS_2026-07-28.md) | 行业多源链路与维表验收数字 |
| 旧回测 CSV/PNG 与 `report_artifact.tar.gz` | **已从磁盘删除**（口径作废；结论留在本目录 md） |

### v0.2/

| 文件 | 一句话用途 |
|---|---|
| [AUDIT_EVIDENCE.md](v0.2/AUDIT_EVIDENCE.md) | 0.2.0 质量门、数据规模与探测哈希 |
| `artifact.json` | 机器可读审计工件 |

### v0.3/

| 文件 | 一句话用途 |
|---|---|
| [AUDIT_REPORT.md](v0.3/AUDIT_REPORT.md) | 0.3 真实收盘验收与 P0/P1 结论 |
| [ACCEPTANCE.md](v0.3/ACCEPTANCE.md) | 2026-07-28 盘中/盘后验收数字 |
| [ROADMAP_0.3_FULL.md](v0.3/ROADMAP_0.3_FULL.md) | **归档** 0.3 计划全文（现行见 `docs/ROADMAP.md`） |

### v0.3.1 – v0.3.9

| 文件 | 一句话用途 |
|---|---|
| [v0.3.1/AUDIT_REPORT.md](v0.3.1/AUDIT_REPORT.md) | 持续审计：面板/时区/对账/腾讯主取等 17 项修复 |
| [v0.3.2/AUDIT_REPORT.md](v0.3.2/AUDIT_REPORT.md) | 未来函数与执行漏洞专项；pytest/覆盖率/回测路径 |
| [v0.3.4/AUDIT_REPORT.md](v0.3.4/AUDIT_REPORT.md) | 调度锁、交易规则、隔离进程与三周回测数字 |
| [v0.3.5/AUDIT_REPORT.md](v0.3.5/AUDIT_REPORT.md) | 纠正「删实盘」误解；ExternalLive 失败关闭框架 |
| [v0.3.6/AUDIT_REPORT.md](v0.3.6/AUDIT_REPORT.md) | 大盘新鲜度/量能口径修复与收盘交叉核验 |
| [v0.3.9/AUDIT_REPORT.md](v0.3.9/AUDIT_REPORT.md) | Copilot 后验校准闭环；schema migration 5 |
| `v0.3.2` 原始 xml/json 扫描 | **已从磁盘删除**；结论留在 AUDIT_REPORT |

### v0.4.0-dev/

| 文件 | 一句话用途 |
|---|---|
| [AUDIT_REPORT.md](v0.4.0-dev/AUDIT_REPORT.md) | 2026-08-03 开发前架构审计 A01–A16 |
| [SYSTEM_OVERVIEW_PRE_CONSOLIDATION.md](v0.4.0-dev/SYSTEM_OVERVIEW_PRE_CONSOLIDATION.md) | **归档** 文档合并前系统全貌快照 |
| [UPGRADE_0.4_PLAN_FULL.md](v0.4.0-dev/UPGRADE_0.4_PLAN_FULL.md) | **归档** 0.4 Phase/迁移/门禁全文 |
| [HANDOFF_2026-08-04.md](v0.4.0-dev/HANDOFF_2026-08-04.md) | **归档** 交接数字与恢复点 |
| [HANDOFF_AUDIT_2026-08-04.md](v0.4.0-dev/HANDOFF_AUDIT_2026-08-04.md) | **归档** 交接审计发现 H01–H09 |
| [GIT_BASELINE_2026-08-04.md](v0.4.0-dev/GIT_BASELINE_2026-08-04.md) | 本地 Git 基线与树哈希 |
| [EXTERNAL_BENCHMARK_2026-08-04.md](v0.4.0-dev/EXTERNAL_BENCHMARK_2026-08-04.md) | 外部对标取舍备忘（落地摘要） |
| [GPT_AUDIT_REVIEW_FULL.md](v0.4.0-dev/GPT_AUDIT_REVIEW_FULL.md) | GPT 审计评审**全文**（根目录 `GPT审计.md` 仅为入口） |
| [BUG_AUDIT_2026-08-05.md](v0.4.0-dev/BUG_AUDIT_2026-08-05.md) | 2026-08-05+ Bug 修复清单（含持续审计轮次） |
| [CANVAS_BENCHMARK_AND_BACKFILL_2026-10-29.md](v0.4.0-dev/CANVAS_BENCHMARK_AND_BACKFILL_2026-10-29.md) | 对标 Page 文字归档（2026-10-29 快照，含后续状态） |
| [FTSHARE_SIGNUP_2026-10-29.md](v0.4.0-dev/FTSHARE_SIGNUP_2026-10-29.md) | ftshare 注册入口、免费权益与限速调研（无密钥） |
| [DATA_BACKFILL_2026-10.md](v0.4.0-dev/DATA_BACKFILL_2026-10.md) | 第一轮两源交叉补数（约 2023-10-09～2026-10-27） |
| [BACKFILL_PROGRESS_2026-10.md](v0.4.0-dev/BACKFILL_PROGRESS_2026-10.md) | 第二轮 hist2010 过程稿（自工作区 logs 复制） |
| [DATA_GAP_AUDIT_2026-10.md](v0.4.0-dev/DATA_GAP_AUDIT_2026-10.md) | 数据缺口审计（自工作区 logs 复制） |
| [RESEARCH_AND_CHANGES_2026-10.md](v0.4.0-dev/RESEARCH_AND_CHANGES_2026-10.md) | 2026-10 对标改进说明 |
| `*_2026-08-0*.json` · `BASELINE_MANIFEST.json` · `CLEANUP_*.json` | 机器可读证据 / 回填 / 清理记录 |

### incr_20261105/

| 文件 | 一句话用途 |
|---|---|
| [STATUS.md](incr_20261105/STATUS.md) | 2026-11-05 增量补数未完成状态（主库仍停在 2026-10-27） |

对应脚本（已收拢，不移动原 `logs/` 文件）：`scripts/incr_20261105/`。

---

维护原则：审计证据只追加不抹除；未达标前禁止写「稳定盈利 / 实盘就绪 / INTRADAY 生产可用」。
