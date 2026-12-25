---
name: Bug Report
about: Report a bug in server install, auth plugin, Web Manager, or client setup
title: "[Bug] "
labels: bug
---

## Environment
- Server OS & architecture (e.g. Ubuntu 24.04 x86_64):
- Caddy / Nginx version:
- Client OS (macOS arm64 / macOS Intel / Windows):
- Mobile OS (iOS / Android):

## What happened?
Describe the error clearly. Paste sanitized logs from `sudo journalctl -u frps -u orca-frp-auth -u orca-relay-manager -n 30 --no-pager` (redact any tokens or keys).

## Expected behavior
What did you expect to happen?
