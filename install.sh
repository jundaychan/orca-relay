#!/usr/bin/env bash
# Orca CN Relay 一键服务端部署脚本（支持 Ubuntu / Debian，零外部 Python 依赖）
# 用法：
#   sudo bash install.sh --domain orca.example.com --password 'YourStrongPassword'
# 或直接交互式运行：
#   sudo bash install.sh

set -euo pipefail

FRP_VERSION="0.72.1"
BASE_DOMAIN=""
ADMIN_PASSWORD=""
CADDY_BIN=""
CADDYFILE=""
SKIP_BIN_DOWNLOAD="0"
GITHUB_MIRROR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --domain) BASE_DOMAIN="$2"; shift 2 ;;
    --password) ADMIN_PASSWORD="$2"; shift 2 ;;
    --caddy-bin) CADDY_BIN="$2"; shift 2 ;;
    --caddyfile) CADDYFILE="$2"; shift 2 ;;
    --github-mirror) GITHUB_MIRROR="$2"; shift 2 ;;
    --skip-client-bins) SKIP_BIN_DOWNLOAD="1"; shift 1 ;;
    -h|--help)
      echo "Usage: sudo bash install.sh [--domain orca.example.com] [--password <pwd>] [--caddy-bin /usr/bin/caddy] [--caddyfile /etc/caddy/Caddyfile] [--github-mirror https://gh-proxy.com/]"
      exit 0
      ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "请使用 sudo 或 root 运行本脚本：sudo bash install.sh" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -z "$BASE_DOMAIN" ]; then
  read -r -p "请输入你的 Orca 主域名（如 orca.example.com，需已配 A 记录与 *.orca 泛解析）: " BASE_DOMAIN
fi
BASE_DOMAIN="$(echo "$BASE_DOMAIN" | tr '[:upper:]' '[:lower:]' | xargs)"
if [ -z "$BASE_DOMAIN" ]; then
  echo "主域名不能为空" >&2
  exit 1
fi
MANAGER_DOMAIN="relay.${BASE_DOMAIN}"

if [ -z "$ADMIN_PASSWORD" ]; then
  read -r -s -p "请设置 Web 授权管理后台密码（至少 6 位）: " ADMIN_PASSWORD
  echo ""
fi
if [ "${#ADMIN_PASSWORD}" -lt 6 ]; then
  echo "管理员密码至少需要 6 位" >&2
  exit 1
fi

# 1. 检测 Caddy
if [ -z "$CADDY_BIN" ]; then
  CADDY_BIN="$(command -v caddy || true)"
  if [ -z "$CADDY_BIN" ] && [ -x "/home/ubuntu/caddy" ]; then
    CADDY_BIN="/home/ubuntu/caddy"
  fi
fi
if [ -z "$CADDY_BIN" ]; then
  echo "未检测到 Caddy。请先安装 Caddy v2（参考 README），或用 --caddy-bin 指定路径。" >&2
  exit 1
fi

if [ -z "$CADDYFILE" ]; then
  if [ -f "/etc/caddy/Caddyfile" ]; then
    CADDYFILE="/etc/caddy/Caddyfile"
  elif [ -f "/home/ubuntu/Caddyfile" ]; then
    CADDYFILE="/home/ubuntu/Caddyfile"
  else
    CADDYFILE="/etc/caddy/Caddyfile"
    mkdir -p /etc/caddy
    touch "$CADDYFILE"
  fi
fi

echo "==> 配置概览："
echo "    主域名:       ${BASE_DOMAIN}"
echo "    管理后台域名: ${MANAGER_DOMAIN}"
echo "    Caddy 路径:   ${CADDY_BIN}"
echo "    Caddyfile:    ${CADDYFILE}"

# 2. 下载并安装 frps（如尚未安装）
ARCH_RAW="$(uname -m)"
case "$ARCH_RAW" in
  x86_64) FRP_ARCH="amd64" ;;
  aarch64|arm64) FRP_ARCH="arm64" ;;
  *) echo "不支持的 Linux 架构: $ARCH_RAW" >&2; exit 1 ;;
esac

dl_url() {
  local raw="$1"
  if [ -n "$GITHUB_MIRROR" ]; then
    echo "${GITHUB_MIRROR%/}/${raw}"
  else
    echo "$raw"
  fi
}

TMPD="$(mktemp -d)"
trap 'rm -rf "$TMPD"' EXIT

