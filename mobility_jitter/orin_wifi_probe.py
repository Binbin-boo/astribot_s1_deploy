#!/usr/bin/env python3
"""Onboard Orin multi-stream Wi-Fi & telemetry probe (Python 3.8 stdlib only)."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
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

_PING_LINE_RE = re.compile(r"icmp_seq=(\d+).*?time=([0-9.]+)\s*ms")
_PING_STAT_RE = re.compile(
    r"(\d+)\s+packets transmitted,\s+(\d+)\s+received,(?:\s+\+\d+\s+errors,)?\s+([0-9.]+)%\s+packet loss"
)
_CURL_METRICS_RE = re.compile(
    r"code=(\d+)\s+dns=([0-9.]+)\s+tcp=([0-9.]+)\s+tls=([0-9.]+)\s+ttfb=([0-9.]+)\s+total=([0-9.]+)"
)
_TEGRA_RAM_RE = re.compile(r"RAM\s+(\d+)/(\d+)MB")
_TEGRA_CPU_RE = re.compile(r"CPU\s+\[([^\]]+)\]")
_TEGRA_RAIL_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]+)\s+(\d+)mW/(\d+)mW")
_TEGRA_TEMP_RE = re.compile(r"\b(CPU|GPU|tj|Tboard)@(-?[0-9.]+)C")


def now_ms() -> int:
    return int(time.time() * 1000)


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


def extract_json_payload(text: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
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


class JsonlWriter:
    def __init__(self, path: Path, phase: str) -> None:
        self.path = path
        self.phase = phase
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("w", encoding="utf-8")

    def write(self, stream: str, payload: Dict[str, Any], ts_ms: Optional[int] = None) -> None:
        record = {
            "ts_ms": now_ms() if ts_ms is None else ts_ms,
            "phase": self.phase,
            "stream": stream,
        }
        record.update(payload)
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            self._fh.write(line + "\n")
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            self._fh.close()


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


def worker_wifi_phy(writer: JsonlWriter, stop_event: threading.Event, iface: str, interval: float = 0.5) -> None:
    next_t = time.monotonic()
    while not stop_event.is_set():
        try:
            proc = subprocess.run(
                ["iw", "dev", iface, "link"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            data = parse_iw_link(proc.stdout)
            if proc.returncode != 0 and not data["connected"]:
                data["error"] = proc.stderr.strip() or f"iw exit {proc.returncode}"
        except Exception as exc:
            data = {"connected": False, "error": f"{type(exc).__name__}: {exc}"}
        writer.write("wifi_phy", data)
        next_t += interval
        wait = next_t - time.monotonic()
        if wait > 0:
            stop_event.wait(wait)
        else:
            next_t = time.monotonic()


def worker_ping(writer: JsonlWriter, stop_event: threading.Event, iface: str, target: str) -> None:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    cmd = ["ping", "-n", "-I", iface, "-i", "0.2", "-W", "1", target]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    def stopper() -> None:
        stop_event.wait()
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGINT)
            except Exception:
                pass

    threading.Thread(target=stopper, daemon=True).start()

    prev_rtt: Optional[float] = None
    prev_seq: Optional[int] = None
    summary_emitted = False

    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            m = _PING_LINE_RE.search(line)
            if m:
                seq = int(m.group(1))
                rtt_ms = float(m.group(2))
                jitter_ms = round(abs(rtt_ms - prev_rtt), 3) if prev_rtt is not None else None
                seq_gap = max(0, seq - prev_seq - 1) if prev_seq is not None and seq > prev_seq else 0
                prev_rtt = rtt_ms
                prev_seq = seq
                writer.write(
                    "ping",
                    {
                        "target": target,
                        "icmp_seq": seq,
                        "rtt_ms": rtt_ms,
                        "jitter_ms": jitter_ms,
                        "seq_gap": seq_gap,
                    },
                )
                continue
            ms = _PING_STAT_RE.search(line)
            if ms:
                summary_emitted = True
                writer.write(
                    "ping_summary",
                    {
                        "target": target,
                        "sent": int(ms.group(1)),
                        "recv": int(ms.group(2)),
                        "loss_pct": float(ms.group(3)),
                    },
                )
    finally:
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        if not summary_emitted:
            writer.write(
                "ping_summary",
                {"target": target, "sent": None, "recv": None, "loss_pct": None, "note": "summary not parsed"},
            )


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


def worker_https_probe(
    writer: JsonlWriter,
    stop_event: threading.Event,
    iface: str,
    url: str,
    interval: float,
    curl_cfg_path: Optional[str],
) -> None:
    next_t = time.monotonic()
    fmt = "code=%{http_code} dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}"
    while not stop_event.is_set():
        cmd = ["curl", "--interface", iface, "-sS", "-o", "/dev/null", "--max-time", "8", "-w", fmt]
        if curl_cfg_path:
            cmd.extend(["-K", curl_cfg_path])
        cmd.append(url)
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0)
            metrics = parse_curl_writeout(proc.stdout)
            if metrics is not None:
                ok = (200 <= metrics["http_status"] < 400) and proc.returncode == 0
                err = "" if ok else (proc.stderr.strip() or f"curl rc={proc.returncode} http={metrics['http_status']}")
                metrics["ok"] = ok
                metrics["url"] = url
                metrics["error"] = err
                writer.write("https_probe", metrics)
            else:
                writer.write(
                    "https_probe",
                    {
                        "url": url,
                        "http_status": 0,
                        "total_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                        "ok": False,
                        "error": proc.stderr.strip() or f"curl rc={proc.returncode}",
                    },
                )
        except Exception as exc:
            writer.write(
                "https_probe",
                {
                    "url": url,
                    "http_status": 0,
                    "total_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
        next_t += interval
        wait = next_t - time.monotonic()
        if wait > 0:
            stop_event.wait(wait)
        else:
            next_t = time.monotonic()


def worker_vlm_e2e(
    writer: JsonlWriter,
    stop_event: threading.Event,
    iface: str,
    endpoint: str,
    model: str,
    image_path: Path,
    count: int,
    duration: float,
    timeout_s: float,
    curl_cfg_path: Optional[str],
) -> None:
    if count <= 0:
        return
    if not curl_cfg_path:
        writer.write("vlm_e2e", {"model": model, "cloud_error": True, "error": "Missing VLM_API_KEY"})
        return
    if not image_path.exists():
        writer.write("vlm_e2e", {"model": model, "cloud_error": True, "error": f"Image not found: {image_path}"})
        return

    b64_jpeg = base64.b64encode(image_path.read_bytes()).decode("ascii")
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
    uplink_kb = round(len(body_bytes) / 1024.0, 2)

    fd_payload, payload_file = tempfile.mkstemp(prefix="vlm_payload_", suffix=".json", dir="/tmp")
    fd_resp, resp_file = tempfile.mkstemp(prefix="vlm_resp_", suffix=".json", dir="/tmp")
    os.close(fd_payload)
    os.close(fd_resp)
    Path(payload_file).write_bytes(body_bytes)

    fmt = "code=%{http_code} dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}"
    start_t = time.monotonic()
    try:
        for idx in range(count):
            # Spread requests across the measurement window while leaving room before end.
            target_offset = ((idx + 0.35) / max(1, count)) * max(1.0, duration - 1.5)
            wait = target_offset - (time.monotonic() - start_t)
            if wait > 0 and stop_event.wait(wait):
                break
            if stop_event.is_set():
                break

            t0 = time.perf_counter()
            http_status = 0
            parsed_ok = False
            skill_id = ""
            error = ""
            metrics: Dict[str, Any] = {}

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
                "--max-time",
                f"{timeout_s:.1f}",
                "-w",
                fmt,
                endpoint,
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 3.0)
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
                        choices = resp_obj.get("choices") or []
                        content = str((choices[0].get("message") or {}).get("content") or "") if choices else ""
                        ok, parsed = extract_json_payload(content)
                        if ok and parsed is not None:
                            cand_skill = str(parsed.get("skill_id") or "")
                            skill_id = cand_skill
                            if cand_skill in CANDIDATE_SKILLS:
                                parsed_ok = True
                            else:
                                error = f"unexpected skill_id={cand_skill}"
                        else:
                            error = f"non-JSON content: {content[:120]}"
                    except Exception as exc:
                        error = f"resp parse error: {exc}"
                else:
                    error = proc.stderr.strip() or f"http={http_status} rc={proc.returncode} {resp_text[:160]}"
            except Exception as exc:
                rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                error = f"{type(exc).__name__}: {exc}"

            rec: Dict[str, Any] = {
                "idx": idx + 1,
                "model": model,
                "http_status": http_status,
                "rtt_ms": rtt_ms,
                "uplink_kb": uplink_kb,
                "parsed_json_ok": parsed_ok,
                "skill_id": skill_id,
                "cloud_error": not (http_status == 200 and parsed_ok),
                "error": error,
            }
            for k in ("dns_ms", "tcp_ms", "tls_ms", "ttfb_ms"):
                if k in metrics:
                    rec[k] = metrics[k]
            writer.write("vlm_e2e", rec)
    finally:
        for p in (payload_file, resp_file):
            try:
                os.unlink(p)
            except OSError:
                pass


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


def worker_tegrastats(
    writer: JsonlWriter,
    stop_event: threading.Event,
    interval_ms: int = 500,
    sudo_pass: str = "",
) -> None:
    if sudo_pass:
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
            proc.stdin.write(sudo_pass + "\n")
            proc.stdin.flush()
            proc.stdin.close()
        except Exception:
            pass
    else:
        cmd = ["sudo", "-n", "tegrastats", "--interval", str(interval_ms)]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    time.sleep(0.35)
    if proc.poll() is not None:
        # Fallback if sudo is unavailable.
        proc = subprocess.Popen(
            ["tegrastats", "--interval", str(interval_ms)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

    def stopper() -> None:
        stop_event.wait()
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    threading.Thread(target=stopper, daemon=True).start()
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            if stop_event.is_set():
                break
            parsed = parse_tegrastats_line(line)
            if parsed:
                writer.write("tegrastats", parsed)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Orin 4-channel Wi-Fi mobility jitter collector")
    parser.add_argument("--phase", required=True, help="Phase label (DRYRUN, M0, M1, M2, M3)")
    parser.add_argument("--duration", type=float, default=60.0, help="Duration in seconds")
    parser.add_argument("--iface", default="wlan0", help="Wireless interface to bind")
    parser.add_argument("--ping-targets", default="", help="Comma-separated ping targets")
    parser.add_argument("--https-url", default="https://api.siliconflow.cn/v1/models")
    parser.add_argument("--https-interval", type=float, default=2.0)
    parser.add_argument("--vlm-endpoint", default="https://api.siliconflow.cn/v1/chat/completions")
    parser.add_argument("--vlm-model", default="Qwen/Qwen3-VL-8B-Instruct")
    parser.add_argument("--vlm-image", default="/tmp/head_rgbd_sample.jpg")
    parser.add_argument("--vlm-count", type=int, default=6)
    parser.add_argument("--vlm-timeout", type=float, default=15.0)
    parser.add_argument("--out", default="/tmp/orin_probe.jsonl")
    parser.add_argument("--api-key-stdin", action="store_true", help="Read VLM_API_KEY from first line of stdin")
    parser.add_argument("--sudo-stdin", action="store_true", help="Read sudo password from next line of stdin for tegrastats")
    args = parser.parse_args()

    api_key = ""
    if args.api_key_stdin:
        api_key = sys.stdin.readline().strip()
    if not api_key:
        api_key = os.environ.get("VLM_API_KEY", "").strip()

    sudo_pass = ""
    if args.sudo_stdin:
        sudo_pass = sys.stdin.readline().rstrip("\r\n")

    curl_cfg_path: Optional[str] = None
    if api_key:
        fd_cfg, curl_cfg_path = tempfile.mkstemp(prefix="curl_auth_", suffix=".cfg", dir="/tmp")
        os.fchmod(fd_cfg, 0o600)
        with os.fdopen(fd_cfg, "w", encoding="utf-8") as fh:
            fh.write(f'header = "Authorization: Bearer {api_key}"\n')

    targets = [t.strip() for t in args.ping_targets.split(",") if t.strip()]
    writer = JsonlWriter(Path(args.out), args.phase)
    stop_event = threading.Event()
    threads: List[threading.Thread] = []

    try:
        threads.append(threading.Thread(target=worker_wifi_phy, args=(writer, stop_event, args.iface, 0.5), daemon=True))
        for tgt in targets:
            threads.append(threading.Thread(target=worker_ping, args=(writer, stop_event, args.iface, tgt), daemon=True))
        threads.append(
            threading.Thread(
                target=worker_https_probe,
                args=(writer, stop_event, args.iface, args.https_url, args.https_interval, curl_cfg_path),
                daemon=True,
            )
        )
        threads.append(
            threading.Thread(
                target=worker_vlm_e2e,
                args=(
                    writer,
                    stop_event,
                    args.iface,
                    args.vlm_endpoint,
                    args.vlm_model,
                    Path(args.vlm_image),
                    args.vlm_count,
                    args.duration,
                    args.vlm_timeout,
                    curl_cfg_path,
                ),
                daemon=True,
            )
        )
        threads.append(
            threading.Thread(
                target=worker_tegrastats,
                args=(writer, stop_event, 500, sudo_pass),
                daemon=True,
            )
        )

        for t in threads:
            t.start()

        deadline = time.monotonic() + args.duration
        while time.monotonic() < deadline:
            time.sleep(min(0.5, max(0.05, deadline - time.monotonic())))
    finally:
        stop_event.set()
        for t in threads:
            t.join(timeout=6.0)
        writer.close()
        if curl_cfg_path:
            try:
                os.unlink(curl_cfg_path)
            except OSError:
                pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
