# Controlled `B1` (1 Hz Periodic Polling) vs. `Ours` (Event-Triggered + Single-Slot) over Orin `wlan0`

- Generated: `2026-12-12T05:21:09+08:00` | Window: `60 s` (`6` events @ `0,10,20,30,40,50 s`)
- Orin `wlan0` Telemetry (`n=496` @ 2 Hz): SSID `荣耀X50`, RSSI P50 `-53.5 dBm` (min `-86.0` / max `-48.0`), TX P50 `234.0 Mbps`, RX P50 `351.0 Mbps`, Orin CPU `8.59%`, Power `17151.4 mW`

## 1. Side-by-Side Comparison (`B1` vs. `Ours`)

| Model | Mode | Calls | Uplink Total (KB) | Reduction (Calls / Uplink) | Errors | Peak In-Flight | RTT P50 / P95 / Max (ms) | Handshake P50 | Stale | Out-of-Order | Free-Text OOD | Canonical Match | RSSI P50 (dBm) | Gate (`>=3x & 0 err`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Qwen/Qwen3-VL-8B-Instruct` | **B1** | 60 | 1964.0 | 1.0x / 1.0x | 0 | 3 | 1053.97 / 1993.96 / 2957.8 | 160.87 | 4 | 1 | 60/60 (100.0%) | 0/60 (0.0%) | -53.0 | Baseline |
| `Qwen/Qwen3-VL-8B-Instruct` | **Ours** | 6 | 211.7 | **10.0x / 9.28x** | 0 | 1 | 4874.07 / 6866.7 / 7050.29 | 1402.51 | 0 | 0 | 0/6 (0.0%) | 6/6 (100.0%) | -53.0 | **PASS** |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | **B1** | 60 | 1964.2 | 1.0x / 1.0x | 0 | 3 | 1041.95 / 2046.48 / 2242.3 | 158.91 | 2 | 2 | 60/60 (100.0%) | 0/60 (0.0%) | -54.0 | Baseline |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | **Ours** | 6 | 211.72 | **10.0x / 9.28x** | 0 | 1 | 2355.98 / 2548.96 / 2575.36 | 504.72 | 0 | 0 | 0/6 (0.0%) | 6/6 (100.0%) | -54.0 | **PASS** |

## 2. `Ours` Per-Event Execution Trace

### `Qwen/Qwen3-VL-8B-Instruct`
- `t=0s` `E1_pick_corn` (`initial_event`): rtt=6315.95ms | raw=`pick_left_corn` -> final=`pick_left_corn` (guard=False, match=True)
- `t=10s` `E2_place_corn` (`intent_change+gripper_change`): rtt=4665.16ms | raw=`place_left_basket` -> final=`place_left_basket` (guard=False, match=True)
- `t=20s` `E3_switch_bread` (`visual_change+intent_change+gripper_change`): rtt=4237.19ms | raw=`pick_right_bread` -> final=`pick_right_bread` (guard=False, match=True)
- `t=30s` `E4_midgrasp_abort` (`intent_change+gripper_change`): rtt=5082.99ms | raw=`move_to_home` -> final=`right_arm_safe_lift` (guard=True, match=True)
- `t=40s` `E5_cleanup_can` (`visual_change+intent_change+gripper_change`): rtt=4093.44ms | raw=`pick_right_can` -> final=`pick_right_can` (guard=False, match=True)
- `t=50s` `E6_urgent_banana` (`visual_change+intent_change`): rtt=7050.29ms | raw=`pick_left_banana` -> final=`pick_left_banana` (guard=False, match=True)

### `Qwen/Qwen3-VL-30B-A3B-Instruct`
- `t=0s` `E1_pick_corn` (`initial_event`): rtt=2469.76ms | raw=`pick_left_corn` -> final=`pick_left_corn` (guard=False, match=True)
- `t=10s` `E2_place_corn` (`intent_change+gripper_change`): rtt=2318.99ms | raw=`place_left_basket` -> final=`place_left_basket` (guard=False, match=True)
- `t=20s` `E3_switch_bread` (`visual_change+intent_change+gripper_change`): rtt=1663.65ms | raw=`pick_right_bread` -> final=`pick_right_bread` (guard=False, match=True)
- `t=30s` `E4_midgrasp_abort` (`intent_change+gripper_change`): rtt=2299.22ms | raw=`move_to_home` -> final=`right_arm_safe_lift` (guard=True, match=True)
- `t=40s` `E5_cleanup_can` (`visual_change+intent_change+gripper_change`): rtt=2575.36ms | raw=`pick_right_can` -> final=`pick_right_can` (guard=False, match=True)
- `t=50s` `E6_urgent_banana` (`visual_change+intent_change`): rtt=2392.97ms | raw=`pick_left_banana` -> final=`pick_left_banana` (guard=False, match=True)

