# 强信号 (`-54 dBm`) vs. 弱信号 (`-65 dBm`) × 多远端 Agent × `B1 / Ours` 完整无线对照总结（V11–V14）

> 本报告汇总 **同一台机载 Orin (`wlan0`, 5 GHz 手机热点 `荣耀X50`, `5745 MHz`)** 在 **远端弱信号位置（`-65.0 dBm`, min `-91.0 dBm`, TX P50 `58.5 Mbps`）** 与 **近端强信号位置（`-54.0` 至 `-53.5 dBm`, TX P50 `234.0 Mbps`）** 下，跨 4 个云端 VLM 模型、受控 `B1 vs. Ours` 与 3 视角实时推流的完整实测对照数据。除 V13 实机桌面闭环外，所有无线对照组均在**零机械臂/底盘运动**下完成。

---

## 一、物理无线信道环境对照（Orin `wlan0` 2 Hz `iw + tegrastats`）

| 组别 / 阶段 | 采样数 | RSSI P50 / Mean / Min (dBm) | TX 速率 P50 (Mbps) | RX 速率 P50 (Mbps) | Orin CPU Mean | Orin 功耗 Mean |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **V11 弱信号** (`weak_signal_m3`) | `901` | `-65.0 / -67.92 / -91.0` | `58.5` | `117.0` | `8.43%` | `17097.2 mW` |
| **V11 强信号** (`strong_signal_m3`) | `1475` | **`-54.0 / -55.20 / -86.0`** | **`234.0`** (`4.0x`) | **`351.0`** (`3.0x`) | `8.32%` | `17117.8 mW` |
| **V12 弱信号** (`b1_vs_ours_weak_signal`) | `495` | `-65.0 / -66.76 / -91.0` | `58.5` | `117.0` | `8.19%` | `17128.9 mW` |
| **V12 强信号** (`b1_vs_ours_strong_signal`) | `496` | **`-53.5 / -54.16 / -86.0`** | **`234.0`** (`4.0x`) | **`351.0`** (`3.0x`) | `8.59%` | `17151.4 mW` |
| **V13 弱信号 3 视角** (`v13_task1_30b_a3b_3cam_wlan0`) | `211` | `-64.0 / -65.06 / -91.0` | `58.5` | `234.0` | `8.04%` | `17151.8 mW` |
| **V14 强信号 3 视角** (`strong_signal_3cam_shadow`, 3 模型) | `28`–`80` | **`-54.0 ~ -53.0`** | **`234.0`** | **`351.0`** | `7.80%–8.58%` | `17147.2–17201.4 mW` |

---

## 二、V11 跨远端 Agent 20 步 Shadow 强弱对照（`480px` 单图，`~33.5 KB`）

