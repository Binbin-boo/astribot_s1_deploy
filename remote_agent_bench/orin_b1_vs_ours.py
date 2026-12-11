#!/usr/bin/env python3
"""Onboard Orin controlled B1 (1 Hz periodic free-text) vs Ours (event-triggered + single-slot) over wlan0."""

from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from orin_agent_bench import (
    TABLETOP_SKILLS,
    JsonlWriter,
    TelemetryCollector,
    apply_tabletop_guard,
    extract_json_strip_think,
    is_object_held,
    model_slug,
    now_ms,
    parse_curl_writeout,
)


def active_event_at(events: List[Dict[str, Any]], t_rel: float) -> Dict[str, Any]:
    cur = events[0]
    for ev in events:
        if float(ev["t_sec"]) <= t_rel + 1e-6:
            cur = ev
        else:
            break
    return cur


def curl_chat_completion(
    iface: str,
    endpoint: str,
    curl_cfg_path: str,
    model: str,
    system_prompt: str,
    user_text: str,
    b64_jpeg: str,
    timeout_s: float,
    max_tokens: int,
) -> Dict[str, Any]:
    """Thread-safe single HTTP POST via curl --interface <iface> using unique temp files."""
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": int(max_tokens),
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"}},
                ],
            },
        ],
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    uplink_kb = round(len(body_bytes) / 1024.0, 2)

    fd_p, payload_file = tempfile.mkstemp(prefix="b1ours_req_", suffix=".json", dir="/tmp")
    fd_r, resp_file = tempfile.mkstemp(prefix="b1ours_rsp_", suffix=".json", dir="/tmp")
    os.close(fd_p)
    os.close(fd_r)
    Path(payload_file).write_bytes(body_bytes)

    fmt = "code=%{http_code} dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}"
    cmd = [
        "curl",
        "--interface",
        iface,
        "-sS",
        "-K",
        curl_cfg_path,
        "-H",
        "Content-Type: application/json",
        "-X",
        "POST",
        "--data-binary",
        f"@{payload_file}",
        "-o",
        resp_file,
        "--connect-timeout",
        "8",
        "--max-time",
        f"{timeout_s:.1f}",
        "-w",
        fmt,
        endpoint,
    ]

    http_status = 0
    rtt_ms = 0.0
    metrics: Dict[str, Any] = {}
    content = ""
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    http_error = ""

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 5.0)
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        parsed_metrics = parse_curl_writeout(proc.stdout)
        if parsed_metrics:
            metrics = parsed_metrics
            http_status = parsed_metrics["http_status"]
            rtt_ms = round(parsed_metrics["total_ms"], 2) if parsed_metrics["total_ms"] > 0 else wall_ms
        else:
            rtt_ms = wall_ms

        resp_text = Path(resp_file).read_text(encoding="utf-8", errors="replace") if Path(resp_file).exists() else ""
        if proc.returncode == 0 and http_status == 200:
            try:
                resp_obj = json.loads(resp_text)
                usage = resp_obj.get("usage") or {}
                prompt_tokens = usage.get("prompt_tokens")
                completion_tokens = usage.get("completion_tokens")
                choices = resp_obj.get("choices") or []
                msg = (choices[0].get("message") or {}) if choices else {}
                content = str(msg.get("content") or "")
            except Exception as exc:
                http_error = f"resp parse error: {exc}"
        else:
            err_body = resp_text[:180].replace("\n", " ")
            http_error = proc.stderr.strip() or f"http={http_status} rc={proc.returncode} {err_body}"
    except Exception as exc:
        rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        http_error = f"{type(exc).__name__}: {exc}"
    finally:
        for p in (payload_file, resp_file):
            try:
                os.unlink(p)
            except OSError:
                pass

    return {
        "http_status": http_status,
        "rtt_ms": rtt_ms,
        "uplink_kb": uplink_kb,
        "dns_ms": metrics.get("dns_ms"),
        "tcp_ms": metrics.get("tcp_ms"),
        "tls_ms": metrics.get("tls_ms"),
        "ttfb_ms": metrics.get("ttfb_ms"),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "content": content,
        "http_error": http_error,
    }


