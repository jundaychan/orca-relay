#!/usr/bin/env python3
"""Orca Domestic Relay Web Authorization Manager (zero external dependencies)."""

import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config

RESERVED_NAMES = {"owner", "relay", "www", "api", "admin", "mail", "ns1", "ns2"}
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
ALLOWED_BINS = {
    "frpc-darwin-arm64",
    "frpc-darwin-amd64",
    "frpc-windows-amd64.exe",
}

STATE_LOCK = threading.Lock()
INVITES = {}      # token -> {user, platform, expires_at}
LOGIN_FAILS = {}  # ip -> [timestamps]
BIN_HASHES = {}   # filename -> sha256


def compute_bin_hashes(bin_dir: str) -> dict:
    hashes = {}
    for fname in ALLOWED_BINS:
        fpath = os.path.join(bin_dir, fname)
        if os.path.isfile(fpath):
            h = hashlib.sha256()
            with open(fpath, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            hashes[fname] = h.hexdigest()
    return hashes


def load_auth_cfg(auth_file: str) -> dict:
    with open(auth_file, "r", encoding="utf-8") as f:
        return json.load(f)


def verify_password(auth_file: str, password: str) -> bool:
    cfg = load_auth_cfg(auth_file)
    salt = bytes.fromhex(cfg["salt"])
    expected = cfg["pw_hash"]
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200000).hex()
    return hmac.compare_digest(derived, expected)


def sign_session(auth_file: str, ttl: int) -> str:
    cfg = load_auth_cfg(auth_file)
    secret = cfg["session_secret"].encode("utf-8")
    exp = int(time.time()) + ttl
    nonce = secrets.token_hex(8)
    payload = f"admin.{exp}.{nonce}"
    sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session(auth_file: str, token: str) -> bool:
    if not token:
        return False
    parts = token.split(".")
    if len(parts) != 4:
        return False
    user, exp_s, nonce, sig = parts
    if user != "admin":
        return False
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    cfg = load_auth_cfg(auth_file)
    secret = cfg["session_secret"].encode("utf-8")
    payload = f"{user}.{exp_s}.{nonce}"
    expected_sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def load_store(users_file: str) -> dict:
    if not os.path.exists(users_file):
        return {"version": 1, "users": {}}
    with open(users_file, "r", encoding="utf-8") as f:
        return json.load(f)


