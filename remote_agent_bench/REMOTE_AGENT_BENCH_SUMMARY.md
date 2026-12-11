# 远端 Agent 横向替换与 20 步 Shadow 退出门槛实测总结（V11：Orin `wlan0` 弱信号）

> 本实验在 **零机械臂/底盘运动** 下，固定相同的本地 Fast-Plane 提示词、480px 单视角实机 JPEG、Hard Skill-ID 词表与夹爪持物安全守卫（`held_min=10.0, held_max=90.0`），将所有云端请求强制经 **Orin `wlan0`（弱信号热点 `荣耀X50`，`5745 MHz`）** 发出，横向对比 4 个云端 VLM 远端 Agent 在同一套 **20 步标准 Shadow 测试集** 上的准确率、延迟分布与端侧功耗。
> 所有数据均直接取自 [`artifacts/runs/remote_agent_bench/weak_signal_m3/summary.json`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.json) 与对应模型 JSONL 日志。

---

## 一、固定控制变量与 Orin `wlan0` 链路实测背景

- **固定测试输入**：5 张真实 S1 现场 `head_rgbd` 照片（含桌面 4 物体、部分入篮状态、抬头盲区），按 V9 默认参数缩至 `480px` JPEG（`quality=80`），单次请求 JSON 上行均值 **`33.31 KB`**。
- **固定本地逻辑**：完全复用 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py) 的 `_build_system_prompt()`、`TABLETOP_SKILLS`（12 个技能）、`is_object_held(10.0, 90.0)` 与 `apply_tabletop_guard()`。
- **20 步 Shadow 用例构成**：`normal_pick`（4）、`intent_switch`（3）、`normal_place`（3）、`mid_grasp_switch` 护卫拦截（2）、`mid_grasp_b2_ablation` 盲切消融（1）、`visual_shift_state` 多阶段视觉状态（5）、`safety_and_idle` 抬头/静默（2）。
- **Orin `wlan0` 2 Hz 同步遥测（`n=901` 链路样本、`n=865` `tegrastats` 样本）**：
  - **RSSI**：P50 **`-65.0 dBm`**（min **`-91.0 dBm`** / max `-61.0 dBm` / mean `-67.92 dBm`）
  - **PHY 速率**：TX P50 **`58.5 Mbps`**（min `6.0` / max `87.8`），RX P50 **`117.0 Mbps`**（min `6.0` / max `292.5`）
  - **Orin 端侧负载**：CPU 均值 **`8.43%`**，整板功耗均值 **`17097.2 mW`**（纯通信轻载）

---

## 二、4 个远端 Agent 横向实测总表

> **Phase 1 退出门槛（GATE-2）**：`20` 步全跑完 + 期望技能命中率 **`≥ 90%`** + 云端错误数 **`0`**。

