#!/usr/bin/env python3
"""Run tabletop_demo_bench.py closed-loop on real S1 routing all VLM traffic through Orin wlan0 proxy."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

TOOLS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS_ROOT / "mobility_jitter"))
sys.path.insert(0, str(TOOLS_ROOT / "remote_agent_bench"))

from run_mobility_phase import SshClient, load_dotenv, sync_orin_clock  # noqa: E402
from run_remote_agent_bench import load_jsonl, percentile, stats_summary  # noqa: E402

ORIN_AGENT_BENCH_SRC = Path(__file__).resolve().parent / "orin_agent_bench.py"
ORIN_PROXY_SRC = Path(__file__).resolve().parent / "orin_wlan0_proxy.py"
ENV_SH = TOOLS_ROOT / "qwen_rua_sdk" / "env_qwen_sdk.sh"
BENCH_PY = TOOLS_ROOT / "qwen_rua_sdk" / "tabletop_demo_bench.py"


def build_combined_summary(
    model: str,
    run_tag: str,
    bench_jsonl: Path,
    telemetry_jsonl: Path,
    requests_jsonl: Path,
    video_path: Path,
    snapshot_path: Path,
) -> Dict[str, Any]:
    bench_rows = load_jsonl(bench_jsonl)
    tele_rows = load_jsonl(telemetry_jsonl)
    req_rows = load_jsonl(requests_jsonl)

    phy_rows = [r for r in tele_rows if r.get("stream") == "wifi_phy" and r.get("connected")]
    tegra_rows = [r for r in tele_rows if r.get("stream") == "tegrastats"]

    evaluated = [r for r in bench_rows if r.get("expected_skill") is not None]
    matched = sum(1 for r in evaluated if r.get("matched_expected"))
    err_cnt = sum(1 for r in bench_rows if r.get("error"))

    tts_all = [float(r["latencies_ms"]["tts_ms"]) for r in bench_rows]
    cloud_all = [float(r["latencies_ms"]["t_cloud_rtt_ms"]) for r in bench_rows]
    sched_all = [float(r["latencies_ms"]["t_local_sched_ms"]) for r in bench_rows]

    rssi_vals = [float(r["rssi_dbm"]) for r in phy_rows if r.get("rssi_dbm") is not None]
    tx_vals = [float(r["tx_bitrate_mbps"]) for r in phy_rows if r.get("tx_bitrate_mbps") is not None]
    rx_vals = [float(r["rx_bitrate_mbps"]) for r in phy_rows if r.get("rx_bitrate_mbps") is not None]
    cpu_vals = [float(r["cpu_avg_pct"]) for r in tegra_rows if r.get("cpu_avg_pct") is not None]
    pwr_vals = [float(r["power_total_mw"]) for r in tegra_rows if r.get("power_total_mw") is not None]
    tls_vals = [float(r["tls_ms"]) for r in req_rows if r.get("tls_ms") is not None and float(r["tls_ms"]) > 0]
    proxy_rtt_vals = [float(r["rtt_ms"]) for r in req_rows if r.get("rtt_ms") is not None]

    mean_tts = statistics.mean(tts_all) if tts_all else 0.0
    mean_cloud = statistics.mean(cloud_all) if cloud_all else 0.0
    mean_sched = statistics.mean(sched_all) if sched_all else 0.0

    steps_summary = []
    for r in bench_rows:
        disp = r.get("dispatch") or {}
        steps_summary.append(
            {
                "step_id": r.get("step_id"),
                "expected": r.get("expected_skill"),
                "raw": r.get("raw_skill_id"),
                "final": r.get("final_skill_id"),
                "matched": r.get("matched_expected"),
                "guard_triggered": r.get("guard_triggered"),
                "tts_ms": r["latencies_ms"].get("tts_ms"),
                "t_cloud_rtt_ms": r["latencies_ms"].get("t_cloud_rtt_ms"),
                "t_local_sched_ms": r["latencies_ms"].get("t_local_sched_ms"),
                "t_sdk_exec_ms": r["latencies_ms"].get("t_sdk_exec_ms"),
                "t_pick_align_ms": r["latencies_ms"].get("t_pick_align_ms"),
                "t_align_ms": r["latencies_ms"].get("t_align_ms"),
                "num_views": r.get("num_views", 1),
                "uplink_kb": r.get("uplink_kb"),
                "pick_align_steps": len(r.get("pick_align_trace") or disp.get("pick_align_trace") or []),
                "place_align_steps": len(r.get("align_trace") or disp.get("align_trace") or []),
                "grasp_held_ok": disp.get("grasp_held_ok"),
                "gripper_before_lift": disp.get("gripper_before_lift"),
                "gripper_pos_after": disp.get("gripper_pos_after"),
                "dual_arm_guard": disp.get("dual_arm_guard"),
                "visual_target_xy": disp.get("visual_target_xy"),
                "retry_count": len(disp.get("retry_trace") or []),
                "error": r.get("error", ""),
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "model": model,
        "run_tag": run_tag,
        "bench_jsonl": str(bench_jsonl),
        "video_path": str(video_path) if video_path and str(video_path) != "." else "",
        "snapshot_path": str(snapshot_path) if snapshot_path and str(snapshot_path) != "." else "",
        "routing": {
            "steps_executed": len(bench_rows),
            "matched_expected": matched,
            "evaluated": len(evaluated),
            "match_pct": round((matched / len(evaluated)) * 100.0, 1) if evaluated else 0.0,
            "cloud_or_parse_errors": err_cnt,
            "uplink_kb_mean": round(statistics.mean(float(r["uplink_kb"]) for r in bench_rows), 2) if bench_rows else None,
        },
        "tts_ms": stats_summary(tts_all),
        "cloud_thinking_ms": stats_summary(cloud_all),
        "local_sched_ms": stats_summary(sched_all),
        "tts_share_pct": {
            "thinking_pct": round((mean_cloud / mean_tts) * 100.0, 1) if mean_tts > 0 else None,
            "local_sched_pct": round((mean_sched / mean_tts) * 100.0, 1) if mean_tts > 0 else None,
        },
        "orin_wlan0": {
            "proxy_requests": len(req_rows),
            "proxy_errors": sum(1 for r in req_rows if r.get("error")),
            "proxy_rtt_ms": stats_summary(proxy_rtt_vals),
            "handshake_p50_ms": percentile(tls_vals, 50.0),
            "wifi_phy_samples": len(phy_rows),
            "rssi_dbm": stats_summary(rssi_vals),
            "tx_mbps_p50": percentile(tx_vals, 50.0),
            "rx_mbps_p50": percentile(rx_vals, 50.0),
            "cpu_pct_mean": round(statistics.mean(cpu_vals), 2) if cpu_vals else None,
            "power_mw_mean": round(statistics.mean(pwr_vals), 1) if pwr_vals else None,
        },
        "steps": steps_summary,
    }


def main() -> int:
    load_dotenv(TOOLS_ROOT / ".env")

    parser = argparse.ArgumentParser(description="Run closed-loop or shadow tabletop demo routed over Orin wlan0 proxy")
    parser.add_argument("--model", required=True)
    parser.add_argument("--run-tag", required=True)
    parser.add_argument("--mode", choices=("shadow", "execute"), default="execute")
    parser.add_argument("--out-subdir", default="weak_signal_closed_loop")
    parser.add_argument("--suite-flag", default="--run-closed-loop")
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--orin-host", default="192.168.0.11")
    parser.add_argument("--orin-user", default="astribot")
    parser.add_argument("--confirm-real-robot", action="store_true")
    args = parser.parse_args()

    if args.mode == "execute" and not args.confirm_real_robot:
        print("[SAFETY BLOCK] --mode execute requires --confirm-real-robot.", file=sys.stderr)
        return 2

    upstream_base_url = os.environ.get("VLM_BASE_URL", "https://api.siliconflow.cn/v1").strip().rstrip("/")
    orin_pass = os.environ.get("ORIN_PASS", "x")
    ts_tag = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")

    file_prefix = "shadow" if args.mode == "shadow" else "real"
    bench_jsonl = TOOLS_ROOT / "artifacts" / "runs" / "qwen_rua_demo" / f"{file_prefix}_{args.run_tag}.jsonl"
    if args.mode == "execute":
        snapshot_path = TOOLS_ROOT / "artifacts" / "runs" / "scene_snap" / f"head_rgbd_after_{args.run_tag}.jpg"
        video_path = TOOLS_ROOT / "artifacts" / "runs" / "videos" / f"{ts_tag}_{args.run_tag}.mp4"
    else:
        snapshot_path = Path("")
        video_path = Path("")
    proxy_out_local = TOOLS_ROOT / "artifacts" / "runs" / "remote_agent_bench" / args.out_subdir / args.run_tag
    proxy_out_local.mkdir(parents=True, exist_ok=True)
    if bench_jsonl.exists():
        bench_jsonl.unlink()

    remote_dir = f"/tmp/wlan0_proxy_{int(time.time())}"
    remote_out = f"{remote_dir}/out"

    cfg_blob = json.dumps(
        {
            "upstream_base_url": upstream_base_url,
            "sudo_pass": orin_pass,
            "iface": "wlan0",
            "bind_host": args.orin_host,
            "port": args.port,
            "out_dir": remote_out,
        }
    )

    rc_bench = 1
    with SshClient(args.orin_host, args.orin_user, orin_pass) as ssh:
        offset = sync_orin_clock(ssh, orin_pass)
        print(f"[OK] Orin clock offset: {offset:.3f} s", flush=True)
        ssh.run(f"pkill -TERM -f orin_wlan0_proxy.py || true", timeout=10.0)
        mk = ssh.run(f"mkdir -p {remote_out}", timeout=10.0)
        if mk.returncode != 0:
            raise RuntimeError(f"Orin mkdir failed: {mk.stderr.strip()}")

        ssh.scp_put(ORIN_AGENT_BENCH_SRC, f"{remote_dir}/orin_agent_bench.py")
        ssh.scp_put(ORIN_PROXY_SRC, f"{remote_dir}/orin_wlan0_proxy.py")

        proxy_proc = ssh.popen(f"PYTHONPATH={remote_dir} python3 -u {remote_dir}/orin_wlan0_proxy.py")
        assert proxy_proc.stdin is not None
        proxy_proc.stdin.write(cfg_blob)
        proxy_proc.stdin.flush()
        proxy_proc.stdin.close()
        proxy_proc.stdin = None

        try:
            health_url = f"http://{args.orin_host}:{args.port}/health"
            ready_info = None
            for _ in range(25):
                if proxy_proc.poll() is not None:
                    err_s = proxy_proc.stderr.read() if proxy_proc.stderr else ""
                    out_s = proxy_proc.stdout.read() if proxy_proc.stdout else ""
                    raise RuntimeError(f"Orin proxy exited early ({proxy_proc.returncode}): {err_s} {out_s}")
                try:
                    with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                        if resp.getcode() == 200:
                            data = json.loads(resp.read().decode("utf-8"))
                            if data.get("ok") and (data.get("phy") or {}).get("connected"):
                                ready_info = data
                                break
                except Exception:
                    pass
                time.sleep(0.4)
            if ready_info is None:
                raise RuntimeError("Timed out waiting for Orin wlan0 proxy /health")
            print(f"[PROXY HEALTH] {json.dumps(ready_info, ensure_ascii=False)}", flush=True)

            proxy_base = f"http://{args.orin_host}:{args.port}/v1"
            if args.mode == "shadow":
                cmd_str = (
                    f"source {shlex.quote(str(ENV_SH))} && "
                    f"export VLM_BASE_URL={shlex.quote(proxy_base)} && "
                    f"export VLM_MODEL={shlex.quote(args.model)} && "
                    f"/home/astribot/core-wam/.venv/bin/python -u {shlex.quote(str(BENCH_PY))} "
                    f"--mode shadow --no-record-video {args.suite_flag} --multi-view "
                    f"--cam-topic /astribot_camera/head_rgbd/color_compress/compressed "
                    f"--vlm-width 480 --timeout {args.timeout:.1f} --held-min 10.0 --held-max 90.0 "
                    f"--out {shlex.quote(str(bench_jsonl))}"
                )
            else:
                cmd_str = (
                    f"source {shlex.quote(str(ENV_SH))} && "
                    f"export VLM_BASE_URL={shlex.quote(proxy_base)} && "
                    f"export VLM_MODEL={shlex.quote(args.model)} && "
                    f"printf 'yes\\n' | /home/astribot/core-wam/.venv/bin/python -u {shlex.quote(str(BENCH_PY))} "
                    f"--mode execute --confirm-real-robot {args.suite_flag} "
                    f"--multi-view --visual-align --max-pick-align-iters 1 --max-align-iters 1 --skip-ready-return --visual-xy "
                    f"--cam-topic /astribot_camera/head_rgbd/color_compress/compressed "
                    f"--vlm-width 480 --timeout {args.timeout:.1f} --held-min 10.0 --held-max 90.0 --max-grasp-retries 2 "
                    f"--snapshot-out {shlex.quote(str(snapshot_path))} "
                    f"--video-out {shlex.quote(str(video_path))} "
                    f"--out {shlex.quote(str(bench_jsonl))}"
                )
            print(f"[RUN BENCH] model={args.model} via {proxy_base}", flush=True)
            bench_proc = subprocess.Popen(
                ["bash", "-lc", cmd_str],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert bench_proc.stdout is not None
            for line in bench_proc.stdout:
                print(line.rstrip("\n"), flush=True)
            rc_bench = bench_proc.wait()
        finally:
            ssh.run(f"pkill -TERM -f '{remote_dir}/orin_wlan0_proxy.py' || true", timeout=10.0)
            try:
                proxy_proc.wait(timeout=8.0)
            except subprocess.TimeoutExpired:
                proxy_proc.kill()
                proxy_proc.wait()

            if ssh.run(f"test -f {remote_out}/telemetry.jsonl", timeout=10.0).returncode == 0:
                ssh.scp_get(f"{remote_out}/telemetry.jsonl", proxy_out_local / "telemetry.jsonl")
            if ssh.run(f"test -f {remote_out}/requests.jsonl", timeout=10.0).returncode == 0:
                ssh.scp_get(f"{remote_out}/requests.jsonl", proxy_out_local / "requests.jsonl")
            ssh.run(f"rm -rf {remote_dir}", timeout=10.0)

    summary = build_combined_summary(
        model=args.model,
        run_tag=args.run_tag,
        bench_jsonl=bench_jsonl,
        telemetry_jsonl=proxy_out_local / "telemetry.jsonl",
        requests_jsonl=proxy_out_local / "requests.jsonl",
        video_path=video_path,
        snapshot_path=snapshot_path,
    )
    summary_path = proxy_out_local / "combined_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\n[COMBINED SUMMARY] {summary_path}")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return rc_bench


if __name__ == "__main__":
    raise SystemExit(main())