def save_store(users_file: str, store: dict):
    os.makedirs(os.path.dirname(users_file), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".users.", dir=os.path.dirname(users_file))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, users_file)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_frps_token(frps_toml: str) -> str:
    with open(frps_toml, "r", encoding="utf-8") as f:
        text = f.read()
    m = re.search(r'^auth\.token\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        raise RuntimeError(f"auth.token missing in {frps_toml}")
    return m.group(1)


def listening_ports() -> set:
    out = subprocess.check_output(["ss", "-tln"], text=True)
    ports = set()
    for line in out.splitlines():
        m = re.search(r"127\.0\.0\.1:(\d+)\b", line)
        if m:
            ports.add(int(m.group(1)))
    return ports


def reload_caddy(cfg: dict):
    subprocess.run([cfg["caddy_bin"], "validate", "--config", cfg["caddyfile"]], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    subprocess.run([cfg["caddy_bin"], "reload", "--config", cfg["caddyfile"]], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def write_caddy_user(cfg: dict, name: str, domain: str, port: int) -> str:
    os.makedirs(cfg["caddy_users_dir"], exist_ok=True)
    path = os.path.join(cfg["caddy_users_dir"], f"{name}.caddy")
    content = (
        f"# Managed by orca-relay for user {name}\n"
        f"{domain} {{\n"
        f"    reverse_proxy 127.0.0.1:{port} {{\n"
        f"        flush_interval -1\n"
        f"    }}\n"
        f"}}\n"
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, 0o644)
    return path


def remove_caddy_user(cfg: dict, name: str) -> bool:
    path = os.path.join(cfg["caddy_users_dir"], f"{name}.caddy")
    if os.path.exists(path):
        os.unlink(path)
        return True
    return False


def restart_frps():
    subprocess.run(["systemctl", "restart", "frps.service"], check=True)


def render_frpc_toml(cfg: dict, name: str, record: dict) -> str:
    frps_token = read_frps_token(cfg["frps_toml"])
    return (
        f'serverAddr = "{cfg["base_domain"]}"\n'
        f"serverPort = 443\n"
        f'user = "{name}"\n\n'
        f'auth.method = "token"\n'
        f'auth.token = "{frps_token}"\n\n'
        f'metadatas.orca_key = "{record["key"]}"\n\n'
        f'transport.protocol = "wss"\n'
        f"transport.tls.enable = false\n"
        f"transport.heartbeatInterval = 20\n"
        f"transport.heartbeatTimeout = 90\n"
        f"loginFailExit = false\n\n"
        f"[[proxies]]\n"
        f'name = "orca-{name}"\n'
        f'type = "tcp"\n'
        f'localIP = "127.0.0.1"\n'
        f"localPort = 6768\n"
        f'remotePort = {record["port"]}\n'
    )


def build_mac_setup_script(cfg: dict, name: str, record: dict, bin_hashes: dict) -> str:
    toml = render_frpc_toml(cfg, name, record)
    domain = record["domain"]
    mgr_domain = cfg["manager_domain"]
    sha_arm = bin_hashes.get("frpc-darwin-arm64", "")
    sha_amd = bin_hashes.get("frpc-darwin-amd64", "")
    return f"""#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$HOME/.local/orca-relay"
LOG_DIR="$HOME/Library/Logs"
PLIST="$HOME/Library/LaunchAgents/com.orca-relay.frpc.plist"
mkdir -p "$APP_DIR" "$LOG_DIR" "$HOME/Library/LaunchAgents"

ARCH="$(uname -m)"
if [ "$ARCH" = "arm64" ]; then
  BIN_NAME="frpc-darwin-arm64"
  EXPECTED_SHA="{sha_arm}"
elif [ "$ARCH" = "x86_64" ]; then
  BIN_NAME="frpc-darwin-amd64"
  EXPECTED_SHA="{sha_amd}"
else
  echo "Unsupported macOS architecture: $ARCH" >&2
  exit 1
fi

echo "[1/4] 正在从私有中转节点高速下载 frpc ($ARCH)..."
curl -fsSL "https://{mgr_domain}/dl/$BIN_NAME" -o "$APP_DIR/frpc.new"
if [ -n "$EXPECTED_SHA" ]; then
  ACTUAL_SHA="$(shasum -a 256 "$APP_DIR/frpc.new" | awk '{{print $1}}')"
  if [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
    rm -f "$APP_DIR/frpc.new"
    echo "下载文件 SHA256 校验失败，已中止安装。" >&2
    exit 1
  fi
fi
chmod 755 "$APP_DIR/frpc.new"
mv "$APP_DIR/frpc.new" "$APP_DIR/frpc"

echo "[2/4] 正在写入专属加密隧道配置 ({domain})..."
cat > "$APP_DIR/frpc.toml" <<'ORCA_FRP_TOML_EOF'
{toml.rstrip()}
ORCA_FRP_TOML_EOF
chmod 600 "$APP_DIR/frpc.toml"

echo "[3/4] 正在配置登录自动启动（无需管理员密码）..."
cat > "$PLIST" <<ORCA_PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.orca-relay.frpc</string>
  <key>ProgramArguments</key>
  <array>
    <string>$APP_DIR/frpc</string>
    <string>-c</string>
    <string>$APP_DIR/frpc.toml</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/orca-frpc.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/orca-frpc.log</string>
</dict>
</plist>
ORCA_PLIST_EOF

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/com.orca-relay.frpc" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST"
launchctl kickstart -k "gui/$UID_NUM/com.orca-relay.frpc" >/dev/null 2>&1 || true

sleep 3
echo "[4/4] 隧道状态检查："
tail -n 6 "$LOG_DIR/orca-frpc.log" || true

ORCA_BIN="$(command -v orca || true)"
if [ -z "$ORCA_BIN" ] && [ -x "/Applications/Orca.app/Contents/Resources/bin/orca" ]; then
  ORCA_BIN="/Applications/Orca.app/Contents/Resources/bin/orca"
fi

echo ""
echo "=================================================="
echo "安装完成！专属国内直连地址：wss://{domain}"
echo "=================================================="
if [ -n "$ORCA_BIN" ]; then
  echo "正在生成手机免 VPN 直连配对二维码与链接..."
  "$ORCA_BIN" pair --mobile --address 'https://{domain}' || true
else
  echo "请确保 Orca 已运行，并在终端或 Orca 对话中执行："
  echo "orca pair --mobile --address 'https://{domain}'"
fi
"""


def build_win_setup_script(cfg: dict, name: str, record: dict, bin_hashes: dict) -> str:
    toml = render_frpc_toml(cfg, name, record)
    domain = record["domain"]
    mgr_domain = cfg["manager_domain"]
    sha_win = bin_hashes.get("frpc-windows-amd64.exe", "")
    return f"""$ErrorActionPreference = "Stop"
$AppDir = Join-Path $env:LOCALAPPDATA "orca-relay"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null

Write-Host "[1/4] 正在从私有中转节点高速下载 frpc..."
$ExePath = Join-Path $AppDir "frpc.exe"
$TmpExe = Join-Path $AppDir "frpc.new.exe"
Invoke-WebRequest -Uri "https://{mgr_domain}/dl/frpc-windows-amd64.exe" -OutFile $TmpExe
if ("{sha_win}" -ne "") {{
  $Actual = (Get-FileHash -Algorithm SHA256 $TmpExe).Hash.ToLower()
  if ($Actual -ne "{sha_win}") {{
    Remove-Item -Force $TmpExe
    throw "下载文件 SHA256 校验失败，已中止安装。"
  }}
}}
Get-Process frpc -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq $ExePath }} | Stop-Process -Force -ErrorAction SilentlyContinue
Move-Item -Force $TmpExe $ExePath

Write-Host "[2/4] 正在写入专属加密隧道配置 ({domain})..."
$TomlPath = Join-Path $AppDir "frpc.toml"
@'
{toml.rstrip()}
'@ | Set-Content -Path $TomlPath -Encoding UTF8

Write-Host "[3/4] 正在配置开机自动启动..."
$VbsPath = Join-Path $AppDir "start-frpc.vbs"
$q = [char]34
$VbsContent = 'CreateObject(' + $q + 'WScript.Shell' + $q + ').Run ' + $q + $q + $q + $ExePath + $q + $q + ' -c ' + $q + $q + $TomlPath + $q + $q + $q + ', 0, False'
Set-Content -Path $VbsPath -Value $VbsContent -Encoding ASCII
Set-ItemProperty -Path "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run" -Name "OrcaDomesticRelay" -Value ('wscript.exe "' + $VbsPath + '"')
Start-Process -FilePath $ExePath -ArgumentList @("-c", $TomlPath) -WindowStyle Hidden

Start-Sleep -Seconds 3
Write-Host "[4/4] 安装完成！专属国内直连地址：wss://{domain}"
if (Get-Command orca -ErrorAction SilentlyContinue) {{
  orca pair --mobile --address "https://{domain}"
}} else {{
  Write-Host '请在 Orca 中运行: orca pair --mobile --address "https://{domain}"'
}}
"""


def create_invite(cfg: dict, name: str, platform: str) -> dict:
    now = time.time()
    ttl = int(cfg["invite_ttl_seconds"])
    for tok in list(INVITES.keys()):
        if INVITES[tok]["expires_at"] <= now:
            del INVITES[tok]
    token = secrets.token_urlsafe(24)
    INVITES[token] = {"user": name, "platform": platform, "expires_at": now + ttl}
    setup_url = f"https://{cfg['manager_domain']}/setup/{token}"
    if platform == "win":
        cmd = f"irm '{setup_url}' | iex"
    else:
        cmd = f"curl -fsSL '{setup_url}' | bash"
    orca_prompt = (
        f"请帮我执行下面这条安装命令，帮我配置好这台电脑的 Orca 国内免 VPN 直连通道（含开机自启），"
        f"完成后把终端输出的手机配对二维码和 orca://pair 配对链接直接展示给我：\n{cmd}"
    )
    return {
        "token": token,
        "setup_url": setup_url,
        "command": cmd,
        "orca_prompt": orca_prompt,
        "expires_in_minutes": ttl // 60,
        "platform": platform,
    }


def render_html(cfg: dict) -> str:
    base_domain = cfg["base_domain"]
    return HTML_TEMPLATE.replace("__BASE_DOMAIN__", base_domain)


HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Orca 国内直连授权管理器</title>
<style>
  :root {
    --bg: #f6f7fb; --card: #ffffff; --fg: #111827; --muted: #6b7280;
    --border: #e5e7eb; --primary: #111827; --primary-fg: #ffffff;
    --accent: #2563eb; --danger: #dc2626; --ok: #16a34a; --radius: 12px;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0b0d12; --card: #141821; --fg: #f3f4f6; --muted: #9ca3af;
      --border: #252b37; --primary: #f3f4f6; --primary-fg: #111827; --accent: #3b82f6;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--fg); font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif; font-size: 14px; line-height: 1.5; }
  .container { max-width: 960px; margin: 0 auto; padding: 24px 16px 64px; }
  .header { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 20px; flex-wrap: wrap; }
  .title { font-size: 20px; font-weight: 700; margin: 0; }
  .subtitle { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px; margin-bottom: 16px; }
  .login-box { max-width: 380px; margin: 80px auto; }
  .stats { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
  .stat { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 14px 16px; }
  .stat-label { font-size: 12px; color: var(--muted); }
  .stat-val { font-size: 22px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }
  label { display: block; font-size: 12px; font-weight: 600; color: var(--muted); margin-bottom: 6px; }
  input, select, textarea { width: 100%; padding: 9px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--fg); font-size: 14px; font-family: inherit; }
  textarea { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; resize: vertical; }
  .form-grid { display: grid; grid-template-columns: 1.2fr 1.5fr 0.9fr auto; gap: 10px; align-items: end; }
  @media (max-width: 700px) { .form-grid, .stats { grid-template-columns: 1fr; } }
  button { border: 1px solid var(--border); background: var(--card); color: var(--fg); padding: 8px 14px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; white-space: nowrap; }
  button.primary { background: var(--primary); color: var(--primary-fg); border-color: var(--primary); }
  button.accent { background: var(--accent); color: #fff; border-color: var(--accent); }
  button.danger { color: var(--danger); border-color: rgba(220,38,38,.35); }
  .user-list { display: flex; flex-direction: column; gap: 10px; }
  .user-row { border: 1px solid var(--border); border-radius: 10px; padding: 14px; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
  .user-main { min-width: 220px; flex: 1; }
  .user-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .user-name { font-weight: 700; font-size: 15px; }
  .badge { display: inline-flex; align-items: center; gap: 5px; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; background: rgba(107,114,128,.14); color: var(--muted); }
  .badge.online { background: rgba(22,163,74,.14); color: var(--ok); }
  .badge.revoked { background: rgba(220,38,38,.14); color: var(--danger); }
  .badge.owner { background: rgba(37,99,235,.14); color: var(--accent); }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
  .meta { font-size: 12px; color: var(--muted); margin-top: 4px; font-family: ui-monospace, SFMono-Regular, monospace; word-break: break-all; }
  .note { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .actions { display: flex; gap: 6px; flex-wrap: wrap; }
  .modal-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.55); display: none; align-items: center; justify-content: center; padding: 16px; z-index: 50; }
  .modal-backdrop.open { display: flex; }
  .modal { background: var(--card); border: 1px solid var(--border); border-radius: 14px; max-width: 580px; width: 100%; padding: 20px; }
  .modal-title { font-size: 16px; font-weight: 700; margin: 0 0 8px; }
  .hint { font-size: 12px; color: var(--muted); margin: 0 0 12px; }
  .toast { position: fixed; bottom: 20px; left: 50%; transform: translateX(-50%); background: var(--primary); color: var(--primary-fg); padding: 9px 16px; border-radius: 999px; font-size: 13px; font-weight: 600; opacity: 0; pointer-events: none; transition: opacity .2s; z-index: 100; }
  .toast.show { opacity: 1; }
  .err { color: var(--danger); font-size: 12px; margin-top: 8px; min-height: 18px; }
</style>
</head>
<body>
<div class="container">
  <div id="loginView" class="card login-box" style="display:none">
    <h1 class="title" style="margin-bottom:4px">Orca 国内直连授权管理器</h1>
    <div class="subtitle" style="margin-bottom:16px">*.__BASE_DOMAIN__ · 独立密钥防顶号隔离</div>
    <form id="loginForm">
      <label for="pw">管理员密码</label>
      <input id="pw" type="password" autocomplete="current-password" placeholder="请输入管理密码" required />
      <div id="loginErr" class="err"></div>
      <button type="submit" class="primary" style="width:100%;margin-top:8px">登录管理后台</button>
    </form>
  </div>

  <div id="appView" style="display:none">
    <div class="header">
      <div>
        <h1 class="title">Orca 国内直连授权管理器</h1>
        <div class="subtitle">*.__BASE_DOMAIN__ · 独立密钥防顶号 · 零命令行 Orca 一句话接入</div>
      </div>
      <div class="actions">
        <button onclick="loadUsers()">刷新状态</button>
        <button onclick="logout()">退出登录</button>
      </div>
    </div>

    <div class="stats">
      <div class="stat"><div class="stat-label">已授权设备</div><div class="stat-val" id="statTotal">-</div></div>
      <div class="stat"><div class="stat-label">实时在线隧道</div><div class="stat-val" id="statOnline">-</div></div>
      <div class="stat"><div class="stat-label">剩余可用端口</div><div class="stat-val" id="statFree">-</div></div>
    </div>

    <div class="card">
      <div style="font-weight:700;margin-bottom:12px">开通新设备</div>
      <form id="addForm" class="form-grid">
        <div>
          <label for="newName">子域名前缀（英文/数字）</label>
          <input id="newName" placeholder="如 alice / mac-office" required pattern="[a-z0-9][a-z0-9-]{0,31}" />
        </div>
        <div>
          <label for="newNote">设备备注</label>
          <input id="newNote" placeholder="如 Alice 的 MacBook" />
        </div>
        <div>
          <label for="newPlatform">对方电脑系统</label>
          <select id="newPlatform">
            <option value="mac">macOS</option>
            <option value="win">Windows</option>
          </select>
        </div>
        <button type="submit" class="primary">一键开通</button>
      </form>
      <div id="addErr" class="err"></div>
    </div>

    <div class="card">
      <div style="font-weight:700;margin-bottom:12px">已授权设备列表</div>
      <div id="userList" class="user-list"></div>
    </div>
  </div>
</div>

<div id="inviteModal" class="modal-backdrop" onclick="if(event.target===this)closeModal()">
  <div class="modal">
    <h2 class="modal-title" id="modalTitle">发送给对方的 Orca 一句话授权</h2>
    <p class="hint">对方无需打开终端或安装 Homebrew：把下面整段话粘贴发给自己电脑的 Orca 对话框即可自动配置开机自启并弹出手机扫码二维码。链接 30 分钟有效、拉取 1 次后自动作废。</p>
    <div style="display:flex;gap:8px;margin-bottom:10px">
      <button id="tabMac" onclick="switchInvitePlatform('mac')">macOS 版本</button>
      <button id="tabWin" onclick="switchInvitePlatform('win')">Windows 版本</button>
    </div>
    <label>发给对方粘贴进 Orca 对话框的话术（推荐）</label>
    <textarea id="invitePrompt" rows="5" readonly></textarea>
    <div style="display:flex;gap:8px;margin-top:12px;justify-content:flex-end;flex-wrap:wrap">
      <button onclick="copyField('inviteCmd')">仅复制安装命令</button>
      <button class="accent" onclick="copyField('invitePrompt')">复制整段发给对方</button>
      <button onclick="closeModal()">关闭</button>
    </div>
    <input type="hidden" id="inviteCmd" />
  </div>
</div>

<div id="toast" class="toast"></div>

<script>
let currentInviteUser = null;
function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 2200);
}
async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: 'same-origin', headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) { showLogin(); throw new Error(data.error || '请先登录'); }
  if (!res.ok) throw new Error(data.error || ('请求失败: ' + res.status));
  return data;
}
function showLogin() { document.getElementById('loginView').style.display = 'block'; document.getElementById('appView').style.display = 'none'; }
function showApp() { document.getElementById('loginView').style.display = 'none'; document.getElementById('appView').style.display = 'block'; }
document.getElementById('loginForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  document.getElementById('loginErr').textContent = '';
  try {
    await api('/api/login', { method: 'POST', body: JSON.stringify({ password: document.getElementById('pw').value }) });
    document.getElementById('pw').value = '';
    showApp(); await loadUsers();
  } catch (err) { document.getElementById('loginErr').textContent = err.message; }
});
async function logout() { await api('/api/logout', { method: 'POST' }).catch(() => {}); showLogin(); }
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
async function loadUsers() {
  const data = await api('/api/users');
  document.getElementById('statTotal').textContent = data.users.length;
  document.getElementById('statOnline').textContent = data.users.filter(u => u.online).length;
  document.getElementById('statFree').textContent = data.free_ports;
  const list = document.getElementById('userList');
  list.innerHTML = '';
  for (const u of data.users) {
    const row = document.createElement('div');
    row.className = 'user-row';
    const isOwner = u.name === 'owner';
    const statusBadge = u.status !== 'active' ? '<span class="badge revoked">已停用</span>' : (u.online ? '<span class="badge online"><span class="dot"></span>ONLINE</span>' : '<span class="badge">等待上线</span>');
    const ownerTag = isOwner ? '<span class="badge owner">主控机</span>' : '';
    row.innerHTML = `<div class="user-main"><div class="user-top"><span class="user-name">${esc(u.name)}</span>${ownerTag}${statusBadge}</div><div class="meta">wss://${esc(u.domain)} · 端口 ${u.port}</div>${u.note ? `<div class="note">${esc(u.note)}</div>` : ''}</div><div class="actions">${u.status === 'active' ? `<button class="accent" onclick="openInvite('${esc(u.name)}','mac')">生成 Orca 授权</button>` : ''}${!isOwner ? `<button onclick="toggleUser('${esc(u.name)}')">${u.status === 'active' ? '停用' : '重新启用'}</button>` : ''}${!isOwner ? `<button onclick="rotateUser('${esc(u.name)}')">重置密钥</button>` : ''}${!isOwner ? `<button class="danger" onclick="deleteUser('${esc(u.name)}')">删除</button>` : ''}</div>`;
    list.appendChild(row);
  }
}
document.getElementById('addForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const errEl = document.getElementById('addErr'); errEl.textContent = '';
  const name = document.getElementById('newName').value.trim().toLowerCase();
  const note = document.getElementById('newNote').value.trim();
  const platform = document.getElementById('newPlatform').value;
  try {
    const res = await api('/api/users', { method: 'POST', body: JSON.stringify({ name, note, platform }) });
    document.getElementById('newName').value = ''; document.getElementById('newNote').value = '';
    await loadUsers(); showToast(`已开通 ${res.user.domain}`); showInviteData(name, platform, res.invite);
  } catch (err) { errEl.textContent = err.message; }
});
async function openInvite(name, platform) {
  try { const res = await api(`/api/users/${encodeURIComponent(name)}/invite`, { method: 'POST', body: JSON.stringify({ platform }) }); showInviteData(name, platform, res); } catch (err) { showToast(err.message); }
}
function switchInvitePlatform(platform) { if (currentInviteUser) openInvite(currentInviteUser, platform); }
function showInviteData(name, platform, invite) {
  currentInviteUser = name;
  document.getElementById('modalTitle').textContent = `发送给「${name}」的 Orca 一句话授权`;
  document.getElementById('invitePrompt').value = invite.orca_prompt;
  document.getElementById('inviteCmd').value = invite.command;
  document.getElementById('tabMac').className = platform === 'mac' ? 'primary' : '';
  document.getElementById('tabWin').className = platform === 'win' ? 'primary' : '';
  document.getElementById('inviteModal').classList.add('open');
}
function closeModal() { document.getElementById('inviteModal').classList.remove('open'); }
async function copyField(id) {
  const val = document.getElementById(id).value;
  try { await navigator.clipboard.writeText(val); showToast('已复制到剪贴板'); }
  catch { const el = document.getElementById(id); if (el.select) { el.select(); document.execCommand('copy'); } showToast('已复制'); }
}
async function toggleUser(name) {
  if (!confirm(`确认切换设备「${name}」的启用/停用状态？`)) return;
  try { const res = await api(`/api/users/${encodeURIComponent(name)}/toggle`, { method: 'POST' }); await loadUsers(); showToast(res.status === 'active' ? `已重新启用 ${name}` : `已停用 ${name}`); } catch (err) { showToast(err.message); }
}
async function rotateUser(name) {
  if (!confirm(`确认重置「${name}」的独立密钥？旧配置将立即失效。`)) return;
  try { const res = await api(`/api/users/${encodeURIComponent(name)}/rotate`, { method: 'POST' }); await loadUsers(); showToast(`已重置 ${name} 密钥`); showInviteData(name, 'mac', res.invite); } catch (err) { showToast(err.message); }
}
async function deleteUser(name) {
  if (!confirm(`确认永久删除「${name}」并回收端口和路由？`)) return;
  try { await api(`/api/users/${encodeURIComponent(name)}`, { method: 'DELETE' }); await loadUsers(); showToast(`已删除 ${name}`); } catch (err) { showToast(err.message); }
}
(async function init() { try { await api('/api/me'); showApp(); await loadUsers(); } catch { showLogin(); } })();
</script>
</body>
</html>
"""


def make_handler(cfg: dict, bin_hashes: dict):
    html_page = render_html(cfg)

    class ManagerHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            sys.stdout.write(f"[orca-relay-mgr] {fmt % args}\n")
            sys.stdout.flush()

        def _client_ip(self):
            return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()

        def _is_authed(self):
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return False
            c = cookies.SimpleCookie()
            try:
                c.load(raw_cookie)
            except Exception:
                return False
            morsel = c.get("orca_mgr_session")
            return bool(morsel and verify_session(cfg["auth_file"], morsel.value))

        def _send_json(self, obj, status=200, extra_headers=None):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers:
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_text(self, text, status=200, content_type="text/plain; charset=utf-8"):
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 65536:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self):
            path = urlparse(self.path).path

            if path in ("/", "/index.html"):
                self._send_text(html_page, 200, "text/html; charset=utf-8")
                return

            if path.startswith("/dl/"):
                fname = path[len("/dl/"):]
                if fname not in ALLOWED_BINS:
                    self._send_text("Not found", 404)
                    return
                fpath = os.path.join(cfg["bin_dir"], fname)
                if not os.path.isfile(fpath):
                    self._send_text("Binary not provisioned", 404)
                    return
                size = os.path.getsize(fpath)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(size))
                self.end_headers()
                with open(fpath, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        self.wfile.write(chunk)
                return

            if path.startswith("/setup/"):
                token = path[len("/setup/"):].strip()
                with STATE_LOCK:
                    invite = INVITES.pop(token, None)
                if not invite or invite["expires_at"] < time.time():
                    self._send_text("# 此一次性安装链接已失效或已使用，请联系管理员在后台重新生成。\nexit 1\n", 410)
                    return
                with STATE_LOCK:
                    store = load_store(cfg["users_file"])
                    record = store.get("users", {}).get(invite["user"])
                if not record or record.get("status") != "active":
                    self._send_text("# 该设备授权已停用或不存在。\nexit 1\n", 403)
                    return
                script = (
                    build_win_setup_script(cfg, invite["user"], record, bin_hashes)
                    if invite["platform"] == "win"
                    else build_mac_setup_script(cfg, invite["user"], record, bin_hashes)
                )
                self._send_text(script, 200, "text/plain; charset=utf-8")
                return

            if path == "/api/me":
                if not self._is_authed():
                    self._send_json({"error": "未登录"}, 401)
                    return
                self._send_json({"ok": True, "user": "admin"})
                return

            if path == "/api/users":
                if not self._is_authed():
                    self._send_json({"error": "未登录"}, 401)
                    return
                with STATE_LOCK:
                    store = load_store(cfg["users_file"])
                online = listening_ports()
                pmin, pmax = int(cfg["port_min"]), int(cfg["port_max"])
                users, used_ports = [], set()
                for name, u in sorted(store.get("users", {}).items(), key=lambda kv: kv[1].get("port", 0)):
                    port = u.get("port", 0)
                    if u.get("status") == "active" and pmin <= port <= pmax:
                        used_ports.add(port)
                    users.append({
                        "name": name,
                        "domain": u.get("domain", ""),
                        "port": port,
                        "status": u.get("status", "unknown"),
                        "note": u.get("note", ""),
                        "online": port in online,
                        "created_at": u.get("created_at", ""),
                    })
                self._send_json({"users": users, "free_ports": (pmax - pmin + 1) - len(used_ports)})
                return

            self._send_json({"error": "Not found"}, 404)

        def do_POST(self):
            path = urlparse(self.path).path

            if path == "/api/login":
                ip = self._client_ip()
                now = time.time()
                with STATE_LOCK:
                    recent = [t for t in LOGIN_FAILS.get(ip, []) if now - t < 600]
                    LOGIN_FAILS[ip] = recent
                    if len(recent) >= 10:
                        self._send_json({"error": "密码尝试次数过多，请 10 分钟后再试"}, 429)
                        return
                try:
                    body = self._read_json()
                except Exception:
                    self._send_json({"error": "请求格式错误"}, 400)
                    return
                if not verify_password(cfg["auth_file"], str(body.get("password") or "")):
                    with STATE_LOCK:
                        LOGIN_FAILS.setdefault(ip, []).append(now)
                    self._send_json({"error": "密码错误"}, 401)
                    return
                with STATE_LOCK:
                    LOGIN_FAILS.pop(ip, None)
                ttl = int(cfg["session_ttl_seconds"])
                tok = sign_session(cfg["auth_file"], ttl)
                cookie_val = f"orca_mgr_session={tok}; Path=/; Max-Age={ttl}; HttpOnly; Secure; SameSite=Lax"
                self._send_json({"ok": True}, 200, [("Set-Cookie", cookie_val)])
                return

            if path == "/api/logout":
                self._send_json({"ok": True}, 200, [("Set-Cookie", "orca_mgr_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")])
                return

            if not self._is_authed():
                self._send_json({"error": "未登录"}, 401)
                return

            if path == "/api/users":
                try:
                    body = self._read_json()
                except Exception:
                    self._send_json({"error": "请求格式错误"}, 400)
                    return
                name = str(body.get("name") or "").strip().lower()
                note = str(body.get("note") or "").strip()[:120]
                platform = str(body.get("platform") or "mac").strip().lower()
                if platform not in ("mac", "win"):
                    platform = "mac"
                if not NAME_RE.match(name) or name in RESERVED_NAMES:
                    self._send_json({"error": f"无效或保留的名称 '{name}'"}, 400)
                    return
                with STATE_LOCK:
                    store = load_store(cfg["users_file"])
                    users = store.setdefault("users", {})
                    if name in users and users[name].get("status") == "active":
                        self._send_json({"error": f"设备 '{name}' 已存在"}, 409)
                        return
                    used_ports = {u["port"] for u in users.values() if u.get("status") == "active"}
                    pmin, pmax = int(cfg["port_min"]), int(cfg["port_max"])
                    port = next((p for p in range(pmin, pmax + 1) if p not in used_ports), None)
                    if port is None:
                        self._send_json({"error": "没有可用端口了"}, 500)
                        return
                    domain = f"{name}.{cfg['base_domain']}"
                    record = {
                        "domain": domain,
                        "port": port,
                        "key": secrets.token_hex(32),
                        "status": "active",
                        "note": note,
                        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                    }
                    caddy_file = write_caddy_user(cfg, name, domain, port)
                    try:
                        reload_caddy(cfg)
                    except Exception as exc:
                        if os.path.exists(caddy_file):
                            os.unlink(caddy_file)
                        self._send_json({"error": f"Caddy 重载失败: {exc}"}, 500)
                        return
                    users[name] = record
                    save_store(cfg["users_file"], store)
                    invite = create_invite(cfg, name, platform)
                self._send_json({"ok": True, "user": {"name": name, "domain": domain, "port": port, "status": "active", "note": note}, "invite": invite})
                return

            m_inv = re.match(r"^/api/users/([a-z0-9-]+)/(invite|toggle|rotate)$", path)
            if m_inv:
                name, action = m_inv.group(1), m_inv.group(2)
                try:
                    body = self._read_json()
                except Exception:
                    body = {}
                if action == "invite":
                    platform = str(body.get("platform") or "mac").strip().lower()
                    if platform not in ("mac", "win"):
                        platform = "mac"
                    with STATE_LOCK:
                        store = load_store(cfg["users_file"])
                        u = store.get("users", {}).get(name)
                        if not u or u.get("status") != "active":
                            self._send_json({"error": "设备不存在或已停用"}, 404)
                            return
                        invite = create_invite(cfg, name, platform)
                    self._send_json(invite)
                    return

                if name == "owner":
                    self._send_json({"error": "主控机 owner 受保护，不可在页面停用或重置"}, 400)
                    return

                if action == "toggle":
                    with STATE_LOCK:
                        store = load_store(cfg["users_file"])
                        users = store.get("users", {})
                        if name not in users:
                            self._send_json({"error": "设备不存在"}, 404)
                            return
                        u = users[name]
                        if u.get("status") == "active":
                            u["status"] = "revoked"
                            u["revoked_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
                            save_store(cfg["users_file"], store)
                            if remove_caddy_user(cfg, name):
                                reload_caddy(cfg)
                            restart_frps()
                            new_status = "revoked"
                        else:
                            u["status"] = "active"
                            u.pop("revoked_at", None)
                            write_caddy_user(cfg, name, u["domain"], u["port"])
                            reload_caddy(cfg)
                            save_store(cfg["users_file"], store)
                            new_status = "active"
                    self._send_json({"ok": True, "status": new_status})
                    return

                if action == "rotate":
                    with STATE_LOCK:
                        store = load_store(cfg["users_file"])
                        users = store.get("users", {})
                        if name not in users:
                            self._send_json({"error": "设备不存在"}, 404)
                            return
                        users[name]["key"] = secrets.token_hex(32)
                        save_store(cfg["users_file"], store)
                        restart_frps()
                        invite = create_invite(cfg, name, "mac")
                    self._send_json({"ok": True, "invite": invite})
                    return

            self._send_json({"error": "Not found"}, 404)

        def do_DELETE(self):
            if not self._is_authed():
                self._send_json({"error": "未登录"}, 401)
                return
            m = re.match(r"^/api/users/([a-z0-9-]+)$", urlparse(self.path).path)
            if not m:
                self._send_json({"error": "Not found"}, 404)
                return
            name = m.group(1)
            if name == "owner":
                self._send_json({"error": "主控机 owner 不可删除"}, 400)
                return
            with STATE_LOCK:
                store = load_store(cfg["users_file"])
                users = store.get("users", {})
                if name not in users:
                    self._send_json({"error": "设备不存在"}, 404)
                    return
                del users[name]
                save_store(cfg["users_file"], store)
                if remove_caddy_user(cfg, name):
                    reload_caddy(cfg)
                restart_frps()
            self._send_json({"ok": True})

    return ManagerHandler


def main():
    cfg = load_config()
    bin_hashes = compute_bin_hashes(cfg["bin_dir"])
    print(f"[orca-relay-mgr] loaded binaries: {list(bin_hashes.keys())}", flush=True)
    host = cfg["manager_host"]
    port = int(cfg["manager_port"])
    server = ThreadingHTTPServer((host, port), make_handler(cfg, bin_hashes))
    print(f"[orca-relay-mgr] listening on {host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
