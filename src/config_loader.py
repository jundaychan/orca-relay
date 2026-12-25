#!/usr/bin/env python3
"""Shared configuration loader for orca-cn-relay (zero hardcoded domains or paths)."""

import json
import os

DEFAULT_CONFIG_PATH = os.environ.get("ORCA_RELAY_CONFIG", "/etc/orca-relay/config.json")

DEFAULTS = {
    "base_domain": "orca.example.com",
    "manager_domain": "relay.orca.example.com",
    "users_file": "/etc/frp/users.json",
    "frps_toml": "/etc/frp/frps.toml",
    "auth_file": "/etc/frp/manager_auth.json",
    "caddy_bin": "/usr/bin/caddy",
    "caddyfile": "/etc/caddy/Caddyfile",
    "caddy_users_dir": "/etc/caddy/orca-users",
    "bin_dir": "/var/lib/orca-relay/bin",
    "auth_host": "127.0.0.1",
    "auth_port": 7001,
    "manager_host": "127.0.0.1",
    "manager_port": 7002,
    "owner_port": 16768,
    "port_min": 16769,
    "port_max": 16850,
    "invite_ttl_seconds": 1800,
    "session_ttl_seconds": 86400 * 7,
    "frp_version": "0.72.1",
}


def load_config(config_path: str = None) -> dict:
    cfg = dict(DEFAULTS)
    path = config_path or DEFAULT_CONFIG_PATH
    if path and os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
        if isinstance(user_cfg, dict):
            cfg.update(user_cfg)

    # Allow environment variable overrides for testing or custom deployments
    env_map = {
        "ORCA_RELAY_BASE_DOMAIN": "base_domain",
        "ORCA_RELAY_MANAGER_DOMAIN": "manager_domain",
        "ORCA_RELAY_USERS_FILE": "users_file",
        "ORCA_RELAY_FRPS_TOML": "frps_toml",
        "ORCA_RELAY_AUTH_FILE": "auth_file",
        "ORCA_RELAY_CADDY_BIN": "caddy_bin",
        "ORCA_RELAY_CADDYFILE": "caddyfile",
        "ORCA_RELAY_CADDY_USERS_DIR": "caddy_users_dir",
        "ORCA_RELAY_BIN_DIR": "bin_dir",
    }
    for env_key, cfg_key in env_map.items():
        if os.environ.get(env_key):
            cfg[cfg_key] = os.environ[env_key]

    return cfg
