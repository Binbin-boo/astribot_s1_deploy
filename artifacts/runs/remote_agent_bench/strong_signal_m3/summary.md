# Cross-Model Remote Agent Benchmark Summary (Orin `wlan0` Weak-Signal Wi-Fi)

- Generated: `2026-12-12T05:15:38+08:00`
- Orin `wlan0` Telemetry (`n=1475` @ 2 Hz): SSID `荣耀X50`, RSSI P50 `-54.0 dBm` (min `-86.0` / max `-45.0`), TX P50 `234.0 Mbps`, RX P50 `351.0 Mbps`, Orin CPU mean `8.32%`, Power mean `17117.8 mW`

## 1. Per-Model Accuracy, Latency & Phase 1 Exit Gate (`>=90%` & `0` errors)

| Remote Agent Model | Match | Parse OK | Errors | Gate | Uplink KB | RTT P50 / P95 / Mean / Max (ms) | TTFB P50 | Handshake P50 | Comp Tok | >5s / >15s | RSSI P50 (dBm) | TX/RX P50 (Mbps) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Qwen/Qwen3-VL-8B-Instruct` | 20/20 (100.0%) | 20/20 (100.0%) | 0 | **PASS** | 33.61 | 2218.97 / 3979.61 / 2375.28 / 4575.17 | 174.09 | 173.87 | 57.5 | 0 / 0 | -54.0 | 234.0 / 351.0 |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | 20/20 (100.0%) | 20/20 (100.0%) | 0 | **PASS** | 33.62 | 1888.67 / 3552.9 / 2131.07 / 4036.42 | 169.77 | 169.55 | 55.0 | 0 / 0 | -54.0 | 234.0 / 351.0 |
| `Qwen/Qwen3-VL-32B-Instruct` | 20/20 (100.0%) | 20/20 (100.0%) | 0 | **PASS** | 33.61 | 4705.88 / 7771.42 / 4945.64 / 7866.81 | 251.34 | 251.14 | 59.8 | 9 / 0 | -54.0 | 234.0 / 351.0 |
| `Qwen/Qwen3-VL-8B-Thinking` | 18/20 (90.0%) | 18/20 (90.0%) | 2 | **FAIL** | 33.61 | 9659.59 / 45001.46 / 15948.81 / 45001.96 | 556.28 | 556.09 | 703.7 | 16 / 8 | -54.0 | 234.0 / 351.0 |

## 2. Per-Category Accuracy Breakdown

| Remote Agent Model | intent_switch | mid_grasp_b2_ablation | mid_grasp_switch | normal_pick | normal_place | safety_and_idle | visual_shift_state |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Qwen/Qwen3-VL-8B-Instruct` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 5/5 |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 5/5 |
| `Qwen/Qwen3-VL-32B-Instruct` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 5/5 |
| `Qwen/Qwen3-VL-8B-Thinking` | 3/3 | 1/1 | 2/2 | 2/4 | 3/3 | 2/2 | 5/5 |

## 3. Mismatches & Cloud Errors

### `Qwen/Qwen3-VL-8B-Thinking`
- `S01_pick_corn`: expected=`pick_left_corn`, raw=`hold_and_idle`, final=`hold_and_idle`, http=0, rtt=45001.96ms, err=`curl: (28) Operation timed out after 45001 milliseconds with 0 bytes received`
- `S04_pick_bread`: expected=`pick_right_bread`, raw=`hold_and_idle`, final=`hold_and_idle`, http=0, rtt=45001.43ms, err=`curl: (28) Operation timed out after 45001 milliseconds with 0 bytes received`

