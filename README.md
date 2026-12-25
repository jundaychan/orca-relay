# Orca CN Relay — Orca 国内免 VPN 多设备极速直连自建套件

> 用一台普通国内云服务器（最低 1 核 1G 即可）+ 一个已备案域名，把手机连电脑 Orca 的延迟从 **600ms+（海外官方 Relay）** 降到 **20–80ms（国内免 VPN 秒连）**；内置 **一人一独立密钥防顶号隔离**、**Web 授权管理后台** 与 **零命令行一句话接入**，自己、家人、团队多台电脑共用一台服务器，互不干扰。

---

## 核心特性

- **极速免 VPN 直连**：手机在纯国内 4G/5G 或 Wi-Fi 下直连自己电脑上的 Orca，告别海外 Relay 卡顿与断线。
- **单端口复用 443，免开安全组**：`frps` 仅监听回环地址 `127.0.0.1:7000`，通过 Caddy 443 的 `/~!frp` WebSocket 隧道与 WSS 统一反代，**服务器公网只需放行 80 / 443**，无需开放任何额外端口。
- **一次配泛解析，以后零触碰 DNS**：在 DNS 控制台配好 `orca.example.com` 和 `*.orca.example.com` 后，以后新增 10 台、80 台设备全由服务端自动签发 Let's Encrypt HTTPS 证书，**永不再登云控制台改 DNS**。
- **企业级隔离与防顶号**：
  - 保留 Orca 原生 **端到端加密（E2EE）**，中转服务器只做密文盲转发，**谁也看不到别人的聊天记录和代码**；
  - 内置 `orca-frp-auth` 鉴权插件：**一人一独立 32 字节密钥 + 锁定唯一端口**，彻底杜绝同事改配置抢占或顶掉他人端口；离职/换机随时一键停用踢断。
- **零命令行「一句话接入」**：
  - Web 后台（`https://relay.orca.example.com`）一键生成 **30 分钟有效、拉取 1 次即作废** 的一次性安装口令；
  - 对方**不用开终端、不用装 Homebrew、不用翻墙下 GitHub**（Mac Apple Silicon / Intel 与 Windows 官方 `frpc` 二进制直接由你的国内服务器高速分发并校验 SHA256），把一句话粘贴发给自己电脑的 Orca 对话框，10 秒自动配好开机自启并弹出手机扫码二维码。
- **极致轻量，零第三方依赖**：服务端全部基于 **Python 3 标准库 + Caddy v2 + frp v0.72.1**，内存占用仅 ~40MB。

---

## 系统架构

```mermaid
flowchart LR
    Phone["手机 Orca Mobile (免 VPN / 国内直连)"] -->|"WSS 443 (E2EE 密文)"| Caddy["国内云服务器 · Caddy v2 (:443 自动 HTTPS)"]
    Caddy -->|"handle /~!frp"| Frps["frps (127.0.0.1:7000)"]
    Frps <-->|"Login / NewProxy 独立密钥+端口校验"| Auth["orca-frp-auth (127.0.0.1:7001)"]
    Caddy -->|"relay.orca.example.com"| Mgr["Web 授权管理器 (127.0.0.1:7002)"]
    Caddy -->|"orca.example.com → :16768"| Frps
    Caddy -->|"alice.orca.example.com → :16769"| Frps
    Frps <-->|"WSS 443 加密反向隧道"| Mac1["你的 MacBook · frpc → Orca :6768"]
    Frps <-->|"WSS 443 加密反向隧道"| Mac2["朋友/同事电脑 · frpc → Orca :6768"]
```

---

## 一、前置准备（5 分钟）

1. **一台中国大陆云服务器**（腾讯云 / 阿里云轻量或 CVM 均可，Ubuntu 22.04/24.04 或 Debian 12，1C1G 以上，公网安全组放行 **80、443** 端口）。
2. **一个已完成 ICP 备案的域名**（例如 `example.com`）。
3. **添加 2 条 DNS A 记录**（指向你的国内服务器公网 IP `YOUR_SERVER_IP`，TTL `600`）：

