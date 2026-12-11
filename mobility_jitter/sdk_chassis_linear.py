#!/usr/bin/env python3
"""Safe chassis-only body-local linear shuttle via 250 Hz set_joints_velocity (keeps 'safe' mode)."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from typing import Callable, Tuple


CONTROL_FREQ = 250.0
MAX_ABS_DIST_M = 0.50


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe chassis-only linear shuttle via 250 Hz velocity control")
    parser.add_argument("--mode", required=True, choices=("trial_lin15", "m2_pm05"), help="Linear motion profile")
    parser.add_argument("--confirm-real-robot", action="store_true", help="Required safety confirmation flag")
    parser.add_argument("--start-delay", type=float, default=0.0, help="Delay before starting motion (s)")
    parser.add_argument("--speed", type=float, default=None, help="Override forward/backward speed (m/s)")
    args = parser.parse_args()

    if not args.confirm_real_robot:
        print("[ERROR] Refusing to move real robot without --confirm-real-robot", file=sys.stderr)
        return 2

    speed = args.speed if args.speed is not None else (0.10 if args.mode == "trial_lin15" else 0.14)
    if not (0.04 <= speed <= 0.25):
        print(f"[ERROR] Speed {speed} m/s outside safe band [0.04, 0.25]", file=sys.stderr)
        return 2

    from core.astribot_api.astribot_client import Astribot

    astribot = Astribot(freq=CONTROL_FREQ)
    have_rights = getattr(astribot.astribot_interface, "_AstribotInterface__have_control_rights", None)
    print(f"[INFO] have_control_rights={have_rights}")
    if not have_rights:
        print("[ERROR] SDK does not have robot control rights. Check WebUI / control mode.", file=sys.stderr)
        return 1

    def read_pose() -> Tuple[float, float, float]:
        cur = astribot.get_current_joints_position([astribot.chassis_name])[0]
        return float(cur[0]), float(cur[1]), float(cur[2])

    x0, y0, yaw0 = read_pose()
    print(f"[INFO] Initial chassis pose: x={x0:.4f} m, y={y0:.4f} m, yaw={math.degrees(yaw0):.2f} deg")

    dt = 1.0 / CONTROL_FREQ

    def send_zero_brake(duration: float = 0.6) -> None:
        steps = max(1, int(round(duration * CONTROL_FREQ)))
        next_t = time.monotonic()
        for _ in range(steps):
            astribot.set_joints_velocity([astribot.chassis_name], [[0.0, 0.0, 0.0]])
            next_t += dt
            rem = next_t - time.monotonic()
            if rem > 0:
                time.sleep(rem)

    def drive_leg(
        vx: float,
        stop_fn: Callable[[float, float, float], bool],
        max_time_s: float,
        dwell_s: float,
    ) -> Tuple[float, float, float]:
        t_start = time.monotonic()
        next_t = t_start
        tick = 0
        while True:
            astribot.set_joints_velocity([astribot.chassis_name], [[vx, 0.0, 0.0]])
            tick += 1
            if tick % 10 == 0:
                x, y, yaw = read_pose()
                if stop_fn(x, y, yaw):
                    break
            if time.monotonic() - t_start >= max_time_s:
                print(f"[WARN] drive_leg reached max_time_s={max_time_s:.1f}s")
                break
            next_t += dt
            rem = next_t - time.monotonic()
            if rem > 0:
                time.sleep(rem)

        send_zero_brake(0.6)
        if dwell_s > 0:
            time.sleep(dwell_s)
        return read_pose()

    try:
        if args.start_delay > 0:
            print(f"[INFO] Waiting {args.start_delay:.1f}s start delay...")
            time.sleep(args.start_delay)

        if args.mode == "trial_lin15":
            print(f"[MOVE] Forward +0.15 m @ vx=+{speed:.2f} m/s")
            x1, y1, yaw1 = drive_leg(
                +speed,
                lambda x, y, _yaw: math.hypot(x - x0, y - y0) >= 0.15,
                max_time_s=3.0,
                dwell_s=1.0,
            )
            d1 = math.hypot(x1 - x0, y1 - y0)
            if d1 < 1e-4:
                print("[ERROR] Chassis did not move during forward trial", file=sys.stderr)
                return 1
            ufx, ufy = (x1 - x0) / d1, (y1 - y0) / d1
            odom_axis_deg = math.degrees(math.atan2(y1 - y0, x1 - x0))
            yaw_err1 = math.degrees(yaw1 - yaw0)
            print(f"[STAT] fwd_dist={d1:.4f} m, odom_axis={odom_axis_deg:.2f} deg, yaw_err={yaw_err1:+.2f} deg")

            print(f"[MOVE] Backward to 0.00 m @ vx=-{speed:.2f} m/s")
            x2, y2, yaw2 = drive_leg(
                -speed,
                lambda x, y, _yaw: ((x - x0) * ufx + (y - y0) * ufy) <= 0.0,
                max_time_s=3.0,
                dwell_s=0.5,
            )
            ret_dist = math.hypot(x2 - x0, y2 - y0)
            yaw_err2 = math.degrees(yaw2 - yaw0)
            max_yaw_err = max(abs(yaw_err1), abs(yaw_err2))
            print(f"[STAT] return_dist={ret_dist:.4f} m, yaw_err={yaw_err2:+.2f} deg")

            ok = 0.11 <= d1 <= 0.21 and ret_dist <= 0.06 and max_yaw_err <= 4.0
            summary = {
                "ok": ok,
                "fwd_dist_m": round(d1, 4),
                "return_dist_m": round(ret_dist, 4),
                "odom_axis_deg": round(odom_axis_deg, 2),
                "max_yaw_err_deg": round(max_yaw_err, 3),
            }
            print("TRIAL_LIN15_SUMMARY=" + json.dumps(summary))
            return 0 if ok else 1

        # m2_pm05: Leg 1 forward to +0.50 m, then shuttles [-0.50, +0.50, ..., 0.00]
        print(f"[MOVE] Leg 1: forward +0.50 m @ vx=+{speed:.2f} m/s")
        x1, y1, yaw1 = drive_leg(
            +speed,
            lambda x, y, _yaw: math.hypot(x - x0, y - y0) >= MAX_ABS_DIST_M,
            max_time_s=6.0,
            dwell_s=1.8,
        )
        d1 = math.hypot(x1 - x0, y1 - y0)
        if d1 < 0.10:
            print(f"[ERROR] Chassis moved only {d1:.4f} m on Leg 1", file=sys.stderr)
            return 1
        ufx, ufy = (x1 - x0) / d1, (y1 - y0) / d1

        def signed_s(x: float, y: float) -> float:
            return (x - x0) * ufx + (y - y0) * ufy

        s_now = signed_s(x1, y1)
        max_pos_m = s_now
        min_neg_m = 0.0
        max_yaw_err = abs(math.degrees(yaw1 - yaw0))
        print(f"[STAT] Leg 1 s={s_now:+.4f} m, yaw_err={math.degrees(yaw1 - yaw0):+.2f} deg")

        targets = [-0.50, +0.50, -0.50, +0.50, -0.50, +0.50, 0.00]
        x_last, y_last = x1, y1
        for idx, tgt in enumerate(targets, start=2):
            if not (-MAX_ABS_DIST_M <= tgt <= MAX_ABS_DIST_M):
                raise ValueError(f"Target {tgt} exceeds safety bounds")
            if tgt < s_now:
                vx = -speed
                stop_fn = lambda x, y, _yaw, t=tgt: signed_s(x, y) <= t
            else:
                vx = +speed
                stop_fn = lambda x, y, _yaw, t=tgt: signed_s(x, y) >= t
            dwell = 1.5 if idx == len(targets) + 1 else 2.0
            print(f"[MOVE] Leg {idx}: target s={tgt:+.2f} m @ vx={vx:+.2f} m/s")
            x_last, y_last, yaw_last = drive_leg(vx, stop_fn, max_time_s=10.0, dwell_s=dwell)
            s_now = signed_s(x_last, y_last)
            max_pos_m = max(max_pos_m, s_now)
            min_neg_m = min(min_neg_m, s_now)
            yaw_err = math.degrees(yaw_last - yaw0)
            max_yaw_err = max(max_yaw_err, abs(yaw_err))
            print(f"[STAT] Leg {idx} s={s_now:+.4f} m, yaw_err={yaw_err:+.2f} deg")

        ret_dist = math.hypot(x_last - x0, y_last - y0)
        ok = max_pos_m >= 0.42 and min_neg_m <= -0.42 and ret_dist <= 0.10 and max_yaw_err <= 6.0
        summary = {
            "ok": ok,
            "max_pos_m": round(max_pos_m, 4),
            "min_neg_m": round(min_neg_m, 4),
            "return_dist_m": round(ret_dist, 4),
            "max_yaw_err_deg": round(max_yaw_err, 3),
        }
        print("M2_PM05_SUMMARY=" + json.dumps(summary))
        return 0 if ok else 1

    except KeyboardInterrupt:
        print("\n[ABORT] Interrupted — zeroing chassis velocity and stopping robot", file=sys.stderr)
        try:
            send_zero_brake(0.5)
            astribot.stop_robot()
        except Exception:
            pass
        return 130
    finally:
        try:
            send_zero_brake(0.2)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
