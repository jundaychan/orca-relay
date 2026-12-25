# Contributing to Orca Relay

Contributions are welcome! We follow a **KISS / zero-dependency** philosophy for the server components so anyone can run this on a tiny 1 vCPU / 1 GB RAM VPS.

## Guidelines
1. Keep server scripts (`src/*.py`) strictly Python 3 standard library only (no `pip install` required).
2. Never commit real domains, IP addresses, API keys, tokens, or passwords.
3. Run the verification suite before opening a PR:
   ```bash
   bash -n install.sh
   python3 -W error -m py_compile src/*.py tests/*.py
   python3 -m unittest discover -s tests -v
   ```
