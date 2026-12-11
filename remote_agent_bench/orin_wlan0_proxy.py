#!/usr/bin/env python3
"""Onboard Orin HTTP proxy forwarding /v1/chat/completions over wlan0 with 2 Hz telemetry (Python 3.8 stdlib)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from orin_agent_bench import JsonlWriter, TelemetryCollector, now_ms, parse_curl_writeout


class ThreadingWlan0Proxy(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple,
        handler_cls: Any,
        upstream_base_url: str,
        iface: str,
        telemetry: TelemetryCollector,
        req_writer: JsonlWriter,
    ) -> None:
        self.upstream_base_url = upstream_base_url.rstrip("/")
        self.iface = iface
        self.telemetry = telemetry
        self.req_writer = req_writer
        super().__init__(server_address, handler_cls)


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        # Keep stdout clean for structured request logs.
        return

    def _send_json(self, status: int, obj: Dict[str, Any]) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") == "/health":
            srv: ThreadingWlan0Proxy = self.server  # type: ignore[assignment]
            self._send_json(200, {"ok": True, "iface": srv.iface, "phy": srv.telemetry.latest_phy()})
            return
        self._send_json(404, {"error": f"Unknown GET path: {self.path}"})

    def do_POST(self) -> None:  # noqa: N802
        srv: ThreadingWlan0Proxy = self.server  # type: ignore[assignment]
        clean_path = self.path.split("?", 1)[0]
        if clean_path not in ("/v1/chat/completions", "/chat/completions"):
            self._send_json(404, {"error": f"Unsupported POST path: {self.path}"})
            return

        content_len = int(self.headers.get("Content-Length") or "0")
        body_bytes = self.rfile.read(content_len) if content_len > 0 else b""
        uplink_kb = round(len(body_bytes) / 1024.0, 2)
        auth_header = (self.headers.get("Authorization") or "").strip()

        model = ""
        try:
            req_obj = json.loads(body_bytes.decode("utf-8", errors="replace"))
            if isinstance(req_obj, dict):
                model = str(req_obj.get("model") or "")
        except Exception:
            pass

        upstream_url = f"{srv.upstream_base_url}/chat/completions"

        fd_cfg, cfg_file = tempfile.mkstemp(prefix="px_auth_", suffix=".cfg", dir="/tmp")
        fd_req, req_file = tempfile.mkstemp(prefix="px_req_", suffix=".json", dir="/tmp")
        fd_rsp, rsp_file = tempfile.mkstemp(prefix="px_rsp_", suffix=".json", dir="/tmp")
        os.close(fd_req)
        os.close(fd_rsp)
        try:
            os.fchmod(fd_cfg, 0o600)
            with os.fdopen(fd_cfg, "w", encoding="utf-8") as fh:
                if auth_header:
                    fh.write(f'header = "Authorization: {auth_header}"\n')
            Path(req_file).write_bytes(body_bytes)

            fmt = "code=%{http_code} dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}"
            cmd = [
                "curl",
                "--interface",
                srv.iface,
                "-sS",
                "-K",
                cfg_file,
                "-H",
                "Content-Type: application/json",
                "-X",
                "POST",
                "--data-binary",
                f"@{req_file}",
                "-o",
                rsp_file,
                "--connect-timeout",
                "8",
                "--max-time",
                "30",
                "-w",
                fmt,
                upstream_url,
            ]

            t0 = time.perf_counter()
            http_status = 502
            rtt_ms = 0.0
            metrics: Dict[str, Any] = {}
            rsp_bytes = b""
            error = ""

            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=35.0)
                wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                parsed_metrics = parse_curl_writeout(proc.stdout)
                if parsed_metrics:
                    metrics = parsed_metrics
                    if parsed_metrics["http_status"] > 0:
                        http_status = parsed_metrics["http_status"]
                    rtt_ms = round(parsed_metrics["total_ms"], 2) if parsed_metrics["total_ms"] > 0 else wall_ms
                else:
                    rtt_ms = wall_ms
                if Path(rsp_file).exists():
                    rsp_bytes = Path(rsp_file).read_bytes()
                if proc.returncode != 0:
                    error = proc.stderr.strip() or f"curl rc={proc.returncode}"
                    if not rsp_bytes:
                        rsp_bytes = json.dumps({"error": error}).encode("utf-8")
                elif http_status != 200:
                    error = f"http={http_status} {rsp_bytes[:160].decode('utf-8', errors='replace')}"
            except Exception as exc:
                rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                error = f"{type(exc).__name__}: {exc}"
                rsp_bytes = json.dumps({"error": error}).encode("utf-8")

            phy = srv.telemetry.latest_phy()
            rec: Dict[str, Any] = {
                "ts_ms": now_ms(),
                "model": model,
                "http_status": http_status,
                "rtt_ms": rtt_ms,
                "dns_ms": metrics.get("dns_ms"),
                "tcp_ms": metrics.get("tcp_ms"),
                "tls_ms": metrics.get("tls_ms"),
                "ttfb_ms": metrics.get("ttfb_ms"),
                "uplink_kb": uplink_kb,
                "rssi_dbm": phy.get("rssi_dbm"),
                "tx_bitrate_mbps": phy.get("tx_bitrate_mbps"),
                "rx_bitrate_mbps": phy.get("rx_bitrate_mbps"),
                "bssid": phy.get("bssid"),
                "error": error,
            }
            srv.req_writer.write(rec)
            print(
                f"[PROXY] model={model} http={http_status} rtt={rtt_ms:.1f}ms "
                f"tls={metrics.get('tls_ms')}ms uplink={uplink_kb:.2f}KB rssi={phy.get('rssi_dbm')}",
                flush=True,
            )

            self.send_response(http_status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(rsp_bytes)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(rsp_bytes)
        finally:
            for p in (cfg_file, req_file, rsp_file):
                try:
                    os.unlink(p)
                except OSError:
                    pass


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    upstream_base_url = str(cfg.get("upstream_base_url") or "https://api.siliconflow.cn/v1")
    sudo_pass = str(cfg.get("sudo_pass") or "")
    iface = str(cfg.get("iface") or "wlan0")
    bind_host = str(cfg.get("bind_host") or "192.168.0.11")
    port = int(cfg.get("port") or 18080)
    out_dir = Path(cfg.get("out_dir") or "/tmp/wlan0_proxy_out")
    out_dir.mkdir(parents=True, exist_ok=True)

    telemetry = TelemetryCollector(out_dir / "telemetry.jsonl", iface=iface, sudo_pass=sudo_pass)
    req_writer = JsonlWriter(out_dir / "requests.jsonl")
    telemetry.start()

    server = ThreadingWlan0Proxy((bind_host, port), ProxyHandler, upstream_base_url, iface, telemetry, req_writer)

    def _handle_sig(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    print(f"[PROXY READY] http://{bind_host}:{port} -> {upstream_base_url} via {iface}", flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        telemetry.stop()
        req_writer.close()
        print("[PROXY STOPPED]", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
