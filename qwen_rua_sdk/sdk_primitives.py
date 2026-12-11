#!/usr/bin/env python3
"""Safe Astribot S1 SDK motion primitives and read-only ROS snapshot helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

# Workspace safety bounds in robot chassis frame (meters)
X_BOUNDS = (0.15, 0.65)
Y_BOUNDS = (-0.55, 0.55)
Z_BOUNDS = (0.75, 1.45)

SKILL_CATALOG: Dict[str, str] = {
    "hold_and_idle": "Keep current pose with zero motion (safe wait / no target).",
    "move_to_home": "Move arms and torso back to the robot home pose (blocked if holding object unless blind-switch).",
    "right_arm_ready": "Move right arm to safe tabletop ready pose [0.40, -0.25, 1.05].",
    "left_arm_ready": "Move left arm to safe tabletop ready pose [0.40, 0.25, 1.05].",
    "right_arm_lift": "Lift right arm +0.10 m along Z from its current Cartesian pose.",
    "right_arm_shift_left": "Shift right arm +0.08 m along Y from its current Cartesian pose.",
    "right_arm_shift_right": "Shift right arm -0.08 m along Y from its current Cartesian pose.",
    "right_gripper_close": "Close right gripper gently (max_force=25 N) to grasp.",
    "right_gripper_open": "Open right gripper to release (blocked if object held unless blind-switch).",
    "left_gripper_close": "Close left gripper gently (max_force=25 N) to grasp.",
    "left_gripper_open": "Open left gripper to release (blocked if object held unless blind-switch).",
    "emergency_stop": "Immediately stop all robot motion via stop_robot().",
}


@dataclass
class LiveSnapshot:
    jpeg_bytes: bytes
    jpeg_format: str
    left_gripper_pos: Optional[float]
    right_gripper_pos: Optional[float]
    left_arm_pose: Optional[List[float]]
    right_arm_pose: Optional[List[float]]


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def clamp_cartesian_pose(pose: List[float]) -> List[float]:
    """Clamp [x, y, z, qx, qy, qz, qw] position to safe workspace bounds."""
    if len(pose) != 7:
        raise ValueError(f"Expected 7D pose [x,y,z,qx,qy,qz,qw], got len={len(pose)}")
    return [
        _clamp(pose[0], *X_BOUNDS),
        _clamp(pose[1], *Y_BOUNDS),
        _clamp(pose[2], *Z_BOUNDS),
        float(pose[3]),
        float(pose[4]),
        float(pose[5]),
        float(pose[6]),
    ]


def is_object_held(
    gripper_pos: Optional[float],
    held_min: float = 15.0,
    held_max: float = 85.0,
) -> bool:
    """Return True when gripper position lies strictly in the object-held band (0=open, 100=closed)."""
    if gripper_pos is None:
        return False
    return held_min <= float(gripper_pos) <= held_max


def _try_extract_pose(msg: Any) -> Optional[List[float]]:
    """Best-effort extraction of 7D pose from an endpoint state message."""
    for attr in ("pose", "position"):
        val = getattr(msg, attr, None)
        if isinstance(val, (list, tuple)) and len(val) >= 7:
            return [float(x) for x in val[:7]]
    p = getattr(msg, "pose", None)
    pos = getattr(p, "position", None)
    ori = getattr(p, "orientation", None)
    if pos is not None and ori is not None:
        return [
            float(pos.x),
            float(pos.y),
            float(pos.z),
            float(ori.x),
            float(ori.y),
            float(ori.z),
            float(ori.w),
        ]
    return None


def read_live_snapshot(
    cam_topic: str = "/astribot_camera/head_rgbd/color_compress/compressed",
    timeout_s: float = 5.0,
) -> LiveSnapshot:
    """Read camera JPEG + gripper states (+ optional endpoint pose) with zero robot motion."""
    import rospy
    from astribot_msgs.msg import RobotJointState
    from sensor_msgs.msg import CompressedImage

    if not rospy.core.is_initialized():
        rospy.init_node("qwen_rua_sdk_bridge", anonymous=True, disable_signals=True)

    img_msg = rospy.wait_for_message(cam_topic, CompressedImage, timeout=timeout_s)

    left_g: Optional[float] = None
    right_g: Optional[float] = None
    try:
        st_l = rospy.wait_for_message(
            "/astribot_gripper_left/joint_space_states", RobotJointState, timeout=1.5
        )
        if getattr(st_l, "position", None):
            left_g = float(st_l.position[0])
    except Exception:
        pass
    try:
        st_r = rospy.wait_for_message(
            "/astribot_gripper_right/joint_space_states", RobotJointState, timeout=1.5
        )
        if getattr(st_r, "position", None):
            right_g = float(st_r.position[0])
    except Exception:
        pass

    left_pose: Optional[List[float]] = None
    right_pose: Optional[List[float]] = None
    for topic_name, target in (
        ("/astribot_arm_left/endpoint_current_states", "left"),
        ("/astribot_arm_right/endpoint_current_states", "right"),
    ):
        try:
            any_msg = rospy.wait_for_message(topic_name, rospy.AnyMsg, timeout=0.5)
            # Only deserialize if type header matches a known pose/joint type; otherwise skip cleanly
            msg_type = any_msg._connection_header.get("type", "")
            if msg_type == "geometry_msgs/PoseStamped":
                from geometry_msgs.msg import PoseStamped

                typed = PoseStamped().deserialize(any_msg._buff)
                extracted = _try_extract_pose(typed)
            elif msg_type == "astribot_msgs/RobotCartesianState":
                from astribot_msgs.msg import RobotCartesianState

                typed = RobotCartesianState().deserialize(any_msg._buff)
                extracted = _try_extract_pose(typed)
            else:
                extracted = None
            if extracted is not None:
                if target == "left":
                    left_pose = extracted
                else:
                    right_pose = extracted
        except Exception:
            pass

    return LiveSnapshot(
        jpeg_bytes=bytes(img_msg.data),
        jpeg_format=str(img_msg.format),
        left_gripper_pos=left_g,
        right_gripper_pos=right_g,
        left_arm_pose=left_pose,
        right_arm_pose=right_pose,
    )


def apply_object_held_guard(
    skill_id: str,
    left_held: bool,
    right_held: bool,
    allow_blind_switch: bool = False,
) -> Tuple[str, bool, str]:
    """Protect held objects from blind drop/reset during mid-grasp transitions."""
    if skill_id not in SKILL_CATALOG:
        return "hold_and_idle", True, f"unknown skill '{skill_id}' -> hold_and_idle"

    if allow_blind_switch:
        return skill_id, False, "blind_switch_allowed"

    if (left_held or right_held) and skill_id == "move_to_home":
        return (
            "right_arm_lift",
            True,
            "object_held_guard: substituted move_to_home -> right_arm_lift (keep gripper closed)",
        )
    if right_held and skill_id == "right_gripper_open":
        return (
            "right_arm_lift",
            True,
            "object_held_guard: blocked blind right_gripper_open -> right_arm_lift",
        )
    if left_held and skill_id == "left_gripper_open":
        return (
            "hold_and_idle",
            True,
            "object_held_guard: blocked blind left_gripper_open -> hold_and_idle",
        )
    return skill_id, False, "ok"


class S1PrimitiveExecutor:
    """Dispatches Hard Skill-IDs to Astribot SDK primitives (dry_run=True by default)."""

    def __init__(self, dry_run: bool = True, max_gripper_force: float = 25.0) -> None:
        self.dry_run = dry_run
        self.max_gripper_force = float(max_gripper_force)
        self._client: Any = None
        if not self.dry_run:
            from core.astribot_api.astribot_client import Astribot

            self._client = Astribot()

    def _get_current_arm_pose(self, arm_name: str, fallback: List[float]) -> List[float]:
        if self._client is None:
            return list(fallback)
        poses = self._client.get_current_cartesian_pose(names=[arm_name])
        if poses and len(poses[0]) >= 7:
            return [float(x) for x in poses[0][:7]]
        return list(fallback)

    def execute(self, skill_id: str) -> Dict[str, Any]:
        if skill_id not in SKILL_CATALOG:
            raise ValueError(f"Unsupported skill_id: {skill_id}")

        if self.dry_run:
            return {
                "executed": False,
                "dry_run": True,
                "skill_id": skill_id,
                "detail": f"[DRY-RUN] would run SDK primitive '{skill_id}'",
            }

        c = self._client
        if skill_id == "hold_and_idle":
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "no-op idle"}

        if skill_id == "emergency_stop":
            c.stop_robot()
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "stop_robot()"}

        if skill_id == "move_to_home":
            c.move_to_home(duration=4.0, use_wbc=False)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "move_to_home(4.0s)"}

        if skill_id == "right_arm_ready":
            target = clamp_cartesian_pose([0.40, -0.25, 1.05, 0.0, 0.0, 0.707, 0.707])
            c.move_cartesian_pose([c.arm_right_name], [target], duration=3.5, use_wbc=True)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "target": target}

        if skill_id == "left_arm_ready":
            target = clamp_cartesian_pose([0.40, 0.25, 1.05, 0.0, 0.0, 0.707, 0.707])
            c.move_cartesian_pose([c.arm_left_name], [target], duration=3.5, use_wbc=True)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "target": target}

        if skill_id in ("right_arm_lift", "right_arm_shift_left", "right_arm_shift_right"):
            cur = self._get_current_arm_pose(c.arm_right_name, [0.40, -0.25, 1.05, 0.0, 0.0, 0.707, 0.707])
            if skill_id == "right_arm_lift":
                cur[2] += 0.10
            elif skill_id == "right_arm_shift_left":
                cur[1] += 0.08
            else:
                cur[1] -= 0.08
            target = clamp_cartesian_pose(cur)
            c.move_cartesian_pose([c.arm_right_name], [target], duration=3.0, use_wbc=True)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "target": target}

        if skill_id == "right_gripper_close":
            c.set_effector_max_force([c.effector_right_name], [self.max_gripper_force])
            c.close_effector(names=[c.effector_right_name], duration=1.2)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "closed right gripper"}

        if skill_id == "right_gripper_open":
            c.open_effector(names=[c.effector_right_name], duration=1.2)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "opened right gripper"}

        if skill_id == "left_gripper_close":
            c.set_effector_max_force([c.effector_left_name], [self.max_gripper_force])
            c.close_effector(names=[c.effector_left_name], duration=1.2)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "closed left gripper"}

        if skill_id == "left_gripper_open":
            c.open_effector(names=[c.effector_left_name], duration=1.2)
            return {"executed": True, "dry_run": False, "skill_id": skill_id, "detail": "opened left gripper"}

        raise ValueError(f"Unhandled skill_id: {skill_id}")
