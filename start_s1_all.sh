#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Astribot S1 Unified Launcher (x86 WebUI + Orin ROS1 Camera + Video Diagnostics)
# ==============================================================================
ROBOT_HOST="192.168.0.10"
ROBOT_USER="astribot"
ROBOT_PASS="Astribot@123456"
WEB_PORT="5141"
VIDEO_PORT="8080"
NM_CONN="astribot_s1"
LOCAL_IP="192.168.0.75/24"
WEB_URL="http://${ROBOT_HOST}:${WEB_PORT}/"
AUTO_START_DIR="/home/astribot/astribot_workspace/astribot_deployment/core/system_monitor/scripts/system_scripts"

ORIN_HOST="192.168.0.11"
ORIN_USER="astribot"
ORIN_PASS="x"
CAMERA_SCRIPT="/home/astribot/astribot_workspace/astribot_device_driver/astribot_camera_abs/sdk_run_ros1.sh"

MODE="start"
OPEN_BROWSER=0
RESTART_CAMERA=0
WITH_CAMERA=1
OPEN_VIEW=0

for arg in "$@"; do
  case "$arg" in
    --open)
      OPEN_BROWSER=1
      ;;
    --status)
      MODE="status"
      ;;
    --diagnose-video)
      MODE="diagnose-video"
      ;;
    --restart-camera)
      RESTART_CAMERA=1
      WITH_CAMERA=1
      ;;
    --no-camera)
      WITH_CAMERA=0
      ;;
    --view)
      OPEN_VIEW=1
      ;;
    -h|--help)
      cat <<EOF
Usage: $(basename "$0") [--open] [--status] [--diagnose-video] [--restart-camera] [--no-camera] [--view]

Unified launcher for Astribot S1 WebUI (${ROBOT_HOST}:${WEB_PORT}) and onboard
Orin (${ORIN_HOST}) ROS1 camera driver, with proxy guard, ROS web_video_server
auto-check, and video-stream troubleshooting.

Options:
  --open            Open ${WEB_URL} in default browser after services are ready
  --status          Read-only check of WebUI, web_video_server (:${VIDEO_PORT}), Orin camera, and topics
  --diagnose-video  Inspect x86 & Orin listening ports, video/webrtc/stream processes, frontend URLs & logs
  --restart-camera  Stop & restart Orin ROS1 camera driver (recover frozen camera without rebooting)
  --no-camera       Only check/start x86 WebUI and skip Orin camera driver
  --view            Launch local rqt_image_view as a fallback live camera viewer
  -h, --help        Show this help message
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

warn_proxy_if_needed() {
  local proxy_val="${http_proxy:-${https_proxy:-${all_proxy:-${HTTP_PROXY:-${HTTPS_PROXY:-${ALL_PROXY:-}}}}}}"
  local no_proxy_val="${no_proxy:-${NO_PROXY:-}}"
  if [ -n "$proxy_val" ]; then
    if [[ "$no_proxy_val" != *"${ROBOT_HOST}"* ]] || [[ "$no_proxy_val" != *"${ORIN_HOST}"* ]]; then
      echo "[WARN] Proxy environment detected (${proxy_val}) and NO_PROXY does not include ${ROBOT_HOST}/${ORIN_HOST}."
      echo "       If the WebUI shows 'TypeError: Failed to fetch' when opening video streams,"
      echo "       bypass proxy for 192.168.0.0/24 in your browser/system proxy settings."
    fi
  fi
}

