#!/usr/bin/env python3
"""Dual-arm Zero-Gravity Teach Mode via Astribot SDK (250 Hz torque=0 + safety guards)."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from pathlib import Path
from typing import List

import rospy
from core.astribot_api.astribot_client import Astribot

PID_FILE = Path("/tmp/astribot_teach_mode.pid")


def main() -> int:
    parser = argparse.ArgumentParser(description="Enable Astribot S1 Zero-G Teach Mode.")
    parser.add_argument("--arms", choices=("both", "left", "right"), default="both")
    parser.add_argument("--freq", type=float, default=250.0)
    parser.add_argument("--max-speed", type=float, default=2.0)
    args = parser.parse_args()

    astribot = Astribot(freq=args.freq)
    if args.arms == "both":
        names: List[str] = [astribot.arm_left_name, astribot.arm_right_name]
    elif args.arms == "left":
        names = [astribot.arm_left_name]
    else:
        names = [astribot.arm_right_name]

    torque_cmd = [[0.0] * 7 for _ in names]
    lower_limit, upper_limit = astribot.get_joints_position_limit(names)

    running = True

    def _shutdown(signum, _frame):
        nonlocal running
        running = False
        print(f"\n[TEACH] Signal {signum} received, stopping robot safely...", flush=True)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    print(f"TEACH_MODE_ACTIVE pid={os.getpid()} arms={names} freq={args.freq}", flush=True)

    rate = rospy.Rate(args.freq)
    try:
        while running and not rospy.is_shutdown():
            astribot.set_joints_torque(names, torque_cmd)

            speeds = astribot.get_current_joints_velocity(names=names)
            joints_position = astribot.get_current_joints_position(names=names)

            if any(abs(float(v)) > args.max_speed for row in speeds for v in row):
                print("[TEACH WARN] Joint speed exceeds limit, stopping movement.", flush=True)
                astribot.stop_robot()
                break

            out_of_limit = any(
                float(pos) < float(lo) or float(pos) > float(hi)
                for pos_row, lo_row, hi_row in zip(joints_position, lower_limit, upper_limit)
                for pos, lo, hi in zip(pos_row, lo_row, hi_row)
            )
            if out_of_limit:
                print("[TEACH WARN] Joint position exceeded limit, stopping movement.", flush=True)
                astribot.stop_robot()
                break

            rate.sleep()
    finally:
        try:
            astribot.stop_robot()
        except Exception as exc:
            print(f"[TEACH WARN] stop_robot during cleanup: {exc}", flush=True)
        if PID_FILE.exists():
            try:
                PID_FILE.unlink()
            except OSError:
                pass
        print("[TEACH] Exited teach mode cleanly.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
