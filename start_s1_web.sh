#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Astribot S1 Web Service One-Click Launcher
# ==============================================================================
ROBOT_HOST="192.168.0.10"
ROBOT_USER="astribot"
ROBOT_PASS="Astribot@123456"
WEB_PORT="5141"
NM_CONN="astribot_s1"
LOCAL_IP="192.168.0.75/24"

WEB_URL="http://${ROBOT_HOST}:${WEB_PORT}/"
AUTO_START_DIR="/home/astribot/astribot_workspace/astribot_deployment/core/system_monitor/scripts/system_scripts"

MODE="start"
OPEN_BROWSER=0

for arg in "$@"; do
  case "$arg" in
    --open)
      OPEN_BROWSER=1
      ;;
    --status)
      MODE="status"
      ;;
    -h|--help)
      cat <<EOF
Usage: $(basename "$0") [--open] [--status]

Options:
  --open    Open ${WEB_URL} in default browser after service is ready
  --status  Check network connectivity, x86 processes, and port ${WEB_PORT} without starting
  -h,--help Show this help message
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

run_ssh() {
  local remote_cmd="$1"
  ROBOT_HOST="$ROBOT_HOST" ROBOT_USER="$ROBOT_USER" ROBOT_PASS="$ROBOT_PASS" REMOTE_CMD="$remote_cmd" python3 - <<'PY'
import os
import pty
import select
import sys
import time

host = os.environ["ROBOT_HOST"]
user = os.environ["ROBOT_USER"]
password = os.environ["ROBOT_PASS"]
cmd = os.environ["REMOTE_CMD"]

pid, fd = pty.fork()
if pid == 0:
    os.execvp(
        "ssh",
        [
            "ssh",
            "-o", "StrictHostKeyChecking=no",
            "-o", "ConnectTimeout=5",
            "-o", "NumberOfPasswordPrompts=1",
            f"{user}@{host}",
            cmd,
        ],
    )

out = bytearray()
sent = False
deadline = time.time() + 20.0
while time.time() < deadline:
    r, _, _ = select.select([fd], [], [], 0.5)
    if not r:
        continue
    try:
        chunk = os.read(fd, 4096)
    except OSError:
        break
    if not chunk:
        break
    out.extend(chunk)
    if not sent and b"password:" in bytes(out).lower():
        os.write(fd, (password + "\n").encode("utf-8"))
        sent = True

_, status = os.waitpid(pid, 0)
text = out.decode("utf-8", errors="replace")
# Strip the ssh password prompt echo if present
lines = []
for line in text.splitlines():
    if "password:" in line.lower() and f"{user}@{host}" in line.lower():
        continue
    lines.append(line)
print("\n".join(lines).strip())
sys.exit(os.WEXITSTATUS(status) if os.WIFEXITED(status) else 1)
PY
}

check_connectivity() {
  if ping -c 1 -W 2 "$ROBOT_HOST" >/dev/null 2>&1; then
    return 0
  fi

  echo "[INFO] Cannot reach ${ROBOT_HOST}, trying to bring up NetworkManager connection '${NM_CONN}'..."
  if command -v nmcli >/dev/null 2>&1; then
    nmcli connection up "$NM_CONN" >/dev/null 2>&1 || true
    sleep 1
    if ping -c 1 -W 2 "$ROBOT_HOST" >/dev/null 2>&1; then
      return 0
    fi
  fi

  echo "[ERROR] Cannot reach robot x86 (${ROBOT_HOST})." >&2
  echo "Troubleshooting steps:" >&2
  echo "  1. Check that the Ethernet cable between your PC and the robot is plugged in." >&2
  echo "  2. Check interface and connection status: nmcli device status" >&2
  echo "  3. Ensure your PC Ethernet interface is in 192.168.0.x/24 (recommended: ${LOCAL_IP}, no conflicting gateway)." >&2
  return 1
}

check_web() {
  curl -fsS --max-time 2 -I "$WEB_URL" >/dev/null 2>&1
}

open_browser_if_requested() {
  if [ "$OPEN_BROWSER" -eq 1 ]; then
    if command -v xdg-open >/dev/null 2>&1; then
      echo "[INFO] Opening ${WEB_URL} in default browser..."
      nohup xdg-open "$WEB_URL" >/dev/null 2>&1 &
    else
      echo "[WARN] xdg-open not found; please open ${WEB_URL} manually."
    fi
  fi
}