check_x86_connectivity() {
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
  curl --noproxy '*' -fsS --max-time 2 -I "$WEB_URL" >/dev/null 2>&1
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

open_local_rqt_viewer() {
  if [ ! -f /opt/ros/noetic/setup.bash ]; then
    echo "[WARN] /opt/ros/noetic/setup.bash not found locally; cannot start rqt_image_view."
    return 0
  fi
  local local_robot_ip
  local_robot_ip="$(ip -4 -o addr show scope global 2>/dev/null | awk '$4 ~ /^192\.168\.0\./ {sub(/\/.*/, "", $4); print $4; exit}')"
  echo "[INFO] Launching local rqt_image_view (ROS_MASTER_URI=http://${ROBOT_HOST}:11311, ROS_IP=${local_robot_ip:-192.168.0.67})..."
  nohup bash -lc "
    source /opt/ros/noetic/setup.bash
    export ROS_MASTER_URI='http://${ROBOT_HOST}:11311'
    export ROS_IP='${local_robot_ip:-192.168.0.67}'
    unset ROS_HOSTNAME
    exec rqt_image_view
  " >/tmp/astribot_rqt_image_view.log 2>&1 </dev/null &
}

warn_proxy_if_needed

echo "[1/6] Checking connectivity to x86 (${ROBOT_HOST})..."
check_x86_connectivity
echo "[OK] ${ROBOT_HOST} is reachable."

if [ "$MODE" = "status" ]; then
  echo "[2/6] Checking web service ${WEB_URL}..."
  if check_web; then
    echo "[OK] Web service is UP (${WEB_URL})."
  else
    echo "[DOWN] Web service is NOT responding on ${WEB_URL}."
  fi

  echo "[3/6] Checking x86 processes, WebUI port ${WEB_PORT}, and web_video_server (:${VIDEO_PORT})..."
  run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "
    echo '--- Listening ports (${WEB_PORT}, ${VIDEO_PORT}) ---'
    ss -tlnp 2>/dev/null | grep -E ':${WEB_PORT} |:${VIDEO_PORT} ' || echo 'No matching listening ports'
    echo '--- Key x86 processes ---'
    ps aux | grep -E 'system_monitor\.py|roscore|web_server_main\.py|web_control_client\.py|web_video_server' | grep -v 'bash -c' | grep -v grep || echo 'No matching processes'
  "

  echo "[4/6] Checking Orin (${ORIN_HOST}) reachability & camera processes..."
  if ping -c 1 -W 2 "$ORIN_HOST" >/dev/null 2>&1; then
    run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "ps aux | grep -E 'astribot_camera_main|astribot_camera_sub|web_video_server|webrtc|stream' | grep -v 'bash -c' | grep -v grep || echo 'No camera/video processes running'"
  else
    echo "[DOWN] Cannot reach Orin (${ORIN_HOST})."
  fi

  echo "[5/6] Checking compressed camera ROS topics on ${ROBOT_HOST}..."
  run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "source /opt/ros/noetic/setup.bash 2>/dev/null && rostopic list 2>/dev/null | grep -E '^/astribot_camera/.*/color_compress/compressed$' || echo 'No compressed color topics'"
  exit 0
fi

if [ "$MODE" = "diagnose-video" ]; then
  echo "[2/4] Inspecting x86 (${ROBOT_HOST}) TCP ports, video processes, and web frontend references..."
  run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "
    echo '--- x86 Listening TCP Ports ---'
    ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null || true
    echo '--- x86 Web / Video / Stream Processes ---'
    ps aux | grep -E 'web_server|web_control|web_video_server|webrtc|stream|rtsp|ffmpeg|gstreamer|nginx|uvicorn|fastapi|flask' | grep -v 'bash -c' | grep -v grep || echo '(none)'
    echo '--- Frontend / Backend Video URL/Port Hints ---'
    grep -rnE 'web_video|webrtc|8080|8888|8000|video|stream|192\.168\.0\.11' /home/astribot/astribot_workspace/astribot_deployment 2>/dev/null | head -n 40 || echo '(none found under astribot_deployment)'
    echo '--- Tail of /home/astribot/log/web_*.log ---'
    for f in /home/astribot/log/web_*.log; do
      [ -f \"\$f\" ] || continue
      echo \"==> \$f <==\"
      tail -n 20 \"\$f\" 2>/dev/null || true
    done
  "

  echo "[3/4] Checking Orin (${ORIN_HOST}) TCP ports, processes, and camera log..."
  if ping -c 1 -W 2 "$ORIN_HOST" >/dev/null 2>&1; then
    run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "
      echo '--- Orin Listening TCP Ports ---'
      ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null || true
      echo '--- Orin Camera / Video / Stream Processes ---'
      ps aux | grep -E 'astribot_camera|web_video_server|webrtc|stream|rtsp|ffmpeg|gstreamer|uvicorn|fastapi|flask' | grep -v 'bash -c' | grep -v grep || echo '(none)'
      echo '--- Tail of /tmp/astribot_camera_ros1.log ---'
      tail -n 25 /tmp/astribot_camera_ros1.log 2>/dev/null || echo '(missing)'
    "
  else
    echo "[DOWN] Cannot reach Orin (${ORIN_HOST})."
  fi

  echo "[4/4] Checking compressed camera ROS topics on ${ROBOT_HOST}..."
  run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "source /opt/ros/noetic/setup.bash 2>/dev/null && rostopic list 2>/dev/null | grep -E '^/astribot_camera/.*/color_compress/compressed$' || echo 'No compressed color topics'"
  exit 0
fi

echo "[2/6] Checking / starting x86 system_monitor & WebUI (${WEB_URL})..."
if check_web; then
  echo "[OK] Web service is already UP at ${WEB_URL}"
else
  run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "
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

  echo "Waiting for ${WEB_URL} to become ready (up to 30s)..."
  WEB_READY=0
  for i in $(seq 1 15); do
    if check_web; then
      WEB_READY=1
      break
    fi
    sleep 2
  done

  if [ "$WEB_READY" -ne 1 ]; then
    echo "[ERROR] Timed out waiting for ${WEB_URL} after 30s." >&2
    run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "
      echo '--- /tmp/astribot_auto_start.log ---'
      cat /tmp/astribot_auto_start.log 2>/dev/null || echo '(missing)'
      echo '--- /home/astribot/log/web_control_client.log ---'
      tail -n 30 /home/astribot/log/web_control_client.log 2>/dev/null || echo '(missing)'
    " >&2 || true
    exit 1
  fi
  echo "[OK] Web service is ready at ${WEB_URL}"
fi

if [ "$WITH_CAMERA" -eq 0 ]; then
  echo "[3/6] Skipping Orin camera driver (--no-camera)."
  echo "[SUCCESS] S1 WebUI is ready: ${WEB_URL}"
  echo "  安全提示：上电/解抱闸之前，请务必确认本地没有开启仿真！"
  open_browser_if_requested
  exit 0
fi

echo "[3/6] Checking Orin (${ORIN_HOST}) reachability..."
if ! ping -c 1 -W 2 "$ORIN_HOST" >/dev/null 2>&1; then
  echo "[ERROR] Cannot reach Orin (${ORIN_HOST}). Check Ethernet / robot power." >&2
  exit 1
fi
echo "[OK] ${ORIN_HOST} is reachable."

echo "[4/6] Ensuring Orin ROS1 camera driver is running..."
if [ "$RESTART_CAMERA" -eq 1 ]; then
  run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "
    bash -lc 'source /etc/profile.d/astribot_camera_env.sh && source /opt/ros/noetic/setup.bash && bash ${CAMERA_SCRIPT} stop || true'
    sleep 1
    bash -lc 'source /etc/profile.d/astribot_camera_env.sh && source /opt/ros/noetic/setup.bash && nohup bash ${CAMERA_SCRIPT} >/tmp/astribot_camera_ros1.log 2>&1 </dev/null &'
    echo 'Restarted camera driver in background.'
  "
else
  run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "
    if pgrep -f '^/home/astribot/.*astribot_camera_main' >/dev/null 2>&1; then
      echo 'Camera driver is already running.'
    else
      bash -lc 'source /etc/profile.d/astribot_camera_env.sh && source /opt/ros/noetic/setup.bash && nohup bash ${CAMERA_SCRIPT} >/tmp/astribot_camera_ros1.log 2>&1 </dev/null &'
      echo 'Started camera driver in background.'
    fi
  "
fi

echo "[5/6] Verifying compressed camera ROS topics on ${ROBOT_HOST} (up to 20s)..."
TOPICS=""
for i in $(seq 1 10); do
  TOPICS=$(run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "source /opt/ros/noetic/setup.bash 2>/dev/null && rostopic list 2>/dev/null | grep -E '^/astribot_camera/.*/color_compress/compressed$' || true")
  if [ -n "$TOPICS" ]; then
    break
  fi
  sleep 2
done

if [ -z "$TOPICS" ]; then
  echo "[ERROR] Timed out waiting for camera ROS topics after 20s." >&2
  echo "Fetching Orin camera diagnostics (/tmp/astribot_camera_ros1.log):" >&2
  run_ssh "$ORIN_HOST" "$ORIN_USER" "$ORIN_PASS" "tail -n 30 /tmp/astribot_camera_ros1.log 2>/dev/null || echo '(missing)'" >&2 || true
  exit 1
fi

echo "[6/6] Checking optional ROS1 web_video_server on x86 (${ROBOT_HOST}:${VIDEO_PORT})..."
run_ssh "$ROBOT_HOST" "$ROBOT_USER" "$ROBOT_PASS" "
  if pgrep -f 'web_video_server' >/dev/null 2>&1; then
    echo '[OK] web_video_server is already running on ${ROBOT_HOST}.'
  else
    bash -lc '
      source /opt/ros/noetic/setup.bash 2>/dev/null || true
      if rospack find web_video_server >/dev/null 2>&1; then
        nohup rosrun web_video_server web_video_server >/tmp/astribot_web_video_server.log 2>&1 </dev/null &
        echo \"[OK] Started web_video_server (port ${VIDEO_PORT}) in background.\"
      else
        echo \"[INFO] ROS package web_video_server is not installed on x86 (WebUI may use another video endpoint; run --diagnose-video if Needed).\"
      fi
    '
  fi
"

echo ""
echo "[SUCCESS] Astribot S1 WebUI + Orin Camera Driver are UP!"
echo "  Web UI: ${WEB_URL}"
echo "  Active Camera Topics:"
echo "$TOPICS" | sed 's/^/    /'
echo "  如网页打开视频流仍报 TypeError: Failed to fetch："
echo "    1. 可先加 --diagnose-video 定位网页实际请求的视频端口/进程；"
echo "    2. 或加 --view 直接在本地启动 rqt_image_view 看实时图。"
echo "  安全提示：上电/解抱闸之前，请务必确认本地没有开启仿真！"
open_browser_if_requested
if [ "$OPEN_VIEW" -eq 1 ]; then
  open_local_rqt_viewer
fi
