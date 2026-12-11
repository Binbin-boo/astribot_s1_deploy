#!/usr/bin/env python3
"""Safe chassis-only SDK rotation script for Astribot S1 (keeps 'safe' mode, net rotation = 0)."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from typing import Tuple


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe chassis-only rotation via Astribot SDK")
    parser.add_argument("--mode", required=True, choices=("trial15", "m1_180", "m1_pm90"), help="Rotation profile")
    parser.add_argument("--confirm-real-robot", action="store_true", help="Required safety confirmation flag")
    parser.add_argument("--start-delay", type=float, default=0.0, help="Delay before starting motion (s)")
    parser.add_argument("--step-duration", type=float, default=3.5, help="Duration for each 45-deg step (s)")
    args = parser.parse_args()

    if not args.confirm_real_robot:
        print("[ERROR] Refusing to move real robot without --confirm-real-robot", file=sys.stderr)
        return 2

    from core.astribot_api.astribot_client import Astribot

    astribot = Astribot()
    have_rights = getattr(astribot.astribot_interface, "_AstribotInterface__have_control_rights", None)
    print(f"[INFO] have_control_rights={have_rights}")
    if not have_rights:
        print("[ERROR] SDK does not have robot control rights. Check WebUI / control mode.", file=sys.stderr)
        return 1

    cur0 = astribot.get_current_joints_position([astribot.chassis_name])[0]
    x0, y0, yaw0 = float(cur0[0]), float(cur0[1]), float(cur0[2])
    print(f"[INFO] Initial chassis pose: x={x0:.4f} m, y={y0:.4f} m, yaw={math.degrees(yaw0):.2f} deg")

    def read_delta() -> Tuple[float, float]:
        cur = astribot.get_current_joints_position([astribot.chassis_name])[0]
        x, y, yaw = float(cur[0]), float(cur[1]), float(cur[2])
        delta_deg = math.degrees(yaw - yaw0)
        xy_drift_m = math.hypot(x - x0, y - y0)
        return delta_deg, xy_drift_m

    def rotate_to(target_offset_deg: float, duration: float, dwell_s: float) -> Tuple[float, float]:
        yaw_target = yaw0 + math.radians(target_offset_deg)
        print(f"[MOVE] target_offset={target_offset_deg:+.1f} deg, duration={duration:.1f}s")
        res = astribot.move_joints_position(
            [astribot.chassis_name],
            [[x0, y0, yaw_target]],
            duration=duration,
            use_wbc=False,
            add_default_torso=False,
        )
        if dwell_s > 0:
            time.sleep(dwell_s)
        delta_deg, xy_drift_m = read_delta()
        print(
            f"[STAT] cmd={target_offset_deg:+.1f} deg -> actual_delta={delta_deg:+.2f} deg, "
            f"xy_drift={xy_drift_m:.4f} m, sdk_res={res}"
        )
        if res is None:
            raise RuntimeError(f"move_joints_position returned None at cmd={target_offset_deg:+.1f} deg")
        return delta_deg, xy_drift_m

    max_xy_drift = 0.0
    try:
        if args.start_delay > 0:
            print(f"[INFO] Waiting {args.start_delay:.1f}s start delay...")
            time.sleep(args.start_delay)

        if args.mode == "trial15":
            peak_delta_deg, d1 = rotate_to(-15.0, duration=2.0, dwell_s=1.5)
            return_err_deg, d2 = rotate_to(0.0, duration=2.0, dwell_s=1.0)
            max_xy_drift = max(d1, d2)
            ok = (
                10.0 <= abs(peak_delta_deg) <= 20.0
                and abs(return_err_deg) <= 4.0
                and max_xy_drift <= 0.08
            )
            summary = {
                "ok": ok,
                "peak_delta_deg": round(peak_delta_deg, 3),
                "return_err_deg": round(return_err_deg, 3),
                "max_xy_drift_m": round(max_xy_drift, 5),
            }
            print("TRIAL15_SUMMARY=" + json.dumps(summary))
            return 0 if ok else 1

        if args.mode == "m1_pm90":
            # Symmetric +/-90 deg sweep (180 deg total coverage, max 90 deg single-side cable bend).
            schedule = [
                (+45.0, args.step_duration, 3.0),
                (+90.0, args.step_duration, 4.0),
                (+45.0, args.step_duration, 2.5),
                (0.0, args.step_duration, 2.5),
                (-45.0, args.step_duration, 3.0),
                (-90.0, args.step_duration, 4.0),
                (-45.0, args.step_duration, 2.5),
                (0.0, args.step_duration, 1.5),
            ]
            max_pos_deg = 0.0
            min_neg_deg = 0.0
            final_err_deg = 0.0
            for deg, dur, dwell in schedule:
                delta_deg, drift = rotate_to(deg, duration=dur, dwell_s=dwell)
                max_pos_deg = max(max_pos_deg, delta_deg)
                min_neg_deg = min(min_neg_deg, delta_deg)
                max_xy_drift = max(max_xy_drift, drift)
                final_err_deg = delta_deg

            ok = max_pos_deg >= 80.0 and min_neg_deg <= -80.0 and abs(final_err_deg) <= 5.0
            summary = {
                "ok": ok,
                "max_pos_deg": round(max_pos_deg, 3),
                "min_neg_deg": round(min_neg_deg, 3),
                "return_err_deg": round(final_err_deg, 3),
                "max_xy_drift_m": round(max_xy_drift, 5),
            }
            print("M1_PM90_SUMMARY=" + json.dumps(summary))
            return 0 if ok else 1

        # m1_180: CW to -180 deg in 45 deg increments (anti-tangle), then CCW back to 0 deg.
        schedule = [
            (-45.0, args.step_duration, 4.5),
            (-90.0, args.step_duration, 4.5),
            (-135.0, args.step_duration, 4.5),
            (-180.0, args.step_duration, 5.0),
            (-135.0, args.step_duration, 2.5),
            (-90.0, args.step_duration, 2.5),
            (-45.0, args.step_duration, 2.5),
            (0.0, args.step_duration, 1.0),
        ]
        peak_abs_deg = 0.0
        final_err_deg = 0.0
        for deg, dur, dwell in schedule:
            delta_deg, drift = rotate_to(deg, duration=dur, dwell_s=dwell)
            peak_abs_deg = max(peak_abs_deg, abs(delta_deg))
            max_xy_drift = max(max_xy_drift, drift)
            final_err_deg = delta_deg

        summary = {
            "ok": abs(final_err_deg) <= 5.0 and peak_abs_deg >= 150.0,
            "peak_abs_deg": round(peak_abs_deg, 3),
            "return_err_deg": round(final_err_deg, 3),
            "max_xy_drift_m": round(max_xy_drift, 5),
        }
        print("M1_180_SUMMARY=" + json.dumps(summary))
        return 0

    except KeyboardInterrupt:
        print("\n[ABORT] Interrupted — calling astribot.stop_robot()", file=sys.stderr)
        try:
            astribot.stop_robot()
        except Exception:
            pass
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
