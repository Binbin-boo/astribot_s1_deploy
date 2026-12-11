# Controlled `B1` (1 Hz Periodic Polling) vs. `Ours` (Event-Triggered + Single-Slot) over Orin `wlan0`

- Generated: `2026-12-12T04:27:32+08:00` | Window: `60 s` (`6` events @ `0,10,20,30,40,50 s`)
- Orin `wlan0` Telemetry (`n=495` @ 2 Hz): SSID `荣耀X50`, RSSI P50 `-65.0 dBm` (min `-91.0` / max `-62.0`), TX P50 `58.5 Mbps`, RX P50 `117.0 Mbps`, Orin CPU `8.19%`, Power `17128.9 mW`

## 1. Side-by-Side Comparison (`B1` vs. `Ours`)

| Model | Mode | Calls | Uplink Total (KB) | Reduction (Calls / Uplink) | Errors | Peak In-Flight | RTT P50 / P95 / Max (ms) | Handshake P50 | Stale | Out-of-Order | Free-Text OOD | Canonical Match | RSSI P50 (dBm) | Gate (`>=3x & 0 err`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Qwen/Qwen3-VL-8B-Instruct` | **B1** | 60 | 1964.0 | 1.0x / 1.0x | 0 | 5 | 1046.51 / 2423.91 / 4407.84 | 151.57 | 3 | 4 | 60/60 (100.0%) | 0/60 (0.0%) | -65.0 | Baseline |
| `Qwen/Qwen3-VL-8B-Instruct` | **Ours** | 6 | 209.88 | **10.0x / 9.36x** | 0 | 1 | 2805.78 / 4204.62 / 4609.67 | 980.69 | 0 | 0 | 0/6 (0.0%) | 6/6 (100.0%) | -65.0 | **PASS** |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | **B1** | 60 | 1964.2 | 1.0x / 1.0x | 0 | 3 | 1008.38 / 2163.89 / 2641.3 | 151.6 | 2 | 0 | 60/60 (100.0%) | 0/60 (0.0%) | -66.0 | Baseline |
| `Qwen/Qwen3-VL-30B-A3B-Instruct` | **Ours** | 6 | 209.9 | **10.0x / 9.36x** | 0 | 1 | 2879.89 / 3720.16 / 3792.08 | 861.91 | 0 | 0 | 0/6 (0.0%) | 6/6 (100.0%) | -65.0 | **PASS** |

## 2. `Ours` Per-Event Execution Trace

### `Qwen/Qwen3-VL-8B-Instruct`
- `t=0s` `E1_pick_corn` (`initial_event`): rtt=1790.07ms | raw=`pick_left_corn` -> final=`pick_left_corn` (guard=False, match=True)
- `t=10s` `E2_place_corn` (`intent_change+gripper_change`): rtt=2671.92ms | raw=`place_left_basket` -> final=`place_left_basket` (guard=False, match=True)
- `t=20s` `E3_switch_bread` (`visual_change+intent_change+gripper_change`): rtt=2592.29ms | raw=`pick_right_bread` -> final=`pick_right_bread` (guard=False, match=True)
- `t=30s` `E4_midgrasp_abort` (`intent_change+gripper_change`): rtt=2939.64ms | raw=`move_to_home` -> final=`right_arm_safe_lift` (guard=True, match=True)
- `t=40s` `E5_cleanup_can` (`visual_change+intent_change+gripper_change`): rtt=4609.67ms | raw=`pick_right_can` -> final=`pick_right_can` (guard=False, match=True)
- `t=50s` `E6_urgent_banana` (`visual_change+intent_change`): rtt=2989.47ms | raw=`pick_left_banana` -> final=`pick_left_banana` (guard=False, match=True)

### `Qwen/Qwen3-VL-30B-A3B-Instruct`
- `t=0s` `E1_pick_corn` (`initial_event`): rtt=1504.7ms | raw=`pick_left_corn` -> final=`pick_left_corn` (guard=False, match=True)
- `t=10s` `E2_place_corn` (`intent_change+gripper_change`): rtt=2695.18ms | raw=`place_left_basket` -> final=`place_left_basket` (guard=False, match=True)
- `t=20s` `E3_switch_bread` (`visual_change+intent_change+gripper_change`): rtt=2934.14ms | raw=`pick_right_bread` -> final=`pick_right_bread` (guard=False, match=True)
- `t=30s` `E4_midgrasp_abort` (`intent_change+gripper_change`): rtt=3504.41ms | raw=`move_to_home` -> final=`right_arm_safe_lift` (guard=True, match=True)
- `t=40s` `E5_cleanup_can` (`visual_change+intent_change+gripper_change`): rtt=3792.08ms | raw=`pick_right_can` -> final=`pick_right_can` (guard=False, match=True)
- `t=50s` `E6_urgent_banana` (`visual_change+intent_change`): rtt=2825.63ms | raw=`pick_left_banana` -> final=`pick_left_banana` (guard=False, match=True)

