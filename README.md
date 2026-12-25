<div align="center">

![Orca Relay Banner](assets/banner.svg)

# Orca Relay

**Self-hosted, low-latency, multi-device direct relay & web authorization manager for [Orca](https://github.com/stablyai/orca) Mobile & Desktop.**

Cut mobile-to-desktop latency from **650ms+ → 30–70ms**, connect **without VPN**, share **one tiny 1 vCPU VPS across 80+ isolated machines**, and onboard teammates with **zero CLI commands** (paste one sentence into Orca).

[![CI](https://github.com/jundaychan/orca-relay/actions/workflows/ci.yml/badge.svg)](https://github.com/jundaychan/orca-relay/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/jundaychan/orca-relay?color=2563eb)](https://github.com/jundaychan/orca-relay/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-16a34a.svg)](LICENSE)
[![Python Zero Deps](https://img.shields.io/badge/Python%203-Zero%20External%20Deps-38bdf8.svg)](src/)
[![Platforms](https://img.shields.io/badge/Client-macOS%20%7C%20Windows-818cf8.svg)](#4-onboard-any-device-in-10-seconds-zero-cli)
[![Stars](https://img.shields.io/github/stars/jundaychan/orca-relay?style=social)](https://github.com/jundaychan/orca-relay/stargazers)

**English** · [**简体中文完整保姆教程 (Chinese Guide)**](README_CN.md) · [**3-Min Client Guide (客户端极简手册)**](docs/client-guide.md)

</div>

---

> **中文用户速览**：如果你在国内用手机连电脑上的 Orca 觉得延迟高（官方海外 Relay 约 650ms+）或不想开 VPN，用一台自己的国内服务器（1核1G 即可）+ 已备案域名，5 分钟就能搭好这套 **Caddy 443 + frp WSS 多人多设备直连 + Web 授权管理后台**，延迟降至 **30–70ms**，家人和团队同事**不用开终端、不用装 Homebrew**，把一句口令粘进 Orca 就能 10 秒自动连上。👉 [**点此阅读完整中文部署与避坑教程 (`README_CN.md`)**](README_CN.md)

---

## Why Orca Relay?

Connecting **Orca Mobile** to your local machine over the official remote relay routes traffic through distant cloud regions (often **600ms–900ms RTT** from Asia or behind corporate/ISP firewalls, and frequently requires a VPN).

**Orca Relay** gives you your own regional, ultra-low-latency direct tunnel without patching a single line of Orca:

| Feature | Official Remote Relay | Ad-hoc DIY Tunnel | **Orca Relay** |
| :--- | :---: | :---: | :---: |
| Latency from Asia / Regional VPS | ~650ms+ | ~30–70ms | **~30–70ms (~10× faster)** |
| Works without VPN (China / Corporate NAT) | Unstable / Blocked | Manual setup | **Native Direct WSS on 443** |
| Extra Firewall / Security Group Ports | None | Multiple TCP ports | **Zero (reuses port 443 only)** |
| Multi-User / Team Isolation (80+ Hosts) | Per-account | Shared token risk | **Per-user 32-byte key + port lock** |
| Built-in Web Authorization Manager | — | None | **Included (mobile-friendly)** |
| Zero-CLI Onboarding (macOS & Windows) | — | Manual `frpc` install | **1-sentence AI prompt, 1-time link** |
| End-to-End Encryption (E2EE) | Yes | Yes | **100% Native Orca E2EE preserved** |
| Server Footprint | — | Docker + heavy stack | **~40 MB RAM · Zero pip/npm deps** |

---

## Architecture

```mermaid
flowchart LR
    Phone["Orca Mobile (iOS / Android · No VPN)"] -->|"WSS :443 (Native E2EE)"| Caddy["Your Regional VPS · Caddy v2 (:443 Auto-HTTPS)"]
    Caddy -->|"handle /~!frp"| Frps["frps (127.0.0.1:7000)"]
    Frps <-->|"Login & NewProxy Auth"| Auth["orca-frp-auth (127.0.0.1:7001)"]
    Caddy -->|"relay.orca.example.com"| Mgr["Web Auth Manager (127.0.0.1:7002)"]
    Caddy -->|"orca.example.com → :16768"| Frps
    Caddy -->|"alice.orca.example.com → :16769"| Frps
    Frps <-->|"WSS :443 Reverse Tunnel"| Host1["Your Mac · frpc → Orca :6768"]
    Frps <-->|"WSS :443 Reverse Tunnel"| Host2["Teammate Mac/Win · frpc → Orca :6768"]
```

### How Security & Isolation Work
1. **Native E2EE Untouched**: Orca encrypts all messages, files, and sessions end-to-end between your phone and your desktop. The relay only forwards opaque encrypted frames.
2. **Zero Extra Open Ports**: `frps` binds strictly to `127.0.0.1:7000`. All tunnels and mobile connections multiplex over standard HTTPS/WSS port **443** via Caddy (`/!frp` → exact frp v0.72.1 path `/~!frp`).
3. **Anti-Hijack Per-User Isolation (`orca-frp-auth`)**: Every enrolled computer receives its own 32-byte `orca_key` locked to one assigned port (`16768–16850`). Even if a revoked user strips their username or tries to hijack port `16768`, `orca-frp-auth` rejects them immediately at `Login` / `NewProxy`.
4. **Hardened Web Manager & One-Time Invites**: PBKDF2-HMAC-SHA256 (200,000 iterations) salted password storage, `HttpOnly; Secure; SameSite=Lax` HMAC cookies, brute-force rate limiting, and **single-use 30-minute setup URLs** (second fetch returns `410 Gone`).

---

## Quick Start (5 Minutes)

### 1. Prerequisites
- A VPS near you (Ubuntu 22.04/24.04 or Debian 12, 1 vCPU / 1 GB RAM is plenty; ports `80` and `443` open).
- A domain you control (in Mainland China, an ICP-filed domain).
- Add **2 DNS `A` records** pointing to your VPS public IP (TTL `600`):

| Host | Type | Value | Purpose |
| :--- | :--- | :--- | :--- |
| `orca` | `A` | `YOUR_VPS_IP` | Primary host (`orca.example.com`) + shared frp WSS entry |
| `*.orca` | `A` | `YOUR_VPS_IP` | Wildcard for Web Manager (`relay.orca.example.com`) & all added devices — **never touch DNS again** |

### 2. Install Caddy v2 (if not installed yet)

```bash
sudo apt update && sudo apt install -y curl tar unzip python3 debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

*(Already running Nginx on port 443? See the [Nginx reverse-proxy snippet](#using-existing-nginx-on-port-443) below.)*

### 3. One-Command Server Install

```bash
git clone https://github.com/jundaychan/orca-relay.git
cd orca-relay
sudo bash install.sh --domain orca.example.com --password 'ChooseAStrongPassword'
```

*(In Mainland China where GitHub downloads may be slow, pass `--github-mirror https://your-mirror/` or `--skip-client-bins` and upload `frpc-darwin-arm64`, `frpc-darwin-amd64`, `frpc-windows-amd64.exe` into `/var/lib/orca-relay/bin/`.)*

Wait ~20 seconds for Caddy to issue Let's Encrypt certificates, then verify:

```bash
sudo systemctl status orca-frp-auth frps orca-relay-manager --no-pager
sudo orca-relay list
curl -I https://relay.orca.example.com
```

### 4. Onboard Any Device in 10 Seconds (Zero CLI!)

1. Open **`https://relay.orca.example.com`** on your phone or desktop and sign in.
2. Click **Generate Orca Invite** on `owner` (or create a new device like `alice` in one click — Caddy auto-provisions `alice.orca.example.com` + HTTPS in seconds).
3. Copy the generated **1-sentence AI prompt** and paste it into **any chat inside Orca** on the target Mac or Windows computer.
   - No terminal, no Homebrew, no sudo password, and no GitHub access required (binaries download straight from your VPS with SHA256 verification).
   - Auto-configures logon startup (`LaunchAgent` on macOS / `HKCU\Run` on Windows) and immediately prints your mobile QR code + `orca://pair?code=...` link.
4. Turn **off VPN** on your phone, open **Orca Mobile → Pair**, scan the QR code (or paste the pairing link), and enjoy instant direct speed.

---

## CLI Administration (`sudo orca-relay`)

```bash
sudo orca-relay list                          # View all devices, ports & real-time ONLINE status
sudo orca-relay add alice --note 'Alice Mac'  # Provision a new isolated host + auto-reload Caddy
sudo orca-relay revoke alice --kick           # Revoke access & drop active tunnels immediately
sudo orca-relay set-password                  # Reset Web Manager admin password interactively
```

---

## FAQ & Troubleshooting

### Android Push Notifications When VPN Is Off
- **iOS**: Apple Push Notification service (APNs) works natively in Mainland China without VPN.
- **Android**: Orca background push uses Google FCM. Without VPN, foreground chat via Orca Relay is instant, while background/lock-screen FCM notifications may be blocked.
- **Recommended Fix**: Use **rule-based split tunneling** on your phone proxy with `DOMAIN-SUFFIX,example.com,DIRECT` (chat hits your domestic VPS directly at ~30ms while FCM stays alive), **or** lock Orca Mobile in background with unrestricted battery & auto-start enabled. Also check Orca Mobile notification settings if *"Only when desktop away"* is suppressing alerts while your Mac is awake.

### Using Existing Nginx on Port 443
Keep `frps`, `orca-frp-auth`, and `orca-relay-manager`, and proxy WebSockets in Nginx (**important: frp v0.72.1 uses `/~!frp`, not `/~frp`**):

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

### Uninstall on Client Machine
- **macOS**:
  ```bash
  launchctl bootout "gui/$(id -u)/com.orca-relay.frpc" 2>/dev/null || true
  rm -rf "$HOME/Library/LaunchAgents/com.orca-relay.frpc.plist" "$HOME/.local/orca-relay"
  ```
- **Windows (PowerShell)**:
  ```powershell
  Get-Process frpc -ErrorAction SilentlyContinue | Stop-Process -Force
  Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "OrcaDomesticRelay" -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force "$env:LOCALAPPDATA\orca-relay"
  ```

---

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) if you want to submit improvements (Docker Compose support, systemd-less setups, Nginx auto-generator, etc.).

## Star History

If **Orca Relay** saved your mobile latency, consider giving it a ⭐ so more Orca users can find it!

[![Star History Chart](https://api.star-history.com/svg?repos=jundaychan/orca-relay&type=Date)](https://star-history.com/#jundaychan/orca-relay&Date)

## License

[MIT](LICENSE)
