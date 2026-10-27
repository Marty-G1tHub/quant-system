# 本地 Git 基线记录

创建时间：2026-08-04T17:01:37+08:00

## 策略

- 仅初始化本地仓库，不配置远端，不 push。
- 包版本保持 `0.3.10`；0.4 仍为受控开发。
- 数据库恢复点继续使用交接备份，不把活跃 SQLite 纳入版本库。

## 数据库恢复点

- 路径：`backups/quant_system_2026-08-04_153219.db`
- 字节数：41877504
- SHA-256：`05fe34c4d4c39c6d6ce4d9b493d040c6b79149abe9294c76c079cfb2236b42fc`
- schema_version：10；integrity_check：ok

## 初始化前树哈希

| 树 | 文件数 | SHA-256 |
|---|---:|---|
| source_py | 76 | `5df8cb4ee23e6296fec453ca1c65da9f605c6528f81e0b489578354040c0352d` |
| tests_py | 53 | `1bdf98fec473c8ffee9f36a6eeadf321db7115d7bc3dc4241392967528dd137c` |
| config | 12 | `2766024171c5a2df3a5c8d48171d4ea0ebf37305527115f42356776d3862ac41` |
| migrations | 10 | `e6e133ae0c6759991bb319ef59555e8575adf03330ff2310938d020e4e8aa7a6` |
| docs | 15 | `e9f11eb842715fd704823cb09fe8057fdffe5a51e1b2a04d8e8fd7b60dad10f7` |
| scripts | 17 | `a8c9cadb287e5c76c302e14de3ddfa6a1b45a40bcbd78e51ecffa6b3341340f3` |

## 说明

- 完整机器可读证据见同目录 `GIT_BASELINE_2026-08-04.json`。
- 交接审计证据见 `HANDOFF_EVIDENCE_2026-08-04.json`。
- 后续若连接私有远端，必须再次获得用户明确授权后再添加 remote 或 push。
