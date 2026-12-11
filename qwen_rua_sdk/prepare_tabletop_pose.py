#!/usr/bin/env python3
"""Safely move Astribot S1 arms, torso, and head to tabletop_ready pose (keeps 'safe' mode)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HEAD_CAM_TOPIC = "/astribot_camera/head_rgbd/color_compress/compressed"
DEFAULT_WAYPOINTS_JSON = Path(__file__).resolve().parent / "tabletop_waypoints.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Lower Astribot S1 torso & pitch head down to tabletop_ready.")
    parser.add_argument("--confirm-real-robot", action="store_true", help="Required safety confirmation flag")
    parser.add_argument("--waypoints-json", type=Path, default=DEFAULT_WAYPOINTS_JSON)
    parser.add_argument("--snapshot-out", type=Path, default=Path("/tmp/s1_live_head_down_check.jpg"))
    args = parser.parse_args()

    if not args.confirm_real_robot:
        print("[SAFETY BLOCK] --confirm-real-robot is required.", file=sys.stderr)
        return 2

    if not args.waypoints_json.exists():
        print(f"[ERROR] Waypoints file not found: {args.waypoints_json}", file=sys.stderr)
        return 2

    waypoints = json.loads(args.waypoints_json.read_text(encoding="utf-8"))
    ready_joints = (waypoints.get("tabletop_ready") or {}).get("joints") or {}
    for k in ("torso", "arm_left", "arm_right"):
        if k not in ready_joints:
            print(f"[ERROR] tabletop_ready.joints.{k} missing in {args.waypoints_json}", file=sys.stderr)
            return 2

    from core.astribot_api.astribot_client import Astribot
    import rospy
    from sensor_msgs.msg import CompressedImage

    c = Astribot()
    have_rights = getattr(c.astribot_interface, "_AstribotInterface__have_control_rights", None)
    print(f"[INFO] have_control_rights={have_rights}")
    if not have_rights:
        print("[ERROR] SDK does not have robot control rights. Check WebUI / control mode.", file=sys.stderr)
        return 1

    # 1. Move arms first while torso is still high for guaranteed table clearance.
    print("[STEP 1/3] Moving arms to tabletop_ready joints (duration=3.0s)...")
    c.move_joints_position(
        [c.arm_left_name, c.arm_right_name],
        [ready_joints["arm_left"], ready_joints["arm_right"]],
        duration=3.0,
        use_wbc=False,
        add_default_torso=False,
    )

    # 2. Lower torso smoothly to tabletop_ready torso joints.
    print("[STEP 2/3] Lowering torso to tabletop_ready joints (duration=4.0s)...")
    c.move_joints_position(
        [c.torso_name],
        [ready_joints["torso"]],
        duration=4.0,
        use_wbc=False,
        add_default_torso=False,
    )

    # 3. Pitch head down to inspect tabletop.
    print("[STEP 3/3] Pitching head down to [0.0, 0.70] rad (duration=2.5s)...")
    c.move_joints_position(
        [c.head_name],
        [[0.0, 0.70]],
        duration=2.5,
        use_wbc=False,
        add_default_torso=False,
    )
    time.sleep(0.5)

    final_joints = {
        "torso": [round(float(x), 4) for x in c.get_current_joints_position([c.torso_name])[0]],
        "head": [round(float(x), 4) for x in c.get_current_joints_position([c.head_name])[0]],
        "arm_left": [round(float(x), 4) for x in c.get_current_joints_position([c.arm_left_name])[0]],
        "arm_right": [round(float(x), 4) for x in c.get_current_joints_position([c.arm_right_name])[0]],
        "gripper_left": [round(float(x), 4) for x in c.get_current_joints_position([c.effector_left_name])[0]],
        "gripper_right": [round(float(x), 4) for x in c.get_current_joints_position([c.effector_right_name])[0]],
    }
    print("FINAL_JOINTS=" + json.dumps(final_joints))

    snap_msg = rospy.wait_for_message(HEAD_CAM_TOPIC, CompressedImage, timeout=5.0)
    args.snapshot_out.parent.mkdir(parents=True, exist_ok=True)
    args.snapshot_out.write_bytes(bytes(snap_msg.data))
    print(f"[SNAPSHOT] Saved {args.snapshot_out} ({len(snap_msg.data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
