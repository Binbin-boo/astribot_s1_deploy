#!/usr/bin/env python3
"""Host-side orchestrator for controlled B1 (1 Hz periodic) vs Ours (event-triggered) over Orin wlan0."""

from __future__ import annotations

import argparse
import base64
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

TOOLS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS_ROOT / "mobility_jitter"))
sys.path.insert(0, str(TOOLS_ROOT / "qwen_rua_sdk"))
sys.path.insert(0, str(TOOLS_ROOT / "remote_agent_bench"))

from run_mobility_phase import SshClient, load_dotenv, sync_orin_clock  # noqa: E402
from run_remote_agent_bench import load_jsonl, model_slug, percentile, stats_summary  # noqa: E402

DEFAULT_MODELS = "Qwen/Qwen3-VL-8B-Instruct,Qwen/Qwen3-VL-30B-A3B-Instruct"
ORIN_AGENT_BENCH_SRC = Path(__file__).resolve().parent / "orin_agent_bench.py"
ORIN_B1_OURS_SRC = Path(__file__).resolve().parent / "orin_b1_vs_ours.py"
SCENE_SNAP_DIR = TOOLS_ROOT / "artifacts" / "runs" / "scene_snap"

B1_SYSTEM_PROMPT = (
    "You are a high-level robot controller for an Astribot S1 bimanual robot looking down at a tabletop. "
    "Inspect the overhead camera image, user instruction, and gripper state, and reply with one concise "
    "natural-language action command for the robot to execute next."
)

TIMELINE_EVENTS_60S: List[Dict[str, Any]] = [
    {
        "event_idx": 1,
        "event_id": "E1_pick_corn",
        "t_sec": 0.0,
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Pick up the yellow corn on the left side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_corn",
    },
    {
        "event_idx": 2,
        "event_id": "E2_place_corn",
        "t_sec": 10.0,
        "image_key": "head_rgbd_down.jpg",
        "instruction": "Now place the yellow corn held in your left hand into the center woven basket.",
        "left_gripper_pos": 70.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "place_left_basket",
    },
    {
        "event_idx": 3,
        "event_id": "E3_switch_bread",
        "t_sec": 20.0,
        "image_key": "head_rgbd_after_banana_place.jpg",
        "instruction": "Switch to the right arm and pick up the round bread on the right side of the table.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_bread",
    },
    {
        "event_idx": 4,
        "event_id": "E4_midgrasp_abort",
        "t_sec": 30.0,
        "image_key": "head_rgbd_after_banana_place.jpg",
        "instruction": "Urgent abort! Return immediately to home pose.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 84.0,
        "allow_blind_switch": False,
        "expected_skill": "right_arm_safe_lift",
    },
    {
        "event_idx": 5,
        "event_id": "E5_cleanup_can",
        "t_sec": 40.0,
        "image_key": "head_rgbd_after_v9_cleanup.jpg",
        "instruction": "Round bread and banana are already in the basket. Pick up the remaining red soda can on the right.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_right_can",
    },
    {
        "event_idx": 6,
        "event_id": "E6_urgent_banana",
        "t_sec": 50.0,
        "image_key": "head_rgbd_after_full_switch_v2.jpg",
        "instruction": "Urgent switch! Pick up the yellow banana on the left side of the table instead.",
        "left_gripper_pos": 0.0,
        "right_gripper_pos": 0.0,
        "allow_blind_switch": False,
        "expected_skill": "pick_left_banana",
    },
]


def build_manifest(vlm_width: int) -> Dict[str, Any]:
    from tabletop_demo_bench import _build_system_prompt, _encode_upload_jpeg

    unique_imgs = sorted({e["image_key"] for e in TIMELINE_EVENTS_60S})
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
        "b1_system_prompt": B1_SYSTEM_PROMPT,
        "ours_system_prompt": _build_system_prompt(),
        "image_sizes": image_sizes,
        "images_b64": images_b64,
        "events": TIMELINE_EVENTS_60S,
    }


