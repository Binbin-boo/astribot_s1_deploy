#!/usr/bin/env python3
"""Analyze merged multi-stream mobility jitter JSONL logs and render summary.md / summary.json."""

from __future__ import annotations

import argparse
import bisect
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def percentile(sorted_vals: List[float], pct: float) -> Optional[float]:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 3)
    rank = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(sorted_vals[lo], 3)
    frac = rank - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 3)


def summarize_nums(vals: List[float]) -> Dict[str, Optional[float]]:
    if not vals:
        return {
            "count": 0,
            "min": None,
            "p50": None,
            "p95": None,
            "p99": None,
            "mean": None,
            "max": None,
        }
    s = sorted(vals)
    return {
        "count": len(s),
        "min": round(s[0], 3),
        "p50": percentile(s, 50.0),
        "p95": percentile(s, 95.0),
        "p99": percentile(s, 99.0),
        "mean": round(statistics.mean(s), 3),
        "max": round(s[-1], 3),
    }


def fmt(val: Optional[float], digits: int = 1) -> str:
    if val is None:
        return "-"
    return f"{val:.{digits}f}"


def load_records(paths: List[Path]) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for p in paths:
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return records


def nearest_chassis_motion(
    ts_ms: int,
    chassis_ts: List[int],
    chassis_recs: List[Dict[str, Any]],
    max_delta_ms: int = 350,
) -> Optional[str]:
    if not chassis_ts:
        return None
    idx = bisect.bisect_left(chassis_ts, ts_ms)
    best_i = None
    best_diff = max_delta_ms + 1
    for cand in (idx - 1, idx):
        if 0 <= cand < len(chassis_ts):
            diff = abs(chassis_ts[cand] - ts_ms)
            if diff <= max_delta_ms and diff < best_diff:
                best_diff = diff
                best_i = cand
    if best_i is None:
        return None
    rec = chassis_recs[best_i]
    v_lin = float(rec.get("speed_lin") or 0.0)
    v_ang = float(rec.get("speed_ang") or 0.0)
    return "stationary" if (v_lin <= 0.015 and v_ang <= 0.03) else "moving"