if [ ! -x "/usr/local/bin/frps" ]; then
  echo "[1/6] 正在下载 frps v${FRP_VERSION} (linux_${FRP_ARCH})..."
  FRP_TAR="frp_${FRP_VERSION}_linux_${FRP_ARCH}.tar.gz"
  curl -fsSL "$(dl_url "https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${FRP_TAR}")" -o "$TMPD/$FRP_TAR"
  tar -xzf "$TMPD/$FRP_TAR" -C "$TMPD"
  install -m 755 "$TMPD/frp_${FRP_VERSION}_linux_${FRP_ARCH}/frps" /usr/local/bin/frps
else
  echo "[1/6] 已存在 /usr/local/bin/frps，跳过下载。"
fi

# 3. 缓存多平台 frpc 二进制供客户端免翻墙高速拉取
mkdir -p /var/lib/orca-relay/bin
if [ "$SKIP_BIN_DOWNLOAD" != "1" ]; then
  echo "[2/6] 正在缓存 Mac (arm64/amd64) 与 Windows frpc 二进制到 /var/lib/orca-relay/bin..."
  for pair in "darwin_arm64:frpc-darwin-arm64:tar.gz" "darwin_amd64:frpc-darwin-amd64:tar.gz" "windows_amd64:frpc-windows-amd64.exe:zip"; do
    IFS=: read -r plat outname ext <<< "$pair"
    if [ -f "/var/lib/orca-relay/bin/$outname" ]; then
      continue
    fi
    pkg="frp_${FRP_VERSION}_${plat}.${ext}"
    if curl -fsSL "$(dl_url "https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${pkg}")" -o "$TMPD/$pkg"; then
      if [ "$ext" = "tar.gz" ]; then
        tar -xzf "$TMPD/$pkg" -C "$TMPD"
        install -m 755 "$TMPD/frp_${FRP_VERSION}_${plat}/frpc" "/var/lib/orca-relay/bin/$outname"
      else
        unzip -qo "$TMPD/$pkg" -d "$TMPD"
        install -m 755 "$TMPD/frp_${FRP_VERSION}_${plat}/frpc.exe" "/var/lib/orca-relay/bin/$outname"
      fi
    else
      echo "警告: 下载 $pkg 失败（可稍后手动放入 /var/lib/orca-relay/bin/$outname，或重跑脚本加 --github-mirror）" >&2
    fi
  done
else
  echo "[2/6] 跳过客户端 frpc 二进制缓存（--skip-client-bins）。"
fi

# 4. 安装程序文件与统一配置
echo "[3/6] 正在安装程序文件与配置..."
mkdir -p /usr/local/lib/orca-relay /etc/orca-relay /etc/frp /etc/caddy/orca-users
install -m 755 "$SCRIPT_DIR/src/config_loader.py" /usr/local/lib/orca-relay/config_loader.py
install -m 755 "$SCRIPT_DIR/src/auth_server.py" /usr/local/lib/orca-relay/auth_server.py
install -m 755 "$SCRIPT_DIR/src/manager_server.py" /usr/local/lib/orca-relay/manager_server.py
install -m 755 "$SCRIPT_DIR/src/orca_relay.py" /usr/local/bin/orca-relay

python3 - "$BASE_DOMAIN" "$MANAGER_DOMAIN" "$CADDY_BIN" "$CADDYFILE" "$ADMIN_PASSWORD" <<'PYEOF'
import datetime, hashlib, json, os, secrets, sys

base_domain, mgr_domain, caddy_bin, caddyfile, admin_pw = sys.argv[1:6]

