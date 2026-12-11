#!/usr/bin/env python3
"""Onboard Orin cross-model remote VLM agent benchmark over wlan0 (Python 3.8 stdlib only)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

_CURL_METRICS_RE = re.compile(
    r"code=(\d+)\s+dns=([0-9.]+)\s+tcp=([0-9.]+)\s+tls=([0-9.]+)\s+ttfb=([0-9.]+)\s+total=([0-9.]+)"
)
_TEGRA_RAM_RE = re.compile(r"RAM\s+(\d+)/(\d+)MB")
_TEGRA_CPU_RE = re.compile(r"CPU\s+\[([^\]]+)\]")
_TEGRA_RAIL_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]+)\s+(\d+)mW/(\d+)mW")
_TEGRA_TEMP_RE = re.compile(r"\b(CPU|GPU|tj|Tboard)@(-?[0-9.]+)C")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def now_ms() -> int:
    return int(time.time() * 1000)


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", model).strip("_")


def decode_iw_ssid(raw: str) -> str:
    """Decode `iw dev wlan0 link` \\xHH escaped UTF-8 SSID strings safely."""
    if "\\x" not in raw:
        return raw
    try:
        out = bytearray()
        i = 0
        while i < len(raw):
            if raw[i : i + 2] == "\\x" and i + 4 <= len(raw):
                out.append(int(raw[i + 2 : i + 4], 16))
                i += 4
            else:
                out.extend(raw[i].encode("utf-8"))
                i += 1
        return out.decode("utf-8", errors="replace")
    except Exception:
        return raw


def parse_iw_link(output: str) -> Dict[str, Any]:
    if "Not connected." in output or not output.strip():
        return {
            "connected": False,
            "bssid": None,
            "ssid": None,
            "freq_mhz": None,
            "rssi_dbm": None,
            "tx_bitrate_mbps": None,
            "rx_bitrate_mbps": None,
        }
    bssid = None
    ssid = None
    freq_mhz = None
    rssi_dbm = None
    tx_mbps = None
    rx_mbps = None

    for line in output.splitlines():
        s = line.strip()
        if s.startswith("Connected to "):
            parts = s.split()
            if len(parts) >= 3:
                bssid = parts[2].lower()
        elif s.startswith("SSID:"):
            ssid = decode_iw_ssid(s.split("SSID:", 1)[1].strip())
        elif s.startswith("freq:"):
            try:
                freq_mhz = int(float(s.split("freq:", 1)[1].strip()))
            except ValueError:
                pass
        elif s.startswith("signal:"):
            m = re.search(r"(-?\d+(?:\.\d+)?)\s*dBm", s)
            if m:
                rssi_dbm = float(m.group(1))
        elif s.startswith("tx bitrate:"):
            m = re.search(r"([0-9.]+)\s*MBit/s", s)
            if m:
                tx_mbps = float(m.group(1))
        elif s.startswith("rx bitrate:"):
            m = re.search(r"([0-9.]+)\s*MBit/s", s)
            if m:
                rx_mbps = float(m.group(1))

    return {
        "connected": bssid is not None,
        "bssid": bssid,
        "ssid": ssid,
        "freq_mhz": freq_mhz,
        "rssi_dbm": rssi_dbm,
        "tx_bitrate_mbps": tx_mbps,
        "rx_bitrate_mbps": rx_mbps,
    }


def parse_curl_writeout(text: str) -> Optional[Dict[str, Any]]:
    m = _CURL_METRICS_RE.search(text)
    if not m:
        return None
    return {
        "http_status": int(m.group(1)),
        "dns_ms": round(float(m.group(2)) * 1000.0, 3),
        "tcp_ms": round(float(m.group(3)) * 1000.0, 3),
        "tls_ms": round(float(m.group(4)) * 1000.0, 3),
        "ttfb_ms": round(float(m.group(5)) * 1000.0, 3),
        "total_ms": round(float(m.group(6)) * 1000.0, 3),
    }


def parse_tegrastats_line(line: str) -> Optional[Dict[str, Any]]:
    if "RAM " not in line and "CPU " not in line:
        return None
    rec: Dict[str, Any] = {}
    m_ram = _TEGRA_RAM_RE.search(line)
    if m_ram:
        rec["ram_used_mb"] = int(m_ram.group(1))
        rec["ram_total_mb"] = int(m_ram.group(2))

    m_cpu = _TEGRA_CPU_RE.search(line)
    if m_cpu:
        loads = [int(x) for x in re.findall(r"(\d+)%@", m_cpu.group(1))]
        if loads:
            rec["cpu_avg_pct"] = round(sum(loads) / len(loads), 2)
            rec["cpu_max_pct"] = max(loads)

    rails: Dict[str, int] = {}
    for name, cur_mw, _avg_mw in _TEGRA_RAIL_RE.findall(line):
        rails[name] = int(cur_mw)
    if rails:
        rec["power_rails_mw"] = rails
        rec["power_total_mw"] = sum(rails.values())
        if "VDD_IN" in rails:
            rec["vdd_in_mw"] = rails["VDD_IN"]

    temps: Dict[str, float] = {}
    for name, val in _TEGRA_TEMP_RE.findall(line):
        temps[name] = float(val)
    if temps:
        rec["temps_c"] = temps

    return rec if rec else None


def is_object_held(gripper_pos: Optional[float], held_min: float = 10.0, held_max: float = 90.0) -> bool:
    if gripper_pos is None:
        return False
    return float(held_min) <= float(gripper_pos) <= float(held_max)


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


def extract_json_strip_think(content: str) -> Tuple[bool, Optional[Dict[str, Any]], int]:
    """Strip <think>...</think> blocks if present, then parse strict/embedded JSON object."""
    think_chars = 0
    for m in _THINK_BLOCK_RE.finditer(content):
        think_chars += len(m.group(0))
    cleaned = _THINK_BLOCK_RE.sub("", content).strip()
    if "<think>" in cleaned.lower():
        # Unclosed <think> if truncated at max_tokens: drop from <think> onward if no JSON after it
        idx = cleaned.lower().find("<think>")
        tail = cleaned[idx:]
        if "{" not in tail:
            think_chars += len(tail)
            cleaned = cleaned[:idx].strip()

    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            cleaned = "\n".join(lines[1:-1]).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return True, obj, think_chars
    except json.JSONDecodeError:
        pass
    s = cleaned.find("{")
    e = cleaned.rfind("}")
    if s != -1 and e > s:
        try:
            obj = json.loads(cleaned[s : e + 1])
            if isinstance(obj, dict):
                return True, obj, think_chars
        except json.JSONDecodeError:
            pass
    return False, None, think_chars


class JsonlWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("w", encoding="utf-8")

    def write(self, payload: Dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            self._fh.write(line + "\n")
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()


class TelemetryCollector:
    """Background 2 Hz wifi_phy + tegrastats collector writing to telemetry.jsonl."""

    def __init__(self, out_path: Path, iface: str, sudo_pass: str) -> None:
        self.writer = JsonlWriter(out_path)
        self.iface = iface
        self.sudo_pass = sudo_pass
        self.stop_event = threading.Event()
        self._phy_lock = threading.Lock()
        self._latest_phy: Dict[str, Any] = {}
        self._threads: List[threading.Thread] = []

    def latest_phy(self) -> Dict[str, Any]:
        with self._phy_lock:
            return dict(self._latest_phy)

    def _worker_wifi_phy(self, interval: float = 0.5) -> None:
        next_t = time.monotonic()
        while not self.stop_event.is_set():
            try:
                proc = subprocess.run(
                    ["iw", "dev", self.iface, "link"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
                data = parse_iw_link(proc.stdout)
                if proc.returncode != 0 and not data["connected"]:
                    data["error"] = proc.stderr.strip() or f"iw exit {proc.returncode}"
            except Exception as exc:
                data = {"connected": False, "error": f"{type(exc).__name__}: {exc}"}
            with self._phy_lock:
                self._latest_phy = dict(data)
            rec = {"ts_ms": now_ms(), "stream": "wifi_phy"}
            rec.update(data)
            self.writer.write(rec)
            next_t += interval
            wait = next_t - time.monotonic()
            if wait > 0:
                self.stop_event.wait(wait)
            else:
                next_t = time.monotonic()

    def _worker_tegrastats(self, interval_ms: int = 500) -> None:
        if self.sudo_pass:
            cmd = ["sudo", "-S", "-p", "", "tegrastats", "--interval", str(interval_ms)]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert proc.stdin is not None
            try:
                proc.stdin.write(self.sudo_pass + "\n")
                proc.stdin.flush()
                proc.stdin.close()
            except Exception:
                pass
        else:
            cmd = ["sudo", "-n", "tegrastats", "--interval", str(interval_ms)]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        time.sleep(0.35)
        if proc.poll() is not None:
            proc = subprocess.Popen(
                ["tegrastats", "--interval", str(interval_ms)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )

        def stopper() -> None:
            self.stop_event.wait()
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass

        threading.Thread(target=stopper, daemon=True).start()
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                if self.stop_event.is_set():
                    break
                parsed = parse_tegrastats_line(line)
                if parsed:
                    rec = {"ts_ms": now_ms(), "stream": "tegrastats"}
                    rec.update(parsed)
                    self.writer.write(rec)
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def start(self) -> None:
        self._threads = [
            threading.Thread(target=self._worker_wifi_phy, daemon=True),
            threading.Thread(target=self._worker_tegrastats, daemon=True),
        ]
        for t in self._threads:
            t.start()
        # Brief warmup so latest_phy is populated before step 1.
        time.sleep(0.6)

    def stop(self) -> None:
        self.stop_event.set()
        for t in self._threads:
            t.join(timeout=5.0)
        self.writer.close()


def call_vlm_via_curl(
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

    fd_p, payload_file = tempfile.mkstemp(prefix="bench_req_", suffix=".json", dir="/tmp")
    fd_r, resp_file = tempfile.mkstemp(prefix="bench_rsp_", suffix=".json", dir="/tmp")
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
        "10",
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
    reasoning_chars = 0
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    parsed: Optional[Dict[str, Any]] = None
    parsed_ok = False
    error = ""

    try:
        for attempt in range(2):
            http_status = 0
            metrics = {}
            content = ""
            reasoning_chars = 0
            prompt_tokens = None
            completion_tokens = None
            parsed = None
            parsed_ok = False
            error = ""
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
                        rc = msg.get("reasoning_content")
                        if isinstance(rc, str):
                            reasoning_chars += len(rc)
                        ok, parsed_obj, think_chars = extract_json_strip_think(content)
                        reasoning_chars += think_chars
                        if ok and parsed_obj is not None:
                            parsed = parsed_obj
                        else:
                            error = f"non-JSON response: {content[:120]}"
                    except Exception as exc:
                        error = f"resp parse error: {exc}"
                    break

                err_body = resp_text[:200].replace("\n", " ")
                error = proc.stderr.strip() or f"http={http_status} rc={proc.returncode} {err_body}"
                if http_status in (400, 401, 403, 404):
                    break
                if attempt == 0 and (http_status in (500, 502, 503, 504) or proc.returncode != 0):
                    time.sleep(0.5)
                    continue
                break
            except Exception as exc:
                rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                error = f"{type(exc).__name__}: {exc}"
                if attempt == 0:
                    time.sleep(0.5)
                    continue
                break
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
        "reasoning_chars": reasoning_chars,
        "parsed": parsed,
        "content": content,
        "error": error,
    }


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    api_key = str(cfg["api_key"]).strip()
    base_url = str(cfg["base_url"]).rstrip("/")
    endpoint = f"{base_url}/chat/completions"
    sudo_pass = str(cfg.get("sudo_pass") or "")
    iface = str(cfg.get("iface") or "wlan0")
    timeout_s = float(cfg.get("timeout_s") or 45.0)
    max_tokens = int(cfg.get("max_tokens") or 1024)
    models: List[str] = list(cfg["models"])
    manifest_path = Path(cfg["manifest_path"])
    out_dir = Path(cfg["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    system_prompt = str(manifest["system_prompt"])
    images_b64: Dict[str, str] = manifest["images_b64"]
    steps: List[Dict[str, Any]] = manifest["steps"]

    fd_cfg, curl_cfg_path = tempfile.mkstemp(prefix="curl_auth_", suffix=".cfg", dir="/tmp")
    os.fchmod(fd_cfg, 0o600)
    with os.fdopen(fd_cfg, "w", encoding="utf-8") as fh:
        fh.write(f'header = "Authorization: Bearer {api_key}"\n')

    telemetry = TelemetryCollector(out_dir / "telemetry.jsonl", iface=iface, sudo_pass=sudo_pass)
    telemetry.start()

    try:
        for model in models:
            slug = model_slug(model)
            writer = JsonlWriter(out_dir / f"{slug}.jsonl")
            print(f"=== MODEL: {model} (steps={len(steps)}, iface={iface}) ===", flush=True)
            try:
                for idx, step in enumerate(steps, start=1):
                    left_g = float(step["left_gripper_pos"])
                    right_g = float(step["right_gripper_pos"])
                    left_held = is_object_held(left_g, 10.0, 90.0)
                    right_held = is_object_held(right_g, 10.0, 90.0)
                    allow_blind = bool(step.get("allow_blind_switch", False))

                    user_text = (
                        f"Instruction: {step['instruction']}\n"
                        f"Gripper state (0=open, 100=closed): left={left_g}, right={right_g}, "
                        f"left_object_held={left_held}, right_object_held={right_held}.\n"
                        'Output strict JSON: {"skill_id": "...", "direction": "none", "step_cm": 0, "confidence": 0.0, "reason": "..."}'
                    )
                    b64_jpeg = images_b64[step["image_key"]]
                    res = call_vlm_via_curl(
                        iface=iface,
                        endpoint=endpoint,
                        curl_cfg_path=curl_cfg_path,
                        model=model,
                        system_prompt=system_prompt,
                        user_text=user_text,
                        b64_jpeg=b64_jpeg,
                        timeout_s=timeout_s,
                        max_tokens=max_tokens,
                    )

                    raw_skill = "hold_and_idle"
                    direction = "none"
                    step_cm = 0
                    confidence = 0.0
                    reason = ""
                    parsed_ok = False
                    error = res["error"]
                    parsed = res["parsed"]

                    if not error and parsed is not None:
                        raw_skill = str(parsed.get("skill_id") or "hold_and_idle")
                        direction = str(parsed.get("direction") or "none")
                        try:
                            step_cm = int(parsed.get("step_cm") or 0)
                        except (TypeError, ValueError):
                            step_cm = 0
                        try:
                            confidence = float(parsed.get("confidence") or 0.0)
                        except (TypeError, ValueError):
                            confidence = 0.0
                        reason = str(parsed.get("reason") or "")
                        parsed_ok = raw_skill in TABLETOP_SKILLS
                        if not parsed_ok:
                            error = f"skill_id '{raw_skill}' outside catalog"

                    final_skill, guard_triggered, guard_note = apply_tabletop_guard(
                        raw_skill, left_held, right_held, allow_blind_switch=allow_blind
                    )
                    expected = str(step["expected_skill"])
                    matched = (not error) and parsed_ok and (final_skill == expected)
                    phy = telemetry.latest_phy()

                    rec: Dict[str, Any] = {
                        "ts_ms": now_ms(),
                        "model": model,
                        "step_idx": idx,
                        "step_id": step["step_id"],
                        "category": step["category"],
                        "image_name": step["image_key"],
                        "instruction": step["instruction"],
                        "left_gripper_pos": left_g,
                        "right_gripper_pos": right_g,
                        "left_object_held": left_held,
                        "right_object_held": right_held,
                        "allow_blind_switch": allow_blind,
                        "expected_skill": expected,
                        "raw_skill_id": raw_skill,
                        "final_skill_id": final_skill,
                        "direction": direction,
                        "step_cm": step_cm,
                        "confidence": confidence,
                        "reason": reason,
                        "guard_triggered": guard_triggered,
                        "guard_note": guard_note,
                        "matched_expected": matched,
                        "parsed_ok": parsed_ok,
                        "http_status": res["http_status"],
                        "rtt_ms": res["rtt_ms"],
                        "dns_ms": res["dns_ms"],
                        "tcp_ms": res["tcp_ms"],
                        "tls_ms": res["tls_ms"],
                        "ttfb_ms": res["ttfb_ms"],
                        "uplink_kb": res["uplink_kb"],
                        "prompt_tokens": res["prompt_tokens"],
                        "completion_tokens": res["completion_tokens"],
                        "reasoning_chars": res["reasoning_chars"],
                        "cloud_error": bool(error),
                        "error": error,
                        "rssi_dbm": phy.get("rssi_dbm"),
                        "tx_bitrate_mbps": phy.get("tx_bitrate_mbps"),
                        "rx_bitrate_mbps": phy.get("rx_bitrate_mbps"),
                        "bssid": phy.get("bssid"),
                    }
                    writer.write(rec)

                    print(
                        f"[{model}] [{idx:02d}/{len(steps)}] {step['step_id']} "
                        f"http={res['http_status']} rtt={res['rtt_ms']:.1f}ms "
                        f"raw={raw_skill} final={final_skill} match={matched} "
                        f"rssi={phy.get('rssi_dbm')}",
                        flush=True,
                    )

                    if idx == 1 and res["http_status"] in (400, 401, 403, 404):
                        print(
                            f"[FAIL-FAST] {model} returned HTTP {res['http_status']} on step 1; skipping remaining steps.",
                            flush=True,
                        )
                        break
            finally:
                writer.close()
    finally:
        telemetry.stop()
        try:
            os.unlink(curl_cfg_path)
        except OSError:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
