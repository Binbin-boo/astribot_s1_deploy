#!/usr/bin/env python3
"""Benchmark a cloud VLM OpenAI-compatible API with a live S1 robot camera JPEG."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CANDIDATE_SKILLS = ["pick_bottle", "place_object", "open_door", "idle_no_target"]

SYSTEM_PROMPT = (
    "You are a high-level robot skill router for Astribot S1. "
    "Look at the robot head camera image and choose exactly one skill_id from this fixed table: "
    '["pick_bottle", "place_object", "open_door", "idle_no_target"]. '
    "Return ONLY valid JSON with keys: skill_id (string), confidence (float 0.0-1.0), "
    "scene (1 concise sentence describing the workspace)."
)

USER_PROMPT = (
    "Inspect the current robot workspace image, describe the scene in 1 sentence, "
    "and output strict JSON: "
    '{"skill_id": "...", "confidence": 0.0, "scene": "..."}'
)


def load_dotenv(env_path: Path) -> None:
    """Load KEY=VALUE pairs from .env without overriding existing environment variables."""
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def extract_json_payload(text: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Parse JSON from a model response, tolerating optional markdown code fences."""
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
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, dict):
                return True, obj
        except json.JSONDecodeError:
            pass
    return False, None


def percentile(sorted_vals: List[float], pct: float) -> float:
    """Linear-interpolated percentile on an already-sorted non-empty list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return sorted_vals[lo]
    frac = rank - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def call_once(
    endpoint: str,
    api_key: str,
    model: str,
    b64_jpeg: str,
    timeout_s: float,
) -> Dict[str, Any]:
    """Execute one chat completions request and return structured telemetry."""
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 180,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": USER_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"},
                    },
                ],
            },
        ],
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    uplink_kb = len(body_bytes) / 1024.0
    req = urllib.request.Request(
        endpoint,
        data=body_bytes,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )

    t0 = time.perf_counter()
    http_status = 0
    prompt_tokens = 0
    completion_tokens = 0
    parsed_json_ok = False
    skill_id = ""
    scene = ""
    error = ""

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            http_status = resp.getcode()
            resp_bytes = resp.read()
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        resp_obj = json.loads(resp_bytes.decode("utf-8", errors="replace"))
        usage = resp_obj.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        choices = resp_obj.get("choices") or []
        content = ""
        if choices:
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "")
        ok, parsed = extract_json_payload(content)
        if ok and parsed is not None:
            cand_skill = str(parsed.get("skill_id") or "")
            scene = str(parsed.get("scene") or "")
            if cand_skill in CANDIDATE_SKILLS:
                parsed_json_ok = True
                skill_id = cand_skill
            else:
                skill_id = cand_skill
                error = f"skill_id '{cand_skill}' not in candidate table"
        else:
            error = f"non-JSON content: {content[:160]}"
    except urllib.error.HTTPError as exc:
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        http_status = exc.code
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        error = f"HTTP {exc.code}: {err_body}"
    except Exception as exc:
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        error = f"{type(exc).__name__}: {exc}"

    return {
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "model": model,
        "http_status": http_status,
        "rtt_ms": round(rtt_ms, 2),
        "uplink_kb": round(uplink_kb, 2),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "parsed_json_ok": parsed_json_ok,
        "skill_id": skill_id,
        "scene": scene,
        "error": error,
    }


def append_survey(survey_path: Path, summary_lines: List[str]) -> None:
    """Append VLM benchmark summary to gate2_s1_site_survey.txt."""
    if not survey_path.exists():
        return
    block = "\n6. CLOUD BLACK-BOX VLM API BENCHMARK\n" + "-" * 80 + "\n" + "\n".join(summary_lines) + "\n"
    with survey_path.open("a", encoding="utf-8") as f:
        f.write(block)


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    load_dotenv(script_dir / ".env")

    parser = argparse.ArgumentParser(description="Benchmark cloud VLM API using a live S1 JPEG frame.")
    parser.add_argument(
        "--image",
        type=Path,
        default=script_dir / "artifacts" / "runs" / "head_rgbd_sample.jpg",
        help="Path to JPEG frame",
    )
    parser.add_argument("--runs", type=int, default=10, help="Number of sequential calls (default: 10)")
    parser.add_argument(
        "--out",
        type=Path,
        default=script_dir / "artifacts" / "runs" / "gate2_vlm_api_bench.jsonl",
        help="Output JSONL path",
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds")
    args = parser.parse_args()

    base_url = os.environ.get("VLM_BASE_URL", "").rstrip("/")
    model = os.environ.get("VLM_MODEL", "")
    api_key = os.environ.get("VLM_API_KEY", "")
    if not (base_url and model and api_key):
        print("[ERROR] Missing VLM_BASE_URL / VLM_MODEL / VLM_API_KEY in env or .env", file=sys.stderr)
        return 2
    if not args.image.exists():
        print(f"[ERROR] Image not found: {args.image}", file=sys.stderr)
        return 2

    endpoint = f"{base_url}/chat/completions"
    raw_bytes = args.image.read_bytes()
    b64_jpeg = base64.b64encode(raw_bytes).decode("ascii")
    args.out.parent.mkdir(parents=True, exist_ok=True)

    records: List[Dict[str, Any]] = []
    print(f"[INFO] Endpoint: {endpoint} | Model: {model} | Image: {args.image.name} ({len(raw_bytes)} B) | Runs: {args.runs}")

    for idx in range(1, args.runs + 1):
        res = call_once(endpoint, api_key, model, b64_jpeg, args.timeout)
        rec = {"run_idx": idx, **res}
        records.append(rec)
        print(
            f"  run {idx:2d}/{args.runs}: status={rec['http_status']} rtt={rec['rtt_ms']:.1f}ms "
            f"uplink={rec['uplink_kb']:.1f}KB json_ok={rec['parsed_json_ok']} "
            f"skill={rec['skill_id'] or '-'} err={rec['error'] or 'none'}"
        )
        # Fail fast on run #1 auth/endpoint errors so we don't waste calls
        if idx == 1 and rec["http_status"] in (401, 403, 404):
            with args.out.open("w", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(f"[FAIL-FAST] Probe #1 returned HTTP {rec['http_status']}: {rec['error']}", file=sys.stderr)
            return 1

    with args.out.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    cloud_errors = sum(1 for r in records if r["http_status"] != 200 or r["error"])
    rtts = sorted(float(r["rtt_ms"]) for r in records)
    ok_rtts = sorted(float(r["rtt_ms"]) for r in records if r["http_status"] == 200)
    json_ok_cnt = sum(1 for r in records if r["parsed_json_ok"])
    mean_uplink = statistics.mean(float(r["uplink_kb"]) for r in records)
    sample_scene = next((r["scene"] for r in records if r["scene"]), "")
    sample_skill = next((r["skill_id"] for r in records if r["skill_id"]), "")

    target_rtts = ok_rtts if ok_rtts else rtts
    summary_lines = [
        f"- Endpoint / Model: {endpoint} | {model}",
        f"- Timestamp: {records[0]['timestamp']}",
        f"- Total Runs: {len(records)} | cloud_error_count: {cloud_errors} | JSON Parse Rate: {json_ok_cnt}/{len(records)} ({100.0*json_ok_cnt/len(records):.1f}%)",
        f"- RTT (ms): min={target_rtts[0]:.1f}, P50={percentile(target_rtts, 50):.1f}, mean={statistics.mean(target_rtts):.1f}, P95={percentile(target_rtts, 95):.1f}, max={target_rtts[-1]:.1f}",
        f"- Mean Uplink Payload: {mean_uplink:.2f} KB (from {len(raw_bytes)} B live head_rgbd JPEG)",
        f"- Sample Output: skill_id={sample_skill} | scene={sample_scene}",
        f"- Raw JSONL: {args.out}",
    ]
    print("\n=== Summary ===")
    for line in summary_lines:
        print(line)

    append_survey(script_dir / "artifacts" / "runs" / "gate2_s1_site_survey.txt", summary_lines)
    return 0 if cloud_errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
