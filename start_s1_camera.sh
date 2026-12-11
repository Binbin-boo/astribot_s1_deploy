#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Astribot S1 Orin Camera Driver Helper (0-motion, leaves driver running)
# ==============================================================================
ORIN_HOST="192.168.0.11"
ORIN_USER="astribot"
ORIN_PASS="x"
X86_HOST="192.168.0.10"
X86_USER="astribot"
X86_PASS="Astribot@123456"
CAMERA_SCRIPT="/home/astribot/astribot_workspace/astribot_device_driver/astribot_camera_abs/sdk_run_ros1.sh"

MODE="start"
for arg in "$@"; do
  case "$arg" in
    --status) MODE="status" ;;
    -h|--help)
      cat <<EOF
Usage: $(basename "$0") [--status]

Starts the Orin (${ORIN_HOST}) ROS1 camera driver in the background if not
already running and verifies camera topics on ${X86_HOST}. Never stops the driver.

Options:
  --status  Check Orin camera processes and ROS camera topics without starting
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
  local host="$1" user="$2" pass="$3" cmd="$4"
  SSH_HOST="$host" SSH_USER="$user" SSH_PASS="$pass" REMOTE_CMD="$cmd" python3 - <<'PY'
import os
import pty
import select
import sys
import time

host = os.environ["SSH_HOST"]
user = os.environ["SSH_USER"]
password = os.environ["SSH_PASS"]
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
    r, _, _ = select.select([fd], [], [], 0.4)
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
lines = []
for line in out.decode("utf-8", errors="replace").splitlines():
    if "password:" in line.lower() and f"{user}@{host}" in line.lower():
        continue
    lines.append(line)
print("\n".join(lines).strip())
sys.exit(os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (os.WEXITSTATUS(status) if os.WIFEXITED(status) else 1))
PY
}

echo "[1/3] Checking Orin (${ORIN_HOST}) reachability..."
if ! ping -c 1 -W 2 "$ORIN_HOST" >/dev/null 2>&1; then
  echo "[ERROR] Cannot reach Orin (${ORIN_HOST}). Check Ethernet / power." >&2
  exit 1
fi
echo "[OK] ${ORIN_HOST} is reachable."

if [ "$MODE" = "status" ]; then
  echo "[2/3] Checking Orin camera processes..."
  run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "ps aux | grep -E 'astribot_camera_main|astribot_camera_sub' | grep -v 'bash -c' | grep -v grep || echo 'No camera processes running'"
  echo "[3/3] Checking camera ROS topics on ${X86_HOST}..."
  run_ssh "$X86_HOST" "$X86_USER" "$X86_PASS" "source /opt/ros/noetic/setup.bash 2>/dev/null && rostopic list 2>/dev/null | grep -E '^/astribot_camera/.*/color_compress/compressed$' || echo 'No compressed color topics'"
  exit 0
fi

echo "[2/3] Ensuring camera driver is running on Orin (${ORIN_HOST})..."
run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "
  if pgrep -f '^/home/astribot/.*astribot_camera_main' >/dev/null 2>&1; then
    echo 'Camera driver is already running.'
  else
    bash -lc 'source /etc/profile.d/astribot_camera_env.sh && source /opt/ros/noetic/setup.bash && nohup bash ${CAMERA_SCRIPT} >/tmp/astribot_camera_ros1.log 2>&1 </dev/null &'
    echo 'Started camera driver in background.'
  fi
"

echo "[3/3] Verifying compressed camera topics on ${X86_HOST}..."
for i in $(seq 1 10); do
  TOPICS=$(run_ssh "$X86_HOST" "$X86_USER" "$X86_PASS" "source /opt/ros/noetic/setup.bash 2>/dev/null && rostopic list 2>/dev/null | grep -E '^/astribot_camera/.*/color_compress/compressed$' || true")
  if [ -n "$TOPICS" ]; then
    echo "[SUCCESS] Camera topics active:"
    echo "$TOPICS"
    exit 0
  fi
  sleep 2
done

echo "[ERROR] Timed out waiting for camera ROS topics." >&2
exit 1
