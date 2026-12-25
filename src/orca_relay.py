#!/usr/bin/env python3
"""orca-relay CLI: Manage per-device Orca direct-connect users and admin password."""

import argparse
import datetime
import getpass
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config

RESERVED_NAMES = {"owner", "relay", "www", "api", "admin", "mail", "ns1", "ns2"}
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")


def require_root():
    if os.geteuid() != 0:
        sys.exit("Error: please run with sudo (e.g. sudo orca-relay list)")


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
        sys.exit(f"Error: could not read auth.token from {frps_toml}")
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
    subprocess.run([cfg["caddy_bin"], "validate", "--config", cfg["caddyfile"]], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([cfg["caddy_bin"], "reload", "--config", cfg["caddyfile"]], check=True, stdout=subprocess.DEVNULL)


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


def render_frpc_toml(cfg: dict, name: str, record: dict, frps_token: str, mask_secret: bool = False) -> str:
    tok = "<REDACTED>" if mask_secret else frps_token
    key = "<REDACTED>" if mask_secret else record["key"]
    return (
        f'serverAddr = "{cfg["base_domain"]}"\n'
        f"serverPort = 443\n"
        f'user = "{name}"\n\n'
        f'auth.method = "token"\n'
        f'auth.token = "{tok}"\n\n'
        f'metadatas.orca_key = "{key}"\n\n'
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


def print_setup(cfg: dict, name: str, record: dict, platform: str, show_secret: bool = True):
    token = read_frps_token(cfg["frps_toml"])
    toml = render_frpc_toml(cfg, name, record, token, mask_secret=not show_secret)
    domain = record["domain"]
    print(f"User:   {name}")
    print(f"Domain: https://{domain} (WSS: wss://{domain})")
    print(f"Port:   {record['port']} (status: {record['status']})")
    print("\n--- frpc.toml ---")
    print(toml.rstrip())
    print("\n--- Mobile Pairing Command ---")
    print(f"orca pair --mobile --address 'https://{domain}'")
    if platform == "mac":
        print("\n--- macOS Manual Notes ---")
        print("Tip: Prefer generating a one-time setup prompt from the Web Manager:")
        print(f"     https://{cfg['manager_domain']}")
    elif platform == "win":
        print("\n--- Windows Manual Notes ---")
        print("Tip: Prefer generating a one-time PowerShell setup prompt from the Web Manager:")
        print(f"     https://{cfg['manager_domain']}")


def cmd_add(cfg: dict, args):
    name = args.name.strip().lower()
    if not NAME_RE.match(name) or name in RESERVED_NAMES:
        sys.exit(f"Error: invalid or reserved user name '{name}'")
    store = load_store(cfg["users_file"])
    users = store.setdefault("users", {})
    if name in users and users[name].get("status") == "active":
        sys.exit(f"Error: user '{name}' already exists (port {users[name]['port']})")

    used_ports = {u["port"] for u in users.values() if u.get("status") == "active"}
    pmin, pmax = int(cfg["port_min"]), int(cfg["port_max"])
    port = next((p for p in range(pmin, pmax + 1) if p not in used_ports), None)
    if port is None:
        sys.exit(f"Error: no free ports left in {pmin}-{pmax}")

    domain = f"{name}.{cfg['base_domain']}"
    record = {
        "domain": domain,
        "port": port,
        "key": secrets.token_hex(32),
        "status": "active",
        "note": args.note or "",
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    caddy_file = write_caddy_user(cfg, name, domain, port)
    try:
        reload_caddy(cfg)
    except Exception:
        if os.path.exists(caddy_file):
            os.unlink(caddy_file)
        raise

    users[name] = record
    save_store(cfg["users_file"], store)
    print(f"Added user '{name}' -> {domain} (port {port})\n")
    print_setup(cfg, name, record, args.platform, show_secret=not args.no_secret)


def cmd_list(cfg: dict, _args):
    store = load_store(cfg["users_file"])
    users = store.get("users", {})
    online = listening_ports()
    if not users:
        print("No users registered.")
        return
    print(f"{'USER':<16} {'PORT':<7} {'STATUS':<9} {'TUNNEL':<9} {'DOMAIN':<36} {'NOTE'}")
    print("-" * 96)
    for name, u in sorted(users.items(), key=lambda kv: kv[1].get("port", 0)):
        port = u.get("port", 0)
        tun = "ONLINE" if port in online else "offline"
        print(f"{name:<16} {port:<7} {u.get('status','?'):<9} {tun:<9} {u.get('domain',''):<36} {u.get('note','')}")


def cmd_show(cfg: dict, args):
    store = load_store(cfg["users_file"])
    u = store.get("users", {}).get(args.name)
    if not u:
        sys.exit(f"Error: user '{args.name}' not found")
    print_setup(cfg, args.name, u, args.platform, show_secret=args.show_secret)


def cmd_revoke(cfg: dict, args):
    name = args.name.strip().lower()
    if name == "owner" and not args.force:
        sys.exit("Error: refusing to revoke 'owner' without --force")
    store = load_store(cfg["users_file"])
    users = store.get("users", {})
    if name not in users:
        sys.exit(f"Error: user '{name}' not found")

    if args.purge:
        del users[name]
    else:
        users[name]["status"] = "revoked"
        users[name]["revoked_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    save_store(cfg["users_file"], store)

    caddy_file = os.path.join(cfg["caddy_users_dir"], f"{name}.caddy")
    if os.path.exists(caddy_file):
        os.unlink(caddy_file)
        reload_caddy(cfg)

    if args.kick:
        subprocess.run(["systemctl", "restart", "frps"], check=True)
        print(f"Revoked '{name}', removed Caddy route, and restarted frps.")
    else:
        print(f"Revoked '{name}' and removed Caddy route (pass --kick to drop active sessions immediately).")


def cmd_set_password(cfg: dict, args):
    pw = args.password
    if not pw:
        pw = getpass.getpass("New Web Manager admin password: ")
        pw2 = getpass.getpass("Confirm password: ")
        if pw != pw2:
            sys.exit("Error: passwords do not match")
    if len(pw) < 6:
        sys.exit("Error: password must be at least 6 characters")

    salt = secrets.token_bytes(16)
    pw_hash = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 200000).hex()
    auth_cfg = {
        "salt": salt.hex(),
        "pw_hash": pw_hash,
        "session_secret": secrets.token_hex(32),
    }
    auth_file = cfg["auth_file"]
    os.makedirs(os.path.dirname(auth_file), exist_ok=True)
    with open(auth_file, "w", encoding="utf-8") as f:
        json.dump(auth_cfg, f, indent=2)
        f.write("\n")
    os.chmod(auth_file, 0o600)
    print(f"Admin password updated in {auth_file} (all existing browser sessions invalidated).")


def main():
    require_root()
    cfg = load_config()
    parser = argparse.ArgumentParser(prog="orca-relay", description="Manage Orca domestic direct-connect relay users")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add", help="Add a new device user and reload Caddy")
    p_add.add_argument("name", help="Subdomain label, e.g. alice, mac-office")
    p_add.add_argument("--platform", choices=["mac", "win", "linux"], default="mac")
    p_add.add_argument("--note", default="", help="Optional remark")
    p_add.add_argument("--no-secret", action="store_true", help="Mask secrets in output")
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", help="List all relay users and live tunnel status")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="Show config and instructions for an existing user")
    p_show.add_argument("name")
    p_show.add_argument("--platform", choices=["mac", "win", "linux"], default="mac")
    p_show.add_argument("--show-secret", action="store_true", help="Include plaintext credentials")
    p_show.set_defaults(func=cmd_show)

    p_rev = sub.add_parser("revoke", help="Revoke a user and remove its Caddy route")
    p_rev.add_argument("name")
    p_rev.add_argument("--kick", action="store_true", help="Restart frps immediately to drop active tunnels")
    p_rev.add_argument("--purge", action="store_true", help="Delete user entry completely")
    p_rev.add_argument("--force", action="store_true", help="Allow revoking owner")
    p_rev.set_defaults(func=cmd_revoke)

    p_pw = sub.add_parser("set-password", help="Set or reset Web Manager admin password")
    p_pw.add_argument("--password", default="", help="Pass password non-interactively (prefer interactive prompt)")
    p_pw.set_defaults(func=cmd_set_password)

    args = parser.parse_args()
    args.func(cfg, args)


if __name__ == "__main__":
    main()