| 主机记录 | 记录类型 | 记录值 | 说明 |
| :--- | :--- | :--- | :--- |
| `orca` | `A` | `YOUR_SERVER_IP` | 主控机直连域名 + frp 隧道统一入口 |
| `*.orca` | `A` | `YOUR_SERVER_IP` | 泛解析：自动覆盖 `relay.orca.example.com` 管理后台与所有新增成员子域 |

---

## 二、服务端部署（推荐一键脚本）

### 1. 确保服务器已安装 Caddy v2 与基础工具

如果服务器上还没有 Caddy（Ubuntu / Debian）：

```bash
sudo apt update && sudo apt install -y curl tar unzip python3 debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

> 如果你的服务器已经在用 **Nginx** 占用了 443 端口，请直接跳到文末「[已有 Nginx 如何复用 443？](#已有-nginx-如何复用-443)」查看反代要点。

### 2. 克隆仓库并运行一键部署脚本

```bash
git clone https://github.com/jundaychan/orca-cn-relay.git
cd orca-cn-relay
sudo bash install.sh --domain orca.example.com --password '请换成你的强管理密码'
```

> **国内服务器下载 GitHub 慢怎么办？**  
> 可以加 `--github-mirror` 参数走加速代理，或先加 `--skip-client-bins` 完成部署后，从本地把 `frp_0.72.1` 对应平台的 `frpc` 二进制上传到服务器的 `/var/lib/orca-relay/bin/`（文件名分别为 `frpc-darwin-arm64`、`frpc-darwin-amd64`、`frpc-windows-amd64.exe`）并重启 `sudo systemctl restart orca-relay-manager`。

一键脚本会自动完成以下全部工作：
1. 安装 `frps v0.72.1` 到 `/usr/local/bin/frps`（仅监听 `127.0.0.1:7000`，自动生成强随机网关 Token）；
2. 预缓存 macOS（arm64 / amd64）与 Windows 官方 `frpc` 二进制到 `/var/lib/orca-relay/bin/`；
3. 安装统一配置 `/etc/orca-relay/config.json`、初始化主控机 `owner`（`orca.example.com` → 端口 `16768`）与加盐 PBKDF2 管理员密码哈希；
4. 注册并启动 3 个 systemd 守护服务：
   - `orca-frp-auth.service`（独立密钥与端口防顶号鉴权插件）
   - `frps.service`（隧道服务端）
   - `orca-relay-manager.service`（Web 授权管理后台）
5. 自动向 `Caddyfile` 写入路由并零停机重载，等待约 15–30 秒后 Caddy 会自动为 `orca.example.com` 与 `relay.orca.example.com` 签发正式 Let's Encrypt HTTPS 证书。

### 3. 部署后验真

```bash
# 查看 3 个服务状态
sudo systemctl status orca-frp-auth frps orca-relay-manager --no-pager

# 查看当前授权设备列表
sudo orca-relay list

# 验真管理后台 HTTPS 证书生效（返回 HTTP 200）
curl -I https://relay.orca.example.com
```

---

## 三、使用 Web 授权管理后台开通与接入设备

浏览器打开 **`https://relay.orca.example.com`**（手机和电脑均自适应），用你设置的管理员密码登录：

1. **接入你自己的主力电脑（`owner`）**：
   - 在设备列表中找到 `owner`（默认已创建，绑定 `orca.example.com`），点击 **「生成 Orca 授权」**；
   - 选择你的电脑系统（macOS / Windows），点击 **「复制整段发给对方」**；
   - 打开你电脑上的 **Orca**，粘贴进任意对话框发给 AI（无需开终端），10 秒内自动装好并弹出手机配对二维码！
2. **给家人 / 兄弟 / 公司同事开通新设备**：
   - 在顶部「开通新设备」填一个英文标识（如 `alice`）和备注，点 **「一键开通」**；
   - 后台自动分配下一个端口（`16769–16850`）、独立 32 字节密钥、自动生成 `alice.orca.example.com` 并热重载 Caddy 签证书；
   - 点击 **「复制整段发给对方」** 微信发给对方，并把 [`docs/client-guide.md`](docs/client-guide.md) 一起发过去，对方照着 1 分钟即可连上！