echo "[1/4] Checking connectivity to ${ROBOT_HOST}..."
check_connectivity
echo "[OK] ${ROBOT_HOST} is reachable."

if [ "$MODE" = "status" ]; then
  echo "[2/4] Checking web service ${WEB_URL}..."
  if check_web; then
    echo "[OK] Web service is UP (${WEB_URL})."
  else
    echo "[DOWN] Web service is NOT responding on ${WEB_URL}."
  fi
  echo "[3/4] Checking processes and port ${WEB_PORT} on ${ROBOT_HOST}..."
  run_ssh "
    echo '--- Listening port ${WEB_PORT} ---'
    ss -tlnp 2>/dev/null | grep ':${WEB_PORT} ' || echo 'Not listening on :${WEB_PORT}'
    echo '--- Key processes ---'
    ps aux | grep -E 'system_monitor\.py|roscore|web_server_main\.py|web_control_client\.py' | grep -v 'bash -c' | grep -v grep || echo 'No matching processes'
  "
  exit 0
fi

echo "[2/4] Checking if web service is already running..."
if check_web; then
  echo "[OK] Web service is already running at ${WEB_URL}"
  echo "[WARN] 注意：上电/解抱闸之前，请务必确认本地没有开启仿真！"
  open_browser_if_requested
  exit 0
fi

echo "[3/4] Starting robot system_monitor & web service on ${ROBOT_HOST}..."
run_ssh "
  set -e
  mkdir -p /home/astribot/log
  if pgrep -f '^(/usr/bin/)?python3 .*system_monitor\.py' >/dev/null 2>&1; then
    echo 'system_monitor is already running.'
  else
    GNOME_PID=\$(pgrep -u astribot -f gnome-session-binary | head -n 1 || true)
    if [ -n \"\$GNOME_PID\" ] && [ -r \"/proc/\$GNOME_PID/environ\" ]; then
      export DISPLAY=\$(tr '\0' '\n' < \"/proc/\$GNOME_PID/environ\" | sed -n 's/^DISPLAY=//p' | head -n 1)
      export XAUTHORITY=\$(tr '\0' '\n' < \"/proc/\$GNOME_PID/environ\" | sed -n 's/^XAUTHORITY=//p' | head -n 1)
      export DBUS_SESSION_BUS_ADDRESS=\$(tr '\0' '\n' < \"/proc/\$GNOME_PID/environ\" | sed -n 's/^DBUS_SESSION_BUS_ADDRESS=//p' | head -n 1)
    fi
    export DISPLAY=\${DISPLAY:-:0}
    export XAUTHORITY=\${XAUTHORITY:-/run/user/1000/gdm/Xauthority}
    export DBUS_SESSION_BUS_ADDRESS=\${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/1000/bus}
    echo \"Using DISPLAY=\$DISPLAY XAUTHORITY=\$XAUTHORITY\"
    cd '${AUTO_START_DIR}'
    nohup ./auto_start.sh >/tmp/astribot_auto_start.log 2>&1 </dev/null &
    echo 'Triggered auto_start.sh in background.'
  fi
"

echo "[4/4] Waiting for ${WEB_URL} to become ready (up to 30s)..."
for i in $(seq 1 15); do
  if check_web; then
    echo ""
    echo "[SUCCESS] S1 robot web service is ready!"
    echo "  Web UI: ${WEB_URL}"
    echo "  安全提示：上电/解抱闸之前，请务必确认本地没有开启仿真！"
    open_browser_if_requested
    exit 0
  fi
  sleep 2
done

echo ""
echo "[ERROR] Timed out waiting for ${WEB_URL} after 30s." >&2
echo "Fetching diagnostic logs from ${ROBOT_HOST}:" >&2
run_ssh "
  echo '--- /tmp/astribot_auto_start.log ---'
  cat /tmp/astribot_auto_start.log 2>/dev/null || echo '(missing)'
  echo '--- /home/astribot/log/web_control_client.log ---'
  tail -n 30 /home/astribot/log/web_control_client.log 2>/dev/null || echo '(missing)'
  echo '--- Running processes ---'
  ps aux | grep -E 'system_monitor\.py|roscore|web_server_main\.py|web_control_client\.py' | grep -v grep || true
" >&2 || true
exit 1
