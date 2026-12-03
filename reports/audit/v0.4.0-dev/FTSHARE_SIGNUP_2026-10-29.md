# FtShare API Key 注册调研（归档）

> 原文写于 2026-10-29，自工作区 `logs/FTSHARE_SIGNUP.md` 复制进仓库，**未改调研事实**。  
> 本文不含任何密钥。密钥只放环境变量或仓库外文件，禁止提交 Git。

现行读取顺序见 `scripts/ftshare_client.py`：`FTSHARE_API_KEY` → `FTSHARE_API_KEY_FILE` → `<QUANT_WORKSPACE_ROOT>/secrets/ftshare_api_key`。

---

# FtShare API Key 注册调研（2026-10-29 10:00 CST，盒子自有网络调研；Marty 电脑离线）

## 结论速览
| 项 | 结论 | 依据 |
|---|---|---|
| 注册/登录入口 | https://ftai.chat/login （产品页 https://ftai.chat/ftshare 右上「登录/注册」跳转到这里） | 前端路由 `/login` → `login-Sr44UL9y.js` |
| 获取 API Key | 登录后到「账号中心」 https://ftai.chat/me/profile 复制 API Key | ftshare SDK README「API Key 管理：账号中心」 |
| 登录方式 | **「手机号登录/注册」**（个人，用这个）；另有「FtAi 企业微信登录」「非凸内部用户登录」（不适用） | login 组件文案 |
| 需要的字段 | 中国大陆手机号 + 短信验证码（手机号登录即注册，首次登录自动建号）。**未发现邮箱注册/邮箱验证入口** | 登录页只有手机号/企业微信两种入口；手机号表单在第三方登录 iframe 内（地址由 `GET /api/v1/user/login/third-party/phone-number` 下发），表单字段无法匿名读到，"短信验证码"为推断，以页面实际为准 |
| 需要实名/身份证吗 | 协议要求"使用真实、准确、合法、有效的信息注册"；页面未见实名认证步骤 | 《FtShare 数据服务会员服务协议》 |
| 是否免费 | 有**个人免费版**（Free，0 元）；付费版：基础 plus 199/月、专业 pro 599/月；团队 team 999/月/席位 | `/docs/member` 会员权益说明 |
| 免费版能用的接口 | 164 项，含我们要的：股票K线、复权因子、涨跌停价、涨跌停池（含历史 trade_date）、停牌列表、风险警示股、股票历史ST状态、股票历史列表、A股代码变更/状态变更/代码变更时间线、北交所映射、申万行业成份股历史、股票分红记录、交易日历、标的昨收价、指数K线 | https://market.ft.tech/gateway/doc/p/pb8eizu3 （2026-10-16 版） |
| 免费版不含 | 历史分钟K线（基础版，单次≤30 自然日）、批量K线、涨跌停事件时间线、股本、有效分红记录、分钟封单金额（均为基础版）；实时分钟/分时（专业版） | 同上 |
| 免费额度/限频 | **页面与文档均未公开具体数字**（套餐数据由登录后接口 `/api/v1/subscription` 下发）。协议写明"请求额度、调用记录及剩余额度以 FtShare 系统计量为准"，并会按调用频率/并发做风控限流。拿到 key 后在账号中心查看，按查到的额度设限速 | 会员服务协议 |
| 是否有注册 API | 没有公开的注册 API；登录走网页（手机号 iframe 或企业微信），**必须人在网页上完成**，我不能代办 | 前端只有 `user/login/token`、`user/login/third-party*` 等登录回调接口 |
| 无 key 调用 | 现在 `market.ft.tech/gateway/api/v1/...` 无 key 返回 403；旧的 `market.ft.tech/data` 已于 7-01 下线 | 本次实测 |

## 条款要点（与我们用法相关）
- 允许：内部市场研究、内部业务决策支持（我们的回测/研究属于这一类）。
- 禁止：转售/再分发数据、搭建对外数据接口或 SaaS、用于指数编制或金融产品定价；绕过身份认证、额度、并发或频率限制；用非官方爬虫批量抓取；共享/转让账号或 API Key。
- 违规后果：身份核验、限流、暂停凭证或账号。
- SDK（`pip install ftshare`，MIT）只授权代码，不包含数据授权。
- 会员不自动续费，已付费用不退（只用免费版就没有这个问题）。

## 需要 Marty 做的（约 2 分钟）
1. 打开 https://ftai.chat/login ，选「手机号登录/注册」，输入手机号 → 收短信验证码 → 登录（勾选用户协议/隐私政策）。
2. 打开 https://ftai.chat/me/profile ，复制 API Key。
3. 把 key 写入环境变量 `FTSHARE_API_KEY`，或写入工作区 `secrets/ftshare_api_key`（权限 600）。不要发到聊天、不要写入仓库。

## Key 的存放（不进 git）
- 路径：`/workspace/stock-bot/secrets/ftshare_api_key`（在仓库 proj/ 之外；目录 700，文件 600）。
- 脚本读取方式：环境变量 `FTSHARE_API_KEY`，或从这个文件读取，**不打印、不写日志、不提交**。
- 限速：先用 ≤1 req/s 串行，遇 429 指数退避；按账号中心显示的额度设每日上限。

## 2026-10-29 额度核查结果
- 带 key 调 `https://ftai.chat/api/v1/subscription` 返回 401：账户额度接口需手机短信登录的网页会话，key 无权查询。行情网关响应头没有 rate/limit 字段。
- 未知额度时的保守限速：串行单进程，每次请求间隔 ≥1.0 s；遇 429 按 30·2^n 秒退避，多次 429 后每 30 分钟探测一次，不并发、不换 IP、不绕过。
- 如需确认额度：Marty 登录 https://ftai.chat/me/profile 查看。
