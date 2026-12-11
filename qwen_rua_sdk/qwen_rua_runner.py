#!/usr/bin/env python3
"""Qwen RUA -> Astribot S1 SDK Motion Primitive Runner (Shadow / Execute / Calibrate)."""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from sdk_primitives import (
    SKILL_CATALOG,
    S1PrimitiveExecutor,
    apply_object_held_guard,
    is_object_held,
    read_live_snapshot,
)


def _build_system_prompt() -> str:
    catalog_lines = "\n".join(f"- {k}: {v}" for k, v in SKILL_CATALOG.items())
    return (
        "You are Qwen RUA, a high-level robot skill router for Astribot S1.\n"
        "You MUST select exactly one skill_id from the fixed Hard Skill-ID table below:\n"
        f"{catalog_lines}\n\n"
        "Safety rules:\n"
        "1. If the user asks to wait or there is no valid target for the task, choose 'hold_and_idle'.\n"
        "2. If object_held is true, do NOT choose 'move_to_home' or open the holding gripper unless the user explicitly asks to release.\n"
        "3. Return ONLY valid JSON with keys: skill_id (string), confidence (float 0.0-1.0), reason (1 concise sentence)."
    )


def _extract_json(text: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            cleaned = "\n".join(lines[1:-1]).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return True, obj
    except json.JSONDecodeError:
        pass
    s = cleaned.find("{")
    e = cleaned.rfind("}")
    if s != -1 and e > s:
        try:
            obj = json.loads(cleaned[s : e + 1])
            if isinstance(obj, dict):
                return True, obj
        except json.JSONDecodeError:
            pass
    return False, None


class SingleSlotVLMClient:
    """Thread-safe single-slot in-flight client for cloud VLM OpenAI-compatible API."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout_s: float) -> None:
        self.endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout_s = float(timeout_s)
        self._inflight_lock = threading.Lock()
        self._system_prompt = _build_system_prompt()

    def query_skill(
        self,
        jpeg_bytes: bytes,
        instruction: str,
        left_g: Optional[float],
        right_g: Optional[float],
        left_held: bool,
        right_held: bool,
    ) -> Dict[str, Any]:
        if not self._inflight_lock.acquire(blocking=False):
            return {
                "http_status": 0,
                "rtt_ms": 0.0,
                "uplink_kb": 0.0,
                "parsed_ok": False,
                "raw_skill_id": "hold_and_idle",
                "confidence": 0.0,
                "reason": "coalesced: single-slot cloud request already in flight",
                "error": "inflight_busy",
            }
        try:
            b64_jpeg = base64.b64encode(jpeg_bytes).decode("ascii")
            state_summary = (
                f"User instruction: {instruction}\n"
                f"Robot gripper state (0=open, 100=closed): "
                f"left_gripper={left_g}, right_gripper={right_g}, "
                f"left_object_held={left_held}, right_object_held={right_held}.\n"
                'Output strict JSON: {"skill_id": "...", "confidence": 0.0, "reason": "..."}'
            )
            payload = {
                "model": self.model,
                "temperature": 0.0,
                "max_tokens": 180,
                "messages": [
                    {"role": "system", "content": self._system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": state_summary},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"},
                            },
                        ],
                    },
                ],
            }
            body = json.dumps(payload).encode("utf-8")
            uplink_kb = len(body) / 1024.0
            req = urllib.request.Request(
                self.endpoint,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
            )
            t0 = time.perf_counter()
            http_status = 0
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    http_status = resp.getcode()
                    resp_obj = json.loads(resp.read().decode("utf-8", errors="replace"))
                rtt_ms = (time.perf_counter() - t0) * 1000.0
                content = str(
                    ((resp_obj.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                )
                ok, parsed = _extract_json(content)
                if ok and parsed is not None:
                    raw_skill = str(parsed.get("skill_id") or "hold_and_idle")
                    conf = float(parsed.get("confidence") or 0.0)
                    reason = str(parsed.get("reason") or "")
                    valid = raw_skill in SKILL_CATALOG
                    return {
                        "http_status": http_status,
                        "rtt_ms": round(rtt_ms, 2),
                        "uplink_kb": round(uplink_kb, 2),
                        "parsed_ok": valid,
                        "raw_skill_id": raw_skill,
                        "confidence": conf,
                        "reason": reason,
                        "error": "" if valid else f"skill_id '{raw_skill}' outside catalog",
                    }
                return {
                    "http_status": http_status,
                    "rtt_ms": round(rtt_ms, 2),
                    "uplink_kb": round(uplink_kb, 2),
                    "parsed_ok": False,
                    "raw_skill_id": "hold_and_idle",
                    "confidence": 0.0,
                    "reason": "",
                    "error": f"non-JSON response: {content[:160]}",
                }
            except urllib.error.HTTPError as exc:
                rtt_ms = (time.perf_counter() - t0) * 1000.0
                err_txt = exc.read().decode("utf-8", errors="replace")[:300]
                return {
                    "http_status": exc.code,
                    "rtt_ms": round(rtt_ms, 2),
                    "uplink_kb": round(uplink_kb, 2),
                    "parsed_ok": False,
                    "raw_skill_id": "hold_and_idle",
                    "confidence": 0.0,
                    "reason": "",
                    "error": f"HTTP {exc.code}: {err_txt}",
                }
            except Exception as exc:
                rtt_ms = (time.perf_counter() - t0) * 1000.0
                return {
                    "http_status": http_status,
                    "rtt_ms": round(rtt_ms, 2),
                    "uplink_kb": round(uplink_kb, 2),
                    "parsed_ok": False,
                    "raw_skill_id": "hold_and_idle",
                    "confidence": 0.0,
                    "reason": "",
                    "error": f"{type(exc).__name__}: {exc}",
                }
        finally:
            self._inflight_lock.release()


def run_calibrate_gripper(seconds: float, held_min: float, held_max: float) -> int:
    """Zero-motion 2 Hz gripper position monitor for calibrating object-held thresholds."""
    import rospy
    from astribot_msgs.msg import RobotJointState

    if not rospy.core.is_initialized():
        rospy.init_node("qwen_rua_gripper_calib", anonymous=True, disable_signals=True)

    print(
        f"[CALIBRATE] Streaming gripper joint_space_states for {seconds:.1f}s "
        f"(current band: [{held_min}, {held_max}], 0 motion)..."
    )
    t_end = time.time() + seconds
    while time.time() < t_end:
        lg = rg = None
        try:
            st_l = rospy.wait_for_message("/astribot_gripper_left/joint_space_states", RobotJointState, timeout=1.0)
            lg = float(st_l.position[0]) if st_l.position else None
        except Exception:
            pass
        try:
            st_r = rospy.wait_for_message("/astribot_gripper_right/joint_space_states", RobotJointState, timeout=1.0)
            rg = float(st_r.position[0]) if st_r.position else None
        except Exception:
            pass
        print(
            f"  left_gripper={lg} (held={is_object_held(lg, held_min, held_max)}) | "
            f"right_gripper={rg} (held={is_object_held(rg, held_min, held_max)})"
        )
        time.sleep(0.5)
    return 0


def main() -> int:
    tools_root = Path(__file__).resolve().parent.parent
    default_out = tools_root / "artifacts" / "runs" / "qwen_rua_shadow" / "shadow_decisions.jsonl"

    parser = argparse.ArgumentParser(description="Run Qwen RUA -> Astribot S1 SDK primitive bridge.")
    parser.add_argument(
        "--mode",
        choices=("shadow", "execute", "calibrate-gripper"),
        default="shadow",
        help="shadow=0-motion VLM+guard dry-run; execute=live robot SDK; calibrate-gripper=0-motion gripper monitor",
    )
    parser.add_argument("--confirm-real-robot", action="store_true", help="Required safety flag for --mode execute")
    parser.add_argument("--instruction", type=str, default="Check the workspace and hold safely if no target.")
    parser.add_argument("--steps", type=int, default=1, help="Number of RUA decision steps")
    parser.add_argument("--interval", type=float, default=1.0, help="Seconds between steps")
    parser.add_argument("--seconds", type=float, default=10.0, help="Duration for calibrate-gripper mode")
    parser.add_argument("--timeout", type=float, default=30.0, help="Cloud VLM HTTP timeout in seconds")
    parser.add_argument("--held-min", type=float, default=15.0, help="Gripper position lower bound for object_held")
    parser.add_argument("--held-max", type=float, default=85.0, help="Gripper position upper bound for object_held")
    parser.add_argument("--allow-blind-switch", action="store_true", help="Disable object-held guard (B2 ablation)")
    parser.add_argument(
        "--cam-topic",
        type=str,
        default="/astribot_camera/head_rgbd/color_compress/compressed",
        help="Compressed camera ROS topic",
    )
    parser.add_argument("--out", type=Path, default=default_out, help="JSONL log file path")
    args = parser.parse_args()

    if args.mode == "calibrate-gripper":
        return run_calibrate_gripper(args.seconds, args.held_min, args.held_max)

    if args.mode == "execute" and not args.confirm_real_robot:
        print(
            "[SAFETY BLOCK] --mode execute requires --confirm-real-robot "
            "(ensure robot is powered on, brakes released, WebUI in Terminal mode, and E-stop held).",
            file=sys.stderr,
        )
        return 2

    base_url = os.environ.get("VLM_BASE_URL", "")
    model = os.environ.get("VLM_MODEL", "")
    api_key = os.environ.get("VLM_API_KEY", "")
    if not (base_url and model and api_key):
        print("[ERROR] Missing VLM_BASE_URL / VLM_MODEL / VLM_API_KEY (source env_qwen_sdk.sh first).", file=sys.stderr)
        return 2

    dry_run = args.mode != "execute"
    executor = S1PrimitiveExecutor(dry_run=dry_run)
    vlm = SingleSlotVLMClient(base_url=base_url, api_key=api_key, model=model, timeout_s=args.timeout)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    had_error = False
    for step_idx in range(1, args.steps + 1):
        snap = read_live_snapshot(cam_topic=args.cam_topic, timeout_s=5.0)
        left_held = is_object_held(snap.left_gripper_pos, args.held_min, args.held_max)
        right_held = is_object_held(snap.right_gripper_pos, args.held_min, args.held_max)

        vlm_res = vlm.query_skill(
            jpeg_bytes=snap.jpeg_bytes,
            instruction=args.instruction,
            left_g=snap.left_gripper_pos,
            right_g=snap.right_gripper_pos,
            left_held=left_held,
            right_held=right_held,
        )
        safe_skill, guard_triggered, guard_note = apply_object_held_guard(
            skill_id=vlm_res["raw_skill_id"],
            left_held=left_held,
            right_held=right_held,
            allow_blind_switch=args.allow_blind_switch,
        )
        exec_res = executor.execute(safe_skill)

        record = {
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "mode": args.mode,
            "dry_run": dry_run,
            "step": step_idx,
            "instruction": args.instruction,
            "cam_topic": args.cam_topic,
            "jpeg_bytes": len(snap.jpeg_bytes),
            "left_gripper_pos": snap.left_gripper_pos,
            "right_gripper_pos": snap.right_gripper_pos,
            "left_object_held": left_held,
            "right_object_held": right_held,
            "vlm_model": model,
            "http_status": vlm_res["http_status"],
            "rtt_ms": vlm_res["rtt_ms"],
            "uplink_kb": vlm_res["uplink_kb"],
            "parsed_ok": vlm_res["parsed_ok"],
            "raw_skill_id": vlm_res["raw_skill_id"],
            "guarded_skill_id": safe_skill,
            "guard_triggered": guard_triggered,
            "guard_note": guard_note,
            "confidence": vlm_res["confidence"],
            "reason": vlm_res["reason"],
            "error": vlm_res["error"],
            "dispatch": exec_res,
        }
        with args.out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        print(
            f"[STEP {step_idx}/{args.steps}] mode={args.mode} dry_run={dry_run} "
            f"cam={len(snap.jpeg_bytes)}B grippers=({snap.left_gripper_pos}, {snap.right_gripper_pos}) "
            f"status={vlm_res['http_status']} rtt={vlm_res['rtt_ms']}ms "
            f"raw_skill={vlm_res['raw_skill_id']} -> final_skill={safe_skill} "
            f"(guard={guard_triggered})"
        )
        print(f"  reason: {vlm_res['reason']}")
        if vlm_res["error"]:
            print(f"  error: {vlm_res['error']}", file=sys.stderr)
            had_error = True
        if step_idx < args.steps:
            time.sleep(args.interval)

    print(f"[LOGGED] {args.out}")
    return 1 if had_error else 0


if __name__ == "__main__":
    sys.exit(main())