# /etc/orca-relay/config.json
cfg = {
    "base_domain": base_domain,
    "manager_domain": mgr_domain,
    "caddy_bin": caddy_bin,
    "caddyfile": caddyfile,
    "caddy_users_dir": "/etc/caddy/orca-users",
    "users_file": "/etc/frp/users.json",
    "frps_toml": "/etc/frp/frps.toml",
    "auth_file": "/etc/frp/manager_auth.json",
    "bin_dir": "/var/lib/orca-relay/bin",
    "owner_port": 16768,
    "port_min": 16769,
    "port_max": 16850,
}
with open("/etc/orca-relay/config.json", "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
os.chmod("/etc/orca-relay/config.json", 0o644)

# /etc/frp/frps.toml (create if absent)
if not os.path.exists("/etc/frp/frps.toml"):
    gw_token = secrets.token_hex(32)
    frps = f'''bindAddr = "127.0.0.1"
bindPort = 7000
proxyBindAddr = "127.0.0.1"

auth.method = "token"
auth.token = "{gw_token}"

allowPorts = [
  {{ single = 16768 }},
  {{ start = 16769, end = 16850 }},
]

log.to = "console"
log.level = "info"

[[httpPlugins]]
name = "orca-user-isolation"
addr = "127.0.0.1:7001"
path = "/handler"
ops = ["Login", "NewProxy"]
'''
    with open("/etc/frp/frps.toml", "w", encoding="utf-8") as f:
        f.write(frps)
    os.chmod("/etc/frp/frps.toml", 0o600)

# /etc/frp/users.json (initialize owner if absent)
if not os.path.exists("/etc/frp/users.json"):
    store = {
        "version": 1,
        "users": {
            "owner": {
                "domain": base_domain,
                "port": 16768,
                "key": secrets.token_hex(32),
                "status": "active",
                "note": "Primary host (owner)",
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            }
        },
    }
    with open("/etc/frp/users.json", "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.chmod("/etc/frp/users.json", 0o600)

# /etc/frp/manager_auth.json
salt = secrets.token_bytes(16)
pw_hash = hashlib.pbkdf2_hmac("sha256", admin_pw.encode("utf-8"), salt, 200000).hex()
auth = {"salt": salt.hex(), "pw_hash": pw_hash, "session_secret": secrets.token_hex(32)}
with open("/etc/frp/manager_auth.json", "w", encoding="utf-8") as f:
    json.dump(auth, f, indent=2)
    f.write("\n")
os.chmod("/etc/frp/manager_auth.json", 0o600)
PYEOF

# 5. 安装 systemd 服务
echo "[4/6] 正在注册 systemd 服务（orca-frp-auth / frps / orca-relay-manager）..."
cat > /etc/systemd/system/orca-frp-auth.service <<'EOF'
[Unit]
Description=Orca FRP Per-User Isolation Auth Plugin
After=network.target
Before=frps.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/lib/orca-relay/auth_server.py
Restart=always
RestartSec=2
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/frps.service <<'EOF'
[Unit]
Description=FRP Server for Orca Domestic Relay
After=network.target orca-frp-auth.service

[Service]
Type=simple
ExecStart=/usr/local/bin/frps -c /etc/frp/frps.toml
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/orca-relay-manager.service <<'EOF'
[Unit]
Description=Orca Domestic Relay Web Authorization Manager
After=network.target orca-frp-auth.service frps.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/lib/orca-relay/manager_server.py
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now orca-frp-auth.service frps.service orca-relay-manager.service
systemctl restart orca-frp-auth.service frps.service orca-relay-manager.service

# 6. 配置 Caddy 路由并零停机重载
echo "[5/6] 正在写入 Caddy 配置并热重载..."
cp -p "$CADDYFILE" "${CADDYFILE}.bak.$(date +%Y%m%d%H%M%S)"
if ! grep -q "${BASE_DOMAIN}" "$CADDYFILE"; then
  cat >> "$CADDYFILE" <<EOF

# Orca 国内免 VPN 直连主入口（frp WebSocket 隧道 + 主控机 WSS）
${BASE_DOMAIN} {
    handle /~!frp {
        reverse_proxy 127.0.0.1:7000 {
            flush_interval -1
        }
    }
    handle {
        reverse_proxy 127.0.0.1:16768 {
            flush_interval -1
        }
    }
}
EOF
fi
if ! grep -q "/etc/caddy/orca-users/\*.caddy" "$CADDYFILE"; then
  printf '\n# Orca 多设备与授权管理后台目录\nimport /etc/caddy/orca-users/*.caddy\n' >> "$CADDYFILE"
fi

cat > /etc/caddy/orca-users/_manager.caddy <<EOF
# Managed by orca-cn-relay
${MANAGER_DOMAIN} {
    reverse_proxy 127.0.0.1:7002
}
EOF
chmod 644 /etc/caddy/orca-users/_manager.caddy

"$CADDY_BIN" validate --config "$CADDYFILE"
"$CADDY_BIN" reload --config "$CADDYFILE" || systemctl reload caddy || systemctl restart caddy

echo "[6/6] 部署完成！"
echo ""
echo "================================================================"
echo "  Web 授权管理后台: https://${MANAGER_DOMAIN}"
echo "  主控机直连域名:   wss://${BASE_DOMAIN}"
echo "  命令行管理工具:   sudo orca-relay list"
echo "================================================================"
echo "请打开 https://${MANAGER_DOMAIN} 登录，点击 owner 旁的「生成 Orca 授权」接入你的主力电脑！"
