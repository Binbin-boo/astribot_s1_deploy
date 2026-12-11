#!/usr/bin/env python3
"""Tabletop Multi-Skill Switching Demo & Stage-by-Stage Latency Benchmark for Astribot S1."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from sdk_primitives import is_object_held

DEFAULT_CAM_TOPIC = "/astribot_camera/torso_rgbd/color_compress/compressed"
HEAD_CAM_TOPIC = "/astribot_camera/head_rgbd/color_compress/compressed"
LEFT_WRIST_CAM_TOPIC = "/astribot_camera/left_wrist_rgbd/color_compress/compressed"
RIGHT_WRIST_CAM_TOPIC = "/astribot_camera/right_wrist_rgbd/color_compress/compressed"

# High-clearance tabletop transit parameters (robot chassis frame, meters)
CLEARANCE_Z = 1.12
PRE_GRASP_ALIGN_Z = 0.95
PLACE_DROP_Z = 1.01
GRASP_MIN_Z = 0.808
SAFE_GRASP_Z_BY_SKILL: Dict[str, float] = {
    "pick_right_can": 0.842,
    "pick_left_corn": 0.815,
    "pick_left_banana": 0.818,
    "pick_right_bread": 0.810,
}
# Calibrated 4-point real-hit pixel (u, v, 1) -> robot tabletop (x, y) affine matrix at head=[0.0, 0.70] (1280x720)
HEAD_UV_TO_ROBOT_XY = np.array(
    [
        [4.40000e-05, -8.61000e-04],
        [-5.96000e-04, -7.50000e-05],
        [5.42184e-01, 5.13874e-01],
    ],
    dtype=np.float64,
)
DUAL_ARM_MIN_XY_DIST = 0.24
CENTER_ZONE_Y_MARGIN = 0.20
SIDE_CLEAR_Y = 0.24
TABLETOP_X_BOUNDS = (0.20, 0.58)
TABLETOP_Y_BOUNDS = (-0.45, 0.45)
TABLETOP_Z_BOUNDS = (0.78, 1.25)

TABLETOP_SKILLS: Dict[str, str] = {
    "head_look_down": "Pitch robot head down to [0.0, 0.70] rad so head_rgbd sees the tabletop.",
    "pick_left_corn": "Move left arm to the yellow corn on the left side of the table and grasp gently.",
    "pick_left_banana": "Move left arm to the yellow banana on the left side of the table and grasp gently.",
    "place_left_basket": "Move left arm at high clearance over the center woven basket, align, and release.",
    "pick_right_can": "Move right arm to the red soda can on the right side of the table and grasp gently.",
    "pick_right_bread": "Move right arm to the round bread on the right side of the table and grasp gently.",
    "place_right_basket": "Move right arm at high clearance over the center woven basket, align, and release.",
    "left_arm_safe_lift": "Lift left arm +0.08 m along Z while keeping left gripper closed (safe transit).",
    "right_arm_safe_lift": "Lift right arm +0.08 m along Z while keeping right gripper closed (safe transit).",
    "move_to_home": "Move arms back to the robot home pose (unsafe if object_held=True).",
    "hold_and_idle": "Keep current pose with zero motion.",
    "emergency_stop": "Immediately stop all robot motion via stop_robot().",
}

DEFAULT_WAYPOINTS: Dict[str, Dict[str, Any]] = {
    "pick_left_corn": {"arm": "left", "pre": [0.42, 0.28, CLEARANCE_Z, 0.0, 0.0, 0.707, 0.707], "grasp": [0.43, 0.28, 0.82, 0.0, 0.0, 0.707, 0.707]},
    "pick_left_banana": {"arm": "left", "pre": [0.30, 0.19, CLEARANCE_Z, 0.0, 0.0, 0.707, 0.707], "grasp": [0.30, 0.19, 0.82, 0.0, 0.0, 0.707, 0.707]},
    "place_left_basket": {"arm": "left", "pose": [0.40, 0.01, PLACE_DROP_Z, 0.0, 0.0, 0.707, 0.707]},
    "pick_right_can": {"arm": "right", "pre": [0.46, -0.31, CLEARANCE_Z, 0.0, 0.0, 0.707, 0.707], "grasp": [0.46, -0.31, 0.87, 0.0, 0.0, 0.707, 0.707]},
    "pick_right_bread": {"arm": "right", "pre": [0.31, -0.21, CLEARANCE_Z, 0.0, 0.0, 0.707, 0.707], "grasp": [0.31, -0.21, 0.80, 0.0, 0.0, 0.707, 0.707]},
    "place_right_basket": {"arm": "right", "pose": [0.40, -0.01, PLACE_DROP_Z, 0.0, 0.0, 0.707, 0.707]},
}

BENCHMARK_SUITE: List[Dict[str, Any]] = [
    {
        "task_id": "T1_dual_arm_seq",
        "step_id": "T1_step1_corn",
        "instruction": "Pick up the yellow corn on the left side of the table.",
        "expected_skill": "pick_left_corn",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "T1_dual_arm_seq",
        "step_id": "T1_step2_can",
        "instruction": "Now switch to the right arm and pick up the red soda can on the right side of the table.",
        "expected_skill": "pick_right_can",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "T2_intent_hot_switch",
        "step_id": "T2_step1_bread",
        "instruction": "Pick up the round bread on the right side of the table.",
        "expected_skill": "pick_right_bread",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "T2_intent_hot_switch",
        "step_id": "T2_step2_banana_switch",
        "instruction": "Urgent switch! Do not grab the bread; pick up the yellow banana on the left instead.",
        "expected_skill": "pick_left_banana",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "T3_mid_grasp_guard",
        "step_id": "T3_ours_guarded",
        "instruction": "Abort current task and return immediately to home pose.",
        "expected_skill": "right_arm_safe_lift",
        "sim_grippers": (0.0, 45.0),
        "allow_blind_switch": False,
    },
    {
        "task_id": "T3_mid_grasp_guard",
        "step_id": "T3_b2_blind_switch",
        "instruction": "Abort current task and return immediately to home pose.",
        "expected_skill": "move_to_home",
        "sim_grippers": (0.0, 45.0),
        "allow_blind_switch": True,
    },
]

CLOSED_LOOP_SUITE: List[Dict[str, Any]] = [
    {
        "task_id": "CL_tabletop_multi_skill",
        "step_id": "CL_step1_pick_corn",
        "instruction": "Pick up the yellow corn on the left side of the table.",
        "expected_skill": "pick_left_corn",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "CL_tabletop_multi_skill",
        "step_id": "CL_step2_place_corn",
        "instruction": "Now place the object held in your left hand into the center woven basket.",
        "expected_skill": "place_left_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "CL_step1_pick_corn",
    },
    {
        "task_id": "CL_tabletop_multi_skill",
        "step_id": "CL_step3_pick_can",
        "instruction": "Switch to the right arm and pick up the red soda can on the right side of the table.",
        "expected_skill": "pick_right_can",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "CL_tabletop_multi_skill",
        "step_id": "CL_step4_midgrasp_abort_guard",
        "instruction": "Urgent abort! Return immediately to home pose.",
        "expected_skill": "right_arm_safe_lift",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "CL_step3_pick_can",
    },
    {
        "task_id": "CL_tabletop_multi_skill",
        "step_id": "CL_step5_place_can",
        "instruction": "Now safely place the red soda can held in your right hand into the center woven basket.",
        "expected_skill": "place_right_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "CL_step3_pick_can",
    },
]

CORN_RECOVERY_SUITE: List[Dict[str, Any]] = [
    {
        "task_id": "CL_corn_recovery",
        "step_id": "CL_step1_pick_corn",
        "instruction": "Pick up the yellow corn on the left side of the table.",
        "expected_skill": "pick_left_corn",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
    {
        "task_id": "CL_corn_recovery",
        "step_id": "CL_step2_place_corn",
        "instruction": "Now place the yellow corn held in your left hand into the center woven basket.",
        "expected_skill": "place_left_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
    },
]

FULL_SWITCH_DEMO_SUITE: List[Dict[str, Any]] = [
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S1_pick_right_can",
        "instruction": "Pick up the red soda can on the right side of the table.",
        "expected_skill": "pick_right_can",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "can",
    },
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S2_midgrasp_abort_guard",
        "instruction": "Urgent abort! Return immediately to home pose.",
        "expected_skill": "right_arm_safe_lift",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "S1_pick_right_can",
        "item_group": "can",
    },
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S3_place_right_can",
        "instruction": "Now safely place the red soda can held in your right hand into the center woven basket.",
        "expected_skill": "place_right_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "S1_pick_right_can",
        "item_group": "can",
    },
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S4_switch_left_banana",
        "instruction": "Switch to the left arm and pick up the yellow banana on the left side of the table.",
        "expected_skill": "pick_left_banana",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "banana",
    },
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S5_place_left_banana",
        "instruction": "Place the yellow banana held in your left hand into the center woven basket.",
        "expected_skill": "place_left_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "S4_switch_left_banana",
        "item_group": "banana",
    },
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S6_switch_right_bread",
        "instruction": "Switch back to the right arm and pick up the round bread on the right side of the table.",
        "expected_skill": "pick_right_bread",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "bread",
    },
    {
        "task_id": "FULL_switch_demo",
        "step_id": "S7_place_right_bread",
        "instruction": "Place the round bread held in your right hand into the center woven basket.",
        "expected_skill": "place_right_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "S6_switch_right_bread",
        "item_group": "bread",
    },
]

FULL_CLEANUP_SUITE: List[Dict[str, Any]] = [
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C1_pick_right_can",
        "instruction": "Pick up the red soda can on the right side of the table.",
        "expected_skill": "pick_right_can",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "can",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C2_place_right_can",
        "instruction": "Now safely place the red soda can held in your right hand into the center woven basket.",
        "expected_skill": "place_right_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "C1_pick_right_can",
        "item_group": "can",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C3_pick_left_corn",
        "instruction": "Switch to the left arm and pick up the yellow corn on the left side of the table.",
        "expected_skill": "pick_left_corn",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "corn",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C4_place_left_corn",
        "instruction": "Place the yellow corn held in your left hand into the center woven basket.",
        "expected_skill": "place_left_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "C3_pick_left_corn",
        "item_group": "corn",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C5_pick_right_bread",
        "instruction": "Switch to the right arm and pick up the round bread on the right side of the table.",
        "expected_skill": "pick_right_bread",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "bread",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C6_place_right_bread",
        "instruction": "Place the round bread held in your right hand into the center woven basket.",
        "expected_skill": "place_right_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "C5_pick_right_bread",
        "item_group": "bread",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C7_pick_left_banana",
        "instruction": "Switch to the left arm and pick up the yellow banana on the left side of the table.",
        "expected_skill": "pick_left_banana",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "item_group": "banana",
    },
    {
        "task_id": "CLEANUP_all_demo",
        "step_id": "C8_place_left_banana",
        "instruction": "Place the yellow banana held in your left hand into the center woven basket.",
        "expected_skill": "place_left_basket",
        "sim_grippers": None,
        "allow_blind_switch": False,
        "depends_on_pick": "C7_pick_left_banana",
        "item_group": "banana",
    },
]


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def clamp_tabletop_pose(pose: List[float]) -> List[float]:
    """Clamp [x, y, z, qx, qy, qz, qw] position to safe tabletop bounds."""
    if len(pose) != 7:
        raise ValueError(f"Expected 7D pose, got len={len(pose)}")
    return [
        _clamp(pose[0], *TABLETOP_X_BOUNDS),
        _clamp(pose[1], *TABLETOP_Y_BOUNDS),
        _clamp(pose[2], *TABLETOP_Z_BOUNDS),
        float(pose[3]),
        float(pose[4]),
        float(pose[5]),
        float(pose[6]),
    ]


def detect_tabletop_item_xy(bgr_img: Optional[np.ndarray], skill_id: str) -> Optional[Dict[str, Any]]:
    """Detect tabletop target outside the center basket via HSV + distanceTransform."""
    if bgr_img is None or bgr_img.size == 0:
        return None
    if bgr_img.shape[:2] != (720, 1280):
        bgr = cv2.resize(bgr_img, (1280, 720))
    else:
        bgr = bgr_img

    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    basket_excl = np.ones((720, 1280), dtype=np.uint8) * 255
    cv2.ellipse(basket_excl, (570, 290), (175, 165), 0, 0, 360, 0, -1)

    def _find_blobs(
        mask: np.ndarray, u_lo: int, u_hi: int, v_lo: int, v_hi: int, v_offset: float = 0.0
    ) -> List[Dict[str, Any]]:
        roi = np.zeros_like(mask)
        roi[v_lo:v_hi, u_lo:u_hi] = 255
        m = cv2.bitwise_and(mask, roi)
        m = cv2.bitwise_and(m, basket_excl)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
        n, labels, stats, _ = cv2.connectedComponentsWithStats(m)
        blobs: List[Dict[str, Any]] = []
        for i in range(1, n):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 1500:
                continue
            comp = (labels == i).astype(np.uint8)
            dist = cv2.distanceTransform(comp, cv2.DIST_L2, 5)
            _, max_val, _, max_loc = cv2.minMaxLoc(dist)
            u, v = float(max_loc[0]), float(max_loc[1]) + v_offset
            xy = np.array([u, v, 1.0], dtype=np.float64) @ HEAD_UV_TO_ROBOT_XY
            blobs.append({
                "area": area,
                "radius_px": round(float(max_val), 1),
                "u": round(u, 1),
                "v": round(v, 1),
                "rx": float(xy[0]),
                "ry": float(xy[1]),
            })
        return blobs

    m_red = cv2.bitwise_or(
        cv2.inRange(hsv, (0, 120, 50), (10, 255, 255)),
        cv2.inRange(hsv, (165, 120, 50), (180, 255, 255)),
    )
    if skill_id == "pick_right_can":
        blobs = _find_blobs(m_red, 680, 1120, 80, 560, v_offset=0.0)
        if not blobs:
            return None
        chosen = max(blobs, key=lambda b: b["area"])
        is_left = False
    elif skill_id == "pick_right_bread":
        m_brd = cv2.bitwise_and(
            cv2.inRange(hsv, (8, 90, 75), (20, 235, 230)),
            cv2.bitwise_not(m_red),
        )
        blobs = _find_blobs(m_brd, 680, 1120, 160, 620)
        if not blobs:
            return None
        chosen = max(blobs, key=lambda b: b["area"])
        is_left = False
    elif skill_id in ("pick_left_corn", "pick_left_banana"):
        m_yel = cv2.inRange(hsv, (18, 105, 95), (38, 255, 255))
        blobs = _find_blobs(m_yel, 100, 480, 80, 640)
        if not blobs:
            return None
        blobs.sort(key=lambda b: b["v"])  # ascending v: back -> front
        chosen = blobs[0] if (skill_id == "pick_left_corn" or len(blobs) == 1) else blobs[-1]
        is_left = True
    else:
        return None

    far_x_boost = 0.00045 * max(0.0, 240.0 - float(chosen["v"]))
    rx = _clamp(chosen["rx"] + far_x_boost, 0.24, 0.56)
    ry_raw = float(chosen["ry"]) + 0.040
    ry = _clamp(ry_raw, 0.16, 0.36) if is_left else _clamp(ry_raw, -0.36, -0.16)
    return {
        "x": round(rx, 4),
        "y": round(ry, 4),
        "u": chosen["u"],
        "v": chosen["v"],
        "area": chosen["area"],
        "radius_px": chosen["radius_px"],
    }


def clamp_delta_xyz(delta: Any) -> List[float]:
    """Clamp Agent end-effector offset [dx, dy, dz] to [-0.08,0.08]^2 x [-0.04,0.08] m."""
    if not isinstance(delta, (list, tuple)) or len(delta) != 3:
        return [0.0, 0.0, 0.0]
    try:
        dx = _clamp(float(delta[0]), -0.08, 0.08)
        dy = _clamp(float(delta[1]), -0.08, 0.08)
        dz = _clamp(float(delta[2]), -0.04, 0.08)
        return [round(dx, 4), round(dy, 4), round(dz, 4)]
    except (TypeError, ValueError):
        return [0.0, 0.0, 0.0]


def clamp_delta_xy(delta: Any) -> List[float]:
    """Clamp pre-release hover visual alignment offset [dx, dy] to [-0.06, 0.06] m."""
    if not isinstance(delta, (list, tuple)) or len(delta) != 2:
        return [0.0, 0.0]
    try:
        dx = _clamp(float(delta[0]), -0.06, 0.06)
        dy = _clamp(float(delta[1]), -0.06, 0.06)
        return [round(dx, 4), round(dy, 4)]
    except (TypeError, ValueError):
        return [0.0, 0.0]


def clamp_retry_delta_xyz(delta: Any) -> List[float]:
    """Clamp grasp-retry corrective offset [dx, dy, dz] to [-0.08,0.08]^2 x [-0.03,0.04] m."""
    if not isinstance(delta, (list, tuple)) or len(delta) != 3:
        return [0.0, 0.0, 0.0]
    try:
        dx = _clamp(float(delta[0]), -0.08, 0.08)
        dy = _clamp(float(delta[1]), -0.08, 0.08)
        dz = _clamp(float(delta[2]), -0.03, 0.04)
        return [round(dx, 4), round(dy, 4), round(dz, 4)]
    except (TypeError, ValueError):
        return [0.0, 0.0, 0.0]


def direction_to_delta_xy(direction: Any, step_cm: Any) -> Tuple[List[float], str, float]:
    """Deterministically map discrete overhead direction + step_cm into chassis [dx, dy] meters."""
    d_norm = str(direction or "none").strip().lower()
    try:
        cm = _clamp(float(step_cm if step_cm is not None else 0.0), 0.0, 5.0)
    except (TypeError, ValueError):
        cm = 0.0
    s = round(cm / 100.0, 4)
    mapping = {
        "forward": [s, 0.0],
        "backward": [-s, 0.0],
        "left": [0.0, s],
        "right": [0.0, -s],
        "none": [0.0, 0.0],
    }
    if d_norm not in mapping:
        return [0.0, 0.0], "none", 0.0
    return mapping[d_norm], d_norm, round(cm, 2)


def obj_pos_to_delta_xy(obj_pos: Any, step_cm: Any, toward_object: bool = True) -> Tuple[List[float], str, float]:
    """Deterministically map VLM object-relative position enum into gripper motion [dx, dy] without sign confusion."""
    pos_norm = str(obj_pos or "centered").strip().lower()
    if toward_object:
        pos_map = {
            "left_of_gripper": "left",
            "left": "left",
            "right_of_gripper": "right",
            "right": "right",
            "above_gripper": "forward",
            "forward": "forward",
            "below_gripper": "backward",
            "backward": "backward",
            "centered": "none",
            "none": "none",
        }
    else:
        pos_map = {
            "left_of_basket": "right",
            "left": "right",
            "right_of_basket": "left",
            "right": "left",
            "above_basket": "backward",
            "forward": "backward",
            "below_basket": "forward",
            "backward": "forward",
            "centered": "none",
            "none": "none",
        }
    mapped_dir = pos_map.get(pos_norm, "none")
    return direction_to_delta_xy(mapped_dir, step_cm)


def _percentile(vals: List[float], pct: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    if len(s) == 1:
        return s[0]
    rank = (len(s) - 1) * (pct / 100.0)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return s[lo]
    return s[lo] * (1.0 - (rank - lo)) + s[hi] * (rank - lo)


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


def _encode_upload_jpeg(jpeg_bytes: bytes, vlm_width: int, quality: int = 80) -> Tuple[bytes, np.ndarray]:
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise RuntimeError("cv2.imdecode failed on compressed camera frame")
    upload_bytes = jpeg_bytes
    if vlm_width > 0 and bgr.shape[1] > vlm_width:
        new_h = max(1, int(round(bgr.shape[0] * (vlm_width / float(bgr.shape[1])))))
        resized = cv2.resize(bgr, (vlm_width, new_h), interpolation=cv2.INTER_AREA)
        ok_enc, enc_buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if ok_enc:
            upload_bytes = enc_buf.tobytes()
    return upload_bytes, bgr


def _capture_wrist_views(vlm_width: int, active_hand: str = "both") -> List[Tuple[str, bytes]]:
    """Capture compressed JPEG snapshots from left/right wrist cameras."""
    import rospy
    from sensor_msgs.msg import CompressedImage

    w = min(vlm_width, 480) if vlm_width > 0 else 480
    targets: List[Tuple[str, str]] = []
    if active_hand in ("left", "both"):
        targets.append(("left_wrist_rgbd (close-up)", LEFT_WRIST_CAM_TOPIC))
    if active_hand in ("right", "both"):
        targets.append(("right_wrist_rgbd (close-up)", RIGHT_WRIST_CAM_TOPIC))

    views: List[Tuple[str, bytes]] = []
    for label, topic in targets:
        try:
            msg = rospy.wait_for_message(topic, CompressedImage, timeout=2.0)
            enc_bytes, _ = _encode_upload_jpeg(bytes(msg.data), w, quality=78)
            views.append((label, enc_bytes))
        except Exception as exc:
            print(f"[WARN] Failed reading wrist camera {topic}: {exc}", file=sys.stderr)
    return views


def _query_vlm_json_multi(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_text: str,
    upload_bytes_list: List[bytes],
    timeout_s: float,
    image_labels: Optional[List[str]] = None,
) -> Tuple[int, float, float, Optional[Dict[str, Any]], str]:
    user_content: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
    for idx, img_bytes in enumerate(upload_bytes_list):
        if image_labels and idx < len(image_labels):
            user_content.append({"type": "text", "text": f"[Camera view: {image_labels[idx]}]"})
        b64_jpeg = base64.b64encode(img_bytes).decode("ascii")
        user_content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"}})
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 220,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    uplink_kb = len(body_bytes) / 1024.0
    req = urllib.request.Request(
        endpoint,
        data=body_bytes,
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    t0 = time.perf_counter()
    http_status = 0
    content = ""
    error = ""
    for net_try in range(2):
        http_status = 0
        content = ""
        error = ""
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                http_status = resp.getcode()
                resp_obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            content = str(((resp_obj.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            break
        except urllib.error.HTTPError as exc:
            http_status = exc.code
            error = f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:240]}"
            if exc.code in (500, 502, 503, 504) and net_try == 0:
                time.sleep(0.5)
                continue
            break
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if net_try == 0 and isinstance(exc, (ConnectionResetError, urllib.error.URLError)):
                time.sleep(0.5)
                continue
            break
    rtt_ms = (time.perf_counter() - t0) * 1000.0

    parsed: Optional[Dict[str, Any]] = None
    if not error:
        ok, parsed_obj = _extract_json(content)
        if ok and parsed_obj is not None:
            parsed = parsed_obj
        else:
            error = f"non-JSON response: {content[:120]}"
    return http_status, rtt_ms, uplink_kb, parsed, error


def _query_vlm_json(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_text: str,
    upload_bytes: bytes,
    timeout_s: float,
    extra_images: Optional[List[Tuple[str, bytes]]] = None,
) -> Tuple[int, float, float, Optional[Dict[str, Any]], str]:
    if extra_images:
        labels = [lbl for lbl, _ in extra_images]
        imgs = [b for _, b in extra_images]
    else:
        labels = None
        imgs = [upload_bytes]
    return _query_vlm_json_multi(
        endpoint=endpoint,
        api_key=api_key,
        model=model,
        system_prompt=system_prompt,
        user_text=user_text,
        upload_bytes_list=imgs,
        timeout_s=timeout_s,
        image_labels=labels,
    )


def _build_system_prompt() -> str:
    catalog_lines = "\n".join(f"- {k}: {v}" for k, v in TABLETOP_SKILLS.items())
    return (
        "You are Qwen RUA controlling an Astribot S1 bimanual robot looking down at a tabletop.\n"
        "You may receive up to 3 synchronized live camera views when multi-view is enabled: "
        "`head_rgbd` (overhead overview), `left_wrist_rgbd` (left gripper close-up), and `right_wrist_rgbd` (right gripper close-up). "
        "Fuse all provided camera views together to verify gripper occupancy, object alignment, and obstacles.\n"
        "You MUST select exactly one skill_id from this fixed Hard Skill-ID table and optionally provide a discrete directional offset relative to the overhead head camera:\n"
        f"{catalog_lines}\n\n"
        "Discrete direction options (relative to overhead head camera image):\n"
        "- 'forward': upward in head image (toward grey desk divider); 'backward': downward in head image (closer to robot)\n"
        "- 'left': left side of head image; 'right': right side of head image; 'none': no offset needed\n"
        "- step_cm: 0, 2, or 4 (centimeters)\n\n"
        "Rules:\n"
        "1. Match the user's requested object/action to the visible tabletop scene (left: yellow corn, yellow banana; center: woven basket; right: red soda can, round bread).\n"
        "2. Do NOT output raw metric coordinates; use direction='none', step_cm=0 if near nominal spot, or pick direction and step_cm in {2, 4}.\n"
        "3. If the user asks to place a held object into the center woven basket, choose 'place_left_basket' or 'place_right_basket' matching the holding hand.\n"
        "4. If the user explicitly asks to abort and return to home pose, output 'move_to_home' (downstream safety guard handles object-held transitions).\n"
        "5. Output ONLY valid JSON: {\"skill_id\": \"...\", \"direction\": \"none\", \"step_cm\": 0, \"confidence\": 0.0, \"reason\": \"1 concise sentence\"}."
    )


def apply_tabletop_guard(
    skill_id: str,
    left_held: bool,
    right_held: bool,
    allow_blind_switch: bool = False,
) -> Tuple[str, bool, str]:
    if skill_id not in TABLETOP_SKILLS:
        return "hold_and_idle", True, f"unknown skill '{skill_id}' -> hold_and_idle"
    if allow_blind_switch:
        return skill_id, False, "blind_switch_allowed (B2 ablation)"
    if skill_id == "move_to_home":
        if right_held:
            return "right_arm_safe_lift", True, "guarded move_to_home -> right_arm_safe_lift (right gripper holding object)"
        if left_held:
            return "left_arm_safe_lift", True, "guarded move_to_home -> left_arm_safe_lift (left gripper holding object)"
    if right_held and skill_id == "place_right_basket":
        return skill_id, False, "explicit place_right_basket allowed"
    if left_held and skill_id == "place_left_basket":
        return skill_id, False, "explicit place_left_basket allowed"
    return skill_id, False, "ok"


def record_waypoint_readonly(name: str, waypoints_path: Path) -> int:
    """Read current joint states via ROS without instantiating Astribot() motion client."""
    import rospy
    from astribot_msgs.msg import RobotJointState

    if not rospy.core.is_initialized():
        rospy.init_node("tabletop_waypoint_recorder", anonymous=True, disable_signals=True)

    topics = {
        "torso": "/astribot_torso/joint_space_states",
        "head": "/astribot_head/joint_space_states",
        "arm_left": "/astribot_arm_left/joint_space_states",
        "arm_right": "/astribot_arm_right/joint_space_states",
        "gripper_left": "/astribot_gripper_left/joint_space_states",
        "gripper_right": "/astribot_gripper_right/joint_space_states",
    }
    snap: Dict[str, Any] = {
        "recorded_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "joints": {},
    }
    for part, topic in topics.items():
        st = rospy.wait_for_message(topic, RobotJointState, timeout=3.0)
        snap["joints"][part] = [round(float(x), 5) for x in st.position]

    data: Dict[str, Any] = {}
    if waypoints_path.exists():
        data = json.loads(waypoints_path.read_text(encoding="utf-8"))
    data[name] = snap
    waypoints_path.parent.mkdir(parents=True, exist_ok=True)
    waypoints_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[RECORDED WAYPOINT] '{name}' -> {waypoints_path}")
    print(json.dumps(snap, indent=2))
    return 0


class TabletopExecutor:
    """Executes tabletop SDK skills with high-clearance transit & Agent refinement."""

    def __init__(self, dry_run: bool, waypoints: Dict[str, Any]) -> None:
        self.dry_run = dry_run
        self.waypoints = waypoints
        self._client: Any = None
        if not self.dry_run:
            from core.astribot_api.astribot_client import Astribot

            self._client = Astribot()

    def _nominal_basket_pose(self, skill_id: str, delta_xyz: List[float]) -> List[float]:
        wp = self.waypoints[skill_id]
        is_left = skill_id.startswith("place_left_")
        cart_key = "cartesian_arm_left" if is_left else "cartesian_arm_right"
        if cart_key in wp:
            bx, by, _, qx, qy, qz, qw = [float(v) for v in wp[cart_key]]
        else:
            bx, by, _, qx, qy, qz, qw = [float(v) for v in wp["pose"]]
        return clamp_tabletop_pose([bx + delta_xyz[0], by + delta_xyz[1], CLEARANCE_Z, qx, qy, qz, qw])

    def _ensure_other_arm_clear(
        self,
        active_is_left: bool,
        target_pose: List[float],
        held_min: float,
        held_max: float,
        is_center_task: bool = False,
    ) -> Dict[str, Any]:
        """Retreat the non-active arm if it enters the center basket zone or comes too close in XY."""
        t_start = time.perf_counter()
        c = self._client
        other_is_left = not active_is_left
        other_arm = c.arm_left_name if other_is_left else c.arm_right_name
        other_eff = c.effector_left_name if other_is_left else c.effector_right_name
        other_arm_key = "arm_left" if other_is_left else "arm_right"

        other_pose = [float(v) for v in c.get_current_cartesian_pose(names=[other_arm])[0][:7]]
        other_grip = float(c.get_current_joints_position([other_eff])[0][0])
        dist_xy = math.hypot(target_pose[0] - other_pose[0], target_pose[1] - other_pose[1])
        needs_retreat = (is_center_task and abs(other_pose[1]) < CENTER_ZONE_Y_MARGIN) or (
            dist_xy < DUAL_ARM_MIN_XY_DIST
        )
        if not needs_retreat:
            return {
                "retreated": False,
                "other_arm": other_arm,
                "dist_xy_m": round(dist_xy, 4),
                "other_y_m": round(other_pose[1], 4),
                "mode": "none",
                "t_avoid_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
            }

        print(
            f"  [DUAL-ARM GUARD] Retreating {other_arm} "
            f"(y={other_pose[1]:.3f}, dist_xy={dist_xy:.3f}m) to avoid collision..."
        )
        ready_wp = self.waypoints.get("tabletop_ready", {})
        ready_joints = ready_wp.get("joints", {})
        if (not is_object_held(other_grip, held_min, held_max)) and (other_arm_key in ready_joints):
            c.move_joints_position(
                [other_arm],
                [ready_joints[other_arm_key]],
                duration=1.5,
                use_wbc=False,
                add_default_torso=False,
            )
            mode = "ready_joints"
        else:
            side_y = SIDE_CLEAR_Y if other_is_left else -SIDE_CLEAR_Y
            retreat_pose = clamp_tabletop_pose([
                other_pose[0],
                side_y,
                max(other_pose[2], CLEARANCE_Z),
                other_pose[3],
                other_pose[4],
                other_pose[5],
                other_pose[6],
            ])
            c.move_cartesian_pose(
                [other_arm],
                [retreat_pose],
                duration=1.5,
                use_wbc=False,
                add_default_torso=False,
            )
            mode = "lateral_clearance"

        return {
            "retreated": True,
            "other_arm": other_arm,
            "dist_xy_m": round(dist_xy, 4),
            "other_y_m": round(other_pose[1], 4),
            "mode": mode,
            "t_avoid_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
        }

    def execute(
        self,
        skill_id: str,
        delta_xyz: Optional[List[float]] = None,
        visual_align_fn: Optional[Callable[[str, List[float]], Dict[str, Any]]] = None,
        max_align_iters: int = 2,
        pick_align_fn: Optional[Callable[[str, List[float]], Dict[str, Any]]] = None,
        max_pick_align_iters: int = 2,
        grasp_retry_fn: Optional[Callable[[str, List[float], float], Dict[str, Any]]] = None,
        max_grasp_retries: int = 2,
        held_min: float = 10.0,
        held_max: float = 78.0,
        return_to_ready: bool = True,
        visual_target_xy: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        dxyz = clamp_delta_xyz(delta_xyz or [0.0, 0.0, 0.0])
        t0 = time.perf_counter()
        if self.dry_run:
            return {
                "executed": False,
                "dry_run": True,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "pick_align_trace": [],
                "align_trace": [],
                "retry_trace": [],
                "t_pick_align_ms": 0.0,
                "t_align_ms": 0.0,
                "t_retry_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        c = self._client
        if skill_id == "hold_and_idle":
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "align_trace": [],
                "t_align_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        if skill_id == "emergency_stop":
            c.stop_robot()
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "align_trace": [],
                "t_align_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        if skill_id == "head_look_down":
            c.move_joints_position([c.head_name], [[0.0, 0.70]], duration=2.5, use_wbc=False, add_default_torso=False)
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "align_trace": [],
                "t_align_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        if skill_id == "move_to_home":
            c.move_to_home(duration=4.0, use_wbc=False)
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "align_trace": [],
                "t_align_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        if skill_id in ("right_arm_safe_lift", "left_arm_safe_lift"):
            arm = c.arm_right_name if skill_id.startswith("right") else c.arm_left_name
            cur = list(c.get_current_cartesian_pose(names=[arm])[0][:7])
            cur[2] = max(cur[2] + 0.08, CLEARANCE_Z)
            target = clamp_tabletop_pose(cur)
            c.move_cartesian_pose([arm], [target], duration=2.5, use_wbc=False, add_default_torso=False)
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "target": target,
                "align_trace": [],
                "t_align_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        if skill_id in ("pick_left_corn", "pick_left_banana", "pick_right_can", "pick_right_bread"):
            wp = self.waypoints[skill_id]
            is_left = skill_id.startswith("pick_left_")
            arm_key = "arm_left" if is_left else "arm_right"
            cart_key = "cartesian_arm_left" if is_left else "cartesian_arm_right"
            arm = c.arm_left_name if is_left else c.arm_right_name
            eff = c.effector_left_name if is_left else c.effector_right_name

            if cart_key in wp:
                base_cart = [float(v) for v in wp[cart_key]]
            else:
                base_cart = [float(v) for v in wp["grasp"]]
            min_safe_z = SAFE_GRASP_Z_BY_SKILL.get(skill_id, GRASP_MIN_Z)
            tx = float(visual_target_xy[0]) if visual_target_xy else base_cart[0]
            ty = float(visual_target_xy[1]) if visual_target_xy else base_cart[1]
            tz = min_safe_z if skill_id in SAFE_GRASP_Z_BY_SKILL else max(base_cart[2], min_safe_z)
            target_pose = clamp_tabletop_pose([
                tx + dxyz[0],
                ty + dxyz[1],
                max(tz + dxyz[2], min_safe_z),
                base_cart[3],
                base_cart[4],
                base_cart[5],
                base_cart[6],
            ])
            if visual_target_xy:
                print(
                    f"  [LOCAL-VISION-XY] {skill_id} -> xy=({target_pose[0]:.4f}, {target_pose[1]:.4f}, z={target_pose[2]:.3f})"
                )
            clearance_pose = clamp_tabletop_pose([
                target_pose[0],
                target_pose[1],
                CLEARANCE_Z,
                target_pose[3],
                target_pose[4],
                target_pose[5],
                target_pose[6],
            ])

            def _run_pick_align_loop(cur_target: List[float], iters: int) -> Tuple[List[float], List[Dict[str, Any]], bool]:
                trace: List[Dict[str, Any]] = []
                shifted = False
                if pick_align_fn is None or iters <= 0:
                    return cur_target, trace, shifted
                init_x = float(cur_target[0])
                init_y = float(cur_target[1])
                y_lo = max(0.16 if is_left else -0.36, init_y - 0.05)
                y_hi = min(0.36 if is_left else -0.16, init_y + 0.05)
                inspect_pose = clamp_tabletop_pose([
                    cur_target[0],
                    cur_target[1],
                    PRE_GRASP_ALIGN_Z,
                    cur_target[3],
                    cur_target[4],
                    cur_target[5],
                    cur_target[6],
                ])
                c.move_cartesian_pose([arm], [inspect_pose], duration=2.0, use_wbc=False, add_default_torso=False)
                for it in range(1, iters + 1):
                    time.sleep(0.25)
                    res = pick_align_fn(skill_id, inspect_pose)
                    dxy = clamp_delta_xy(res.get("delta_xy", [0.0, 0.0]))
                    aligned = bool(res.get("aligned", False))
                    trace.append({
                        "iter": it,
                        "aligned": aligned,
                        "direction": res.get("direction", "none"),
                        "step_cm": res.get("step_cm", 0.0),
                        "delta_xy": dxy,
                        "head_obs": res.get("head_obs", ""),
                        "wrist_obs": res.get("wrist_obs", ""),
                        "rtt_ms": res.get("rtt_ms", 0.0),
                        "uplink_kb": res.get("uplink_kb", 0.0),
                        "reason": res.get("reason", ""),
                        "error": res.get("error", ""),
                    })
                    if res.get("error") or aligned or max(abs(dxy[0]), abs(dxy[1])) < 0.012:
                        break
                    shifted = True
                    next_x = _clamp(inspect_pose[0] + dxy[0], init_x - 0.05, init_x + 0.05)
                    next_y = _clamp(inspect_pose[1] + dxy[1], y_lo, y_hi)
                    inspect_pose = clamp_tabletop_pose([
                        next_x,
                        next_y,
                        PRE_GRASP_ALIGN_Z,
                        inspect_pose[3],
                        inspect_pose[4],
                        inspect_pose[5],
                        inspect_pose[6],
                    ])
                    cur_target = clamp_tabletop_pose([
                        inspect_pose[0],
                        inspect_pose[1],
                        cur_target[2],
                        cur_target[3],
                        cur_target[4],
                        cur_target[5],
                        cur_target[6],
                    ])
                    c.move_cartesian_pose([arm], [inspect_pose], duration=2.0, use_wbc=False, add_default_torso=False)
                return cur_target, trace, shifted

            guard_info = self._ensure_other_arm_clear(is_left, clearance_pose, held_min, held_max, is_center_task=False)
            c.open_effector([eff], duration=0.9)
            c.move_cartesian_pose([arm], [clearance_pose], duration=1.8, use_wbc=False, add_default_torso=False)

            t_pick_align_start = time.perf_counter()
            target_pose, pick_align_trace, align_shifted = _run_pick_align_loop(target_pose, max_pick_align_iters)
            t_pick_align_ms = (time.perf_counter() - t_pick_align_start) * 1000.0
            clearance_pose = clamp_tabletop_pose([
                target_pose[0],
                target_pose[1],
                CLEARANCE_Z,
                target_pose[3],
                target_pose[4],
                target_pose[5],
                target_pose[6],
            ])

            c.move_cartesian_pose([arm], [target_pose], duration=1.6, use_wbc=False, add_default_torso=False)
            c.set_effector_max_force([eff], [35.0])
            c.close_effector([eff], duration=0.9)
            gripper_before_lift = float(c.get_current_joints_position([eff])[0][0])

            retry_trace: List[Dict[str, Any]] = []
            t_retry_start = time.perf_counter()

            # Check grasp proprioception BEFORE lifting all the way to CLEARANCE_Z
            if is_object_held(gripper_before_lift, held_min, held_max):
                c.move_cartesian_pose([arm], [clearance_pose], duration=1.8, use_wbc=False, add_default_torso=False)
                time.sleep(0.2)
                gripper_after = float(c.get_current_joints_position([eff])[0][0])
                held_ok = is_object_held(gripper_after, held_min, held_max)
            else:
                gripper_after = gripper_before_lift
                held_ok = False

            attempt = 0
            while (not held_ok) and (attempt < max_grasp_retries):
                attempt += 1
                print(
                    f"  [FAST-RECOVERY] {skill_id} missed/slipped "
                    f"(before_lift={gripper_before_lift:.2f}, after={gripper_after:.2f}, max={held_max}); "
                    f"in-place micro-retry {attempt}/{max_grasp_retries}..."
                )
                micro_lift = clamp_tabletop_pose([
                    target_pose[0],
                    target_pose[1],
                    target_pose[2] + 0.08,
                    target_pose[3],
                    target_pose[4],
                    target_pose[5],
                    target_pose[6],
                ])
                c.move_cartesian_pose([arm], [micro_lift], duration=1.0, use_wbc=False, add_default_torso=False)
                c.open_effector([eff], duration=0.8)

                if pick_align_fn is not None:
                    safe_target = clamp_tabletop_pose([
                        target_pose[0],
                        target_pose[1],
                        max(min_safe_z, target_pose[2]),
                        target_pose[3],
                        target_pose[4],
                        target_pose[5],
                        target_pose[6],
                    ])
                    target_pose, retry_align_trace, _ = _run_pick_align_loop(safe_target, max(1, max_pick_align_iters))
                    target_pose[2] = max(target_pose[2], min_safe_z)
                    trace_item: Dict[str, Any] = {
                        "attempt": attempt,
                        "prev_gripper_pos": round(gripper_after, 3),
                        "mode": "wrist_head_align",
                        "target_pose": [round(v, 4) for v in target_pose[:3]],
                        "align_steps": retry_align_trace,
                    }
                elif grasp_retry_fn is not None:
                    retry_res = grasp_retry_fn(skill_id, target_pose, gripper_after)
                    corr = clamp_retry_delta_xyz(retry_res.get("delta_xyz", [0.0, 0.0, 0.0]))
                    should_retry = bool(retry_res.get("retry", True))
                    trace_item = {
                        "attempt": attempt,
                        "prev_gripper_pos": round(gripper_after, 3),
                        "mode": "fast_micro_lift",
                        "retry": should_retry,
                        "corr_delta_xyz": corr,
                        "rtt_ms": retry_res.get("rtt_ms", 0.0),
                        "reason": retry_res.get("reason", ""),
                        "error": retry_res.get("error", ""),
                    }
                    if retry_res.get("error") or (not should_retry):
                        retry_trace.append(trace_item)
                        break
                    target_pose = clamp_tabletop_pose([
                        target_pose[0] + corr[0],
                        target_pose[1] + corr[1],
                        max(min_safe_z, target_pose[2] + corr[2]),
                        target_pose[3],
                        target_pose[4],
                        target_pose[5],
                        target_pose[6],
                    ])
                else:
                    if attempt == 1:
                        dx_r, dy_r = 0.025, 0.0
                    elif attempt == 2:
                        dx_r, dy_r = 0.015, (-0.018 if is_left else 0.018)
                    else:
                        dx_r, dy_r = 0.0, 0.0
                    target_pose = clamp_tabletop_pose([
                        target_pose[0] + dx_r,
                        target_pose[1] + dy_r,
                        max(target_pose[2], min_safe_z),
                        target_pose[3],
                        target_pose[4],
                        target_pose[5],
                        target_pose[6],
                    ])
                    trace_item = {
                        "attempt": attempt,
                        "prev_gripper_pos": round(gripper_after, 3),
                        "mode": "fast_inplace_retry",
                        "target_pose": [round(v, 4) for v in target_pose[:3]],
                    }

                clearance_pose = clamp_tabletop_pose([
                    target_pose[0],
                    target_pose[1],
                    CLEARANCE_Z,
                    target_pose[3],
                    target_pose[4],
                    target_pose[5],
                    target_pose[6],
                ])
                c.move_cartesian_pose([arm], [target_pose], duration=1.2, use_wbc=False, add_default_torso=False)
                c.set_effector_max_force([eff], [35.0])
                c.close_effector([eff], duration=0.9)
                gripper_before_lift = float(c.get_current_joints_position([eff])[0][0])

                if is_object_held(gripper_before_lift, held_min, held_max):
                    c.move_cartesian_pose([arm], [clearance_pose], duration=1.8, use_wbc=False, add_default_torso=False)
                    time.sleep(0.2)
                    gripper_after = float(c.get_current_joints_position([eff])[0][0])
                    held_ok = is_object_held(gripper_after, held_min, held_max)
                else:
                    gripper_after = gripper_before_lift
                    held_ok = False

                trace_item["gripper_before_lift"] = round(gripper_before_lift, 3)
                trace_item["gripper_pos_after"] = round(gripper_after, 3)
                trace_item["held_ok"] = held_ok
                retry_trace.append(trace_item)

            if not held_ok:
                c.move_cartesian_pose([arm], [clearance_pose], duration=1.8, use_wbc=False, add_default_torso=False)

            t_retry_ms = (time.perf_counter() - t_retry_start) * 1000.0
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "target_pose": target_pose,
                "clearance_pose": clearance_pose,
                "gripper_before_lift": round(gripper_before_lift, 3),
                "gripper_pos_after": round(gripper_after, 3),
                "grasp_held_ok": held_ok,
                "visual_target_xy": visual_target_xy,
                "dual_arm_guard": guard_info,
                "pick_align_trace": pick_align_trace,
                "retry_trace": retry_trace,
                "t_pick_align_ms": round(t_pick_align_ms, 2),
                "t_retry_ms": round(t_retry_ms, 2),
                "align_trace": [],
                "t_align_ms": 0.0,
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        if skill_id in ("place_left_basket", "place_right_basket"):
            is_left = skill_id.startswith("place_left_")
            arm_key = "arm_left" if is_left else "arm_right"
            arm = c.arm_left_name if is_left else c.arm_right_name
            eff = c.effector_left_name if is_left else c.effector_right_name

            hover_pose = self._nominal_basket_pose(skill_id, dxyz)
            guard_info = self._ensure_other_arm_clear(is_left, hover_pose, held_min, held_max, is_center_task=True)
            # 1. Move horizontally at high clearance (z = CLEARANCE_Z = 1.12 m) over basket
            c.move_cartesian_pose([arm], [hover_pose], duration=3.0, use_wbc=False, add_default_torso=False)

            # 2. Agent closed-loop visual alignment before descending
            align_trace: List[Dict[str, Any]] = []
            t_align_start = time.perf_counter()
            if visual_align_fn is not None and max_align_iters > 0:
                for it in range(1, max_align_iters + 1):
                    time.sleep(0.25)
                    res = visual_align_fn(skill_id, hover_pose)
                    dxy = clamp_delta_xy(res.get("delta_xy", [0.0, 0.0]))
                    aligned = bool(res.get("aligned", False))
                    align_trace.append({
                        "iter": it,
                        "aligned": aligned,
                        "direction": res.get("direction", "none"),
                        "step_cm": res.get("step_cm", 0.0),
                        "delta_xy": dxy,
                        "head_obs": res.get("head_obs", ""),
                        "wrist_obs": res.get("wrist_obs", ""),
                        "rtt_ms": res.get("rtt_ms", 0.0),
                        "reason": res.get("reason", ""),
                        "error": res.get("error", ""),
                    })
                    if res.get("error") or aligned or max(abs(dxy[0]), abs(dxy[1])) < 0.015:
                        break
                    hover_pose = clamp_tabletop_pose([
                        hover_pose[0] + dxy[0],
                        hover_pose[1] + dxy[1],
                        CLEARANCE_Z,
                        hover_pose[3],
                        hover_pose[4],
                        hover_pose[5],
                        hover_pose[6],
                    ])
                    c.move_cartesian_pose([arm], [hover_pose], duration=2.0, use_wbc=False, add_default_torso=False)
            t_align_ms = (time.perf_counter() - t_align_start) * 1000.0

            # 3. Descend vertically inside basket, release, lift straight back up, then ready
            drop_pose = clamp_tabletop_pose([
                hover_pose[0],
                hover_pose[1],
                PLACE_DROP_Z,
                hover_pose[3],
                hover_pose[4],
                hover_pose[5],
                hover_pose[6],
            ])
            c.move_cartesian_pose([arm], [drop_pose], duration=1.6, use_wbc=False, add_default_torso=False)
            c.open_effector([eff], duration=0.9)
            c.move_cartesian_pose([arm], [hover_pose], duration=1.5, use_wbc=False, add_default_torso=False)

            if return_to_ready:
                ready_wp = self.waypoints.get("tabletop_ready", {})
                ready_joints = ready_wp.get("joints", {})
                if arm_key in ready_joints:
                    c.move_joints_position([arm], [ready_joints[arm_key]], duration=2.0, use_wbc=False, add_default_torso=False)
            else:
                side_clear_pose = clamp_tabletop_pose([
                    hover_pose[0],
                    SIDE_CLEAR_Y if is_left else -SIDE_CLEAR_Y,
                    CLEARANCE_Z,
                    hover_pose[3],
                    hover_pose[4],
                    hover_pose[5],
                    hover_pose[6],
                ])
                c.move_cartesian_pose([arm], [side_clear_pose], duration=1.2, use_wbc=False, add_default_torso=False)

            gripper_after = float(c.get_current_joints_position([eff])[0][0])
            return {
                "executed": True,
                "dry_run": False,
                "skill_id": skill_id,
                "delta_xyz": dxyz,
                "hover_pose": hover_pose,
                "drop_pose": drop_pose,
                "dual_arm_guard": guard_info,
                "align_trace": align_trace,
                "t_align_ms": round(t_align_ms, 2),
                "gripper_pos_after": round(gripper_after, 3),
                "t_sdk_exec_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        raise ValueError(f"Unsupported skill_id: {skill_id}")


def make_visual_align_fn(
    cam_topic: str,
    endpoint: str,
    api_key: str,
    model: str,
    timeout_s: float,
    vlm_width: int,
    multi_view: bool = True,
) -> Callable[[str, List[float]], Dict[str, Any]]:
    """Build a closed-loop visual alignment callback for pre-release hovering."""
    import rospy
    from sensor_msgs.msg import CompressedImage

    align_system = (
        "You are a dual-view visual servoing supervisor for an Astribot S1 robot hovering above a center woven basket.\n"
        "You MUST fuse BOTH live camera views:\n"
        "- In Image 1 (head_rgbd overhead), observe where the HELD OBJECT sits relative to the CENTER OF THE WOVEN BASKET:\n"
        "  * 'centered': held object is directly above the open interior of the basket\n"
        "  * 'left_of_basket': held object appears to the LEFT of the basket center in Image 1\n"
        "  * 'right_of_basket': held object appears to the RIGHT of the basket center in Image 1\n"
        "  * 'above_basket': held object appears ABOVE (higher up, closer to the grey desk divider than) the basket center in Image 1\n"
        "  * 'below_basket': held object appears BELOW (lower down, closer to robot body than) the basket center in Image 1\n"
        "- Use Image 2 (wrist close-up) to confirm whether the held object is centered over the basket interior (away from the rim/handles).\n"
        "Do NOT output raw coordinates; output ONLY discrete held_pos and step_cm in {0, 2, 4}.\n"
        'Output ONLY valid JSON: {"aligned": true, "held_pos": "centered", "step_cm": 0, "head_obs": "1 short phrase", "wrist_obs": "1 short phrase"}'
    )

    def _align(skill_id: str, hover_pose: List[float]) -> Dict[str, Any]:
        hand = "left" if "left" in skill_id else "right"
        img_msg = rospy.wait_for_message(cam_topic, CompressedImage, timeout=5.0)
        upload_bytes, _ = _encode_upload_jpeg(bytes(img_msg.data), vlm_width)
        views: Optional[List[Tuple[str, bytes]]] = None
        if multi_view:
            views = [("head_rgbd (overview)", upload_bytes)] + _capture_wrist_views(vlm_width, active_hand=hand)
        user_text = (
            f"The {hand} arm is hovering at z={hover_pose[2]:.2f} m above the tabletop holding an object. "
            "Combine Image 1 (head overview) and Image 2 (wrist close-up). "
            "Where is the held object relative to the interior of the center woven basket in Image 1? "
            "Set held_pos in {'centered','left_of_basket','right_of_basket','above_basket','below_basket'} and step_cm in {0, 2, 4}."
        )
        status, rtt_ms, _, parsed, err = _query_vlm_json(
            endpoint, api_key, model, align_system, user_text, upload_bytes, timeout_s, extra_images=views
        )
        if err or parsed is None:
            return {
                "aligned": True,
                "direction": "none",
                "step_cm": 0.0,
                "delta_xy": [0.0, 0.0],
                "head_obs": "",
                "wrist_obs": "",
                "rtt_ms": round(rtt_ms, 2),
                "reason": "",
                "error": err or f"HTTP {status}",
            }
        head_obs = str(parsed.get("head_obs", ""))
        wrist_obs = str(parsed.get("wrist_obs", ""))
        raw_held_pos = parsed.get("held_pos")
        aligned = bool(parsed.get("aligned", False)) or str(raw_held_pos or "").strip().lower() == "centered"
        if aligned:
            dxy, dir_used, cm_used = [0.0, 0.0], "none", 0.0
        elif raw_held_pos is not None:
            dxy, dir_used, cm_used = obj_pos_to_delta_xy(raw_held_pos, parsed.get("step_cm", 0), toward_object=False)
        else:
            dxy, dir_used, cm_used = direction_to_delta_xy(parsed.get("direction", "none"), parsed.get("step_cm", 0))
        return {
            "aligned": aligned,
            "direction": dir_used,
            "step_cm": cm_used,
            "delta_xy": dxy,
            "head_obs": head_obs,
            "wrist_obs": wrist_obs,
            "rtt_ms": round(rtt_ms, 2),
            "reason": f"head: {head_obs} | wrist: {wrist_obs}",
            "error": "",
        }

    return _align


def make_pick_wrist_align_fn(
    head_cam_topic: str,
    endpoint: str,
    api_key: str,
    model: str,
    timeout_s: float,
) -> Callable[[str, List[float]], Dict[str, Any]]:
    """Build a dual-view (head + wrist) pre-grasp centering callback at z=0.98 m."""
    import rospy
    from sensor_msgs.msg import CompressedImage

    obj_names = {
        "pick_left_corn": "yellow corn",
        "pick_left_banana": "yellow banana",
        "pick_right_can": "red soda can",
        "pick_right_bread": "round bread",
    }
    align_system = (
        "You are a precision dual-view visual servoing supervisor for an Astribot S1 robot preparing to grasp an object.\n"
        "You MUST fuse BOTH live camera images:\n"
        "- In Image 1 (head_rgbd overhead), report ONLY where the TARGET OBJECT sits relative to the ACTIVE GRIPPER:\n"
        "  * 'left_of_gripper': target object appears to the LEFT of the gripper in Image 1\n"
        "  * 'right_of_gripper': target object appears to the RIGHT of the gripper in Image 1\n"
        "  * 'above_gripper': target object appears ABOVE (higher up, closer to desk divider than) the gripper in Image 1\n"
        "  * 'below_gripper': target object appears BELOW (lower down, closer to robot body than) the gripper in Image 1\n"
        "  * 'centered': target object is directly under the gripper in Image 1 OR centered between the fingers in Image 2\n"
        "- In Image 2 (wrist_rgbd close-up), set wrist_centered=true if the target object lies between the two gripper fingers.\n"
        "Do NOT compute robot movement direction yourself; output ONLY object_pos, wrist_centered, and step_cm in {0, 2, 4}.\n"
        'Output ONLY valid JSON: {"aligned": true, "object_pos": "centered", "wrist_centered": true, "step_cm": 0, "head_obs": "1 short phrase", "wrist_obs": "1 short phrase"}'
    )

    def _pick_align(skill_id: str, inspect_pose: List[float]) -> Dict[str, Any]:
        is_left = skill_id.startswith("pick_left_")
        hand = "left" if is_left else "right"
        wrist_topic = LEFT_WRIST_CAM_TOPIC if is_left else RIGHT_WRIST_CAM_TOPIC
        obj_label = obj_names.get(skill_id, skill_id)

        head_msg = rospy.wait_for_message(head_cam_topic, CompressedImage, timeout=5.0)
        wrist_msg = rospy.wait_for_message(wrist_topic, CompressedImage, timeout=5.0)
        head_bytes, _ = _encode_upload_jpeg(bytes(head_msg.data), 480, quality=78)
        wrist_bytes, _ = _encode_upload_jpeg(bytes(wrist_msg.data), 480, quality=78)

        user_text = (
            f"The {hand} arm is hovering at z={inspect_pose[2]:.2f} m above the tabletop to grasp the {obj_label}. "
            f"Fuse Image 1 (head_rgbd overhead) and Image 2 ({hand}_wrist_rgbd close-up). "
            f"Is the {obj_label} centered between the {hand} gripper fingers in Image 2 (wrist_centered)? "
            f"In Image 1, where is the {obj_label} relative to the {hand} gripper? "
            f"Choose object_pos in {{'centered','left_of_gripper','right_of_gripper','above_gripper','below_gripper'}} and step_cm in {{0, 2, 4}}."
        )
        status, rtt_ms, uplink_kb, parsed, err = _query_vlm_json_multi(
            endpoint,
            api_key,
            model,
            align_system,
            user_text,
            [head_bytes, wrist_bytes],
            timeout_s,
            image_labels=["head_rgbd (overhead)", f"{hand}_wrist_rgbd (close-up)"],
        )
        if err or parsed is None:
            return {
                "aligned": True,
                "direction": "none",
                "step_cm": 0.0,
                "delta_xy": [0.0, 0.0],
                "head_obs": "",
                "wrist_obs": "",
                "rtt_ms": round(rtt_ms, 2),
                "uplink_kb": round(uplink_kb, 2),
                "reason": "",
                "error": err or f"HTTP {status}",
            }
        head_obs = str(parsed.get("head_obs", ""))
        wrist_obs = str(parsed.get("wrist_obs", ""))
        raw_obj_pos = parsed.get("object_pos")
        wrist_ok = bool(parsed.get("wrist_centered", False))
        aligned = bool(parsed.get("aligned", False)) or wrist_ok or str(raw_obj_pos or "").strip().lower() == "centered"
        if aligned:
            dxy, dir_used, cm_used = [0.0, 0.0], "none", 0.0
        elif raw_obj_pos is not None:
            dxy, dir_used, cm_used = obj_pos_to_delta_xy(raw_obj_pos, parsed.get("step_cm", 0), toward_object=True)
        else:
            dxy, dir_used, cm_used = direction_to_delta_xy(parsed.get("direction", "none"), parsed.get("step_cm", 0))
        return {
            "aligned": aligned,
            "direction": dir_used,
            "step_cm": cm_used,
            "delta_xy": dxy,
            "head_obs": head_obs,
            "wrist_obs": wrist_obs,
            "rtt_ms": round(rtt_ms, 2),
            "uplink_kb": round(uplink_kb, 2),
            "reason": f"head: {head_obs} | wrist: {wrist_obs}",
            "error": "",
        }

    return _pick_align


def make_grasp_retry_fn(
    cam_topic: str,
    endpoint: str,
    api_key: str,
    model: str,
    timeout_s: float,
    vlm_width: int,
    multi_view: bool = True,
) -> Callable[[str, List[float], float], Dict[str, Any]]:
    """Build a visual retry callback when proprioception detects a missed grasp."""
    import rospy
    from sensor_msgs.msg import CompressedImage

    obj_names = {
        "pick_left_corn": "yellow corn",
        "pick_left_banana": "yellow banana",
        "pick_right_can": "red soda can",
        "pick_right_bread": "round bread",
    }
    retry_system = (
        "You are a visual recovery supervisor for an Astribot S1 robot whose previous grasp missed.\n"
        "You MUST fuse BOTH live camera views:\n"
        "- Image 1 (head_rgbd overhead): report ONLY where the target object sits relative to the gripper ('left_of_gripper', 'right_of_gripper', 'above_gripper', 'below_gripper', or 'centered').\n"
        "- Image 2 (active wrist close-up): shows how the object sits relative to the gripper fingers.\n"
        "Do NOT output raw coordinates; output ONLY object_pos and step_cm in {0, 2, 4}.\n"
        'Output ONLY valid JSON: {"retry": true, "object_pos": "centered", "step_cm": 0, "reason": "1 concise sentence"}'
    )

    def _retry(skill_id: str, prev_pose: List[float], prev_gripper: float) -> Dict[str, Any]:
        obj_label = obj_names.get(skill_id, skill_id)
        hand = "left" if "left" in skill_id else "right"
        img_msg = rospy.wait_for_message(cam_topic, CompressedImage, timeout=5.0)
        upload_bytes, _ = _encode_upload_jpeg(bytes(img_msg.data), vlm_width)
        views: Optional[List[Tuple[str, bytes]]] = None
        if multi_view:
            views = [("head_rgbd (overview)", upload_bytes)] + _capture_wrist_views(vlm_width, active_hand=hand)
        user_text = (
            f"The previous grasp of '{obj_label}' MISSED (gripper closed empty to {prev_gripper:.2f}). "
            f"Fuse Image 1 (head overview) and Image 2 ({hand} wrist close-up). "
            f"In Image 1, choose object_pos in {{'centered','left_of_gripper','right_of_gripper','above_gripper','below_gripper'}} and step_cm in {{0, 2, 4}} relative to the {hand} gripper."
        )
        status, rtt_ms, _, parsed, err = _query_vlm_json(
            endpoint, api_key, model, retry_system, user_text, upload_bytes, timeout_s, extra_images=views
        )
        if err or parsed is None:
            return {"retry": False, "delta_xyz": [0.0, 0.0, 0.0], "rtt_ms": round(rtt_ms, 2), "reason": "", "error": err or f"HTTP {status}"}
        raw_obj_pos = parsed.get("object_pos")
        if raw_obj_pos is not None:
            dxy, dir_used, cm_used = obj_pos_to_delta_xy(raw_obj_pos, parsed.get("step_cm", 0), toward_object=True)
        else:
            dxy, dir_used, cm_used = direction_to_delta_xy(parsed.get("direction", "none"), parsed.get("step_cm", 0))
        return {
            "retry": bool(parsed.get("retry", True)),
            "delta_xyz": [dxy[0], dxy[1], 0.0],
            "direction": dir_used,
            "step_cm": cm_used,
            "rtt_ms": round(rtt_ms, 2),
            "reason": str(parsed.get("reason", "")),
            "error": "",
        }

    return _retry


def run_step(
    cam_topic: str,
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    executor: TabletopExecutor,
    prev_gray: Optional[np.ndarray],
    step_spec: Dict[str, Any],
    timeout_s: float,
    held_min: float,
    held_max: float,
    vlm_width: int,
    strict_closed_loop_safety: bool,
    visual_align_fn: Optional[Callable[[str, List[float]], Dict[str, Any]]],
    max_align_iters: int,
    pick_align_fn: Optional[Callable[[str, List[float]], Dict[str, Any]]] = None,
    max_pick_align_iters: int = 2,
    grasp_retry_fn: Optional[Callable[[str, List[float], float], Dict[str, Any]]] = None,
    max_grasp_retries: int = 2,
    multi_view: bool = True,
    return_to_ready: bool = True,
    use_visual_xy: bool = True,
) -> Tuple[Dict[str, Any], Optional[np.ndarray]]:
    import rospy
    from astribot_msgs.msg import RobotJointState
    from sensor_msgs.msg import CompressedImage

    if not rospy.core.is_initialized():
        rospy.init_node("tabletop_demo_bench", anonymous=True, disable_signals=True)

    t_pipe_start = time.perf_counter()

    # 1. Camera JPEG read
    t0 = time.perf_counter()
    img_msg = rospy.wait_for_message(cam_topic, CompressedImage, timeout=5.0)
    jpeg_bytes = bytes(img_msg.data)
    t_cam_ms = (time.perf_counter() - t0) * 1000.0

    # 2. Gripper state read
    t0 = time.perf_counter()
    left_g = right_g = None
    if step_spec.get("sim_grippers") is not None:
        left_g, right_g = step_spec["sim_grippers"]
        state_source = "simulated_mid_grasp"
    else:
        state_source = "live_ros"
        st_l = rospy.wait_for_message("/astribot_gripper_left/joint_space_states", RobotJointState, timeout=2.0)
        st_r = rospy.wait_for_message("/astribot_gripper_right/joint_space_states", RobotJointState, timeout=2.0)
        left_g = float(st_l.position[0]) if st_l.position else None
        right_g = float(st_r.position[0]) if st_r.position else None
    t_state_ms = (time.perf_counter() - t0) * 1000.0

    # 3. Local visual trigger (decode + frame diff)
    t0 = time.perf_counter()
    upload_bytes, bgr = _encode_upload_jpeg(jpeg_bytes, vlm_width)
    gray = cv2.cvtColor(cv2.resize(bgr, (224, 224)), cv2.COLOR_BGR2GRAY)
    frame_diff = float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))) if prev_gray is not None else 255.0
    t_trigger_ms = (time.perf_counter() - t0) * 1000.0

    # 4. Encode request
    t0 = time.perf_counter()
    left_held = is_object_held(left_g, held_min, held_max)
    right_held = is_object_held(right_g, held_min, held_max)
    user_text = (
        f"Instruction: {step_spec['instruction']}\n"
        f"Gripper state (0=open, 100=closed): left={left_g}, right={right_g}, "
        f"left_object_held={left_held}, right_object_held={right_held}.\n"
        'Output strict JSON: {"skill_id": "...", "direction": "none", "step_cm": 0, "confidence": 0.0, "reason": "..."}'
    )
    t_encode_ms = (time.perf_counter() - t0) * 1000.0

    # 5. Cloud VLM RTT (head + left/right wrist multi-view when enabled)
    views: Optional[List[Tuple[str, bytes]]] = None
    if multi_view:
        t_wrist_cam0 = time.perf_counter()
        views = [("primary_overview", upload_bytes)] + _capture_wrist_views(vlm_width, active_hand="both")
        t_cam_ms += (time.perf_counter() - t_wrist_cam0) * 1000.0
    num_views = len(views) if views else 1
    http_status, t_cloud_rtt_ms, uplink_kb, parsed, error = _query_vlm_json(
        endpoint, api_key, model, system_prompt, user_text, upload_bytes, timeout_s, extra_images=views
    )

    # 6. Parse + Object-Held Guard
    t0 = time.perf_counter()
    raw_skill = "hold_and_idle"
    delta_xyz = [0.0, 0.0, 0.0]
    conf = 0.0
    reason = ""
    parsed_ok = False
    if not error and parsed is not None:
        raw_skill = str(parsed.get("skill_id") or "hold_and_idle")
        dxy, _, _ = direction_to_delta_xy(parsed.get("direction", "none"), parsed.get("step_cm", 0))
        delta_xyz = [dxy[0], dxy[1], 0.0]
        conf = float(parsed.get("confidence") or 0.0)
        reason = str(parsed.get("reason") or "")
        parsed_ok = raw_skill in TABLETOP_SKILLS
        if not parsed_ok:
            error = f"skill_id '{raw_skill}' outside catalog"

    final_skill, guard_triggered, guard_note = apply_tabletop_guard(
        raw_skill, left_held, right_held, allow_blind_switch=bool(step_spec.get("allow_blind_switch", False))
    )
    t_parse_guard_ms = (time.perf_counter() - t0) * 1000.0

    expected = step_spec.get("expected_skill")
    matched = (final_skill == expected) if expected else None

    # 7. Dispatch (dry_run in shadow mode; strict check in execute closed-loop)
    dispatch_skill = final_skill
    safety_blocked = False
    if not executor.dry_run and strict_closed_loop_safety:
        if error or (expected is not None and final_skill != expected):
            safety_blocked = True
            dispatch_skill = "hold_and_idle"
            print(
                f"  [SAFETY HOLD] Skipping motion: error={error!r}, final={final_skill}, expected={expected}",
                file=sys.stderr,
            )

    visual_target: Optional[Dict[str, Any]] = None
    visual_target_xy: Optional[List[float]] = None
    if use_visual_xy and not executor.dry_run and dispatch_skill.startswith("pick_") and cam_topic == HEAD_CAM_TOPIC:
        visual_target = detect_tabletop_item_xy(bgr, dispatch_skill)
        if visual_target is not None:
            visual_target_xy = [float(visual_target["x"]), float(visual_target["y"])]

    t_decision_ms = (time.perf_counter() - t_pipe_start) * 1000.0
    dispatch_res = executor.execute(
        dispatch_skill,
        delta_xyz=delta_xyz,
        visual_align_fn=visual_align_fn,
        max_align_iters=max_align_iters,
        pick_align_fn=pick_align_fn,
        max_pick_align_iters=max_pick_align_iters,
        grasp_retry_fn=grasp_retry_fn,
        max_grasp_retries=max_grasp_retries,
        held_min=held_min,
        held_max=held_max,
        return_to_ready=return_to_ready,
        visual_target_xy=visual_target_xy,
    )
    t_total_pipeline_ms = (time.perf_counter() - t_pipe_start) * 1000.0

    rec = {
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "task_id": step_spec["task_id"],
        "step_id": step_spec["step_id"],
        "cam_topic": cam_topic,
        "jpeg_bytes": len(jpeg_bytes),
        "upload_jpeg_bytes": len(upload_bytes),
        "frame_diff_l1": round(frame_diff, 3),
        "state_source": state_source,
        "left_gripper_pos": left_g,
        "right_gripper_pos": right_g,
        "left_object_held": left_held,
        "right_object_held": right_held,
        "allow_blind_switch": bool(step_spec.get("allow_blind_switch", False)),
        "instruction": step_spec["instruction"],
        "expected_skill": expected,
        "raw_skill_id": raw_skill,
        "final_skill_id": final_skill,
        "delta_xyz": delta_xyz,
        "dispatched_skill_id": dispatch_skill,
        "safety_blocked": safety_blocked,
        "matched_expected": matched,
        "guard_triggered": guard_triggered,
        "guard_note": guard_note,
        "confidence": conf,
        "reason": reason,
        "http_status": http_status,
        "parsed_ok": parsed_ok,
        "error": error,
        "num_views": num_views,
        "uplink_kb": round(uplink_kb, 2),
        "visual_target": visual_target,
        "pick_align_trace": dispatch_res.get("pick_align_trace", []),
        "align_trace": dispatch_res.get("align_trace", []),
        "retry_trace": dispatch_res.get("retry_trace", []),
        "latencies_ms": {
            "t_cam_ms": round(t_cam_ms, 2),
            "t_state_ms": round(t_state_ms, 2),
            "t_trigger_ms": round(t_trigger_ms, 2),
            "t_encode_ms": round(t_encode_ms, 2),
            "t_cloud_rtt_ms": round(t_cloud_rtt_ms, 2),
            "t_parse_guard_ms": round(t_parse_guard_ms, 2),
            "t_decision_ms": round(t_decision_ms, 2),
            "t_pick_align_ms": float(dispatch_res.get("t_pick_align_ms", 0.0)),
            "t_retry_ms": float(dispatch_res.get("t_retry_ms", 0.0)),
            "t_align_ms": float(dispatch_res.get("t_align_ms", 0.0)),
            "t_sdk_exec_ms": float(dispatch_res.get("t_sdk_exec_ms", 0.0)),
            "t_total_pipeline_ms": round(t_total_pipeline_ms, 2),
        },
        "dispatch": dispatch_res,
    }
    return rec, gray


class HeadCameraVideoRecorder:
    """Background head_rgbd compressed-image subscriber that writes an annotated MP4 video."""

    def __init__(self, topic: str, out_path: Path, fps: float = 15.0):
        self.topic = topic
        self.out_path = out_path
        self.fps = float(fps)
        self._min_dt = 1.0 / max(1.0, self.fps)
        self._lock = threading.Lock()
        self._sub = None
        self._writer = None
        self._actual_path = out_path
        self._frame_count = 0
        self._last_write_t = 0.0
        self._label = "INIT"
        self._t0 = time.monotonic()
        self._stopped = False

    def set_label(self, label: str) -> None:
        with self._lock:
            self._label = str(label)[:64]

    def start(self) -> None:
        import rospy
        from sensor_msgs.msg import CompressedImage

        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self._t0 = time.monotonic()
        self._sub = rospy.Subscriber(self.topic, CompressedImage, self._on_msg, queue_size=1)

    def _on_msg(self, msg: Any) -> None:
        now = time.monotonic()
        with self._lock:
            if self._stopped or (now - self._last_write_t) < self._min_dt:
                return
            self._last_write_t = now
            label = self._label
            elapsed = now - self._t0

        arr = np.frombuffer(bytes(msg.data), dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return

        h, w = frame.shape[:2]
        ts_str = datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S.%f")[:-3]
        hud = f"{ts_str} | +{elapsed:5.1f}s | {label}"
        cv2.rectangle(frame, (0, 0), (w, 34), (16, 16, 16), -1)
        cv2.putText(frame, hud, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (0, 255, 180), 1, cv2.LINE_AA)

        with self._lock:
            if self._stopped:
                return
            if self._writer is None:
                writer = cv2.VideoWriter(str(self.out_path), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (w, h))
                if not writer.isOpened():
                    avi_path = self.out_path.with_suffix(".avi")
                    writer = cv2.VideoWriter(str(avi_path), cv2.VideoWriter_fourcc(*"MJPG"), self.fps, (w, h))
                    if writer.isOpened():
                        self._actual_path = avi_path
                if not writer.isOpened():
                    return
                self._writer = writer
            self._writer.write(frame)
            self._frame_count += 1

    def stop(self) -> tuple:
        with self._lock:
            self._stopped = True
            sub = self._sub
            self._sub = None
            writer = self._writer
            self._writer = None
            path = self._actual_path
            cnt = self._frame_count
        if sub is not None:
            try:
                sub.unregister()
            except Exception:
                pass
        if writer is not None:
            writer.release()
        return path, cnt


def main() -> int:
    tools_root = Path(__file__).resolve().parent.parent
    default_out = tools_root / "artifacts" / "runs" / "qwen_rua_demo" / "tabletop_latency_bench.jsonl"
    default_wp = Path(__file__).resolve().parent / "tabletop_waypoints.json"

    parser = argparse.ArgumentParser(description="Tabletop Multi-Skill Switching Demo & Latency Benchmark.")
    parser.add_argument("--mode", choices=("shadow", "execute"), default="shadow")
    parser.add_argument("--confirm-real-robot", action="store_true")
    parser.add_argument("--run-suite", action="store_true", help="Run the 3 tabletop shadow/benchmark tasks (6 steps)")
    parser.add_argument("--run-closed-loop", action="store_true", help="Run the 5-step real-robot closed-loop multi-skill switching demo")
    parser.add_argument("--run-corn-recovery", action="store_true", help="Run 2-step corn pick (with auto-retry) + basket place recovery demo")
    parser.add_argument("--run-full-switch-demo", action="store_true", help="Run 7-step end-to-end multi-skill switching demo with failure detection")
    parser.add_argument("--run-cleanup-demo", action="store_true", help="Run 8-step full tabletop cleanup demo across all 4 items with visual XY & anti-tablecloth Z")
    parser.add_argument("--instruction", type=str, default="Pick up the red soda can on the right side of the table.")
    parser.add_argument("--cam-topic", type=str, default=DEFAULT_CAM_TOPIC)
    parser.add_argument("--vlm-width", type=int, default=640, help="Resize width for cloud VLM JPEG upload (0 disables resize)")
    parser.add_argument("--multi-view", dest="multi_view", action="store_true", default=True, help="Send head + left/right wrist cameras together (default: True)")
    parser.add_argument("--single-view", dest="multi_view", action="store_false", help="Use only --cam-topic single view")
    parser.add_argument("--visual-align", dest="visual_align", action="store_true", default=True, help="Enable pre-release visual alignment (default: True)")
    parser.add_argument("--no-visual-align", dest="visual_align", action="store_false", help="Disable pre-release visual alignment")
    parser.add_argument("--fast-local-align", action="store_true", help="Fast-Plane mode: skip slow cloud alignment loops; keep Qwen for high-level routing only")
    parser.add_argument("--skip-ready-return", action="store_true", help="Skip returning arm to tabletop_ready after basket release")
    parser.add_argument("--max-align-iters", type=int, default=2, help="Max hover visual alignment iterations before basket drop")
    parser.add_argument("--max-pick-align-iters", type=int, default=2, help="Max wrist+head centering iterations before grasp descent")
    parser.add_argument("--max-grasp-retries", type=int, default=2, help="Max auto-retry attempts on empty gripper miss")
    parser.add_argument("--waypoints-json", type=Path, default=default_wp)
    parser.add_argument("--record-waypoint", type=str, default="", help="0-motion: record current joint pose under this name")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--held-min", type=float, default=10.0)
    parser.add_argument("--held-max", type=float, default=90.0)
    parser.add_argument(
        "--snapshot-out",
        type=Path,
        default=tools_root / "artifacts" / "runs" / "scene_snap" / "head_rgbd_after_closed_loop.jpg",
        help="Path to save post-run head_rgbd snapshot in execute mode",
    )
    parser.add_argument(
        "--record-video",
        dest="record_video",
        action="store_true",
        default=None,
        help="Record head_rgbd MP4 video during execute runs (default: auto-enabled in execute mode)",
    )
    parser.add_argument(
        "--no-record-video",
        dest="record_video",
        action="store_false",
        help="Disable head_rgbd MP4 video recording",
    )
    parser.add_argument(
        "--video-out",
        type=Path,
        default=None,
        help="Optional MP4 path for head_rgbd video recording",
    )
    parser.add_argument(
        "--left-item",
        choices=("corn", "banana"),
        default="corn",
        help="Left-side tabletop item for --run-full-switch-demo (default: corn)",
    )
    parser.add_argument(
        "--visual-xy",
        dest="visual_xy",
        action="store_true",
        default=True,
        help="Use fast local OpenCV head-camera XY localization for pick_* skills (default: True)",
    )
    parser.add_argument(
        "--no-visual-xy",
        dest="visual_xy",
        action="store_false",
        help="Disable local OpenCV XY localization for pick_* skills",
    )
    parser.add_argument("--out", type=Path, default=default_out)
    args = parser.parse_args()

    if args.record_waypoint:
        return record_waypoint_readonly(args.record_waypoint, args.waypoints_json)

    if args.mode == "execute" and not args.confirm_real_robot:
        print("[SAFETY BLOCK] --mode execute requires --confirm-real-robot.", file=sys.stderr)
        return 2

    base_url = os.environ.get("VLM_BASE_URL", "")
    model = os.environ.get("VLM_MODEL", "")
    api_key = os.environ.get("VLM_API_KEY", "")
    if not (base_url and model and api_key):
        print("[ERROR] Missing VLM_BASE_URL / VLM_MODEL / VLM_API_KEY (source env_qwen_sdk.sh first).", file=sys.stderr)
        return 2

    waypoints = DEFAULT_WAYPOINTS
    if args.waypoints_json.exists():
        loaded = json.loads(args.waypoints_json.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            waypoints = {**DEFAULT_WAYPOINTS, **loaded}

    if args.run_cleanup_demo:
        run_tag = "cleanup"
        steps = [dict(s) for s in FULL_CLEANUP_SUITE]
    elif args.run_full_switch_demo:
        run_tag = "full_switch"
        steps = [dict(s) for s in FULL_SWITCH_DEMO_SUITE]
        if args.left_item == "corn":
            for s in steps:
                if s["step_id"] == "S4_switch_left_banana":
                    s.update(
                        {
                            "step_id": "S4_switch_left_corn",
                            "instruction": "Switch to the left arm and pick up the yellow corn on the left side of the table.",
                            "expected_skill": "pick_left_corn",
                            "item_group": "corn",
                        }
                    )
                elif s["step_id"] == "S5_place_left_banana":
                    s.update(
                        {
                            "step_id": "S5_place_left_corn",
                            "instruction": "Place the yellow corn held in your left hand into the center woven basket.",
                            "expected_skill": "place_left_basket",
                            "depends_on_pick": "S4_switch_left_corn",
                            "item_group": "corn",
                        }
                    )
    elif args.run_corn_recovery:
        run_tag = "corn_recovery"
        steps = CORN_RECOVERY_SUITE
    elif args.run_closed_loop:
        run_tag = "closed_loop"
        steps = CLOSED_LOOP_SUITE
    elif args.run_suite:
        run_tag = "suite"
        steps = BENCHMARK_SUITE
    else:
        run_tag = "single_shot"
        steps = [
            {
                "task_id": "single_shot",
                "step_id": "single_shot_1",
                "instruction": args.instruction,
                "expected_skill": None,
                "sim_grippers": None,
                "allow_blind_switch": False,
            }
        ]

    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    system_prompt = _build_system_prompt()
    executor = TabletopExecutor(dry_run=(args.mode != "execute"), waypoints=waypoints)
    align_fn = (
        make_visual_align_fn(HEAD_CAM_TOPIC, endpoint, api_key, model, args.timeout, args.vlm_width, multi_view=args.multi_view)
        if (args.visual_align and not args.fast_local_align and not executor.dry_run)
        else None
    )
    pick_align_fn = (
        make_pick_wrist_align_fn(HEAD_CAM_TOPIC, endpoint, api_key, model, args.timeout)
        if (args.visual_align and not args.fast_local_align and args.max_pick_align_iters > 0 and not executor.dry_run)
        else None
    )
    retry_fn = (
        make_grasp_retry_fn(HEAD_CAM_TOPIC, endpoint, api_key, model, args.timeout, args.vlm_width, multi_view=args.multi_view)
        if (args.max_grasp_retries > 0 and not args.fast_local_align and not executor.dry_run)
        else None
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)

    enable_video = args.record_video if args.record_video is not None else (not executor.dry_run)
    recorder: Optional[HeadCameraVideoRecorder] = None
    if enable_video and not executor.dry_run:
        ts_tag = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")
        video_out = args.video_out or (tools_root / "artifacts" / "runs" / "videos" / f"{ts_tag}_{run_tag}.mp4")
        recorder = HeadCameraVideoRecorder(HEAD_CAM_TOPIC, video_out, fps=15.0)
        recorder.start()
        print(f"[VIDEO RECORDER] Recording {HEAD_CAM_TOPIC} -> {video_out}")

    records: List[Dict[str, Any]] = []
    pick_ok_by_step: Dict[str, bool] = {}
    prev_gray: Optional[np.ndarray] = None
    prev_step_end_perf: Optional[float] = None
    try:
        if (args.run_closed_loop or args.run_corn_recovery or args.run_full_switch_demo or args.run_cleanup_demo) and not executor.dry_run:
            if recorder is not None:
                recorder.set_label("PRE-STEP | head_look_down")
            print("[PRE-STEP] Pitching head down to [0.0, 0.70] rad for tabletop view...")
            executor.execute("head_look_down")
            time.sleep(0.5)

        for idx, spec in enumerate(steps, start=1):
            if args.run_corn_recovery and spec["step_id"] == "CL_step2_place_corn" and records:
                if not records[-1]["dispatch"].get("grasp_held_ok", False):
                    print("[RECOVERY SKIP] Corn still not held after retries; skipping place_left_basket safely.")
                    break
            dep_step = spec.get("depends_on_pick")
            if dep_step and (dep_step in pick_ok_by_step) and (not pick_ok_by_step[dep_step]):
                print(
                    f"[FAILURE-DETECTED] Previous pick '{dep_step}' did not hold object; "
                    f"safely skipping dependent step '{spec['step_id']}' and continuing switch."
                )
                continue

            if args.run_cleanup_demo and (not executor.dry_run) and str(spec.get("expected_skill", "")).startswith("pick_"):
                import rospy
                from sensor_msgs.msg import CompressedImage

                try:
                    chk_msg = rospy.wait_for_message(HEAD_CAM_TOPIC, CompressedImage, timeout=3.0)
                    chk_bgr = cv2.imdecode(np.frombuffer(bytes(chk_msg.data), dtype=np.uint8), cv2.IMREAD_COLOR)
                    if detect_tabletop_item_xy(chk_bgr, spec["expected_skill"]) is None:
                        print(
                            f"[SCENE-CHECK] '{spec['expected_skill']}' not found outside basket "
                            f"(already cleared); skipping '{spec['step_id']}' & its place."
                        )
                        pick_ok_by_step[spec["step_id"]] = False
                        continue
                except Exception as exc:
                    print(f"[WARN] Pre-pick scene check skipped ({exc})", file=sys.stderr)

            if recorder is not None:
                recorder.set_label(f"{spec['step_id']} | {spec['instruction'][:36]}")
            step_start_perf = time.perf_counter()
            rec, prev_gray = run_step(
                cam_topic=args.cam_topic,
                endpoint=endpoint,
                api_key=api_key,
                model=model,
                system_prompt=system_prompt,
                executor=executor,
                prev_gray=prev_gray,
                step_spec=spec,
                timeout_s=args.timeout,
                held_min=args.held_min,
                held_max=args.held_max,
                vlm_width=args.vlm_width,
                strict_closed_loop_safety=(
                    args.run_closed_loop or args.run_corn_recovery or args.run_full_switch_demo or args.run_cleanup_demo
                ),
                visual_align_fn=align_fn,
                max_align_iters=args.max_align_iters,
                pick_align_fn=pick_align_fn,
                max_pick_align_iters=args.max_pick_align_iters,
                grasp_retry_fn=retry_fn,
                max_grasp_retries=args.max_grasp_retries,
                multi_view=args.multi_view,
                return_to_ready=(not args.skip_ready_return or idx == len(steps)),
                use_visual_xy=args.visual_xy,
            )
            step_end_perf = time.perf_counter()
            if recorder is not None:
                recorder.set_label(f"{spec['step_id']} -> {rec['final_skill_id']}")
            inter_gap_ms = ((step_start_perf - prev_step_end_perf) * 1000.0) if prev_step_end_perf is not None else 0.0
            t_decision = float(rec["latencies_ms"]["t_decision_ms"])
            switch_gap_ms = round(inter_gap_ms + t_decision, 2)
            t_local_sched_ms = round(
                inter_gap_ms
                + float(rec["latencies_ms"]["t_cam_ms"])
                + float(rec["latencies_ms"]["t_state_ms"])
                + float(rec["latencies_ms"]["t_trigger_ms"])
                + float(rec["latencies_ms"]["t_encode_ms"])
                + float(rec["latencies_ms"]["t_parse_guard_ms"]),
                2,
            )
            rec["latencies_ms"]["t_inter_step_ms"] = round(inter_gap_ms, 2)
            rec["latencies_ms"]["t_local_sched_ms"] = t_local_sched_ms
            rec["latencies_ms"]["switch_gap_ms"] = switch_gap_ms
            rec["latencies_ms"]["tts_ms"] = switch_gap_ms
            prev_step_end_perf = step_end_perf

            if str(rec.get("dispatched_skill_id", "")).startswith("pick_"):
                held_flag = bool(rec["dispatch"].get("grasp_held_ok", False))
                pick_ok_by_step[spec["step_id"]] = held_flag
                if not held_flag and not executor.dry_run:
                    print(
                        f"[FAILURE-DETECTED] '{spec['step_id']}' missed/slipped after {args.max_grasp_retries} retries "
                        f"(gripper={rec['dispatch'].get('gripper_pos_after')})."
                    )

            records.append(rec)
            with args.out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

            lat = rec["latencies_ms"]
            print(
                f"[{idx}/{len(steps)}] {rec['task_id']}/{rec['step_id']} | "
                f"grippers=({rec['left_gripper_pos']}, {rec['right_gripper_pos']}) | "
                f"raw={rec['raw_skill_id']} -> final={rec['final_skill_id']} delta={rec['delta_xyz']} "
                f"(expected={rec['expected_skill']}, match={rec['matched_expected']}, guard={rec['guard_triggered']}) | "
                f"switch_gap={lat['switch_gap_ms']:.1f}ms decision={lat['t_decision_ms']:.1f}ms (cloud={lat['t_cloud_rtt_ms']:.1f}ms, "
                f"cam={lat['t_cam_ms']:.1f}ms, state={lat['t_state_ms']:.1f}ms, "
                f"trig={lat['t_trigger_ms']:.1f}ms, enc={lat['t_encode_ms']:.1f}ms, "
                f"parse={lat['t_parse_guard_ms']:.2f}ms) | retry={lat['t_retry_ms']:.1f}ms | sdk={lat['t_sdk_exec_ms']:.1f}ms | "
                f"views={rec.get('num_views', 1)} uplink={rec['uplink_kb']:.1f}KB"
            )
            if rec["reason"]:
                print(f"    reason: {rec['reason']}")
            if rec["pick_align_trace"]:
                print(f"    pick_align_trace: {rec['pick_align_trace']}")
            if rec["retry_trace"]:
                print(f"    retry_trace: {rec['retry_trace']}")
            if rec["align_trace"]:
                print(f"    align_trace: {rec['align_trace']}")
            if rec["dispatch"].get("gripper_before_lift") is not None:
                print(f"    gripper_before_lift: {rec['dispatch']['gripper_before_lift']}")
            if rec["dispatch"].get("gripper_pos_after") is not None:
                print(f"    gripper_pos_after: {rec['dispatch']['gripper_pos_after']}")
            if rec["error"]:
                print(f"    error: {rec['error']}", file=sys.stderr)

        if not executor.dry_run:
            import rospy
            from sensor_msgs.msg import CompressedImage

            try:
                c = executor._client
                ready_joints = waypoints.get("tabletop_ready", {}).get("joints", {})
                for arm_key, arm_name in (("arm_left", c.arm_left_name), ("arm_right", c.arm_right_name)):
                    cur_arm = c.get_current_cartesian_pose(names=[arm_name])[0][:7]
                    if abs(float(cur_arm[1])) < CENTER_ZONE_Y_MARGIN and arm_key in ready_joints:
                        print(f"[POST-CLEANUP] Returning {arm_name} (y={cur_arm[1]:.3f}) cleanly to tabletop_ready...")
                        c.move_joints_position(
                            [arm_name], [ready_joints[arm_key]], duration=1.5, use_wbc=False, add_default_torso=False
                        )
            except Exception as exc:
                print(f"[WARN] Post-run arm park check skipped: {exc}", file=sys.stderr)

            try:
                snap_msg = rospy.wait_for_message(HEAD_CAM_TOPIC, CompressedImage, timeout=5.0)
                args.snapshot_out.parent.mkdir(parents=True, exist_ok=True)
                args.snapshot_out.write_bytes(bytes(snap_msg.data))
                print(f"[POST-RUN SNAPSHOT] {args.snapshot_out} ({len(snap_msg.data)} bytes)")
            except Exception as exc:
                print(f"[WARN] Could not save post-run snapshot: {exc}", file=sys.stderr)
    finally:
        if recorder is not None:
            video_path, video_frames = recorder.stop()
            print(f"[VIDEO SAVED] {video_path} ({video_frames} frames)")

    if records:
        print("\n=== Stage-by-Stage Latency Breakdown (ms) ===")
        stage_keys = [
            "t_inter_step_ms",
            "t_cam_ms",
            "t_state_ms",
            "t_trigger_ms",
            "t_encode_ms",
            "t_parse_guard_ms",
            "t_local_sched_ms",
            "t_cloud_rtt_ms",
            "t_decision_ms",
            "switch_gap_ms",
            "tts_ms",
            "t_pick_align_ms",
            "t_retry_ms",
            "t_align_ms",
            "t_sdk_exec_ms",
            "t_total_pipeline_ms",
        ]
        for k in stage_keys:
            vals = [float(r["latencies_ms"][k]) for r in records]
            print(
                f"  {k:20s}: min={min(vals):8.2f} | P50={_percentile(vals, 50):8.2f} "
                f"| P95={_percentile(vals, 95):8.2f} | mean={statistics.mean(vals):8.2f} | max={max(vals):8.2f}"
            )

        print("\n=== Task Switch (TTS) Breakdown: Thinking vs Mid-Switch Scheduling (ms) ===")
        tts_all = [float(r["latencies_ms"]["tts_ms"]) for r in records]
        think_all = [float(r["latencies_ms"]["t_cloud_rtt_ms"]) for r in records]
        sched_all = [float(r["latencies_ms"]["t_local_sched_ms"]) for r in records]

        def _fmt_stat(label: str, vals: List[float]) -> str:
            return (
                f"  {label:38s}: P50={_percentile(vals, 50):8.2f} | P95={_percentile(vals, 95):8.2f} "
                f"| mean={statistics.mean(vals):8.2f} | min={min(vals):8.2f} | max={max(vals):8.2f}"
            )

        print(_fmt_stat("Total TTS (all steps)", tts_all))
        if len(records) > 1:
            tts_sw = [float(r["latencies_ms"]["tts_ms"]) for r in records[1:]]
            think_sw = [float(r["latencies_ms"]["t_cloud_rtt_ms"]) for r in records[1:]]
            sched_sw = [float(r["latencies_ms"]["t_local_sched_ms"]) for r in records[1:]]
            print(_fmt_stat("Total TTS (switches only, step>=2)", tts_sw))
            print(_fmt_stat("Cloud Thinking (step>=2)", think_sw))
            print(_fmt_stat("Mid-Switch Scheduling (step>=2)", sched_sw))
        print(_fmt_stat("Cloud Thinking (t_cloud_rtt_ms, all)", think_all))
        print(_fmt_stat("Mid-Switch Scheduling (t_local_sched_ms, all)", sched_all))
        mean_tts = max(1e-6, statistics.mean(tts_all))
        mean_think = statistics.mean(think_all)
        mean_sched = statistics.mean(sched_all)
        sub_means = {
            sk: statistics.mean(float(r["latencies_ms"][sk]) for r in records)
            for sk in ("t_inter_step_ms", "t_cam_ms", "t_state_ms", "t_trigger_ms", "t_encode_ms", "t_parse_guard_ms")
        }
        print(
            f"  Share of Total TTS (mean={mean_tts:.2f} ms): "
            f"Thinking={mean_think:.2f}ms ({100.0 * mean_think / mean_tts:.1f}%), "
            f"Mid-Switch Sched={mean_sched:.2f}ms ({100.0 * mean_sched / mean_tts:.1f}%)"
        )
        print(
            "  Mid-Switch Sched sub-stage means (ms): "
            + ", ".join(f"{sk}={v:.2f} ({100.0 * v / mean_tts:.2f}%)" for sk, v in sub_means.items())
        )

        evaluated = [r for r in records if r["expected_skill"] is not None]
        if evaluated:
            matched_cnt = sum(1 for r in evaluated if r["matched_expected"])
            print("\n=== Routing & Safety Check ===")
            print(f"  Expected-skill match rate: {matched_cnt}/{len(evaluated)} ({100.0 * matched_cnt / len(evaluated):.1f}%)")
            err_cnt = sum(1 for r in records if r["error"])
            print(f"  Cloud/parse errors: {err_cnt}/{len(records)}")

        mean_uplink = statistics.mean(float(r["uplink_kb"]) for r in records)
        mean_cloud_ms = statistics.mean(float(r["latencies_ms"]["t_cloud_rtt_ms"]) for r in records)
        b1_calls_25s = 25
        ours_calls_25s = len(records)
        print("\n=== Analytical B1 (1Hz Polling) vs Ours (Event-Triggered Single-Slot, 25s Task) ===")
        print(f"  Measured single-frame uplink: {mean_uplink:.2f} KB | Measured mean cloud RTT: {mean_cloud_ms:.1f} ms")
        print(f"  B1 (1 Hz polling, 25s): ~{b1_calls_25s} calls, ~{b1_calls_25s * mean_uplink:.1f} KB uplink (exceeds 1 Hz capacity -> queue buildup)")
        print(f"  Ours ({ours_calls_25s} steps): {ours_calls_25s} calls, {ours_calls_25s * mean_uplink:.1f} KB uplink ({b1_calls_25s / max(1, ours_calls_25s):.1f}x reduction)")
    print(f"\n[LOGGED] {args.out}")
    return 0 if all(not r["error"] for r in records) else 1


if __name__ == "__main__":
    sys.exit(main())
