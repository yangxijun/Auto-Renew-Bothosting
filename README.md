## 🚀 Bot-hosting 自动续期（GitHub Actions）

这是一个基于 GitHub Actions 的自动化脚本，用于定时登录自动续期 [Bot-hosting](https://bot-hosting.net) 服务。

⚠️ 有cf盾,太垃圾的机房节点可能过不了，建议用稍微干净点的节点,[B2proxy住宅代理](https://www.b2proxy.com/signup?code=0F5133)

━━━━━━━━━━━━━━━━━━━━━━

### 之前用Discord Token登录的方式仍然可用，Discord token有时会变化，用账号密码更稳定。

━━━━━━━━━━━━━━━━━━━━━━

### 🔐 Secrets 配置说明

| Secret 名称         | 是否必填 | 说明                                              |
|---------------------|----------|---------------------------------------------------|
| EMAIL              | ✅ 必填  | 登录和通知使用的Email,必须填写                          |
| PASSWORD           | ✅ 必填  | 登录密码,必填,在控制台右上角头像里去设置                 |
| NODE_LINK          | ❌ 可选  | 代理链接（如 vless:// vmess:// trojan:// hysteria2:// tuic:// anytls:// socks5:// )|
| CLASH_SUB_URL      | ❌ 可选（推荐） | 家宽 IP 的 Clash 订阅链接，配置后启用 mihomo 家宽代理层，签到最终出口为家宽 IP |
| CLASH_NODE         | ❌ 可选  | 只使用订阅中名称包含该关键字的家宽节点（不填则自动在全部节点中选延迟最低的可用节点）|
| SSH_PRIVATE_KEY    | ❌ 可选  | 容器巡检用 SSH 私钥（与 `SSH_PASSWORD` 二选一，优先私钥） |
| SSH_PASSWORD       | ❌ 可选  | 容器巡检用 root 密码（未配置私钥时使用） |
| MAIL126_EMAIL      | ❌ 可选  | 126 邮箱地址（供 `serv00-mail-check` 登录 IMAP，建议用 Secret 保存） |
| MAIL126_AUTH_CODE  | ❌ 可选  | 126 邮箱 IMAP 授权码（与 `MAIL126_EMAIL` 配套，用于每日检查 Serv00 相关邮件） |
| TG_BOT_TOKEN       | ❌ 可选  | Telegram Bot Token（用于发送通知）                      |
| TG_CHAT_ID         | ❌ 可选  | Telegram Chat ID（接收通知的用户或群组 ID）              |

> 🏠 家宽代理层说明：配置 `CLASH_SUB_URL` 后，工作流会在 sing-box 之后启动 mihomo（Clash.Meta），监听 `127.0.0.1:7890`，并把签到脚本的 `PROXY_SERVER` 指向该端口。
> - 同时配置了 `NODE_LINK` 且 sing-box 可用时，链路为 `浏览器 → mihomo → sing-box(NODE_LINK) → 家宽节点 → 目标站点`，最终出口为家宽 IP；
> - 链式拨号失败或未配置 `NODE_LINK` 时，自动回退为 `浏览器 → mihomo → 家宽节点 → 目标站点`；
> - 运行日志出现 `✅ 家宽代理层已就绪，出口 IP: x.x.x.x` 即表示生效，可核对该 IP 是否为家宽 IP；
> - `CLASH_SUB_URL` / `CLASH_NODE` 在 `setting`➡`secrets and variables`➡`Actions` 中配置为 Secret 或 Variable 均可；未配置 `CLASH_SUB_URL` 时行为与之前完全一致。
> - `CLASH_SUB_URL` 需为返回 Clash YAML（包含 `proxies` 列表）的订阅链接；`CLASH_NODE` 支持名称关键字匹配，例如 `香港`、`家宽`。

> 🖥️ 容器状态巡检（独立工作流，不走代理）：[check-container.yml](.github/workflows/check-container.yml) 每 3 小时执行一次（cron `17 */3 * * *`，UTC），直接 SSH 到 `root@us-dal03.altare.global:26409` 执行 `cfnew-argo status`：
> - 输出包含 `运行中` / `running` 等且退出码为 0（例如 `✓ 运行中 (PID 2337)`）：判定正常，只写日志，**不发送 Telegram 通知**，任务成功；
> - 容器未运行 / SSH 失败 / 状态无法判断 / 退出码非 0 / 缺少凭据：发送 Telegram 异常通知（配置了 `TG_BOT_TOKEN` + `TG_CHAT_ID` 时），并让任务失败；
> - SSH 凭据用 `SSH_PRIVATE_KEY` 或 `SSH_PASSWORD`；可选 `SSH_HOST` / `SSH_PORT` / `SSH_USER` 覆盖默认主机、端口和用户。

> 💓 自动保活：[keepalive.yml](.github/workflows/keepalive.yml) 每 10 天检查一次，距上次保活满 30 天就自动更新并提交 `.github/keepalive.txt` 时间戳，避免公开仓库连续 60 天无仓库活动导致定时 workflow 被 GitHub 停用。无需额外 Secret。

━━━━━━━━━━━━━━━━━━━━━━

## 部署步骤
1：fork 本项目，在actions菜单允许工作流

2：在`setting`➡`secrets and variables`➡`Actions` 里添加上方必填的secrets

3：去actions菜单手动试运行工作流,根据自己的服务到期日期自行在[renew.yml](.github/workflows/renew.yml)里调整cron运行时间


## 注意事项
* 必填变量必须要填写
* NODE_LINK支持的代理协议有：vmess,vless,hysteria2,tuic,anytls,socks5等
* 自动续期不代表可以无底线的薅羊毛,不建议多账号
* cron运行时间不一定准确,得根据实际到期时间修改,可在设置里暂停actions功能再开启

## ⚠️ 免责声明
* 本程序仅供学习了解, 非盈利目的，如转载须注明来源。
* 使用本程序必循遵守部署服务器所在地、所在国家和用户所在国家的法律法规, 程序作者不对使用者任何不当行为负责。
