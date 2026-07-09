# openclaw-digest-hub

## 在线地址

线上地址：`https://openclaw.chatapi.fun`

本次发布只整理 GitHub 仓库，不改动现有 VPS、Nginx、Cloudflare DNS 或正在运行的服务。

## 项目简介

`openclaw-digest-hub` 是 OpenClaw 的信息推送中枢。项目使用自托管 ntfy Web 作为浏览器前端，配套 Python 定时脚本抓取知乎关注、跨境电商短讯和 AI 短讯，并把整理后的中文消息推送到不同 ntfy topic。

## 功能特性

- `openclaw-digest`：知乎关注内容推送。
- `crossborder-digest`：跨境电商动态推送，包含中文翻译后的正文和 AI 点评。
- `ai-news-digest`：AI 短讯推送，使用短讯 RSS 源，输出中文翻译后的内容和 AI 点评。
- 定制 ntfy Web 前端：默认订阅核心 topic，页面标题和浏览器标题显示为 `openclaw`，隐藏浏览器通知权限提醒。
- systemd timer 定时运行 digest 脚本，Docker Compose 运行 ntfy 服务，Nginx 负责 HTTPS 和静态资源覆盖。

## 技术栈

- Docker Compose：运行 ntfy 服务。
- Nginx：HTTPS 入口、静态前端覆盖、WebSocket 代理。
- Python 3：RSS/知乎抓取、内容过滤、模型翻译与点评、ntfy 推送。
- systemd timer：定时触发 digest 脚本。
- Cloudflare DNS：公开域名入口。

## 本地开发

脚本主要依赖 Python 标准库。可在本地用 `--dry-run` 或 `--no-model` 先检查抓取与格式化逻辑。

```bash
cd rss
python3 bin/ai_news_digest.py --dry-run --no-model --max-items 2
python3 bin/crossborder_ecommerce_digest.py --dry-run --max-push 2
python3 bin/zhihu_following_digest.py --dry-run --max-push 2
```

前端文件位于 `ntfy/i18n/`，当前线上通过 Nginx alias 覆盖 ntfy 容器内的默认 Web 资源。

## 环境变量

| 名称 | 用途 | 是否必需 | 示例 |
| --- | --- | --- | --- |
| `DEEPSEEK_API_URL` | Chat Completions 接口地址 | 否 | `https://opencode.ai/zen/go/v1/chat/completions` |
| `DEEPSEEK_MODEL` | 翻译和点评使用的模型 | 否 | `deepseek-v4-pro` |
| `DEEPSEEK_API_KEY` | 模型接口密钥，优先于密钥文件 | 否 | `your-api-key-here` |
| `DEEPSEEK_API_KEY_PATH` | 模型接口密钥文件路径 | 是 | `/home/your-user/.openclaw/secrets/deepseek-api-key` |
| `DEEPSEEK_TIMEOUT` | 模型请求超时秒数 | 否 | `45` |
| `NTFY_URL` | 默认 ntfy 推送地址 | 否 | `http://172.24.184.10/openclaw-digest` |
| `ZHIHU_NTFY_URL` | 知乎推送 topic 地址 | 否 | `http://172.24.184.10/openclaw-digest` |
| `CROSSBORDER_NTFY_URL` | 跨境电商 topic 地址 | 否 | `http://172.24.184.10/crossborder-digest` |
| `ZHIHU_COOKIE_PATH` | 知乎 Cookie 文件路径 | 是 | `/home/your-user/.openclaw/secrets/zhihu-cookie` |
| `AI_NEWS_STATE_PATH` | AI 资讯去重状态文件路径 | 否 | `/opt/apps/openclaw-rss-digest/state/ai-news-seen.json` |
| `ZHIHU_FOLLOWING_STATE_PATH` | 知乎关注去重状态文件路径 | 否 | `/opt/apps/openclaw-rss-digest/state/zhihu-following-seen.json` |
| `CROSSBORDER_STATE_PATH` | 跨境电商去重状态文件路径 | 否 | `/opt/apps/openclaw-rss-digest/state/crossborder-ecommerce-seen.json` |
| `TELEGRAM_CHAT_ID` | 可选 Telegram 桥接目标，留空则跳过 | 否 | `1234567890` |

不要提交真实 `.env`、Cookie、API Key、数据库、缓存、日志或状态文件。

## 部署信息

| 字段 | 值 |
| --- | --- |
| 项目 slug | `openclaw-digest-hub` |
| GitHub 仓库 | `https://github.com/bulingbuling688/openclaw-digest-hub` |
| VM 部署路径 | ntfy：`/opt/apps/openclaw-ntfy`；digest：`/opt/apps/openclaw-rss-digest` |
| 静态站点目录 | 不适用，Nginx alias 覆盖 `ntfy/i18n/` 文件 |
| 运行方式 | Docker Compose + systemd timer + Nginx |
| 构建命令 | 不适用 |
| 启动命令 | `docker compose up -d`；`systemctl restart openclaw-*.service` |
| 内部端口 | `172.24.184.10:80` |
| 公开域名 | `https://openclaw.chatapi.fun` |
| Nginx 配置 | `/etc/nginx/sites-available/openclaw-ntfy.conf` |
| Cloudflare DNS | `openclaw.chatapi.fun` 现有受保护记录，本次未修改 |
| TLS 证书 | Let's Encrypt：`/etc/letsencrypt/live/openclaw.chatapi.fun/fullchain.pem` |
| 环境文件 | 不提交；密钥保存在 `/home/bulingbuling689/.openclaw/secrets/` |

## 目录结构

```text
.
├── ntfy/
│   ├── config/server.yml
│   ├── docker-compose.yml
│   └── i18n/
├── rss/
│   └── bin/
├── deploy/
│   ├── nginx/
│   └── systemd/
└── tools/
```

## 常用命令

更新 ntfy 容器：

```bash
cd /opt/apps/openclaw-ntfy
docker compose up -d
docker compose logs --tail=80
```

手动运行推送脚本：

```bash
cd /opt/apps/openclaw-rss-digest
python3 bin/ai_news_digest.py --max-new 20 --max-items 1 --feed-timeout 5
python3 bin/crossborder_ecommerce_digest.py --max-new 30 --max-push 6
python3 bin/zhihu_following_digest.py --max-new 10 --max-push 3
```

查看定时器和服务日志：

```bash
systemctl list-timers --all 'openclaw-*'
journalctl -u openclaw-ai-news.service -n 80 --no-pager
journalctl -u openclaw-crossborder-ecommerce.service -n 80 --no-pager
journalctl -u openclaw-zhihu-following.service -n 80 --no-pager
```

检查 Nginx：

```bash
nginx -t
systemctl reload nginx
```

## 许可证与致谢

本仓库内的业务脚本和部署模板未单独声明开源许可证。运行时使用 `binwiederhier/ntfy` Docker 镜像和 ntfy Web 前端资源，请遵守相关组件随附许可证。

## 维护记录

- 2026-07-09：整理当前 VPS 可运行版本，建立干净 GitHub 发布目录；保留现网域名、Nginx、Docker Compose 和 systemd 运行方式。
- 2026-07-09：修复 `openclaw.chatapi.fun` 443 server block 缺少证书路径的问题，使 HTTPS 严格校验返回 openclaw 证书。
- 2026-07-09：清理误放在 `/etc/nginx/sites-enabled/` 的 openclaw 备份配置，消除重复 `server_name` 警告。