def analyze_phase(phase: str, recs: List[Dict[str, Any]]) -> Dict[str, Any]:
    recs_sorted = sorted(recs, key=lambda r: int(r.get("ts_ms") or 0))
    by_stream: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in recs_sorted:
        by_stream[str(r.get("stream") or "unknown")].append(r)

    # 1. Wi-Fi PHY
    phy_recs = by_stream["wifi_phy"]
    rssi_vals = [float(r["rssi_dbm"]) for r in phy_recs if r.get("rssi_dbm") is not None]
    tx_vals = [float(r["tx_bitrate_mbps"]) for r in phy_recs if r.get("tx_bitrate_mbps") is not None]
    rx_vals = [float(r["rx_bitrate_mbps"]) for r in phy_recs if r.get("rx_bitrate_mbps") is not None]
    bssids: List[str] = [str(r["bssid"]) for r in phy_recs if r.get("bssid")]
    unique_bssids = sorted(set(bssids))
    bssid_switches = 0
    for a, b in zip(bssids, bssids[1:]):
        if a != b:
            bssid_switches += 1
    connected_cnt = sum(1 for r in phy_recs if r.get("connected"))

    # 2. Ping per target
    ping_by_target: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in by_stream["ping"]:
        ping_by_target[str(r.get("target") or "unknown")].append(r)
    summary_by_target: Dict[str, Dict[str, Any]] = {}
    for r in by_stream["ping_summary"]:
        summary_by_target[str(r.get("target") or "unknown")] = r

    ping_stats: Dict[str, Dict[str, Any]] = {}
    all_targets = sorted(set(list(ping_by_target.keys()) + list(summary_by_target.keys())))
    for tgt in all_targets:
        precs = ping_by_target.get(tgt, [])
        rtts = [float(r["rtt_ms"]) for r in precs if r.get("rtt_ms") is not None]
        jitters = [float(r["jitter_ms"]) for r in precs if r.get("jitter_ms") is not None]
        srec = summary_by_target.get(tgt, {})
        sent = srec.get("sent")
        recv = srec.get("recv") if srec.get("recv") is not None else len(rtts)
        loss_pct = srec.get("loss_pct")
        if sent is None and precs:
            seqs = [int(r["icmp_seq"]) for r in precs if r.get("icmp_seq") is not None]
            if seqs:
                sent = max(seqs) - min(seqs) + 1
                loss_pct = round(max(0.0, (sent - len(rtts)) * 100.0 / max(1, sent)), 2)
        ping_stats[tgt] = {
            "sent": sent,
            "recv": recv,
            "loss_pct": loss_pct,
            "rtt_ms": summarize_nums(rtts),
            "jitter_ms": summarize_nums(jitters),
        }

    # 3. Lightweight HTTPS
    https_recs = by_stream["https_probe"]
    https_total = [float(r["total_ms"]) for r in https_recs if r.get("ok") and r.get("total_ms") is not None]
    https_ttfb = [float(r["ttfb_ms"]) for r in https_recs if r.get("ok") and r.get("ttfb_ms") is not None]
    https_err = sum(1 for r in https_recs if not r.get("ok"))

    # 4. Cloud VLM E2E
    vlm_recs = by_stream["vlm_e2e"]
    vlm_rtts = [float(r["rtt_ms"]) for r in vlm_recs if not r.get("cloud_error") and r.get("rtt_ms") is not None]
    vlm_all_rtts = [float(r["rtt_ms"]) for r in vlm_recs if r.get("rtt_ms") is not None]
    vlm_err = sum(1 for r in vlm_recs if r.get("cloud_error"))
    vlm_parse_ok = sum(1 for r in vlm_recs if r.get("parsed_json_ok"))
    vlm_uplink = [float(r["uplink_kb"]) for r in vlm_recs if r.get("uplink_kb") is not None]

    # 5. Chassis state & Stationary vs Moving slicing
    chassis_recs = sorted(by_stream["chassis_state"], key=lambda r: int(r.get("ts_ms") or 0))
    chassis_ts = [int(r.get("ts_ms") or 0) for r in chassis_recs]
    moving_frames = sum(
        1
        for r in chassis_recs
        if not (float(r.get("speed_lin") or 0.0) <= 0.015 and float(r.get("speed_ang") or 0.0) <= 0.03)
    )

    slice_rssi: Dict[str, List[float]] = {"stationary": [], "moving": []}
    for r in phy_recs:
        if r.get("rssi_dbm") is None:
            continue
        state = nearest_chassis_motion(int(r["ts_ms"]), chassis_ts, chassis_recs)
        if state in slice_rssi:
            slice_rssi[state].append(float(r["rssi_dbm"]))

    slice_ping: Dict[str, Dict[str, List[float]]] = {
        "stationary": defaultdict(list),
        "moving": defaultdict(list),
    }
    slice_jitter: Dict[str, Dict[str, List[float]]] = {
        "stationary": defaultdict(list),
        "moving": defaultdict(list),
    }
    for tgt, precs in ping_by_target.items():
        for r in precs:
            if r.get("rtt_ms") is None:
                continue
            state = nearest_chassis_motion(int(r["ts_ms"]), chassis_ts, chassis_recs)
            if state in slice_ping:
                slice_ping[state][tgt].append(float(r["rtt_ms"]))
                if r.get("jitter_ms") is not None:
                    slice_jitter[state][tgt].append(float(r["jitter_ms"]))

    motion_slices: Dict[str, Any] = {}
    for state in ("stationary", "moving"):
        per_tgt = {}
        for tgt in all_targets:
            per_tgt[tgt] = {
                "rtt_ms": summarize_nums(slice_ping[state].get(tgt, [])),
                "jitter_ms": summarize_nums(slice_jitter[state].get(tgt, [])),
            }
        motion_slices[state] = {
            "rssi_dbm": summarize_nums(slice_rssi[state]),
            "ping": per_tgt,
        }

    # 6. Tegrastats
    tegra_recs = by_stream["tegrastats"]
    cpu_vals = [float(r["cpu_avg_pct"]) for r in tegra_recs if r.get("cpu_avg_pct") is not None]
    pwr_vals = [float(r["power_total_mw"]) for r in tegra_recs if r.get("power_total_mw") is not None]
    vdd_in_vals = [float(r["vdd_in_mw"]) for r in tegra_recs if r.get("vdd_in_mw") is not None]

    return {
        "phase": phase,
        "record_counts": {k: len(v) for k, v in sorted(by_stream.items())},
        "wifi_phy": {
            "samples": len(phy_recs),
            "connected_samples": connected_cnt,
            "unique_bssids": unique_bssids,
            "bssid_switches": bssid_switches,
            "rssi_dbm": summarize_nums(rssi_vals),
            "tx_bitrate_mbps": summarize_nums(tx_vals),
            "rx_bitrate_mbps": summarize_nums(rx_vals),
        },
        "ping": ping_stats,
        "https_probe": {
            "count": len(https_recs),
            "error_count": https_err,
            "total_ms": summarize_nums(https_total),
            "ttfb_ms": summarize_nums(https_ttfb),
        },
        "vlm_e2e": {
            "count": len(vlm_recs),
            "cloud_error_count": vlm_err,
            "parsed_json_ok_count": vlm_parse_ok,
            "uplink_kb_mean": round(statistics.mean(vlm_uplink), 2) if vlm_uplink else None,
            "rtt_ms_ok": summarize_nums(vlm_rtts),
            "rtt_ms_all": summarize_nums(vlm_all_rtts),
        },
        "chassis": {
            "samples": len(chassis_recs),
            "moving_samples": moving_frames,
            "stationary_samples": len(chassis_recs) - moving_frames,
            "motion_slices": motion_slices,
        },
        "tegrastats": {
            "samples": len(tegra_recs),
            "cpu_avg_pct": summarize_nums(cpu_vals),
            "power_total_mw": summarize_nums(pwr_vals),
            "vdd_in_mw": summarize_nums(vdd_in_vals),
        },
    }