3. **随时吊销 / 重置密钥**：
   - 后台支持一键 **停用**（立刻移除域名路由并踢断现存隧道）、**重置密钥**（旧配置立刻作废）或 **删除**（回收端口）。

### 服务端常用 CLI 命令

```bash
sudo orca-relay list                         # 查看全部设备与实时在线状态（ONLINE/offline）
sudo orca-relay add alice --note 'Alice Mac' # 命令行开通新设备
sudo orca-relay revoke alice --kick          # 立即停用并踢断在线会话
sudo orca-relay set-password                 # 交互式重置 Web 后台管理员密码
```

---

## 四、客户端接入与手机免 VPN 配对（极简流程）

> 管理员可直接把 [`docs/client-guide.md`](docs/client-guide.md) 转发给朋友或同事。

1. **电脑端（0 命令行）**：把管理员给的「一句话授权口令」粘贴发给自己电脑的 Orca 对话框（支持 Mac M 芯片 / Intel / Windows，无需管理员密码、无需 Homebrew、无需翻墙）。
2. **手机端（免 VPN）**：
   - 先**关闭手机 VPN**；
   - 打开手机 **Orca Mobile → 添加 / 配对主机（Pair）**，扫描电脑端生成的二维码，或直接粘贴生成的 `orca://pair?code=...` 配对链接；
   - 切到新连上的这台主机即可体验国内数十毫秒极速直连。

---

## 五、常见问题与避坑指南（FAQ）

### 1. 为什么安卓手机关掉 VPN 后聊天很快，但锁屏收不到通知？
- **iPhone**：苹果推送（APNs）在国内有官方直连节点，关 VPN 锁屏照样秒收通知。
- **Android 手机**：Orca 后台远程推送走 Google FCM，彻底关掉 VPN 后锁屏收不到 FCM，且国产手机省电策略几分钟后会挂起后台 App 断掉长连接。
- **推荐解法（二选一）**：
  - **推荐（规则分流模式）**：手机代理软件切到 **规则分流**（不要全局），确保你的域名走直连（`DOMAIN-SUFFIX,example.com,DIRECT`）。这样 **Orca 聊天 100% 走国内服务器秒开，同时保活 Google FCM 实现锁屏秒推**；
  - **纯无代理方案**：给手机上的 Orca Mobile 开启 **电池无限制 + 允许自启动 + 最近任务加锁** 保活国内 WSS 长连接，并在 Orca 通知设置中按需关闭「仅在离开桌面时通知」。

### 2. 已有 Nginx 如何复用 443？
如果你的服务器已经跑着 Nginx / 宝塔面板且不方便换 Caddy，可以保留 `frps` + `orca-frp-auth` + `orca-relay-manager`，在 Nginx 里给 `orca.example.com` 配置 HTTPS 证书并写入核心反代规则（**关键坑点：frp v0.72.1 的 WebSocket 精确路径是 `/~!frp`，不是 `/~frp`**）：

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
会。Orca 运行在你本地电脑上，合盖休眠断网后手机会暂时连不上，开盖唤醒后 `frpc` 几秒内自动重连。若需 24 小时随时连，建议插电防休眠，或将主力 Orca 放在常开机的 Mac mini / 台式机上。

### 4. 客户端想卸载开机自启怎么办？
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

## 安全设计说明

- **端到端加密（E2EE）**：Orca 原生通信由客户端与手机端端到端加密，本套件仅提供透明 WSS 传输通道，服务端无法读取任何聊天、文件或代码内容。
- **双层鉴权 + 端口绑定**：`frps` 网关 Token + 每用户独立 32 字节 `orca_key`，`orca-frp-auth` 在 `Login` 与 `NewProxy` 两个阶段强制校验用户身份与唯一绑定端口，匿名连接或篡改端口一律拒绝。
- **后台与一次性令牌安全**：Web 后台采用 PBKDF2-HMAC-SHA256（200,000 轮）加盐哈希存储密码、`HttpOnly + Secure + SameSite=Lax` HMAC 会话 Cookie、防暴力破解限流；一次性安装链接默认 30 分钟过期且拉取 1 次后即刻销毁（二次访问返回 `410 Gone`）。

---

## 运行单元测试

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
