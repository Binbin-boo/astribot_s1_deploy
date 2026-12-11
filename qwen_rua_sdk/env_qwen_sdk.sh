# Source in bash:
#   source /home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/env_qwen_sdk.sh

_QWEN_SDK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_TOOLS_ROOT="$(dirname "$_QWEN_SDK_DIR")"

# 1. Activate core-wam ROS1 Noetic + Python 3.8.10 .venv + astribot_sdk
source /home/astribot/core-wam/activate.sh

# 2. Configure ROS Master & local robot-subnet IP
_DETECTED_ROBOT_IP="$(ip -4 -o addr show scope global 2>/dev/null | awk '$4 ~ /^192\.168\.0\./ {sub(/\/.*/, "", $4); print $4; exit}')"
export ROS_MASTER_URI="http://192.168.0.10:11311"
export ROS_IP="${_DETECTED_ROBOT_IP:-192.168.0.67}"
export ROBOT_TYPE="${ROBOT_TYPE:-S1}"
unset ROS_HOSTNAME

# 3. Load VLM API credentials (.env) without echoing secrets
if [ -f "$_TOOLS_ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1090
  source "$_TOOLS_ROOT/.env"
  set +a
fi

# 4. Add qwen_rua_sdk to PYTHONPATH
case ":${PYTHONPATH:-}:" in
  *":$_QWEN_SDK_DIR:"*) ;;
  *) export PYTHONPATH="$_QWEN_SDK_DIR${PYTHONPATH:+:$PYTHONPATH}" ;;
esac
