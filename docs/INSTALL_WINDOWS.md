# Windows 安装

1. 安装当前稳定 64 位 Python（当前实测 3.12.13），勾选加入 PATH。
2. 以普通 PowerShell 进入项目目录，运行 `Set-ExecutionPolicy -Scope Process Bypass` 和 `scripts\install.ps1`。
3. `install.ps1` 创建 `.venv`、安装锁定依赖、复制 `.env`、初始化数据库并运行 Doctor。
4. 首次联网执行 `python -m quant_system probe-apis` 与 `update-history`。
5. 先运行 `smoke-test --date latest`，确认 `reports` 和数据库记录后再注册任务。
6. `register_tasks.ps1` 可能需要管理员权限；S4U 任务不依赖交互登录，但网络/券商客户端权限必须按本机策略验证。

项目路径可任意移动；业务代码只用 `pathlib` 和项目根相对路径。

