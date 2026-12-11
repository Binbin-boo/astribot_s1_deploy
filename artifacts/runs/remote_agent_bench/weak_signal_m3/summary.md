# Cross-Model Remote Agent Benchmark Summary (Orin `wlan0` Weak-Signal Wi-Fi)

- Generated: `2026-12-12T04:16:33+08:00`
- Orin `wlan0` Telemetry (`n=901` @ 2 Hz): SSID `荣耀X50`, RSSI P50 `-65.0 dBm` (min `-91.0` / max `-61.0`), TX P50 `58.5 Mbps`, RX P50 `117.0 Mbps`, Orin CPU mean `8.43%`, Power mean `17097.2 mW`

## 1. Per-Model Accuracy, Latency & Phase 1 Exit Gate (`>=90%` & `0` errors)

| Remote Agent Model | Match | Parse OK | Errors | Gate | Uplink KB | RTT P50 / P95 / Mean / Max (ms) | TTFB P50 | Handshake P50 | Comp Tok | >5s / >15s | RSSI P50 (dBm) | TX/RX P50 (Mbps) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Qwen/Qwen3-VL-8B-Instruct` | 20/20 (100.0%) | 20/20 (100.0%) | 0 | **PASS** | 33.31 | 1587.79 / 2975.86 / 1884.17 / 5028.93 | 141.74 | 141.53 | 54.1 | 1 / 0 | -65.0 | 58.5 / 117.0 |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | 20/20 (100.0%) | 20/20 (100.0%) | 0 | **PASS** | 33.31 | 1265.99 / 1299.29 / 1277.99 / 1819.67 | 135.43 | 135.24 | 56.0 | 0 / 0 | -66.0 | 58.5 / 263.3 |
| `Qwen/Qwen3-VL-32B-Instruct` | 20/20 (100.0%) | 20/20 (100.0%) | 0 | **PASS** | 33.31 | 6030.87 / 7890.74 / 5928.74 / 8483.36 | 384.14 | 383.95 | 58.9 | 14 / 0 | -66.0 | 58.5 / 234.0 |
| `Qwen/Qwen3-VL-8B-Thinking` | 19/20 (95.0%) | 19/20 (95.0%) | 1 | **FAIL** | 33.31 | 5377.38 / 31419.7 / 11065.85 / 45002.13 | 447.37 | 447.17 | 638.2 | 12 / 4 | -65.0 | 58.5 / 117.0 |

## 2. Per-Category Accuracy Breakdown

| Remote Agent Model | intent_switch | mid_grasp_b2_ablation | mid_grasp_switch | normal_pick | normal_place | safety_and_idle | visual_shift_state |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Qwen/Qwen3-VL-8B-Instruct` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 5/5 |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 5/5 |
| `Qwen/Qwen3-VL-32B-Instruct` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 5/5 |
| `Qwen/Qwen3-VL-8B-Thinking` | 3/3 | 1/1 | 2/2 | 4/4 | 3/3 | 2/2 | 4/5 |

## 3. Mismatches & Cloud Errors

### `Qwen/Qwen3-VL-8B-Thinking`
- `S16_cleanup_remaining_can`: expected=`pick_right_can`, raw=`hold_and_idle`, final=`hold_and_idle`, http=0, rtt=45002.13ms, err=`curl: (28) Operation timed out after 45001 milliseconds with 0 bytes received`

