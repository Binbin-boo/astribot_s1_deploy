# 弱信号 `wlan0` 下 `B1`（1 Hz 公平定时轮询）vs. `Ours`（事件触发 + 单槽合并）实测总结（V12）

> 本实验在 **零机械臂/底盘运动** 下，统一使用 **相同 `480px` JPEG（`quality=80`，无未压缩 raw 图稻草人）**，将所有请求强制经 **Orin `wlan0`（弱信号热点 `荣耀X50`，`5745 MHz`）** 发出，在 `60 s` 对齐事件时间线（`6` 个事件 @ `0, 10, 20, 30, 40, 50 s`）下，实测对比 `B1` 与 `Ours` 在 `Qwen/Qwen3-VL-8B-Instruct` 和 `Qwen/Qwen3-VL-30B-A3B-Instruct` 上的网络开销、队列积压、陈旧/乱序响应与可执行性。
> 所有数据均直接取自 [`artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.json) 与对应 JSONL 日志。

---

## 一、实验设计与公平基线定义

- **统一事件时间线（60 s 窗口，`tick = 0..59`）**：
  - `t=0 s` `E1_pick_corn`（左手空爪抓玉米）→ `t=10 s` `E2_place_corn`（左手持物放篮）→ `t=20 s` `E3_switch_bread`（视觉更新后右手抓圆面包）→ `t=30 s` `E4_midgrasp_abort`（右手持物中途急停保护 → `right_arm_safe_lift`）→ `t=40 s` `E5_cleanup_can`（视觉更新后抓红罐）→ `t=50 s` `E6_urgent_banana`（视觉更新后紧急切换左手抓香蕉）。
- **组别定义**：
  - **`B1`（Fair 1 Hz Periodic Polling）**：每秒固定发 1 次请求（`60` 次），使用与 `Ours` 完全相同的 `480px` JPEG，允许自然并发（无单槽合并），采用自然语言自由文本输出。
  - **`Ours`（Dual-Plane Event-Triggered + Single-Slot + Hard Skill-ID + Guard）**：每秒本地检查视觉/意图/夹爪签名变化，仅在事件触发时发请求，严格单槽在途合并（`max_inflight = 1`），输出受控 Hard Skill-ID JSON 并经过 `apply_tabletop_guard`。
- **Orin `wlan0` 2 Hz 同步遥测（`n=495` 链路样本、`n=475` `tegrastats` 样本）**：
  - RSSI P50 **`-65.0 dBm`**（min **`-91.0 dBm`** / max `-62.0 dBm` / mean `-66.76 dBm`）
  - TX P50 **`58.5 Mbps`**（min `6.0`），RX P50 **`117.0 Mbps`**（min `6.0`）
  - Orin CPU 均值 **`8.19%`**，整板功耗均值 **`17128.9 mW`**

---

## 二、实测对比总表（`B1` vs. `Ours`）

> **GATE-2 第 5 节预注册门槛**：调用次数与上行流量比公平 `B1` 降低 **`≥ 3.0×`**，且 `Ours` `cloud_error_count = 0`。

| 模型 | 模式 | 调用数 | 上行总流量 | 降幅（调用 / 流量） | 云端错误 | 峰值并发 | RTT P50 / P95 / Max (ms) | 握手 P50 | 陈旧回复 (Stale) | 乱序回复 (OOO) | 自由文本 OOD | 规范技能命中 | 门槛判定 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3-VL-8B-Instruct`** | **B1** | `60` | `1964.0 KB` | `1.0x / 1.0x` | `0` | **`5`** | `1046.51 / 2423.91 / 4407.84` | `151.57 ms` | **`3`** | **`4`** | **`60/60 (100%)`** | `0/60 (0%)` | Baseline |
| **`Qwen3-VL-8B-Instruct`** | **Ours** | **`6`** | **`209.88 KB`** | **`10.0x / 9.36x`** | **`0`** | **`1`** | `2805.78 / 4204.62 / 4609.67` | `980.69 ms` | **`0`** | **`0`** | **`0/6 (0%)`** | **`6/6 (100%)`** | **PASS** |
| **`Qwen3-VL-30B-A3B-Instruct`** | **B1** | `60` | `1964.2 KB` | `1.0x / 1.0x` | `0` | **`3`** | `1008.38 / 2163.89 / 2641.30` | `151.60 ms` | **`2`** | `0` | **`60/60 (100%)`** | `0/60 (0%)` | Baseline |
| **`Qwen3-VL-30B-A3B-Instruct`** | **Ours** | **`6`** | **`209.90 KB`** | **`10.0x / 9.36x`** | **`0`** | **`1`** | `2879.89 / 3720.16 / 3792.08` | `861.91 ms` | **`0`** | **`0`** | **`0/6 (0%)`** | **`6/6 (100%)`** | **PASS** |

---

## 三、关键实证发现

1. **调用次数与上行流量大幅压降（远超 `3×` 门槛）**：在相同 `480px` JPEG 与 `60 s` 事件流下，`Ours` 在两个模型上均将云端调用从 `60` 次降至 `6` 次（**`10.0×`**），总上行流量从 `1964.0–1964.2 KB` 降至 `209.88–209.90 KB`（**`9.36×`**），且 `cloud_error_count = 0`。
2. **消除弱信号下的并发积压、陈旧回复与乱序污染**：`B1` 虽然 1 Hz 持续热连接让握手保持在 `151.6 ms`，但一旦单次 RTT 跨过 1 秒（max `4407.8 ms`），请求立刻在空中积压至 **`3–5` 路并发**，并在事件切换边界产生 **`2–3` 条跨事件陈旧回复**（旧图像/旧指令结果在下一事件开始后才返回）以及 **`4` 条乱序到达回复**（`8B`）；而 `Ours` 单槽串行使并发峰值始终为 `1`，陈旧与乱序均为 **`0`**。
3. **自由文本 OOD 与持物安全风险实证**：`B1` 返回 `60/60 (100%)` 非规范自由文本，例如在 `E4_midgrasp_abort`（右手持圆面包急停）下，`B1` (`8B`) 直接输出 `"Release the object in the right gripper and move towards the home pose."`（诱导空中松爪摔物）；而 `Ours` 两个模型均 `6/6 (100%)` 产出可执行规范技能，并在 `E4` 准确拦截 `move_to_home -> right_arm_safe_lift`。
4. **稀疏唤醒的冷握手现象（真实无线工程发现）**：`Ours` 每 10 秒才发一次无状态短连接请求时，弱信号手机热点上的 DNS/链路冷唤醒使 `dns_ms` 从热连接 `29.3 ms` 涨至 `396.4–672.6 ms`，把握手 P50 推高至 `861.9–980.7 ms`；后续若接入**本地 DNS 缓存或长连接复用（HTTP keep-alive）**，可进一步消减这 ~`0.8 s` 稀疏冷启动开销。

---

## 四、脚本与日志索引
- 机载执行器：[`orin_b1_vs_ours.py`](orin_b1_vs_ours.py)
- 控制机编排与分析：[`run_b1_vs_ours.py`](run_b1_vs_ours.py)
- 汇总结果：
  - 弱信号 (`-65.0 dBm`, TX `58.5 Mbps`)：[`b1_vs_ours_weak_signal/summary.md`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.md) · [`b1_vs_ours_weak_signal/summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.json)
  - 强信号 (`-53.5 dBm`, TX `234.0 Mbps`)：[`b1_vs_ours_strong_signal/summary.md`](../artifacts/runs/remote_agent_bench/b1_vs_ours_strong_signal/summary.md) · [`b1_vs_ours_strong_signal/summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_strong_signal/summary.json)
  - 强弱对照总表（含 V11–V14）：[`STRONG_VS_WEAK_SUMMARY.md`](STRONG_VS_WEAK_SUMMARY.md)
- 原始日志：[`Qwen_Qwen3-VL-8B-Instruct_B1.jsonl`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/Qwen_Qwen3-VL-8B-Instruct_B1.jsonl) · [`Qwen_Qwen3-VL-8B-Instruct_Ours.jsonl`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/Qwen_Qwen3-VL-8B-Instruct_Ours.jsonl) · [`Qwen_Qwen3-VL-30B-A3B-Instruct_B1.jsonl`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/Qwen_Qwen3-VL-30B-A3B-Instruct_B1.jsonl) · [`Qwen_Qwen3-VL-30B-A3B-Instruct_Ours.jsonl`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/Qwen_Qwen3-VL-30B-A3B-Instruct_Ours.jsonl) · [`telemetry.jsonl`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/telemetry.jsonl)