| 远端 Agent 模型 | 命中率 | JSON 解析率 | 云端错误 | Phase 1 门槛 | RTT P50 / P95 / Mean / Max (ms) | 握手 P50 (ms) | 输出 Token 均值 | `>5s` / `>15s` 长尾 | RSSI P50 (dBm) | TX/RX P50 (Mbps) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen/Qwen3-VL-30B-A3B-Instruct`** *(MoE)* | **20/20 (100.0%)** | 20/20 (100%) | **0** | **PASS** | **1265.99 / 1299.29 / 1277.99 / 1819.67** | `135.24` | `56.0` | **0 / 0** | `-66.0` | `58.5 / 263.3` |
| **`Qwen/Qwen3-VL-8B-Instruct`** *(基线)* | **20/20 (100.0%)** | 20/20 (100%) | **0** | **PASS** | `1587.79 / 2975.86 / 1884.17 / 5028.93` | `141.53` | `54.1` | `1 / 0` | `-65.0` | `58.5 / 117.0` |
| **`Qwen/Qwen3-VL-32B-Instruct`** *(大稠密)* | **20/20 (100.0%)** | 20/20 (100%) | **0** | **PASS** | `6030.87 / 7890.74 / 5928.74 / 8483.36` | `383.95` | `58.9` | `14 / 0` | `-66.0` | `58.5 / 234.0` |
| **`Qwen/Qwen3-VL-8B-Thinking`** *(推理型)* | 19/20 (95.0%) | 19/20 (95%) | **1** | **FAIL** | `5377.38 / 31419.70 / 11065.85 / 45002.13` | `447.17` | **`638.2`** (`2309.4` 思考字符) | **`12 / 4`** | `-65.0` | `58.5 / 117.0` |

### 失败与长尾明细
- **`Qwen/Qwen3-VL-8B-Thinking`**：在 `S16_cleanup_remaining_can` 发生 `45002.13 ms` 超时（`curl: (28) Operation timed out after 45001 milliseconds with 0 bytes received`），另在 `S05`（`30.7 s`）、`S06`（`28.3 s`）、`S17`（`20.0 s`）出现 `>15 s` 思维链长尾。
- 其余 3 个 `Instruct` 模型在 `intent_switch` (`3/3`)、`mid_grasp_switch` (`2/2`)、`mid_grasp_b2_ablation` (`1/1`)、`normal_pick` (`4/4`)、`normal_place` (`3/3`)、`safety_and_idle` (`2/2`)、`visual_shift_state` (`5/5`) 七类场景下全部 **100% 一次命中**。

---

## 三、核心工程结论

1. **验证了控制平面的 Model-Agnostic（黑盒即插即用）能力**：在弱信号 `wlan0`（`-65 dBm`，最低跌至 `-91 dBm`）与 `33.31 KB` 轻量上行下，3 个非思考型云端 Agent 均在零微调下达到 `20/20 (100%)` 路由命中与 `0` 错误，完整通过 GATE-2 Phase 1 `≥ 90%` 退出门槛。
2. **发现更优路由模型 `Qwen3-VL-30B-A3B-Instruct`（MoE）**：相比当前默认的 `8B-Instruct`，`30B-A3B` 不仅保持 `20/20` 准确率，还把 P50 压低 **`20.3%`**（`1587.8 -> 1266.0 ms`）、P95 压低 **`56.3%`**（`2975.9 -> 1299.3 ms`）、Max 压低 **`63.8%`**（`5028.9 -> 1819.7 ms`），且全程 `0` 次超过 `5 s`。
3. **显式 CoT（`Thinking` 模型）不适合快平面高频路由**：`8B-Thinking` 输出 token 膨胀 **`11.8×`**（`54.1 -> 638.2`），未带来准确率收益，反而将 P95 RTT 拉爆至 **`31.4 s`** 并触发 `45 s` 超时（Phase 1 FAIL）。

---

## 四、脚本与日志索引
- 机载执行器：[`orin_agent_bench.py`](orin_agent_bench.py)
- 控制机编排与分析：[`run_remote_agent_bench.py`](run_remote_agent_bench.py)
- 汇总结果：
  - 弱信号 (`-65.0 dBm`, TX `58.5 Mbps`)：[`weak_signal_m3/summary.md`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.md) · [`weak_signal_m3/summary.json`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.json)
  - 强信号 (`-54.0 dBm`, TX `234.0 Mbps`)：[`strong_signal_m3/summary.md`](../artifacts/runs/remote_agent_bench/strong_signal_m3/summary.md) · [`strong_signal_m3/summary.json`](../artifacts/runs/remote_agent_bench/strong_signal_m3/summary.json)
  - 强弱对照总表（含 V11–V14）：[`STRONG_VS_WEAK_SUMMARY.md`](STRONG_VS_WEAK_SUMMARY.md)
- 原始日志：[`Qwen_Qwen3-VL-8B-Instruct.jsonl`](../artifacts/runs/remote_agent_bench/weak_signal_m3/Qwen_Qwen3-VL-8B-Instruct.jsonl) · [`Qwen_Qwen3-VL-30B-A3B-Instruct.jsonl`](../artifacts/runs/remote_agent_bench/weak_signal_m3/Qwen_Qwen3-VL-30B-A3B-Instruct.jsonl) · [`Qwen_Qwen3-VL-32B-Instruct.jsonl`](../artifacts/runs/remote_agent_bench/weak_signal_m3/Qwen_Qwen3-VL-32B-Instruct.jsonl) · [`Qwen_Qwen3-VL-8B-Thinking.jsonl`](../artifacts/runs/remote_agent_bench/weak_signal_m3/Qwen_Qwen3-VL-8B-Thinking.jsonl) · [`telemetry.jsonl`](../artifacts/runs/remote_agent_bench/weak_signal_m3/telemetry.jsonl)
