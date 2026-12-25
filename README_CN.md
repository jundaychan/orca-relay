<div align="center">

![Orca Relay Banner](assets/banner.svg)

# Orca Relay（简体中文完整保姆教程）

**用一台普通国内云服务器（1 核 1G 即可）+ 已备案域名，把手机连电脑 [Orca](https://github.com/stablyai/orca) 的延迟从 `650ms+` 降到 `30–70ms`，手机免 VPN 秒连；自带一人一密防顶号隔离、Web 授权管理后台与「零命令行 AI 一句话接入」。**

[![CI](https://github.com/jundaychan/orca-relay/actions/workflows/ci.yml/badge.svg)](https://github.com/jundaychan/orca-relay/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/jundaychan/orca-relay?color=2563eb)](https://github.com/jundaychan/orca-relay/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-16a34a.svg)](LICENSE)
[![Python Zero Deps](https://img.shields.io/badge/Python%203-零外部依赖-38bdf8.svg)](src/)

[**English README**](README.md) · **简体中文完整教程** · [**发给朋友/同事的 3 分钟客户端手册**](docs/client-guide.md)

</div>

---

## 为什么做这个项目？（核心亮点）

在国内用手机连自己电脑上的 Orca，默认走官方海外 Relay，延迟常常高达 **600ms–900ms**，而且不开 VPN 极易断线或连不上。

**Orca Relay** 让你零修改 Orca 源码，5 分钟自建一套**全家/全团队共用的国内极速直连底座**：

| 对比项 | 官方海外 Relay | 普通单人手动穿透 | **Orca Relay** |
| :--- | :---: | :---: | :---: |
| 国内手机访问延迟 | ~650ms+ | ~30–70ms | **~30–70ms（提速约 10 倍）** |
| 手机免 VPN 直连 | 不稳定 / 需代理 | 需手动折腾 | **原生 443 WSS 免 VPN 直连** |
| 服务器额外开放端口 | 无 | 需开多个 TCP 端口 | **0 额外端口（全复用 443）** |
| 多人/多设备隔离 | 按账号 | 共用 Token 易顶号 | **一人一独立 32 字节密钥 + 端口死锁防顶号** |
| 可视化授权后台 | 无 | 无 | **内置手机/电脑自适应 Web 后台** |
| 新设备接入难度 | — | 装 Homebrew / 敲一堆命令 | **一句话发给对方 Orca，10 秒全自动装好** |
| 端到端加密（E2EE） | 支持 | 支持 | **100% 保留 Orca 原生 E2EE，中转端看不见任何内容** |
| 服务端资源占用 | — | Docker 较重 | **~40 MB 内存 · 纯 Python 标准库零依赖** |

---

## 系统架构

```mermaid
flowchart LR
    Phone["手机 Orca Mobile（免 VPN / 国内直连）"] -->|"WSS 443（原生 E2EE 密文）"| Caddy["国内云服务器 · Caddy v2（:443 自动 HTTPS）"]
    Caddy -->|"handle /~!frp"| Frps["frps（127.0.0.1:7000）"]
    Frps <-->|"Login / NewProxy 独立密钥+端口死锁校验"| Auth["orca-frp-auth（127.0.0.1:7001）"]
    Caddy -->|"relay.orca.example.com"| Mgr["Web 授权管理器（127.0.0.1:7002）"]
    Caddy -->|"orca.example.com → :16768"| Frps
    Caddy -->|"alice.orca.example.com → :16769"| Frps
    Frps <-->|"WSS 443 加密反向隧道"| Mac1["你的主力 Mac · frpc → Orca :6768"]
    Frps <-->|"WSS 443 加密反向隧道"| Mac2["家人/兄弟/同事电脑 · frpc → Orca :6768"]
```

---

## 一、前置准备（3 分钟）

1. **一台中国大陆云服务器**（腾讯云 / 阿里云轻量或 CVM 均可，Ubuntu 22.04/24.04 或 Debian 12，最低 1 核 1G，安全组仅需放行 **80、443**）。
2. **一个已完成 ICP 备案的域名**（例如 `example.com`）。
3. **在 DNS 控制台一次性添加 2 条 A 记录**（指向服务器公网 IP `YOUR_SERVER_IP`，TTL `600`）：

| 主机记录 | 记录类型 | 记录值 | 说明 |
| :--- | :--- | :--- | :--- |
| `orca` | `A` | `YOUR_SERVER_IP` | 主控机直连域名 + frp 隧道统一入口 |
| `*.orca` | `A` | `YOUR_SERVER_IP` | **泛解析**：自动覆盖管理后台 `relay.orca.example.com` 和以后所有新增设备，**以后永不再碰 DNS** |

---

## 二、服务端 5 分钟一键部署

### 1. 安装 Caddy v2（若服务器尚未安装）

```bash
sudo apt update && sudo apt install -y curl tar unzip python3 debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

*(如果你的服务器已有 Nginx / 宝塔占了 443 端口，直接看下方「[已有 Nginx 如何复用 443](#2-已有-nginx-如何复用-443)」)*

### 2. 克隆仓库并一键安装

```bash
git clone https://github.com/jundaychan/orca-relay.git
cd orca-relay
sudo bash install.sh --domain orca.example.com --password '请换成你的强管理密码'
```

> **国内服务器连 GitHub 慢怎么办？**  
> 可以加 `--github-mirror https://你的加速前缀/`，或者先加 `--skip-client-bins` 完成基础部署，再从本机把 `frp_0.72.1` 的 `frpc` 二进制上传到服务器的 `/var/lib/orca-relay/bin/`（分别命名为 `frpc-darwin-arm64`、`frpc-darwin-amd64`、`frpc-windows-amd64.exe`）并运行 `sudo systemctl restart orca-relay-manager`。

### 3. 等待 20 秒验真

```bash
sudo systemctl status orca-frp-auth frps orca-relay-manager --no-pager
sudo orca-relay list
curl -I https://relay.orca.example.com
```

看到 `HTTP/2 200` 就说明证书和后台全部就绪！

---

## 三、Web 后台一键开通 & 零命令行接入（超丝滑）

打开 **`https://relay.orca.example.com`**（手机/电脑均自适应），输入你设置的管理员密码登录：

1. **接入你自己的主力电脑（`owner`）**：
   - 在设备列表中点 `owner` 旁的 **「生成 Orca 授权」** → 选择系统（macOS / Windows）→ 点 **「复制整段发给对方」**；
   - 打开你电脑上的 **Orca**，粘贴进任意对话框发给 AI，10 秒自动装好开机自启并弹出手机配对二维码！
2. **给老婆 / 兄弟 / 公司同事开通**：
   - 在顶部「开通新设备」输入英文标识（如 `alice`）和备注，点 **「一键开通」**（后台自动分配独立端口、独立密钥并热重载 Caddy 签好 HTTPS 证书）；
   - 把弹出的一句话授权口令 + [`docs/client-guide.md`](docs/client-guide.md) 发给对方；
   - 对方**不用开终端、不用装 Homebrew、不用输管理员密码、不用翻墙**（程序直接从你的国内服务器高速拉取并做 SHA256 校验），粘进自己电脑的 Orca 对话框回车即 10 秒搞定；
   - 对方手机**关掉 VPN** 扫屏幕二维码（或粘贴 `orca://pair?code=...` 链接）即可免 VPN 秒连。
3. **随时停用 / 重置密钥 / 踢人**：
   - 后台一键停用会立刻删除域名路由并踢断现存隧道；也支持命令行 `sudo orca-relay list | add | revoke --kick | set-password`。

---

## 四、常见问题与避坑指南

### 1. 为什么安卓手机关 VPN 后聊天飞快，但锁屏收不到通知？
- **iPhone**：苹果推送（APNs）在国内有直连节点，关 VPN 锁屏照样秒收。
- **Android**：Orca 后台远程推送走 Google FCM，关 VPN 后收不到 FCM，且国产系统省电策略几分钟后会挂起后台 App 断掉长连接。
- **推荐解决（二选一）**：
  - **推荐（规则分流）**：手机代理软件切到**规则分流模式**（别开全局），确保你自己的域名直连（`DOMAIN-SUFFIX,example.com,DIRECT`），聊天 100% 走国内服务器秒开，同时保活 FCM 锁屏秒推；
  - **纯无代理**：在手机设置里给 Orca Mobile 开 **电池无限制 + 允许自启动 + 最近任务加锁** 保活国内长连接。
  - *(注：如果想人在电脑旁时手机也响通知，记得在手机 Orca 通知设置里关掉「仅当桌面离开时通知」。)*

### 2. 已有 Nginx 如何复用 443？
保留本项目的 `frps` + `orca-frp-auth` + `orca-relay-manager`，在 Nginx 中反代即可（**关键坑点：frp v0.72.1 的 WebSocket 精确路径是 `/~!frp`，不是 `/~frp`**）：

```nginx
location = /~!frp {
    proxy_pass http://127.0.0.1:7000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 3600s;
    proxy_buffering off;
}

location / {
    proxy_pass http://127.0.0.1:16768;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 3600s;
    proxy_buffering off;
}
```

### 3. 笔记本合盖休眠后会断连吗？
会。Orca 跑在你本地电脑上，合盖休眠断网后手机会暂时连不上，开盖唤醒后几秒自动重连。若需 24 小时在线，建议插电防休眠，或放在常开机的 Mac mini / 台式机上。

### 4. 客户端一键卸载
- **macOS**：
  ```bash
  launchctl bootout "gui/$(id -u)/com.orca-relay.frpc" 2>/dev/null || true
  rm -rf "$HOME/Library/LaunchAgents/com.orca-relay.frpc.plist" "$HOME/.local/orca-relay"
  ```
- **Windows (PowerShell)**：
  ```powershell
  Get-Process frpc -ErrorAction SilentlyContinue | Stop-Process -Force
  Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "OrcaDomesticRelay" -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force "$env:LOCALAPPDATA\orca-relay"
  ```

---

## 如果帮到了你，点个 ⭐ Star 支持一下吧！

[![Star History Chart](https://api.star-history.com/svg?repos=jundaychan/orca-relay&type=Date)](https://star-history.com/#jundaychan/orca-relay&Date)

## License

[MIT](LICENSE)
