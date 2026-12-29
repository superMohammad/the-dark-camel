#!/usr/bin/env bash
# Install the three tools that are not in Ubuntu's apt repos (searchsploit, nuclei, jwt_tool) into /usr/bin,
# where the harness sandbox can bind them (its PATH is /usr/bin:/usr/sbin only, /usr/local is emptied).
# Ubuntu 25.04 (plucky): exploitdb/jwt-tool/nuclei are NOT apt packages, so install them from source.
# Re-runnable. Run with:  sudo bash scripts/install_missing_tools.sh
set -u

RUN_USER="${SUDO_USER:-$USER}"
USER_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
say() { echo; echo "== $* =="; }

if [ "$(id -u)" -ne 0 ]; then
    echo "run with sudo: sudo bash scripts/install_missing_tools.sh"
    exit 1
fi

say "searchsploit (exploitdb) — via git, not apt on Ubuntu"
if [ ! -x /opt/exploitdb/searchsploit ]; then
    git clone --depth 1 https://gitlab.com/exploit-database/exploitdb /opt/exploitdb
fi
ln -sf /opt/exploitdb/searchsploit /usr/bin/searchsploit
chmod -R a+rX /opt/exploitdb

say "nuclei — via Go (build as $RUN_USER so the binary is sandbox-readable)"
apt-get install -y golang-go
sudo -u "$RUN_USER" env HOME="$USER_HOME" GOBIN="$USER_HOME/go/bin" \
    go install github.com/projectdiscovery/nuclei/v3/cmd/nuclei@latest
ln -sf "$USER_HOME/go/bin/nuclei" /usr/bin/nuclei
sudo -u "$RUN_USER" env HOME="$USER_HOME" nuclei -update-templates >/dev/null 2>&1 || true

say "jwt_tool — git clone + vendored deps + a /usr/bin wrapper"
[ -d /opt/jwt_tool ] || git clone --depth 1 https://github.com/ticarpi/jwt_tool /opt/jwt_tool
# termcolor and ratelimit install into /usr/local, which the sandbox wipes (--tmpfs /usr/local).
# Vendor them under /opt/jwt_tool/deps (a readonly_path the sandbox mounts) and point the wrapper there.
# cryptography/pycryptodomex/requests live in /usr/lib and are already visible via the /usr bind.
pip3 install --target /opt/jwt_tool/deps termcolor ratelimit >/dev/null 2>&1 || true
chmod -R a+rX /opt/jwt_tool
# Use the system python3 explicitly: in the sandbox, plain "python3" resolves to the project venv, which
# cannot see the system cryptography/Cryptodome/requests in /usr/lib. /usr/bin/python3 sees both those and
# the vendored /opt/jwt_tool/deps on PYTHONPATH.
printf '#!/bin/bash\nexport PYTHONPATH=/opt/jwt_tool/deps${PYTHONPATH:+:$PYTHONPATH}\nexec /usr/bin/python3 /opt/jwt_tool/jwt_tool.py "$@"\n' > /usr/bin/jwt_tool
chmod +x /usr/bin/jwt_tool

say "verify each runs as $RUN_USER through /usr/bin only"
# Check the tool produces output, not its exit code: searchsploit -h exits 2 by design, so an
# exit-code test would wrongly report it broken.
for c in "searchsploit -h" "nuclei -version" "jwt_tool -h"; do
    out=$(sudo -u "$RUN_USER" env PATH=/usr/bin:/usr/sbin HOME="$USER_HOME" bash -c "$c" 2>&1)
    if [ -n "$out" ]; then echo "  OK  : ${c%% *}"; else echo "  FAIL: ${c%% *}"; fi
done

say "data dirs to whitelist in agents/pentest.md readonly_paths"
echo "  /opt/exploitdb   /opt/jwt_tool   $USER_HOME/nuclei-templates (if present)"
