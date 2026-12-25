#!/usr/bin/env python3
"""Minimal frps HTTP plugin for per-user Orca relay isolation and anti-hijack port binding."""

import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config


def load_users(users_file: str) -> dict:
    try:
        with open(users_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("users", {}) if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[orca-frp-auth] failed to load {users_file}: {exc}", file=sys.stderr, flush=True)
        return {}


def verify_user(users_file: str, user_name: str, metas: dict):
    if not user_name or not isinstance(user_name, str):
        return None, "missing user"
    users = load_users(users_file)
    record = users.get(user_name)
    if not record:
        return None, f"unknown user '{user_name}'"
    if record.get("status") != "active":
        return None, f"user '{user_name}' is not active"
    expected_key = record.get("key", "")
    provided_key = (metas or {}).get("orca_key", "") if isinstance(metas, dict) else ""
    if not expected_key or not provided_key or not hmac.compare_digest(str(provided_key), str(expected_key)):
        return None, f"invalid orca_key for user '{user_name}'"
    return record, None


def evaluate_plugin_request(users_file: str, op: str, content: dict) -> dict:
    if op == "Login":
        user_name = content.get("user", "")
        metas = content.get("metas") or {}
        _record, err = verify_user(users_file, user_name, metas)
        if err:
            return {"reject": True, "reject_reason": err}
        return {"reject": False, "unchange": True}

    if op == "NewProxy":
        user_obj = content.get("user") or {}
        user_name = user_obj.get("user", "")
        metas = user_obj.get("metas") or {}
        record, err = verify_user(users_file, user_name, metas)
        if err:
            return {"reject": True, "reject_reason": err}

        proxy_type = content.get("proxy_type", "")
        remote_port = content.get("remote_port")
        expected_port = record.get("port")
        if proxy_type != "tcp":
            return {"reject": True, "reject_reason": f"proxy_type '{proxy_type}' not allowed"}
        if remote_port != expected_port:
            return {
                "reject": True,
                "reject_reason": f"port {remote_port} forbidden for user '{user_name}' (assigned {expected_port})",
            }
        return {"reject": False, "unchange": True}

    return {"reject": False, "unchange": True}


def make_handler(users_file: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            sys.stdout.write(f"[orca-frp-auth] {fmt % args}\n")
            sys.stdout.flush()

        def _send_json(self, payload, status=200):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            parsed = urlparse(self.path)
            if parsed.path != "/handler":
                self._send_json({"reject": True, "reject_reason": "not found"}, 404)
                return

            op = (parse_qs(parsed.query).get("op") or [""])[0]
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                req = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                self._send_json({"reject": True, "reject_reason": f"bad request: {exc}"}, 400)
                return

            content = req.get("content") or {}
            res = evaluate_plugin_request(users_file, op, content)
            if res.get("reject"):
                self.log_message("REJECT %s reason=%s", op, res.get("reject_reason"))
            else:
                self.log_message("ALLOW %s", op)
            self._send_json(res)

    return Handler


def main():
    cfg = load_config()
    host = cfg["auth_host"]
    port = int(cfg["auth_port"])
    users_file = cfg["users_file"]
    server = ThreadingHTTPServer((host, port), make_handler(users_file))
    print(f"[orca-frp-auth] listening on {host}:{port} using {users_file}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
