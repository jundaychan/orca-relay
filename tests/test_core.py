#!/usr/bin/env python3
"""Unit tests for orca-cn-relay auth plugin, manager security, and setup script generation."""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import auth_server
import config_loader
import manager_server


class TestAuthPlugin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users_file = os.path.join(self.tmp.name, "users.json")
        self.owner_key = secrets.token_hex(32)
        self.alice_key = secrets.token_hex(32)
        self.revoked_key = secrets.token_hex(32)
        store = {
            "version": 1,
            "users": {
                "owner": {"domain": "orca.example.com", "port": 16768, "key": self.owner_key, "status": "active"},
                "alice": {"domain": "alice.orca.example.com", "port": 16769, "key": self.alice_key, "status": "active"},
                "bob": {"domain": "bob.orca.example.com", "port": 16770, "key": self.revoked_key, "status": "revoked"},
            },
        }
        with open(self.users_file, "w", encoding="utf-8") as f:
            json.dump(store, f)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_login_and_proxy(self):
        res_login = auth_server.evaluate_plugin_request(
            self.users_file, "Login", {"user": "alice", "metas": {"orca_key": self.alice_key}}
        )
        self.assertFalse(res_login["reject"])

        res_proxy = auth_server.evaluate_plugin_request(
            self.users_file,
            "NewProxy",
            {
                "user": {"user": "alice", "metas": {"orca_key": self.alice_key}},
                "proxy_name": "alice.orca-alice",
                "proxy_type": "tcp",
                "remote_port": 16769,
            },
        )
        self.assertFalse(res_proxy["reject"])

    def test_reject_port_hijack(self):
        res = auth_server.evaluate_plugin_request(
            self.users_file,
            "NewProxy",
            {
                "user": {"user": "alice", "metas": {"orca_key": self.alice_key}},
                "proxy_name": "alice.hijack",
                "proxy_type": "tcp",
                "remote_port": 16768,
            },
        )
        self.assertTrue(res["reject"])
        self.assertIn("forbidden", res["reject_reason"])

    def test_reject_anonymous_and_spoof_and_revoked(self):
        res_anon = auth_server.evaluate_plugin_request(self.users_file, "Login", {"user": "", "metas": {}})
        self.assertTrue(res_anon["reject"])

        res_spoof = auth_server.evaluate_plugin_request(
            self.users_file, "Login", {"user": "owner", "metas": {"orca_key": self.alice_key}}
        )
        self.assertTrue(res_spoof["reject"])

        res_rev = auth_server.evaluate_plugin_request(
            self.users_file, "Login", {"user": "bob", "metas": {"orca_key": self.revoked_key}}
        )
        self.assertTrue(res_rev["reject"])


class TestManagerCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.auth_file = os.path.join(self.tmp.name, "manager_auth.json")
        self.frps_toml = os.path.join(self.tmp.name, "frps.toml")
        salt = secrets.token_bytes(16)
        pw_hash = hashlib.pbkdf2_hmac("sha256", b"TestPass123!", salt, 200000).hex()
        with open(self.auth_file, "w", encoding="utf-8") as f:
            json.dump({"salt": salt.hex(), "pw_hash": pw_hash, "session_secret": secrets.token_hex(32)}, f)
        with open(self.frps_toml, "w", encoding="utf-8") as f:
            f.write('auth.token = "deadbeef1234567890"\n')
        self.cfg = dict(config_loader.DEFAULTS)
        self.cfg["auth_file"] = self.auth_file
        self.cfg["frps_toml"] = self.frps_toml

    def tearDown(self):
        self.tmp.cleanup()

    def test_password_and_session(self):
        self.assertTrue(manager_server.verify_password(self.auth_file, "TestPass123!"))
        self.assertFalse(manager_server.verify_password(self.auth_file, "WrongPass"))
        tok = manager_server.sign_session(self.auth_file, 3600)
        self.assertTrue(manager_server.verify_session(self.auth_file, tok))
        self.assertFalse(manager_server.verify_session(self.auth_file, tok + "x"))

    def test_mac_setup_script_valid_bash(self):
        record = {"domain": "alice.orca.example.com", "port": 16769, "key": secrets.token_hex(32), "status": "active"}
        script = manager_server.build_mac_setup_script(self.cfg, "alice", record, {})
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("alice.orca.example.com", script)
        self.assertIn("orca pair --mobile", script)


if __name__ == "__main__":
    unittest.main()
