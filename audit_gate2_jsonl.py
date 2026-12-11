#!/usr/bin/env python3
"""Read-only auditor and SHA-256 verifier for GATE-2 S1 real-robot JSONL logs."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

REQUIRED_FIELDS: Dict[str, Any] = {
    "trial_id": str,
    "branch": str,
    "mode": str,
    "task_sequence": list,
    "disturbance_type": str,
    "wifi_rssi_dbm": (int, float, type(None)),
    "uplink_kb_total": (int, float),
    "cloud_calls": int,
    "cloud_rtt_ms_list": list,
    "cloud_error_count": int,
    "vla_chunk_rtt_p50_ms": (int, float, type(None)),
    "vla_chunk_rtt_p95_ms": (int, float, type(None)),
    "rtg_underrun_count": int,
    "nano_cpu_pct_mean": (int, float, type(None)),
    "nano_power_mw_mean": (int, float, type(None)),
    "edge_gpu_power_w_mean": (int, float, type(None)),
    "object_dropped_during_transit": bool,
    "wall_time_s": (int, float),
    "human_estop_triggered": bool,
    "physical_success": bool,
    "failure_reason": str,
}

VALID_BRANCHES = {"A", "B", "C"}
VALID_MODES = {"B0", "B1", "B2", "B3", "Ours"}


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_record(rec: Dict[str, Any], source: str, lineno: int) -> List[str]:
    """Validate one trial record against the GATE-2 Section 6 schema."""
    errors: List[str] = []
    for field, expected_type in REQUIRED_FIELDS.items():
        if field not in rec:
            errors.append(f"{source}:{lineno}: missing required field '{field}'")
            continue
        val = rec[field]
        # bool is a subclass of int in Python; disallow bool for numeric fields
        if expected_type is int and isinstance(val, bool):
            errors.append(f"{source}:{lineno}: field '{field}' must be int, got bool")
        elif isinstance(expected_type, tuple) and int in expected_type and isinstance(val, bool):
            errors.append(f"{source}:{lineno}: field '{field}' must be numeric/null, got bool")
        elif not isinstance(val, expected_type):
            errors.append(
                f"{source}:{lineno}: field '{field}' expected {expected_type}, got {type(val).__name__}"
            )
    if rec.get("branch") not in VALID_BRANCHES:
        errors.append(f"{source}:{lineno}: invalid branch '{rec.get('branch')}'")
    if rec.get("mode") not in VALID_MODES:
        errors.append(f"{source}:{lineno}: invalid mode '{rec.get('mode')}'")
    return errors


def _mean_or_nan(values: List[float]) -> float:
    return statistics.mean(values) if values else math.nan


def audit_files(paths: List[Path]) -> Tuple[int, Dict[str, Any]]:
    """Audit all JSONL files and return (error_count, summary_dict)."""
    all_errors: List[str] = []
    seen_ids: Dict[str, str] = {}
    by_mode: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    file_hashes: List[Dict[str, Any]] = []

    for path in sorted(paths):
        digest = sha256_file(path)
        line_count = 0
        with path.open("r", encoding="utf-8") as f:
            for lineno, raw in enumerate(f, start=1):
                line = raw.strip()
                if not line:
                    continue
                line_count += 1
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError as exc:
                    all_errors.append(f"{path.name}:{lineno}: invalid JSON ({exc})")
                    continue
                if not isinstance(rec, dict):
                    all_errors.append(f"{path.name}:{lineno}: JSON line is not an object")
                    continue
                errs = validate_record(rec, path.name, lineno)
                all_errors.extend(errs)
                tid = rec.get("trial_id")
                if isinstance(tid, str):
                    if tid in seen_ids:
                        all_errors.append(
                            f"{path.name}:{lineno}: duplicate trial_id '{tid}' (first in {seen_ids[tid]})"
                        )
                    else:
                        seen_ids[tid] = f"{path.name}:{lineno}"
                if not errs:
                    by_mode[rec["mode"]].append(rec)
        file_hashes.append({"file": str(path), "lines": line_count, "sha256": digest})

    mode_summary: Dict[str, Dict[str, Any]] = {}
    for mode, rows in sorted(by_mode.items()):
        n = len(rows)
        succ = sum(1 for r in rows if r["physical_success"])
        drops = sum(1 for r in rows if r["object_dropped_during_transit"])
        estops = sum(1 for r in rows if r["human_estop_triggered"])
        mode_summary[mode] = {
            "trials": n,
            "success_rate": succ / n,
            "drop_rate": drops / n,
            "estop_count": estops,
            "mean_uplink_kb": _mean_or_nan([float(r["uplink_kb_total"]) for r in rows]),
            "mean_cloud_calls": _mean_or_nan([float(r["cloud_calls"]) for r in rows]),
            "total_cloud_errors": sum(int(r["cloud_error_count"]) for r in rows),
            "total_rtg_underruns": sum(int(r["rtg_underrun_count"]) for r in rows),
            "mean_wall_time_s": _mean_or_nan([float(r["wall_time_s"]) for r in rows]),
        }

    return len(all_errors), {
        "errors": all_errors,
        "files": file_hashes,
        "modes": mode_summary,
    }


def run_self_test() -> int:
    """Run an isolated temporary self-test without touching real run artifacts."""
    sample_ok = {
        "trial_id": "20261211_ours_selftest_01",
        "branch": "A",
        "mode": "Ours",
        "task_sequence": ["skill_a", "skill_b"],
        "disturbance_type": "mid_grasp_switch",
        "wifi_rssi_dbm": -58,
        "uplink_kb_total": 142.5,
        "cloud_calls": 2,
        "cloud_rtt_ms_list": [840.2, 1120.6],
        "cloud_error_count": 0,
        "vla_chunk_rtt_p50_ms": 78.4,
        "vla_chunk_rtt_p95_ms": 91.2,
        "rtg_underrun_count": 0,
        "nano_cpu_pct_mean": 34.2,
        "nano_power_mw_mean": 4800,
        "edge_gpu_power_w_mean": 310.5,
        "object_dropped_during_transit": False,
        "wall_time_s": 24.6,
        "human_estop_triggered": False,
        "physical_success": True,
        "failure_reason": "",
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        p = Path(tmpdir) / "selftest.jsonl"
        p.write_text(json.dumps(sample_ok) + "\n", encoding="utf-8")
        err_cnt, summary = audit_files([p])
        assert err_cnt == 0, f"Unexpected validation errors: {summary['errors']}"
        assert summary["modes"]["Ours"]["trials"] == 1
        assert summary["modes"]["Ours"]["success_rate"] == 1.0

        # Negative case: missing field and bool masquerading as int
        bad = dict(sample_ok)
        bad["trial_id"] = "20261211_ours_selftest_02"
        bad["cloud_calls"] = True
        del bad["failure_reason"]
        p2 = Path(tmpdir) / "selftest_bad.jsonl"
        p2.write_text(json.dumps(bad) + "\n", encoding="utf-8")
        err_cnt_bad, _ = audit_files([p2])
        assert err_cnt_bad >= 2, "Expected negative test to catch schema errors"

    print("[SELF-TEST OK] audit_gate2_jsonl.py schema validation, stats, and SHA-256 passed.")
    return 0


def main() -> int:
    default_dir = Path(__file__).resolve().parent / "artifacts" / "runs" / "gate2_s1_real"
    parser = argparse.ArgumentParser(description="Audit GATE-2 S1 real-robot JSONL logs.")
    parser.add_argument(
        "--dir",
        type=Path,
        default=default_dir,
        help=f"Directory containing *.jsonl logs (default: {default_dir})",
    )
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON summary")
    parser.add_argument("--self-test", action="store_true", help="Run isolated schema self-test")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    if not args.dir.exists():
        print(f"[INFO] Log directory does not exist yet: {args.dir}")
        return 0

    files = sorted(args.dir.glob("*.jsonl"))
    if not files:
        print(f"[INFO] No *.jsonl files found in {args.dir}")
        return 0

    err_cnt, summary = audit_files(files)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print("=== File SHA-256 Checksums ===")
        for item in summary["files"]:
            print(f"  {item['sha256']}  ({item['lines']} trials)  {item['file']}")
        print("\n=== Per-Mode Summary ===")
        for mode, st in summary["modes"].items():
            print(
                f"  {mode:5s} | n={st['trials']:2d} | succ={st['success_rate']*100:5.1f}% "
                f"| drop={st['drop_rate']*100:5.1f}% | uplink={st['mean_uplink_kb']:6.1f} KB "
                f"| calls={st['mean_cloud_calls']:4.2f} | cloud_err={st['total_cloud_errors']} "
                f"| rtg_underrun={st['total_rtg_underruns']} | wall={st['mean_wall_time_s']:5.1f}s"
            )
        if summary["errors"]:
            print(f"\n=== Schema Errors ({err_cnt}) ===", file=sys.stderr)
            for e in summary["errors"]:
                print(f"  {e}", file=sys.stderr)

    return 1 if err_cnt > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