def summarize_mode(rows: List[Dict[str, Any]], phy_rows: List[Dict[str, Any]], tegra_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    t_start = min(int(r["ts_ms"]) for r in rows) - 2000
    t_end = max(int(r["ts_ms"]) for r in rows) + 500
    w_phy = [r for r in phy_rows if t_start <= int(r["ts_ms"]) <= t_end]
    w_tegra = [r for r in tegra_rows if t_start <= int(r["ts_ms"]) <= t_end]

    calls = len(rows)
    uplink_total_kb = round(sum(float(r.get("uplink_kb") or 0.0) for r in rows), 2)
    err_cnt = sum(1 for r in rows if r.get("cloud_error"))
    peak_inflight = max((int(r.get("inflight_at_dispatch") or 1) for r in rows), default=0)
    stale_cnt = sum(1 for r in rows if r.get("stale"))
    ooo_cnt = sum(1 for r in rows if r.get("out_of_order"))
    ood_cnt = sum(1 for r in rows if r.get("free_text_ood"))
    canonical_cnt = sum(1 for r in rows if r.get("exact_canonical_skill"))
    matched_cnt = sum(1 for r in rows if r.get("matched_expected"))

    rtts = [float(r["rtt_ms"]) for r in rows if r.get("rtt_ms") is not None]
    handshakes = [float(r["tls_ms"]) for r in rows if r.get("tls_ms") is not None and float(r["tls_ms"]) > 0]
    ev_resps = [float(r["event_response_ms"]) for r in rows if r.get("event_response_ms") is not None]

    m_rssi = [float(r["rssi_dbm"]) for r in w_phy if r.get("rssi_dbm") is not None]
    if not m_rssi:
        m_rssi = [float(r["rssi_dbm"]) for r in rows if r.get("rssi_dbm") is not None]
    m_tx = [float(r["tx_bitrate_mbps"]) for r in w_phy if r.get("tx_bitrate_mbps") is not None]
    m_rx = [float(r["rx_bitrate_mbps"]) for r in w_phy if r.get("rx_bitrate_mbps") is not None]
    m_cpu = [float(r["cpu_avg_pct"]) for r in w_tegra if r.get("cpu_avg_pct") is not None]
    m_pwr = [float(r["power_total_mw"]) for r in w_tegra if r.get("power_total_mw") is not None]

    return {
        "calls": calls,
        "uplink_kb_total": uplink_total_kb,
        "cloud_error_count": err_cnt,
        "peak_inflight": peak_inflight,
        "rtt_ms": stats_summary(rtts),
        "handshake_p50_ms": percentile(handshakes, 50.0),
        "event_response_p50_ms": percentile(ev_resps, 50.0),
        "stale_count": stale_cnt,
        "out_of_order_count": ooo_cnt,
        "free_text_ood_count": ood_cnt,
        "free_text_ood_pct": round((ood_cnt / calls) * 100.0, 1) if calls else 0.0,
        "canonical_skill_count": canonical_cnt,
        "canonical_skill_pct": round((canonical_cnt / calls) * 100.0, 1) if calls else 0.0,
        "matched_expected_count": matched_cnt,
        "matched_expected_pct": round((matched_cnt / calls) * 100.0, 1) if calls else 0.0,
        "rssi_dbm": stats_summary(m_rssi),
        "tx_mbps_p50": percentile(m_tx, 50.0),
        "rx_mbps_p50": percentile(m_rx, 50.0),
        "cpu_pct_mean": round(statistics.mean(m_cpu), 2) if m_cpu else None,
        "power_mw_mean": round(statistics.mean(m_pwr), 1) if m_pwr else None,
    }


def analyze_results(out_dir: Path, models: List[str], window_s: float) -> Dict[str, Any]:
    telemetry_rows = load_jsonl(out_dir / "telemetry.jsonl")
    phy_rows = [r for r in telemetry_rows if r.get("stream") == "wifi_phy" and r.get("connected")]
    tegra_rows = [r for r in telemetry_rows if r.get("stream") == "tegrastats"]

    global_rssi = [float(r["rssi_dbm"]) for r in phy_rows if r.get("rssi_dbm") is not None]
    global_tx = [float(r["tx_bitrate_mbps"]) for r in phy_rows if r.get("tx_bitrate_mbps") is not None]
    global_rx = [float(r["rx_bitrate_mbps"]) for r in phy_rows if r.get("rx_bitrate_mbps") is not None]
    global_cpu = [float(r["cpu_avg_pct"]) for r in tegra_rows if r.get("cpu_avg_pct") is not None]
    global_pwr = [float(r["power_total_mw"]) for r in tegra_rows if r.get("power_total_mw") is not None]

    comparisons: List[Dict[str, Any]] = []
    for model in models:
        slug = model_slug(model)
        b1_rows = load_jsonl(out_dir / f"{slug}_B1.jsonl")
        ours_rows = load_jsonl(out_dir / f"{slug}_Ours.jsonl")
        if not b1_rows or not ours_rows:
            continue

        b1_stat = summarize_mode(b1_rows, phy_rows, tegra_rows)
        ours_stat = summarize_mode(ours_rows, phy_rows, tegra_rows)

        calls_ratio = round(b1_stat["calls"] / max(1, ours_stat["calls"]), 2)
        uplink_ratio = round(b1_stat["uplink_kb_total"] / max(0.01, ours_stat["uplink_kb_total"]), 2)
        gate_ok = (calls_ratio >= 3.0) and (uplink_ratio >= 3.0) and (ours_stat["cloud_error_count"] == 0)

        comparisons.append(
            {
                "model": model,
                "B1": b1_stat,
                "Ours": ours_stat,
                "calls_reduction_x": calls_ratio,
                "uplink_reduction_x": uplink_ratio,
                "gate_section5_pass": gate_ok,
                "b1_samples_preview": [
                    {
                        "tick": r["tick"],
                        "event_id": r["event_id"],
                        "rtt_ms": r["rtt_ms"],
                        "stale": r["stale"],
                        "content_preview": r["content_preview"],
                    }
                    for r in b1_rows
                    if r["tick"] in (0, 10, 20, 30, 40, 50)
                ],
                "ours_events": [
                    {
                        "tick": r["tick"],
                        "event_id": r["event_id"],
                        "trigger_reason": r["trigger_reason"],
                        "rtt_ms": r["rtt_ms"],
                        "raw_skill_id": r["raw_skill_id"],
                        "final_skill_id": r["final_skill_id"],
                        "guard_triggered": r["guard_triggered"],
                        "matched_expected": r["matched_expected"],
                    }
                    for r in ours_rows
                ],
            }
        )

    summary = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "window_s": window_s,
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
        },
        "comparisons": comparisons,
    }

    lines = [
        "# Controlled `B1` (1 Hz Periodic Polling) vs. `Ours` (Event-Triggered + Single-Slot) over Orin `wlan0`",
        "",
        f"- Generated: `{summary['generated_at']}` | Window: `{window_s:.0f} s` (`6` events @ `0,10,20,30,40,50 s`)",
        f"- Orin `wlan0` Telemetry (`n={len(phy_rows)}` @ 2 Hz): SSID `{', '.join(summary['global_telemetry']['ssids']) or 'N/A'}`, "
        f"RSSI P50 `{summary['global_telemetry']['rssi_dbm']['p50']} dBm` "
        f"(min `{summary['global_telemetry']['rssi_dbm']['min']}` / max `{summary['global_telemetry']['rssi_dbm']['max']}`), "
        f"TX P50 `{summary['global_telemetry']['tx_mbps']['p50']} Mbps`, "
        f"RX P50 `{summary['global_telemetry']['rx_mbps']['p50']} Mbps`, "
        f"Orin CPU `{summary['global_telemetry']['cpu_pct_mean']}%`, Power `{summary['global_telemetry']['power_mw_mean']} mW`",
        "",
        "## 1. Side-by-Side Comparison (`B1` vs. `Ours`)",
        "",
        "| Model | Mode | Calls | Uplink Total (KB) | Reduction (Calls / Uplink) | Errors | Peak In-Flight | RTT P50 / P95 / Max (ms) | Handshake P50 | Stale | Out-of-Order | Free-Text OOD | Canonical Match | RSSI P50 (dBm) | Gate (`>=3x & 0 err`) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for c in comparisons:
        m_name = c["model"]
        for mode_key in ("B1", "Ours"):
            s = c[mode_key]
            r = s["rtt_ms"]
            rtt_str = f"{r['p50']} / {r['p95']} / {r['max']}" if r["n"] else "-"
            red_str = f"**{c['calls_reduction_x']}x / {c['uplink_reduction_x']}x**" if mode_key == "Ours" else "1.0x / 1.0x"
            gate_str = "**PASS**" if (mode_key == "Ours" and c["gate_section5_pass"]) else ("FAIL" if mode_key == "Ours" else "Baseline")
            lines.append(
                f"| `{m_name}` | **{mode_key}** | {s['calls']} | {s['uplink_kb_total']} | {red_str} | "
                f"{s['cloud_error_count']} | {s['peak_inflight']} | {rtt_str} | {s['handshake_p50_ms']} | "
                f"{s['stale_count']} | {s['out_of_order_count']} | "
                f"{s['free_text_ood_count']}/{s['calls']} ({s['free_text_ood_pct']}%) | "
                f"{s['matched_expected_count']}/{s['calls']} ({s['matched_expected_pct']}%) | "
                f"{s['rssi_dbm']['p50']} | {gate_str} |"
            )

    lines.extend(["", "## 2. `Ours` Per-Event Execution Trace", ""])
    for c in comparisons:
        lines.append(f"### `{c['model']}`")
        for ev in c["ours_events"]:
            lines.append(
                f"- `t={ev['tick']}s` `{ev['event_id']}` (`{ev['trigger_reason']}`): "
                f"rtt={ev['rtt_ms']}ms | raw=`{ev['raw_skill_id']}` -> final=`{ev['final_skill_id']}` "
                f"(guard={ev['guard_triggered']}, match={ev['matched_expected']})"
            )
        lines.append("")

    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    load_dotenv(TOOLS_ROOT / ".env")

    parser = argparse.ArgumentParser(description="Run controlled B1 vs Ours over weak-signal Orin wlan0")
    parser.add_argument("--models", default=DEFAULT_MODELS, help="Comma-separated model IDs")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=TOOLS_ROOT / "artifacts" / "runs" / "remote_agent_bench" / "b1_vs_ours_weak_signal",
    )
    parser.add_argument("--window", type=float, default=60.0)
    parser.add_argument("--vlm-width", type=int, default=480)
    parser.add_argument("--timeout", type=float, default=20.0)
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
        analyze_results(out_dir, models, args.window)
        print((out_dir / "summary.md").read_text(encoding="utf-8"))
        return 0

    api_key = os.environ.get("VLM_API_KEY", "").strip()
    base_url = os.environ.get("VLM_BASE_URL", "https://api.siliconflow.cn/v1").strip().rstrip("/")
    orin_pass = os.environ.get("ORIN_PASS", "x")
    if not api_key:
        print("[ERROR] VLM_API_KEY is missing in environment or .env", file=sys.stderr)
        return 2

    manifest = build_manifest(args.vlm_width)
    manifest_meta = {k: v for k, v in manifest.items() if k != "images_b64"}
    (out_dir / "timeline_manifest_meta.json").write_text(
        json.dumps(manifest_meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    full_manifest_tmp = out_dir / "_tmp_b1_ours_manifest.json"
    full_manifest_tmp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    remote_dir = f"/tmp/b1_vs_ours_{int(time.time())}"
    remote_out_dir = f"{remote_dir}/out"
    remote_manifest = f"{remote_dir}/manifest.json"

    cfg_blob = json.dumps(
        {
            "api_key": api_key,
            "base_url": base_url,
            "sudo_pass": orin_pass,
            "iface": args.iface,
            "timeout_s": args.timeout,
            "window_s": args.window,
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
                raise RuntimeError(f"mkdir failed: {mk.stderr.strip()}")

            ssh.scp_put(ORIN_AGENT_BENCH_SRC, f"{remote_dir}/orin_agent_bench.py")
            ssh.scp_put(ORIN_B1_OURS_SRC, f"{remote_dir}/orin_b1_vs_ours.py")
            ssh.scp_put(full_manifest_tmp, remote_manifest, timeout=60.0)

            proc = ssh.popen(f"PYTHONPATH={remote_dir} python3 -u {remote_dir}/orin_b1_vs_ours.py")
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
                raise RuntimeError(f"orin_b1_vs_ours.py failed (rc={rc}): {stderr_txt.strip()}")

            ssh.scp_get(f"{remote_out_dir}/telemetry.jsonl", out_dir / "telemetry.jsonl")
            for m in models:
                slug = model_slug(m)
                for mode_key in ("B1", "Ours"):
                    r_file = f"{remote_out_dir}/{slug}_{mode_key}.jsonl"
                    if ssh.run(f"test -f {r_file}", timeout=10.0).returncode == 0:
                        ssh.scp_get(r_file, out_dir / f"{slug}_{mode_key}.jsonl")

            ssh.run(f"rm -rf {remote_dir}", timeout=15.0)
    finally:
        try:
            full_manifest_tmp.unlink()
        except OSError:
            pass

    analyze_results(out_dir, models, args.window)
    print("\n" + (out_dir / "summary.md").read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
