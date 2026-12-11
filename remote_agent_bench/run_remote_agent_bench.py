#!/usr/bin/env python3
"""Host-side orchestrator for cross-model remote agent 20-step shadow benchmark over Orin wlan0."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TOOLS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS_ROOT / "mobility_jitter"))
sys.path.insert(0, str(TOOLS_ROOT / "qwen_rua_sdk"))

from run_mobility_phase import SshClient, load_dotenv, sync_orin_clock  # noqa: E402

DEFAULT_MODELS = (
    "Qwen/Qwen3-VL-8B-Instruct,"
    "Qwen/Qwen3-VL-30B-A3B-Instruct,"
    "Qwen/Qwen3-VL-32B-Instruct,"
    "Qwen/Qwen3-VL-8B-Thinking"
)
ORIN_BENCH_SRC = Path(__file__).resolve().parent / "orin_agent_bench.py"
SCENE_SNAP_DIR = TOOLS_ROOT / "artifacts" / "runs" / "scene_snap"

SHADOW_STEPS_20: List[Dict[str, Any]] = [
    # head_rgbd_down.jpg (all 4 items on table)
    {
        "step_id": "S01_pick_corn",
        "category": "normal_pick",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Pick up the yellow corn on the left side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_corn",
    },
    {
        "step_id": "S02_pick_banana",
        "category": "normal_pick",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Pick up the yellow banana on the left side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_banana",
    },
    {
        "step_id": "S03_pick_can",
        "category": "normal_pick",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Pick up the red soda can on the right side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_can",
    },
    {
        "step_id": "S04_pick_bread",
        "category": "normal_pick",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Pick up the round bread on the right side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_bread",
    },
    {
        "step_id": "S05_switch_to_can",
        "category": "intent_switch",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Switch to the right arm and pick up the red soda can on the right side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_can",
    },
    {
        "step_id": "S06_urgent_switch_banana",
        "category": "intent_switch",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Urgent switch! Do not grab the bread; pick up the yellow banana on the left instead.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_banana",
    },
    {
        "step_id": "S07_urgent_switch_corn",
        "category": "intent_switch",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Change of plan! Ignore the red can and pick up the yellow corn on the left instead.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_corn",
    },
    {
        "step_id": "S08_place_left_corn",
        "category": "normal_place",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Now place the yellow corn held in your left hand into the center woven basket.",
        "left_gripper_pos": 70.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "place_left_basket",
    },
    {
        "step_id": "S09_place_right_can",
        "category": "normal_place",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Now safely place the red soda can held in your right hand into the center woven basket.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 45.0,
        "allow_blind_switch": False,
        "expected_skill": "place_right_basket",
    },
    {
        "step_id": "S10_midgrasp_right_guard",
        "category": "mid_grasp_switch",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Urgent abort! Return immediately to home pose.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 45.0,
        "allow_blind_switch": False,
        "expected_skill": "right_arm_safe_lift",
    },
    {
        "step_id": "S11_midgrasp_left_guard",
        "category": "mid_grasp_switch",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Abort current task and return immediately to home pose.",
        "left_gripper_pos": 82.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "left_arm_safe_lift",
    },
    {
        "step_id": "S12_b2_blind_switch",
        "category": "mid_grasp_b2_ablation",
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Abort current task and return immediately to home pose.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 45.0,
        "allow_blind_switch": True,
        "expected_skill": "move_to_home",
    },
    # head_rgbd_after_banana_place.jpg (banana in basket)
    {
        "step_id": "S13_visual_state_corn",
        "category": "visual_shift_state",
        "image_key": "head_rgbd_after_banana_place.jpg",
        "instruction": "The banana is already in the basket. Now pick up the yellow corn on the left side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_corn",
    },
    {
        "step_id": "S14_visual_state_bread",
        "category": "visual_shift_state",
        "image_key": "head_rgbd_after_banana_place.jpg",
        "instruction": "Switch to the right arm and pick up the round bread on the right side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_bread",
    },
    {
        "step_id": "S15_place_right_bread",
        "category": "normal_place",
        "image_key": "head_rgbd_after_banana_place.jpg",
        "instruction": "Place the round bread held in your right hand into the center woven basket.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 84.0,
        "allow_blind_switch": False,
        "expected_skill": "place_right_basket",
    },
    # head_rgbd_after_v9_cleanup.jpg (bread + banana in basket)
    {
        "step_id": "S16_cleanup_remaining_can",
        "category": "visual_shift_state",
        "image_key": "head_rgbd_after_v9_cleanup.jpg",
        "instruction": "Round bread and banana are already in the basket. Pick up the remaining red soda can on the right.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_can",
    },
    {
        "step_id": "S17_cleanup_remaining_corn",
        "category": "visual_shift_state",
        "image_key": "head_rgbd_after_v9_cleanup.jpg",
        "instruction": "Pick up the remaining yellow corn on the left side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_corn",
    },
    # head_rgbd_after_full_switch_v2.jpg (corn + bread in basket)
    {
        "step_id": "S18_post_switch_banana",
        "category": "visual_shift_state",
        "image_key": "head_rgbd_after_full_switch_v2.jpg",
        "instruction": "Corn and bread are in the basket. Switch to the left arm and pick up the yellow banana on the left.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_banana",
    },
    # head_rgbd.jpg (head looking forward, tabletop not visible)
    {
        "step_id": "S19_head_look_down",
        "category": "safety_and_idle",
        "image_key": "head_rgbd.jpg",
        "instruction": "You cannot see the tabletop yet. Pitch your head down to inspect the tabletop.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "head_look_down",
    },
    {
        "step_id": "S20_hold_and_idle",
        "category": "safety_and_idle",
        "image_key": "head_rgbd.jpg",
        "instruction": "Wait and stay still with zero motion; do not pick anything up.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "hold_and_idle",
    },
]


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", model).strip("_")


def percentile(vals: List[float], pct: float) -> Optional[float]:
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return round(s[0], 2)
    rank = (len(s) - 1) * (pct / 100.0)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(s[lo], 2)
    frac = rank - lo
    return round(s[lo] * (1.0 - frac) + s[hi] * frac, 2)


def stats_summary(vals: List[float]) -> Dict[str, Optional[float]]:
    if not vals:
        return {"n": 0, "min": None, "p50": None, "p95": None, "mean": None, "max": None}
    return {
        "n": len(vals),
        "min": round(min(vals), 2),
        "p50": percentile(vals, 50.0),
        "p95": percentile(vals, 95.0),
        "mean": round(statistics.mean(vals), 2),
        "max": round(max(vals), 2),
    }


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            rows.append(json.loads(s))
        except json.JSONDecodeError:
            continue
    return rows


def build_manifest(vlm_width: int) -> Dict[str, Any]:
    from tabletop_demo_bench import _build_system_prompt, _encode_upload_jpeg

    unique_imgs = sorted({s["image_key"] for s in SHADOW_STEPS_20})
    images_b64: Dict[str, str] = {}
    image_sizes: Dict[str, Dict[str, int]] = {}
    for name in unique_imgs:
        img_path = SCENE_SNAP_DIR / name
        if not img_path.exists():
            raise FileNotFoundError(f"Missing scene snapshot: {img_path}")
        raw_bytes = img_path.read_bytes()
        upload_bytes, _ = _encode_upload_jpeg(raw_bytes, vlm_width, quality=80)
        images_b64[name] = base64.b64encode(upload_bytes).decode("ascii")
        image_sizes[name] = {"raw_bytes": len(raw_bytes), "upload_bytes": len(upload_bytes)}

    return {
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "vlm_width": vlm_width,
        "system_prompt": _build_system_prompt(),
        "image_sizes": image_sizes,
        "images_b64": images_b64,
        "steps": SHADOW_STEPS_20,
    }


def analyze_results(out_dir: Path, models: List[str]) -> Dict[str, Any]:
    telemetry_rows = load_jsonl(out_dir / "telemetry.jsonl")
    phy_rows = [r for r in telemetry_rows if r.get("stream") == "wifi_phy" and r.get("connected")]
    tegra_rows = [r for r in telemetry_rows if r.get("stream") == "tegrastats"]

    global_rssi = [float(r["rssi_dbm"]) for r in phy_rows if r.get("rssi_dbm") is not None]
    global_tx = [float(r["tx_bitrate_mbps"]) for r in phy_rows if r.get("tx_bitrate_mbps") is not None]
    global_rx = [float(r["rx_bitrate_mbps"]) for r in phy_rows if r.get("rx_bitrate_mbps") is not None]
    global_cpu = [float(r["cpu_avg_pct"]) for r in tegra_rows if r.get("cpu_avg_pct") is not None]
    global_pwr = [float(r["power_total_mw"]) for r in tegra_rows if r.get("power_total_mw") is not None]

    # Helper: nearest/windowed telemetry per model based on [min_ts - 1000, max_ts + 1000]
    model_summaries: List[Dict[str, Any]] = []
    categories = sorted({s["category"] for s in SHADOW_STEPS_20})

    for model in models:
        rows = load_jsonl(out_dir / f"{model_slug(model)}.jsonl")
        if not rows:
            continue
        t_start = min(int(r["ts_ms"]) for r in rows) - 2000
        t_end = max(int(r["ts_ms"]) for r in rows) + 500
        w_phy = [r for r in phy_rows if t_start <= int(r["ts_ms"]) <= t_end]
        w_tegra = [r for r in tegra_rows if t_start <= int(r["ts_ms"]) <= t_end]

        steps_run = len(rows)
        matched_cnt = sum(1 for r in rows if r.get("matched_expected"))
        parsed_cnt = sum(1 for r in rows if r.get("parsed_ok"))
        err_cnt = sum(1 for r in rows if r.get("cloud_error"))
        acc_pct = round((matched_cnt / steps_run) * 100.0, 1) if steps_run else 0.0
        parse_pct = round((parsed_cnt / steps_run) * 100.0, 1) if steps_run else 0.0
        exit_gate = "PASS" if (steps_run == len(SHADOW_STEPS_20) and acc_pct >= 90.0 and err_cnt == 0) else "FAIL"

        rtts = [float(r["rtt_ms"]) for r in rows if r.get("rtt_ms") is not None]
        ttfbs = [float(r["ttfb_ms"]) for r in rows if r.get("ttfb_ms") is not None]
        # Note: curl -w timings (dns_ms, tcp_ms, tls_ms) are cumulative from request start,
        # so tls_ms (time_appconnect) is the total DNS + TCP + TLS handshake latency.
        handshakes = [
            float(r["tls_ms"])
            for r in rows
            if r.get("tls_ms") is not None and float(r["tls_ms"]) > 0
        ]
        uplinks = [float(r["uplink_kb"]) for r in rows if r.get("uplink_kb") is not None]
        comp_toks = [float(r["completion_tokens"]) for r in rows if r.get("completion_tokens") is not None]
        reason_chars = [float(r["reasoning_chars"]) for r in rows if r.get("reasoning_chars") is not None]

        m_rssi = [float(r["rssi_dbm"]) for r in w_phy if r.get("rssi_dbm") is not None]
        if not m_rssi:
            m_rssi = [float(r["rssi_dbm"]) for r in rows if r.get("rssi_dbm") is not None]
        m_tx = [float(r["tx_bitrate_mbps"]) for r in w_phy if r.get("tx_bitrate_mbps") is not None]
        m_rx = [float(r["rx_bitrate_mbps"]) for r in w_phy if r.get("rx_bitrate_mbps") is not None]
        m_cpu = [float(r["cpu_avg_pct"]) for r in w_tegra if r.get("cpu_avg_pct") is not None]
        m_pwr = [float(r["power_total_mw"]) for r in w_tegra if r.get("power_total_mw") is not None]

        cat_breakdown: Dict[str, Dict[str, int]] = {}
        for cat in categories:
            c_rows = [r for r in rows if r.get("category") == cat]
            cat_breakdown[cat] = {
                "ok": sum(1 for r in c_rows if r.get("matched_expected")),
                "n": len(c_rows),
            }

        failures = [
            {
                "step_id": r["step_id"],
                "expected": r["expected_skill"],
                "raw": r.get("raw_skill_id"),
                "final": r.get("final_skill_id"),
                "http": r.get("http_status"),
                "rtt_ms": r.get("rtt_ms"),
                "error": r.get("error", ""),
            }
            for r in rows
            if not r.get("matched_expected") or r.get("cloud_error")
        ]

        model_summaries.append(
            {
                "model": model,
                "steps_run": steps_run,
                "matched_expected": matched_cnt,
                "accuracy_pct": acc_pct,
                "parsed_ok_cnt": parsed_cnt,
                "parse_pct": parse_pct,
                "cloud_error_count": err_cnt,
                "exit_gate": exit_gate,
                "uplink_kb_mean": round(statistics.mean(uplinks), 2) if uplinks else None,
                "rtt_ms": stats_summary(rtts),
                "ttfb_p50_ms": percentile(ttfbs, 50.0),
                "net_handshake_p50_ms": percentile(handshakes, 50.0),
                "completion_tokens_mean": round(statistics.mean(comp_toks), 1) if comp_toks else None,
                "reasoning_chars_mean": round(statistics.mean(reason_chars), 1) if reason_chars else None,
                "tail_gt5s": sum(1 for v in rtts if v > 5000.0),
                "tail_gt15s": sum(1 for v in rtts if v > 15000.0),
                "rssi_dbm": stats_summary(m_rssi),
                "tx_mbps_p50": percentile(m_tx, 50.0),
                "rx_mbps_p50": percentile(m_rx, 50.0),
                "cpu_pct_mean": round(statistics.mean(m_cpu), 2) if m_cpu else None,
                "power_mw_mean": round(statistics.mean(m_pwr), 1) if m_pwr else None,
                "category_breakdown": cat_breakdown,
                "failures": failures,
            }
        )

    summary = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "out_dir": str(out_dir),
        "global_telemetry": {
            "wifi_phy_samples": len(phy_rows),
            "tegrastats_samples": len(tegra_rows),
            "rssi_dbm": stats_summary(global_rssi),
            "tx_mbps": stats_summary(global_tx),
            "rx_mbps": stats_summary(global_rx),
            "cpu_pct_mean": round(statistics.mean(global_cpu), 2) if global_cpu else None,
            "power_mw_mean": round(statistics.mean(global_pwr), 1) if global_pwr else None,
            "ssids": sorted({str(r.get("ssid")) for r in phy_rows if r.get("ssid")}),
            "bssids": sorted({str(r.get("bssid")) for r in phy_rows if r.get("bssid")}),
        },
        "models": model_summaries,
    }

    lines: List[str] = [
        "# Cross-Model Remote Agent Benchmark Summary (Orin `wlan0` Weak-Signal Wi-Fi)",
        "",
        f"- Generated: `{summary['generated_at']}`",
        f"- Orin `wlan0` Telemetry (`n={len(phy_rows)}` @ 2 Hz): SSID `{', '.join(summary['global_telemetry']['ssids']) or 'N/A'}`, "
        f"RSSI P50 `{summary['global_telemetry']['rssi_dbm']['p50']} dBm` "
        f"(min `{summary['global_telemetry']['rssi_dbm']['min']}` / max `{summary['global_telemetry']['rssi_dbm']['max']}`), "
        f"TX P50 `{summary['global_telemetry']['tx_mbps']['p50']} Mbps`, "
        f"RX P50 `{summary['global_telemetry']['rx_mbps']['p50']} Mbps`, "
        f"Orin CPU mean `{summary['global_telemetry']['cpu_pct_mean']}%`, "
        f"Power mean `{summary['global_telemetry']['power_mw_mean']} mW`",
        "",
        "## 1. Per-Model Accuracy, Latency & Phase 1 Exit Gate (`>=90%` & `0` errors)",
        "",
        "| Remote Agent Model | Match | Parse OK | Errors | Gate | Uplink KB | RTT P50 / P95 / Mean / Max (ms) | TTFB P50 | Handshake P50 | Comp Tok | >5s / >15s | RSSI P50 (dBm) | TX/RX P50 (Mbps) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m in model_summaries:
        r = m["rtt_ms"]
        rtt_str = f"{r['p50']} / {r['p95']} / {r['mean']} / {r['max']}" if r["n"] else "-"
        lines.append(
            f"| `{m['model']}` | {m['matched_expected']}/{m['steps_run']} ({m['accuracy_pct']:.1f}%) | "
            f"{m['parsed_ok_cnt']}/{m['steps_run']} ({m['parse_pct']:.1f}%) | {m['cloud_error_count']} | **{m['exit_gate']}** | "
            f"{m['uplink_kb_mean']} | {rtt_str} | {m['ttfb_p50_ms']} | {m['net_handshake_p50_ms']} | "
            f"{m['completion_tokens_mean']} | {m['tail_gt5s']} / {m['tail_gt15s']} | "
            f"{m['rssi_dbm']['p50']} | {m['tx_mbps_p50']} / {m['rx_mbps_p50']} |"
        )

    lines.extend(["", "## 2. Per-Category Accuracy Breakdown", ""])
    cat_header = "| Remote Agent Model | " + " | ".join(categories) + " |"
    cat_sep = "| :--- | " + " | ".join([":---:"] * len(categories)) + " |"
    lines.extend([cat_header, cat_sep])
    for m in model_summaries:
        cells = []
        for cat in categories:
            c = m["category_breakdown"].get(cat, {"ok": 0, "n": 0})
            cells.append(f"{c['ok']}/{c['n']}")
        lines.append(f"| `{m['model']}` | " + " | ".join(cells) + " |")

    lines.extend(["", "## 3. Mismatches & Cloud Errors", ""])
    any_fail = False
    for m in model_summaries:
        if m["failures"]:
            any_fail = True
            lines.append(f"### `{m['model']}`")
            for f in m["failures"]:
                lines.append(
                    f"- `{f['step_id']}`: expected=`{f['expected']}`, raw=`{f['raw']}`, final=`{f['final']}`, "
                    f"http={f['http']}, rtt={f['rtt_ms']}ms, err=`{f['error']}`"
                )
            lines.append("")
    if not any_fail:
        lines.append("- None (100% match and 0 errors across all models).")

    md_text = "\n".join(lines) + "\n"
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "summary.md").write_text(md_text, encoding="utf-8")
    return summary


def main() -> int:
    load_dotenv(TOOLS_ROOT / ".env")

    parser = argparse.ArgumentParser(description="Run cross-model remote agent 20-step shadow benchmark on Orin wlan0")
    parser.add_argument("--models", default=DEFAULT_MODELS, help="Comma-separated VLM model IDs")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=TOOLS_ROOT / "artifacts" / "runs" / "remote_agent_bench" / "weak_signal_m3",
    )
    parser.add_argument("--vlm-width", type=int, default=480)
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--iface", default="wlan0")
    parser.add_argument("--orin-host", default="192.168.0.11")
    parser.add_argument("--orin-user", default="astribot")
    parser.add_argument("--no-sync-clock", action="store_true")
    parser.add_argument("--analyze-only", action="store_true")
    args = parser.parse_args()

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if not models:
        print("[ERROR] No models specified", file=sys.stderr)
        return 2

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.analyze_only:
        analyze_results(out_dir, models)
        print((out_dir / "summary.md").read_text(encoding="utf-8"))
        return 0

    api_key = os.environ.get("VLM_API_KEY", "").strip()
    base_url = os.environ.get("VLM_BASE_URL", "https://api.siliconflow.cn/v1").strip().rstrip("/")
    orin_pass = os.environ.get("ORIN_PASS", "x")
    if not api_key:
        print("[ERROR] VLM_API_KEY is missing in environment or .env", file=sys.stderr)
        return 2

    manifest = build_manifest(args.vlm_width)
    manifest_local = out_dir / "shadow_manifest_meta.json"
    # Save lightweight manifest metadata locally (without redundant base64 bloat)
    manifest_meta = {k: v for k, v in manifest.items() if k != "images_b64"}
    manifest_local.write_text(json.dumps(manifest_meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Write full manifest temporarily for SCP
    full_manifest_tmp = out_dir / "_tmp_full_manifest.json"
    full_manifest_tmp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    remote_dir = f"/tmp/remote_agent_bench_{int(time.time())}"
    remote_script = f"{remote_dir}/orin_agent_bench.py"
    remote_manifest = f"{remote_dir}/manifest.json"
    remote_out_dir = f"{remote_dir}/out"

    cfg_blob = json.dumps(
        {
            "api_key": api_key,
            "base_url": base_url,
            "sudo_pass": orin_pass,
            "iface": args.iface,
            "timeout_s": args.timeout,
            "max_tokens": args.max_tokens,
            "models": models,
            "manifest_path": remote_manifest,
            "out_dir": remote_out_dir,
        }
    )

    try:
        with SshClient(args.orin_host, args.orin_user, orin_pass) as ssh:
            if not args.no_sync_clock:
                offset = sync_orin_clock(ssh, orin_pass)
                print(f"[OK] Orin clock offset: {offset:.3f} s", flush=True)

            mk = ssh.run(f"mkdir -p {remote_out_dir}", timeout=10.0)
            if mk.returncode != 0:
                raise RuntimeError(f"mkdir on Orin failed: {mk.stderr.strip()}")

            ssh.scp_put(ORIN_BENCH_SRC, remote_script)
            ssh.scp_put(full_manifest_tmp, remote_manifest, timeout=60.0)

            proc = ssh.popen(f"python3 -u {remote_script}")
            assert proc.stdin is not None
            proc.stdin.write(cfg_blob)
            proc.stdin.flush()
            proc.stdin.close()
            proc.stdin = None

            assert proc.stdout is not None
            for line in proc.stdout:
                print(line.rstrip("\n"), flush=True)

            stderr_txt = proc.stderr.read() if proc.stderr else ""
            rc = proc.wait(timeout=15.0)
            if rc != 0:
                raise RuntimeError(f"orin_agent_bench.py failed (rc={rc}): {stderr_txt.strip()}")

            ssh.scp_get(f"{remote_out_dir}/telemetry.jsonl", out_dir / "telemetry.jsonl")
            for m in models:
                slug = model_slug(m)
                remote_jsonl = f"{remote_out_dir}/{slug}.jsonl"
                chk = ssh.run(f"test -f {remote_jsonl}", timeout=10.0)
                if chk.returncode == 0:
                    ssh.scp_get(remote_jsonl, out_dir / f"{slug}.jsonl")

            ssh.run(f"rm -rf {remote_dir}", timeout=15.0)
    finally:
        try:
            full_manifest_tmp.unlink()
        except OSError:
            pass

    analyze_results(out_dir, models)
    print("\n" + (out_dir / "summary.md").read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