| 远端 Agent | 无线工况 | 命中率 | 云端错误 | Gate | RTT P50 / P95 / Max (ms) | 握手 P50 | 均值 Token | `>5s` / `>15s` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3-VL-30B-A3B-Instruct`** | 弱信号 (`-66 dBm`) | 20/20 (100%) | 0 | **PASS** | `1265.99 / 1299.29 / 1819.67` | `135.24 ms` | `56.0` | `0 / 0` |
| **`Qwen3-VL-30B-A3B-Instruct`** | 强信号 (`-54 dBm`) | 20/20 (100%) | 0 | **PASS** | `1888.67 / 3552.90 / 4036.42` | `169.55 ms` | `55.0` | `0 / 0` |
| **`Qwen3-VL-8B-Instruct`** | 弱信号 (`-65 dBm`) | 20/20 (100%) | 0 | **PASS** | `1587.79 / 2975.86 / 5028.93` | `141.53 ms` | `54.1` | `1 / 0` |
| **`Qwen3-VL-8B-Instruct`** | 强信号 (`-54 dBm`) | 20/20 (100%) | 0 | **PASS** | `2218.97 / 3979.61 / 4575.17` | `173.87 ms` | `57.5` | `0 / 0` |
| **`Qwen3-VL-32B-Instruct`** | 弱信号 (`-66 dBm`) | 20/20 (100%) | 0 | **PASS** | `6030.87 / 7890.74 / 8483.36` | `383.95 ms` | `58.9` | `14 / 0` |
| **`Qwen3-VL-32B-Instruct`** | 强信号 (`-54 dBm`) | 20/20 (100%) | 0 | **PASS** | **`4705.88 / 7771.42 / 7866.81`** | `251.14 ms` | `59.8` | `9 / 0` |
| **`Qwen3-VL-8B-Thinking`** | 弱信号 (`-65 dBm`) | 19/20 (95%) | **1** (`45s`) | **FAIL** | `5377.38 / 31419.70 / 45002.13` | `447.17 ms` | `638.2` | `12 / 4` |
| **`Qwen3-VL-8B-Thinking`** | 强信号 (`-54 dBm`) | 18/20 (90%) | **2** (`45s`) | **FAIL** | `9659.59 / 45001.46 / 45001.96` | `556.09 ms` | `703.7` | `16 / 8` |

> **V11 对照结论**：在轻量 `~33.5 KB` 单图请求下，3 个非思考 `Instruct` 模型在弱/强信号下均保持 **100% 准确率与 0 错误**；而 `8B-Thinking` 即使升级到 `-54 dBm` / `234 Mbps` 强信号仍因生成 `~704` token 长链思考导致 `2` 次 45s 超时（**FAIL**），证明其瓶颈在云端推理而非无线传输。

---

## 三、V12 受控 `B1`（1 Hz 周期轮询）vs. `Ours` 强弱对照（`60 s` 对齐窗口，`6` 事件）

| 模型 | 无线工况 | 模式 | 调用数 | 上行总流量 | 降幅 | 错误 | 峰值并发 | RTT P50 / P95 / Max (ms) | 陈旧 / 乱序 | OOD | 规范命中 | Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`8B-Instruct`** | 弱 (`-65 dBm`) | **B1** | 60 | 1964.0 KB | 1x | 0 | **5** | `1046.51 / 2423.91 / 4407.84` | **3 / 4** | 100% | 0/60 (0%) | Baseline |
| **`8B-Instruct`** | 弱 (`-65 dBm`) | **Ours** | **6** | **209.88 KB** | **10.0x / 9.36x** | 0 | **1** | `2805.78 / 4204.62 / 4609.67` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |
| **`8B-Instruct`** | 强 (`-53 dBm`) | **B1** | 60 | 1964.0 KB | 1x | 0 | **3** | `1053.97 / 1993.96 / 2957.80` | **4 / 1** | 100% | 0/60 (0%) | Baseline |
| **`8B-Instruct`** | 强 (`-53 dBm`) | **Ours** | **6** | **211.70 KB** | **10.0x / 9.28x** | 0 | **1** | `4874.07 / 6866.70 / 7050.29` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |
| **`30B-A3B`** | 弱 (`-65 dBm`) | **B1** | 60 | 1964.2 KB | 1x | 0 | **3** | `1008.38 / 2163.89 / 2641.30` | **2 / 0** | 100% | 0/60 (0%) | Baseline |
| **`30B-A3B`** | 弱 (`-65 dBm`) | **Ours** | **6** | **209.90 KB** | **10.0x / 9.36x** | 0 | **1** | `2879.89 / 3720.16 / 3792.08` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |
| **`30B-A3B`** | 强 (`-54 dBm`) | **B1** | 60 | 1964.2 KB | 1x | 0 | **3** | `1041.95 / 2046.48 / 2242.30` | **2 / 2** | 100% | 0/60 (0%) | Baseline |
| **`30B-A3B`** | 强 (`-54 dBm`) | **Ours** | **6** | **211.72 KB** | **10.0x / 9.28x** | 0 | **1** | `2355.98 / 2548.96 / 2575.36` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |

> **V12 对照结论**：**即便在 `-53.5 dBm / 234 Mbps` 强信号下**，只靠 `B1` 1 Hz 周期轮询依然产生 `max_inflight=3` 排队、每 60 s 出现 `2–4` 条跨事件陈旧回复、`1–2` 条乱序到达以及 `100%` 不可直接执行的自由文本 OOD；而 `Ours`（事件触发 + 单槽合并 + Hard Skill-ID + 持物守卫）在弱信号与强信号下均以 **`10.0x` 调用压缩、`9.28–9.36x` 流量压缩、`0` 错误、`0` 陈旧/乱序、`100%` 规范命中**通过验证。

---

## 四、V13–V14 实时 3 视角（`head + left_wrist + right_wrist`, `~71 KB`）路由基准对照

| 工况 / 运行标签 | 远端 Agent | 视角数 | 上行均值 | 路由命中 | 错误 | TTS P50 / P95 (ms) | Cloud P50 (ms) | Local Sched P50 | Think/Sched 占比 | 握手 P50 | RSSI / TX P50 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **V13 弱信号闭环诊断 1** (`v13_task1_30b_a3b_wlan0`) | `30B-A3B` | `1` | `36.38 KB` | 2/2 (100%) | 0 | `3142.80 / 3604.78` | `3056.49` | `65.43 ms` | `97.3% / 2.1%` | `806.42 ms` | `-65.0 dBm / 29.3 Mbps` |
| **V13 弱信号闭环诊断 2** (`v13_task1_30b_a3b_3cam_wlan0`) | `30B-A3B` | `3` | `73.59 KB` | 2/2 (100%) | 0 | `3122.31 / 3685.12` | `2928.15` | `169.03 ms` | `93.8% / 5.4%` | `914.53 ms` | `-64.0 dBm / 58.5 Mbps` |
| **V14 强信号 3 视角 Shadow** (`v14_3cam_30b_a3b_strong`) | `30B-A3B` | `3` | `70.62 KB` | **6/6 (100%)** | **0** | **`1859.85 / 2616.77`** | **`1703.17`** | `142.55 ms` | `92.6% / 7.4%` | `155.41 ms` | `-53.5 dBm / 234.0 Mbps` |
| **V14 强信号 3 视角 Shadow** (`v14_3cam_8b_strong`) | `8B-Instruct` | `3` | `70.68 KB` | **6/6 (100%)** | **0** | `2239.80 / 3309.36` | `2092.06` | `146.68 ms` | `94.0% / 6.0%` | `161.43 ms` | `-53.0 dBm / 234.0 Mbps` |
| **V14 强信号 3 视角 Shadow** (`v14_3cam_32b_strong`) | `32B-Instruct` | `3` | `70.56 KB` | **6/6 (100%)** | **0** | `5897.19 / 8412.97` | `5751.49` | `145.19 ms` | `97.7% / 2.3%` | `473.34 ms` | `-54.0 dBm / 234.0 Mbps` |

> 说明：
> 1. V14 三组均包含 `T3_ours_guarded`（正确触发 `move_to_home -> right_arm_safe_lift`）与 `T3_b2_blind_switch`（消融允许盲切 `move_to_home`），全部 `6/6 (100%)` 精确命中，`0` 机械臂运动。
> 2. 弱信号高负载（`~73.6 KB`, TX `58.5 Mbps`, 握手 `914.5 ms`）切换至强信号（`~70.6 KB`, TX `234.0 Mbps`, 握手 `155.4 ms`）后，`30B-A3B` 的 3 视角决策 TTS P50 从 `3122.31 ms` 降至 **`1859.85 ms`**（降低 `40.4%`）。
> 3. V13 弱信号闭环过程中暴露出的物理抓取调参经验（`detect_tabletop_item_xy` `+0.040 m` Y 偏差校准、远端 `rx` 伸展上限放宽至 `0.56 m`、`SAFE_GRASP_Z_BY_SKILL` 下探至 `0.815/0.842 m` 以及无符号混淆的 `obj_pos_to_delta_xy` 对准映射）已固化到 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py)，待白天桌面验证时复用（其中 `pick_left_corn` 初次静态标定抓空的原因需在白天核对 `pick_left_corn` 相机手眼 Y/X 与指尖闭合高度）。

---

## 五、原始结果索引

- V11：[`weak_signal_m3/summary.json`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.json) · [`strong_signal_m3/summary.json`](../artifacts/runs/remote_agent_bench/strong_signal_m3/summary.json)
- V12：[`b1_vs_ours_weak_signal/summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.json) · [`b1_vs_ours_strong_signal/summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_strong_signal/summary.json)
- V13：[`v13_task1_30b_a3b_wlan0/combined_summary.json`](../artifacts/runs/remote_agent_bench/weak_signal_closed_loop/v13_task1_30b_a3b_wlan0/combined_summary.json) · [`v13_task1_30b_a3b_3cam_wlan0/combined_summary.json`](../artifacts/runs/remote_agent_bench/weak_signal_closed_loop/v13_task1_30b_a3b_3cam_wlan0/combined_summary.json)
- V14：[`v14_3cam_30b_a3b_strong/combined_summary.json`](../artifacts/runs/remote_agent_bench/strong_signal_3cam_shadow/v14_3cam_30b_a3b_strong/combined_summary.json) · [`v14_3cam_8b_strong/combined_summary.json`](../artifacts/runs/remote_agent_bench/strong_signal_3cam_shadow/v14_3cam_8b_strong/combined_summary.json) · [`v14_3cam_32b_strong/combined_summary.json`](../artifacts/runs/remote_agent_bench/strong_signal_3cam_shadow/v14_3cam_32b_strong/combined_summary.json)