def render_markdown(phases: List[Dict[str, Any]]) -> str:
    lines: List[str] = []
    lines.append("# Mobility Jitter Summary")
    lines.append("")
    lines.append("## 1. Wi-Fi PHY, HTTPS & Cloud VLM Overview")
    lines.append("")
    lines.append(
        "| Phase | RSSI (dBm) P50 / min / max | TX Mbps P50 / min | BSSIDs (Switches) | "
        "HTTPS total ms P50 / P95 / max (err) | VLM 8B RTT ms P50 / P95 / max (ok/n) | Orin CPU% / Power mW mean |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")

    for p in phases:
        phy = p["wifi_phy"]
        r = phy["rssi_dbm"]
        tx = phy["tx_bitrate_mbps"]
        hp = p["https_probe"]
        ht = hp["total_ms"]
        vlm = p["vlm_e2e"]
        vr = vlm["rtt_ms_ok"] if vlm["rtt_ms_ok"]["count"] else vlm["rtt_ms_all"]
        tg = p["tegrastats"]
        pwr = tg["vdd_in_mw"] if tg["vdd_in_mw"]["count"] else tg["power_total_mw"]
        ok_n = f"{vlm['count'] - vlm['cloud_error_count']}/{vlm['count']}"
        lines.append(
            f"| **{p['phase']}** | "
            f"{fmt(r['p50'])} / {fmt(r['min'])} / {fmt(r['max'])} | "
            f"{fmt(tx['p50'])} / {fmt(tx['min'])} | "
            f"{len(phy['unique_bssids'])} ({phy['bssid_switches']}) | "
            f"{fmt(ht['p50'])} / {fmt(ht['p95'])} / {fmt(ht['max'])} ({hp['error_count']}/{hp['count']}) | "
            f"{fmt(vr['p50'])} / {fmt(vr['p95'])} / {fmt(vr['max'])} ({ok_n}) | "
            f"{fmt(tg['cpu_avg_pct']['mean'])}% / {fmt(pwr['mean'], 0)} |"
        )

    lines.append("")
    lines.append("## 2. Ping RTT & Adjacent-Packet Jitter (5 Hz)")
    lines.append("")
    lines.append("| Phase | Target | Sent / Recv | Loss % | RTT ms (P50 / P95 / P99 / max) | Jitter ms (P50 / P95 / max) |")
    lines.append("| :--- | :--- | :---: | :---: | :---: | :---: |")
    for p in phases:
        for tgt, ps in p["ping"].items():
            rt = ps["rtt_ms"]
            jt = ps["jitter_ms"]
            lines.append(
                f"| **{p['phase']}** | `{tgt}` | "
                f"{ps['sent'] if ps['sent'] is not None else '-'} / {ps['recv']} | "
                f"{fmt(ps['loss_pct'], 2)}% | "
                f"{fmt(rt['p50'])} / {fmt(rt['p95'])} / {fmt(rt['p99'])} / {fmt(rt['max'])} | "
                f"{fmt(jt['p50'])} / {fmt(jt['p95'])} / {fmt(jt['max'])} |"
            )

    lines.append("")
    lines.append("## 3. Chassis Motion Slicing (Stationary vs. Moving)")
    lines.append("")
    lines.append("| Phase | Chassis Samples (Stat / Mov) | State | RSSI P50 (n) | Target | Ping RTT P50 / P95 / max (n) | Jitter P50 / P95 |")
    lines.append("| :--- | :---: | :---: | :---: | :--- | :---: | :---: |")
    for p in phases:
        ch = p["chassis"]
        stat_mov = f"{ch['stationary_samples']} / {ch['moving_samples']}"
        targets = sorted(p["ping"].keys()) or ["-"]
        for state in ("stationary", "moving"):
            sl = ch["motion_slices"][state]
            sr = sl["rssi_dbm"]
            for idx, tgt in enumerate(targets):
                pinfo = sl["ping"].get(tgt, {})
                rt = pinfo.get("rtt_ms", summarize_nums([]))
                jt = pinfo.get("jitter_ms", summarize_nums([]))
                lines.append(
                    f"| **{p['phase']}** | {stat_mov if state == 'stationary' and idx == 0 else ''} | "
                    f"{state} | {fmt(sr['p50'])} ({sr['count']}) | "
                    f"`{tgt}` | {fmt(rt['p50'])} / {fmt(rt['p95'])} / {fmt(rt['max'])} ({rt['count']}) | "
                    f"{fmt(jt['p50'])} / {fmt(jt['p95'])} |"
                )

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze mobility jitter merged JSONL logs")
    parser.add_argument("--run-dir", help="Directory containing *_merged.jsonl files")
    parser.add_argument("--jsonl", nargs="*", help="Explicit JSONL file(s) to analyze")
    args = parser.parse_args()

    files: List[Path] = []
    out_dir: Optional[Path] = None
    if args.run_dir:
        out_dir = Path(args.run_dir)
        files.extend(sorted(out_dir.glob("*_merged.jsonl")))
        if not files:
            files.extend(sorted(out_dir.glob("*.jsonl")))
    if args.jsonl:
        files.extend(Path(p) for p in args.jsonl)
        if out_dir is None and files:
            out_dir = files[0].parent

    if not files:
        print("No JSONL files found to analyze.")
        return 1

    records = load_records(files)
    by_phase: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_phase[str(r.get("phase") or "UNKNOWN")].append(r)

    order = {"DRYRUN": 0, "M0": 1, "M1": 2, "M2": 3, "M3": 4}
    phase_names = sorted(by_phase.keys(), key=lambda k: (order.get(k, 99), k))
    phases = [analyze_phase(p, by_phase[p]) for p in phase_names]

    md = render_markdown(phases)
    print(md)

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "summary.md").write_text(md + "\n", encoding="utf-8")
        (out_dir / "summary.json").write_text(json.dumps({"phases": phases}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Saved: {out_dir / 'summary.md'}")
        print(f"Saved: {out_dir / 'summary.json'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