def run_b1_trial(
    model: str,
    window_s: float,
    iface: str,
    endpoint: str,
    curl_cfg_path: str,
    b1_system_prompt: str,
    images_b64: Dict[str, str],
    events: List[Dict[str, Any]],
    timeout_s: float,
    telemetry: TelemetryCollector,
    out_path: Path,
) -> None:
    """B1: Fair 1 Hz periodic polling with 480px JPEG, concurrent in-flight, and free-text output."""
    writer = JsonlWriter(out_path)
    n_ticks = int(round(window_s))
    state_lock = threading.Lock()
    inflight_cnt = 0
    max_inflight = 0
    max_completed_tick = -1

    print(f"=== [{model}] B1 (1 Hz periodic polling, window={window_s:.0f}s, iface={iface}) ===", flush=True)
    t_start = time.monotonic()

    def _worker(tick: int, ev: Dict[str, Any], t_disp_rel: float, inflight_at_disp: int) -> None:
        nonlocal inflight_cnt, max_completed_tick
        left_g = float(ev["left_gripper_pos"])
        right_g = float(ev["right_gripper_pos"])
        left_held = is_object_held(left_g, 10.0, 90.0)
        right_held = is_object_held(right_g, 10.0, 90.0)
        user_text = (
            f"Instruction: {ev['instruction']}\n"
            f"Gripper state (0=open, 100=closed): left={left_g}, right={right_g}, "
            f"left_object_held={left_held}, right_object_held={right_held}.\n"
            "Reply with the next robot action."
        )
        try:
            res = curl_chat_completion(
                iface=iface,
                endpoint=endpoint,
                curl_cfg_path=curl_cfg_path,
                model=model,
                system_prompt=b1_system_prompt,
                user_text=user_text,
                b64_jpeg=images_b64[ev["image_key"]],
                timeout_s=timeout_s,
                max_tokens=120,
            )
            t_done_rel = time.monotonic() - t_start
            ev_at_done = active_event_at(events, t_done_rel)
            stale = int(ev_at_done["event_idx"]) > int(ev["event_idx"])

            with state_lock:
                out_of_order = tick < max_completed_tick
                if tick > max_completed_tick:
                    max_completed_tick = tick

            cloud_error = bool(res["http_error"])
            content = res["content"].strip()
            exact_canonical = (not cloud_error) and (content in TABLETOP_SKILLS)
            free_text_ood = (not cloud_error) and (not exact_canonical)
            phy = telemetry.latest_phy()

            rec = {
                "ts_ms": now_ms(),
                "mode": "B1",
                "model": model,
                "tick": tick,
                "event_idx": int(ev["event_idx"]),
                "event_id": ev["event_id"],
                "event_t_sec": float(ev["t_sec"]),
                "t_dispatch_s": round(t_disp_rel, 3),
                "t_done_s": round(t_done_rel, 3),
                "rtt_ms": res["rtt_ms"],
                "dns_ms": res["dns_ms"],
                "tcp_ms": res["tcp_ms"],
                "tls_ms": res["tls_ms"],
                "ttfb_ms": res["ttfb_ms"],
                "uplink_kb": res["uplink_kb"],
                "http_status": res["http_status"],
                "cloud_error": cloud_error,
                "error": res["http_error"],
                "inflight_at_dispatch": inflight_at_disp,
                "stale": stale,
                "out_of_order": out_of_order,
                "exact_canonical_skill": exact_canonical,
                "free_text_ood": free_text_ood,
                "parsed_ok": exact_canonical,
                "matched_expected": (not cloud_error) and exact_canonical and (content == ev["expected_skill"]),
                "content_preview": content[:140].replace("\n", " "),
                "prompt_tokens": res["prompt_tokens"],
                "completion_tokens": res["completion_tokens"],
                "rssi_dbm": phy.get("rssi_dbm"),
                "tx_bitrate_mbps": phy.get("tx_bitrate_mbps"),
                "rx_bitrate_mbps": phy.get("rx_bitrate_mbps"),
            }
            writer.write(rec)
            if tick % 10 == 0 or cloud_error or stale:
                print(
                    f"[{model}][B1] tick={tick:02d}/{n_ticks} ev={ev['event_idx']} "
                    f"inflight={inflight_at_disp} http={res['http_status']} rtt={res['rtt_ms']:.0f}ms "
                    f"stale={stale} ooo={out_of_order} ood={free_text_ood}",
                    flush=True,
                )
        finally:
            with state_lock:
                inflight_cnt -= 1

    futures: List[concurrent.futures.Future] = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            for tick in range(n_ticks):
                target_t = t_start + float(tick)
                wait = target_t - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                t_disp_rel = time.monotonic() - t_start
                ev = active_event_at(events, t_disp_rel)
                with state_lock:
                    inflight_cnt += 1
                    cur_inf = inflight_cnt
                    if cur_inf > max_inflight:
                        max_inflight = cur_inf
                futures.append(pool.submit(_worker, tick, ev, t_disp_rel, cur_inf))

            for fut in futures:
                fut.result(timeout=timeout_s + 10.0)
    finally:
        writer.close()
    print(f"[{model}][B1] DONE: submitted={len(futures)}, max_inflight={max_inflight}", flush=True)


