#!/usr/bin/env python3
"""Host-side orchestrator for 4-channel mobility jitter measurement (PC ROS + Orin wlan0)."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


TOOLS_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_IMAGE = TOOLS_ROOT / "artifacts" / "runs" / "head_rgbd_sample.jpg"
ORIN_PROBE_SRC = Path(__file__).resolve().parent / "orin_wifi_probe.py"
ANALYZER_SCRIPT = Path(__file__).resolve().parent / "analyze_mobility_jitter.py"


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


class SshClient:
    def __init__(self, host: str, user: str, password: str) -> None:
        self.host = host
        self.user = user
        self.password = password
        self._askpass_path: Optional[str] = None

    def __enter__(self) -> "SshClient":
        fd, path = tempfile.mkstemp(prefix="askpass_", suffix=".sh")
        os.fchmod(fd, 0o700)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            # Escape single quotes for POSIX sh.
            safe_pw = self.password.replace("'", "'\"'\"'")
            fh.write(f"#!/bin/sh\nprintf '%s\\n' '{safe_pw}'\n")
        self._askpass_path = path
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._askpass_path:
            try:
                os.unlink(self._askpass_path)
            except OSError:
                pass
            self._askpass_path = None

    def _env(self) -> Dict[str, str]:
        env = os.environ.copy()
        assert self._askpass_path is not None
        env["SSH_ASKPASS"] = self._askpass_path
        env["DISPLAY"] = ":99"
        return env

    def _ssh_opts(self) -> List[str]:
        return [
            "-o", "StrictHostKeyChecking=no",
            "-o", "GSSAPIAuthentication=no",
            "-o", "PubkeyAuthentication=no",
            "-o", "ConnectTimeout=5",
        ]

    def run(self, remote_cmd: str, stdin_text: str = "", timeout: float = 30.0) -> subprocess.CompletedProcess:
        cmd = ["ssh", "-T", *self._ssh_opts(), f"{self.user}@{self.host}", remote_cmd]
        return subprocess.run(
            cmd,
            input=stdin_text,
            text=True,
            capture_output=True,
            env=self._env(),
            start_new_session=True,
            timeout=timeout,
        )

    def popen(self, remote_cmd: str) -> subprocess.Popen:
        cmd = ["ssh", "-T", *self._ssh_opts(), f"{self.user}@{self.host}", remote_cmd]
        return subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self._env(),
            start_new_session=True,
        )

    def scp_put(self, local_path: Path, remote_path: str, timeout: float = 30.0) -> None:
        cmd = ["scp", "-q", *self._ssh_opts(), str(local_path), f"{self.user}@{self.host}:{remote_path}"]
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=self._env(),
            start_new_session=True,
            timeout=timeout,
        )
        if p.returncode != 0:
            raise RuntimeError(f"scp_put failed ({p.returncode}): {p.stderr.strip()}")

    def scp_get(self, remote_path: str, local_path: Path, timeout: float = 30.0) -> None:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["scp", "-q", *self._ssh_opts(), f"{self.user}@{self.host}:{remote_path}", str(local_path)]
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=self._env(),
            start_new_session=True,
            timeout=timeout,
        )
        if p.returncode != 0:
            raise RuntimeError(f"scp_get failed ({p.returncode}): {p.stderr.strip()}")


def sync_orin_clock(ssh: SshClient, orin_pass: str) -> float:
    p = ssh.run("date +%s.%N", timeout=10.0)
    if p.returncode == 0 and p.stdout.strip():
        remote_ts = float(p.stdout.strip())
        local_ts = time.time()
        offset = abs(local_ts - remote_ts)
        if offset < 0.5:
            return offset
    epoch_int = int(round(time.time()))
    sync_p = ssh.run(
        f"sudo -S -p '' date -u -s '@{epoch_int}' >/dev/null && date +%s.%N",
        stdin_text=orin_pass + "\n",
        timeout=10.0,
    )
    if sync_p.returncode != 0:
        raise RuntimeError(f"Failed to sync Orin clock: {sync_p.stderr.strip()}")
    remote_ts = float(sync_p.stdout.strip())
    return abs(time.time() - remote_ts)


def discover_ping_targets(ssh: SshClient, iface: str) -> List[str]:
    script = (
        f"GW=$(ip route show dev {iface} | awk '/^default/ {{print $3; exit}}'); "
        f"echo \"GW=$GW\"; "
        f"for ip in 10.11.12.108 10.11.12.39 \"$GW\" 223.5.5.5; do "
        f"  [ -n \"$ip\" ] || continue; "
        f"  if ping -I {iface} -c 1 -W 1 \"$ip\" >/dev/null 2>&1; then "
        f"    echo \"REACHABLE=$ip\"; "
        f"  else "
        f"    echo \"UNREACHABLE=$ip\"; "
        f"  fi; "
        f"done"
    )
    p = ssh.run(script, timeout=15.0)
    reachable: List[str] = []
    unreachable: List[str] = []
    for line in p.stdout.splitlines():
        if line.startswith("REACHABLE="):
            ip = line.split("=", 1)[1].strip()
            if ip and ip not in reachable:
                reachable.append(ip)
        elif line.startswith("UNREACHABLE="):
            ip = line.split("=", 1)[1].strip()
            if ip:
                unreachable.append(ip)
    if unreachable:
        print(f"[INFO] Targets unreachable over {iface} (skipped): {', '.join(unreachable)}")
    if not reachable:
        raise RuntimeError(f"No reachable ping targets found over {iface}. Output:\n{p.stdout}\n{p.stderr}")
    return reachable


class ChassisRosLogger:
    def __init__(self, out_path: Path, phase: str, hz: float = 5.0) -> None:
        self.out_path = out_path
        self.phase = phase
        self.min_interval = 1.0 / max(1.0, hz)
        self._stop = threading.Event()
        self._last_write = 0.0
        self._lock = threading.Lock()
        self.sample_count = 0
        self.error: Optional[str] = None
        self._sub = None
        self._fh = None

    def start(self) -> None:
        try:
            import rospy
            from astribot_msgs.msg import RobotJointState
        except Exception as exc:
            self.error = f"ROS import unavailable: {exc}"
            print(f"[WARN] {self.error}")
            return

        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.out_path.open("w", encoding="utf-8")

        try:
            if not rospy.core.is_initialized():
                rospy.init_node("mobility_jitter_chassis_logger", anonymous=True, disable_signals=True)
        except Exception as exc:
            self.error = f"rospy.init_node failed: {exc}"
            print(f"[WARN] {self.error}")
            return

        def cb(msg: Any) -> None:
            if self._stop.is_set():
                return
            now_mono = time.monotonic()
            if now_mono - self._last_write < self.min_interval:
                return
            self._last_write = now_mono
            pos = list(msg.position) if getattr(msg, "position", None) is not None else []
            vel = list(msg.velocity) if getattr(msg, "velocity", None) is not None else []
            x = float(pos[0]) if len(pos) > 0 else 0.0
            y = float(pos[1]) if len(pos) > 1 else 0.0
            yaw = float(pos[2]) if len(pos) > 2 else 0.0
            vx = float(vel[0]) if len(vel) > 0 else 0.0
            vy = float(vel[1]) if len(vel) > 1 else 0.0
            vyaw = float(vel[2]) if len(vel) > 2 else 0.0
            speed_lin = math.hypot(vx, vy)
            speed_ang = abs(vyaw)
            is_moving = not (speed_lin <= 0.015 and speed_ang <= 0.03)
            rec = {
                "ts_ms": int(time.time() * 1000),
                "phase": self.phase,
                "stream": "chassis_state",
                "x": round(x, 5),
                "y": round(y, 5),
                "yaw": round(yaw, 5),
                "vx": round(vx, 5),
                "vy": round(vy, 5),
                "vyaw": round(vyaw, 5),
                "speed_lin": round(speed_lin, 5),
                "speed_ang": round(speed_ang, 5),
                "is_moving": is_moving,
            }
            line = json.dumps(rec, ensure_ascii=False)
            with self._lock:
                if self._fh and not self._fh.closed:
                    self._fh.write(line + "\n")
                    self.sample_count += 1

        self._sub = rospy.Subscriber("/astribot_chassis/joint_space_states", RobotJointState, cb, queue_size=10)

    def stop(self) -> None:
        self._stop.set()
        if self._sub is not None:
            try:
                self._sub.unregister()
            except Exception:
                pass
            self._sub = None
        with self._lock:
            if self._fh is not None and not self._fh.closed:
                self._fh.flush()
                self._fh.close()
        if self.sample_count == 0 and self.error is None:
            print("[WARN] Chassis ROS logger captured 0 samples from /astribot_chassis/joint_space_states")


def merge_jsonl(inputs: List[Path], output_path: Path) -> int:
    rows: List[Dict[str, Any]] = []
    for p in inputs:
        if not p.exists():
            continue
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    rows.append(json.loads(s))
                except json.JSONDecodeError:
                    continue
    rows.sort(key=lambda r: int(r.get("ts_ms") or 0))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as out_fh:
        for r in rows:
            out_fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(rows)


def main() -> int:
    load_dotenv(TOOLS_ROOT / ".env")

    parser = argparse.ArgumentParser(description="Run one synchronized mobility jitter phase (M0/M1/M2/M3/DRYRUN)")
    parser.add_argument("--phase", required=True, help="Phase name: DRYRUN, M0, M1, M2, M3")
    parser.add_argument("--duration", type=float, default=60.0, help="Duration in seconds")
    parser.add_argument(
        "--out-dir",
        default=str(TOOLS_ROOT / "artifacts" / "runs" / "mobility_jitter" / f"run_{datetime.now().strftime('%Y%m%d')}"),
        help="Output directory for phase logs and summary",
    )
    parser.add_argument("--ping-targets", default="", help="Comma-separated ping targets (auto-detect if omitted)")
    parser.add_argument("--vlm-model", default="Qwen/Qwen3-VL-8B-Instruct")
    parser.add_argument("--vlm-count", type=int, default=-1, help="-1 for auto (1 if <=20s, 6 if <=70s, 8 if >70s)")
    parser.add_argument("--vlm-timeout", type=float, default=15.0)
    parser.add_argument("--https-interval", type=float, default=2.0)
    parser.add_argument("--iface", default="wlan0")
    parser.add_argument("--orin-host", default="192.168.0.11")
    parser.add_argument("--orin-user", default="astribot")
    parser.add_argument("--no-sync-clock", action="store_true", help="Skip Orin clock sync check")
    args = parser.parse_args()

    api_key = os.environ.get("VLM_API_KEY", "").strip()
    if not api_key:
        print("[ERROR] VLM_API_KEY is missing in environment or .env", file=sys.stderr)
        return 2
    base_url = os.environ.get("VLM_BASE_URL", "https://api.siliconflow.cn/v1").rstrip("/")
    https_url = f"{base_url}/models"
    vlm_endpoint = f"{base_url}/chat/completions"
    orin_pass = os.environ.get("ORIN_PASS", "x")

    if args.vlm_count >= 0:
        vlm_count = args.vlm_count
    elif args.duration <= 20:
        vlm_count = 1
    elif args.duration <= 70:
        vlm_count = 6
    else:
        vlm_count = 8

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    phase = args.phase.strip()
    chassis_jsonl = out_dir / f"{phase}_chassis.jsonl"
    orin_jsonl = out_dir / f"{phase}_orin.jsonl"
    merged_jsonl = out_dir / f"{phase}_merged.jsonl"

    remote_probe = "/tmp/orin_wifi_probe.py"
    remote_img = "/tmp/head_rgbd_sample.jpg"
    remote_out = f"/tmp/orin_probe_{phase}.jsonl"

    with SshClient(args.orin_host, args.orin_user, orin_pass) as ssh:
        if not args.no_sync_clock:
            offset = sync_orin_clock(ssh, orin_pass)
            print(f"[OK] Orin clock offset: {offset:.3f} s")

        if args.ping_targets.strip():
            targets = [t.strip() for t in args.ping_targets.split(",") if t.strip()]
        else:
            targets = discover_ping_targets(ssh, args.iface)
        print(f"[INFO] Phase={phase} duration={args.duration:.0f}s iface={args.iface} ping_targets={targets} vlm_count={vlm_count}")

        ssh.scp_put(ORIN_PROBE_SRC, remote_probe)
        ssh.scp_put(DEFAULT_IMAGE, remote_img)

        chassis_logger = ChassisRosLogger(chassis_jsonl, phase=phase, hz=5.0)
        chassis_logger.start()

        remote_cmd = (
            f"python3 {remote_probe} "
            f"--phase {phase} "
            f"--duration {args.duration:.1f} "
            f"--iface {args.iface} "
            f"--ping-targets {','.join(targets)} "
            f"--https-url {https_url} "
            f"--https-interval {args.https_interval:.2f} "
            f"--vlm-endpoint {vlm_endpoint} "
            f"--vlm-model {args.vlm_model} "
            f"--vlm-image {remote_img} "
            f"--vlm-count {vlm_count} "
            f"--vlm-timeout {args.vlm_timeout:.1f} "
            f"--out {remote_out} "
            f"--api-key-stdin --sudo-stdin"
        )
        proc = ssh.popen(remote_cmd)
        assert proc.stdin is not None
        proc.stdin.write(f"{api_key}\n{orin_pass}\n")
        proc.stdin.flush()
        proc.stdin.close()
        proc.stdin = None

        t0 = time.monotonic()
        step = 5.0 if args.duration <= 25 else 10.0
        next_report = step
        try:
            while proc.poll() is None:
                elapsed = time.monotonic() - t0
                if elapsed >= next_report and elapsed < args.duration:
                    rem = max(0.0, args.duration - elapsed)
                    print(f"[{phase}] elapsed={elapsed:.0f}s / {args.duration:.0f}s (remaining ~{rem:.0f}s, chassis_samples={chassis_logger.sample_count})")
                    next_report += step
                if elapsed > args.duration + 30.0:
                    proc.kill()
                    raise RuntimeError("Timed out waiting for Orin probe to finish")
                time.sleep(0.5)
        finally:
            chassis_logger.stop()

        stdout_txt = proc.stdout.read() if proc.stdout else ""
        stderr_txt = proc.stderr.read() if proc.stderr else ""
        proc.wait(timeout=5.0)
        if proc.returncode != 0:
            raise RuntimeError(f"Orin probe failed (rc={proc.returncode}): {stderr_txt.strip()} {stdout_txt.strip()}")

        ssh.scp_get(remote_out, orin_jsonl)
        ssh.run(f"rm -f {remote_out}", timeout=10.0)

    total_rows = merge_jsonl([orin_jsonl, chassis_jsonl], merged_jsonl)
    print(f"[OK] Merged {total_rows} records (chassis={chassis_logger.sample_count}) -> {merged_jsonl}")

    analyze_cmd = [sys.executable, str(ANALYZER_SCRIPT), "--run-dir", str(out_dir)]
    subprocess.run(analyze_cmd, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