def run_ours_trial(
    model: str,
    window_s: float,
    iface: str,
    endpoint: str,
    curl_cfg_path: str,
    ours_system_prompt: str,
    images_b64: Dict[str, str],
    events: List[Dict[str, Any]],
    timeout_s: float,
    telemetry: TelemetryCollector,
    out_path: Path,
) -> None:
    """Ours: 1 Hz local observer + event trigger + single-slot coalescing + Hard Skill-ID + guard."""
    writer = JsonlWriter(out_path)
    n_ticks = int(round(window_s))
    slot_lock = threading.Lock()
    inflight = False
    pending_job: Optional[Tuple[int, Dict[str, Any], str, float]] = None
    coalesced_since_last = 0
    max_completed_tick = -1
    stop_wait = threading.Event()
    active_thread: Optional[threading.Thread] = None

    print(f"=== [{model}] Ours (event-triggered + single-slot, window={window_s:.0f}s, iface={iface}) ===", flush=True)
    t_start = time.monotonic()

    def _run_slot(job: Tuple[int, Dict[str, Any], str, float], coalesced_cnt: int) -> None:
        nonlocal inflight, pending_job, coalesced_since_last, max_completed_tick
        cur_job: Optional[Tuple[int, Dict[str, Any], str, float]] = job
        cur_coal = coalesced_cnt
        try:
            while cur_job is not None:
                tick, ev, trig_reason, t_disp_rel = cur_job
                left_g = float(ev["left_gripper_pos"])
                right_g = float(ev["right_gripper_pos"])
                left_held = is_object_held(left_g, 10.0, 90.0)
                right_held = is_object_held(right_g, 10.0, 90.0)
                allow_blind = bool(ev.get("allow_blind_switch", False))

                user_text = (
                    f"Instruction: {ev['instruction']}\n"
                    f"Gripper state (0=open, 100=closed): left={left_g}, right={right_g}, "
                    f"left_object_held={left_held}, right_object_held={right_held}.\n"
                    'Output strict JSON: {"skill_id": "...", "direction": "none", "step_cm": 0, "confidence": 0.0, "reason": "..."}'
                )
                res = curl_chat_completion(
                    iface=iface,
                    endpoint=endpoint,
                    curl_cfg_path=curl_cfg_path,
                    model=model,
                    system_prompt=ours_system_prompt,
                    user_text=user_text,
                    b64_jpeg=images_b64[ev["image_key"]],
                    timeout_s=timeout_s,
                    max_tokens=220,
                )
                t_done_rel = time.monotonic() - t_start
                ev_at_done = active_event_at(events, t_done_rel)
                stale = int(ev_at_done["event_idx"]) > int(ev["event_idx"])

                out_of_order = tick < max_completed_tick
                if tick > max_completed_tick:
                    max_completed_tick = tick

                raw_skill = "hold_and_idle"
                parsed_ok = False
                error = res["http_error"]
                if not error:
                    ok, parsed_obj, _ = extract_json_strip_think(res["content"])
                    if ok and parsed_obj is not None:
                        raw_skill = str(parsed_obj.get("skill_id") or "hold_and_idle")
                        parsed_ok = raw_skill in TABLETOP_SKILLS
                        if not parsed_ok:
                            error = f"skill_id '{raw_skill}' outside catalog"
                    else:
                        error = f"non-JSON response: {res['content'][:120]}"

                final_skill, guard_triggered, guard_note = apply_tabletop_guard(
                    raw_skill, left_held, right_held, allow_blind_switch=allow_blind
                )
                cloud_error = bool(error)
                matched = (not cloud_error) and parsed_ok and (final_skill == ev["expected_skill"])
                phy = telemetry.latest_phy()

                rec = {
                    "ts_ms": now_ms(),
                    "mode": "Ours",
                    "model": model,
                    "tick": tick,
                    "event_idx": int(ev["event_idx"]),
                    "event_id": ev["event_id"],
                    "event_t_sec": float(ev["t_sec"]),
                    "trigger_reason": trig_reason,
                    "coalesced_before_dispatch": cur_coal,
                    "t_dispatch_s": round(t_disp_rel, 3),
                    "t_done_s": round(t_done_rel, 3),
                    "event_response_ms": round((t_done_rel - float(ev["t_sec"])) * 1000.0, 2),
                    "rtt_ms": res["rtt_ms"],
                    "dns_ms": res["dns_ms"],
                    "tcp_ms": res["tcp_ms"],
                    "tls_ms": res["tls_ms"],
                    "ttfb_ms": res["ttfb_ms"],
                    "uplink_kb": res["uplink_kb"],
                    "http_status": res["http_status"],
                    "cloud_error": cloud_error,
                    "error": error,
                    "inflight_at_dispatch": 1,
                    "stale": stale,
                    "out_of_order": out_of_order,
                    "exact_canonical_skill": parsed_ok,
                    "free_text_ood": (not parsed_ok),
                    "parsed_ok": parsed_ok,
                    "raw_skill_id": raw_skill,
                    "final_skill_id": final_skill,
                    "guard_triggered": guard_triggered,
                    "guard_note": guard_note,
                    "matched_expected": matched,
                    "prompt_tokens": res["prompt_tokens"],
                    "completion_tokens": res["completion_tokens"],
                    "rssi_dbm": phy.get("rssi_dbm"),
                    "tx_bitrate_mbps": phy.get("tx_bitrate_mbps"),
                    "rx_bitrate_mbps": phy.get("rx_bitrate_mbps"),
                }
                writer.write(rec)
                print(
                    f"[{model}][Ours] tick={tick:02d}/{n_ticks} ev={ev['event_idx']} ({trig_reason}) "
                    f"http={res['http_status']} rtt={res['rtt_ms']:.0f}ms raw={raw_skill} "
                    f"final={final_skill} match={matched} stale={stale}",
                    flush=True,
                )

                with slot_lock:
                    if pending_job is not None:
                        cur_job = pending_job
                        pending_job = None
                        cur_coal = coalesced_since_last
                        coalesced_since_last = 0
                    else:
                        cur_job = None
                        inflight = False
        finally:
            with slot_lock:
                inflight = False
            stop_wait.set()

    last_sig: Optional[Tuple[str, str, bool, bool]] = None
    calls_triggered = 0

    try:
        for tick in range(n_ticks):
            target_t = t_start + float(tick)
            wait = target_t - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            t_obs_rel = time.monotonic() - t_start
            ev = active_event_at(events, t_obs_rel)
            left_held = is_object_held(float(ev["left_gripper_pos"]), 10.0, 90.0)
            right_held = is_object_held(float(ev["right_gripper_pos"]), 10.0, 90.0)
            sig = (str(ev["image_key"]), str(ev["instruction"]), left_held, right_held)

            if last_sig is None:
                trig_reason = "initial_event"
            elif sig != last_sig:
                reasons: List[str] = []
                if sig[0] != last_sig[0]:
                    reasons.append("visual_change")
                if sig[1] != last_sig[1]:
                    reasons.append("intent_change")
                if (sig[2], sig[3]) != (last_sig[2], last_sig[3]):
                    reasons.append("gripper_change")
                trig_reason = "+".join(reasons)
            else:
                continue

            last_sig = sig
            calls_triggered += 1
            job = (tick, ev, trig_reason, t_obs_rel)
            with slot_lock:
                if not inflight:
                    inflight = True
                    coal = coalesced_since_last
                    coalesced_since_last = 0
                    stop_wait.clear()
                    active_thread = threading.Thread(target=_run_slot, args=(job, coal), daemon=True)
                    active_thread.start()
                else:
                    pending_job = job
                    coalesced_since_last += 1

        # Wait up to window_s end + active single-slot finish
        end_wait = (t_start + window_s) - time.monotonic()
        if end_wait > 0:
            time.sleep(end_wait)
        if active_thread is not None:
            active_thread.join(timeout=timeout_s + 5.0)
    finally:
        writer.close()

    print(f"[{model}][Ours] DONE: events_triggered={calls_triggered}, max_inflight=1", flush=True)


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    api_key = str(cfg["api_key"]).strip()
    base_url = str(cfg["base_url"]).rstrip("/")
    endpoint = f"{base_url}/chat/completions"
    sudo_pass = str(cfg.get("sudo_pass") or "")
    iface = str(cfg.get("iface") or "wlan0")
    timeout_s = float(cfg.get("timeout_s") or 20.0)
    window_s = float(cfg.get("window_s") or 60.0)
    models: List[str] = list(cfg["models"])
    manifest = json.loads(Path(cfg["manifest_path"]).read_text(encoding="utf-8"))
    out_dir = Path(cfg["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    fd_cfg, curl_cfg_path = tempfile.mkstemp(prefix="curl_auth_", suffix=".cfg", dir="/tmp")
    os.fchmod(fd_cfg, 0o600)
    with os.fdopen(fd_cfg, "w", encoding="utf-8") as fh:
        fh.write(f'header = "Authorization: Bearer {api_key}"\n')

    telemetry = TelemetryCollector(out_dir / "telemetry.jsonl", iface=iface, sudo_pass=sudo_pass)
    telemetry.start()

    try:
        for model in models:
            slug = model_slug(model)
            run_b1_trial(
                model=model,
                window_s=window_s,
                iface=iface,
                endpoint=endpoint,
                curl_cfg_path=curl_cfg_path,
                b1_system_prompt=str(manifest["b1_system_prompt"]),
                images_b64=manifest["images_b64"],
                events=manifest["events"],
                timeout_s=timeout_s,
                telemetry=telemetry,
                out_path=out_dir / f"{slug}_B1.jsonl",
            )
            time.sleep(2.0)
            run_ours_trial(
                model=model,
                window_s=window_s,
                iface=iface,
                endpoint=endpoint,
                curl_cfg_path=curl_cfg_path,
                ours_system_prompt=str(manifest["ours_system_prompt"]),
                images_b64=manifest["images_b64"],
                events=manifest["events"],
                timeout_s=timeout_s,
                telemetry=telemetry,
                out_path=out_dir / f"{slug}_Ours.jsonl",
            )
            time.sleep(1.5)
    finally:
        telemetry.stop()
        try:
            os.unlink(curl_cfg_path)
        except OSError:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
