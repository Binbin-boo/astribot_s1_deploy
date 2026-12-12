# Astribot S1 × Qwen VLM 全部实验总报告（V0 → V14：内容、实测结果与深入分析）

> 本报告系统汇总截至 `2026-12-12 08:20` 在 **Astribot S1 双臂移动平台**上完成的全部 **15 个阶段（V0 → V14）** 实验（覆盖所有留存原始 JSON/JSONL 日志）。报告覆盖实验设计内容、精确代码与链路配置、全部实机/零运动无线对照数值，以及跨实验的因果与系统工程分析。所有数据均直接取自仓库留存 JSON/JSONL 日志，无任何估算或外推。

---

## 一、实验总览与物理平台架构

### 1.1 硬件、网络与双平面控制架构

| 节点 / 链路 | 地址与接口 | 角色、配置与关键指标 |
| :--- | :--- | :--- |
| **本地控制机 (`PC260724010`)** | `192.168.0.67` / `.75`（机器人直连千兆网卡 `enx00e04c2b2158`）<br>`10.11.12.108/22`（实验室有线外网 `enp5s0`） | Ubuntu 20.04，RTX 3090 (24 GiB)，Python `3.8.10` (`.venv`)，ROS1 Noetic（`ROS_MASTER_URI=http://192.168.0.10:11311`） |
| **机器人主控 (`x86`)** | `192.168.0.10:5141` | `roscore`、`web_server_main.py`、`astribot_sdk`；有线直连控制机 RTT 仅 **`0.112 ms`**，全程锁定 `'safe'` 安全模式 |
| **机载视觉单元 (`Orin`)** | `eth0`: `192.168.0.11`<br>`wlan0` (`rtl88x2ce`): `192.168.194.215` | Jetson AGX Orin Developer Kit (61 GiB RAM, L4T R35.6.0)；常驻 `head_rgbd` / `left_wrist_rgbd` / `right_wrist_rgbd` 推流（`eth0` RTT `0.644 ms`）；`wlan0` 接入 5 GHz 手机热点 `荣耀X50`（ch149 / `5745 MHz`, BSSID `72:b4:53:b8:ab:41`）承载真实无线实验流量 |
| **云端远端 Agent** | `https://api.siliconflow.cn/v1` | OpenAI 兼容接口，评测模型族：`Qwen3-VL-30B-A3B-Instruct` (MoE)、`Qwen3-VL-8B-Instruct`、`Qwen3-VL-32B-Instruct`、`Qwen3-VL-8B-Thinking` |

**双平面核心分工（Ours）**：
- **云端慢平面（事件触发 + 单槽串行 + Hard Skill-ID）**：仅在视觉变化/意图切换/夹爪状态跳变时触发请求（`max_inflight = 1`），输出固定词表 `TABLETOP_SKILLS`（12 个规范技能 JSON）+ 离散相对位置，拒绝自然语言自由文本与原始 `[dx, dy]` 坐标。
- **本地快平面（ROS + `astribot_sdk` 硬护栏）**：`~55–169 ms` 内完成取图、读爪、事件判定、JSON 校验、持物急停安全改写（`apply_tabletop_guard`：`move_to_home -> *_arm_safe_lift`）、双臂防碰撞退避（`_ensure_other_arm_clear`）、抬臂前本体重试（`fast_inplace_retry`）以及机械臂短行程闭环执行。

### 1.2 全景实验路线图（V0 → V14）

| 阶段 | 实验主题 | 核心验证对象 | 关键实测指标摘要 | 详细归档 |
| :--- | :--- | :--- | :--- | :--- |
| **V0–V1** | 硬件摸底与纯云端基准 | 有线 RTT 与 `32B` API | x86 RTT `0.112 ms`；`32B` RTT Mean `6899.7 ms` / Max `24962.4 ms` (`0/10` err) | [`gate2_s1_site_survey.txt`](../artifacts/runs/gate2_s1_site_survey.txt) · [`gate2_vlm_api_bench.jsonl`](../artifacts/runs/gate2_vlm_api_bench.jsonl) |
| **V2–V6** | 示教闭环 → 方向词 → 快平面 | 防发散 / 消超时 / 依赖跳过 | 切 `8B` + `--fast-local-align` 使 RTT 从 `22.7–45.1 s` 骤降至 `1.70–1.77 s` (`0` err) | [`EXPERIMENT_TIMELINE.md`](EXPERIMENT_TIMELINE.md) |
| **V7–V9** | 双臂切换 + 护栏 + 视觉 XY | TTS / 双臂防碰撞 / 抗夹桌布 | **V9** `6/6 (100%)`，TTS P50 **`1385.97 ms`**，圆面包+香蕉双入篮，触发 `[DUAL-ARM GUARD]` | [`MULTI_SKILL_SWITCH_SUMMARY.md`](../qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md) |
| **V10** | 移动底盘 Wi-Fi 抖动 (`M0–M3`) | `±90°` 转向 / `±0.5 m` 平动 / 弱信号 | 平动 1 跳抖动 P95 `2.8 -> 55.3 ms` (`19.8×`), 丢包 `0.89%`; 弱信号 TX 跌至 `29.3/6.0 Mbps` | [`MOBILITY_JITTER_SUMMARY.md`](../mobility_jitter/MOBILITY_JITTER_SUMMARY.md) |
| **V11** | 无线跨远端 Agent（强/弱信号） | 4 个 Qwen3-VL × 20 步 Shadow | `30B-A3B`、`8B`、`32B` 全 **`20/20`** **PASS**；`8B-Thinking` 强/弱信号均超时 **FAIL** | [`REMOTE_AGENT_BENCH_SUMMARY.md`](../remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md) |
| **V12** | 受控 `B1` vs. `Ours`（强/弱信号） | `60 s` 1 Hz 轮询 vs 事件触发 | `Ours` 调用降 **`10.0×`**、流量降 **`9.28–9.36×`**、陈旧/乱序/OOD 全部归零（**PASS**） | [`B1_VS_OURS_SUMMARY.md`](../remote_agent_bench/B1_VS_OURS_SUMMARY.md) |
| **V13** | 弱信号代理闭环 Task 1 诊断 | Orin `wlan0` 代理 + 3 视角闭环 | 单/三视角路由 **`2/2 (100%)`**、`0` 报错，TTS P50 `3142.8 / 3122.3 ms`；固化 Z/X/Y 调参 | [`real_v13_task1_30b_a3b_3cam_wlan0.jsonl`](../artifacts/runs/qwen_rua_demo/real_v13_task1_30b_a3b_3cam_wlan0.jsonl) |
| **V14** | 强信号 `-54 dBm` 3 视角对比 | V11+V12+3 视角 Shadow 强信号基线 | 3 视角 `6/6` 全过；`30B-A3B` TTS P50 压至 **`1859.85 ms`**（较弱信号快 **`40.4%`**） | [`STRONG_VS_WEAK_SUMMARY.md`](../remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md) |

---

## 二、基础设施摸底与纯 API 延迟初探（V0–V1）

### 2.1 实验内容
1. **V0（运维与链路基线）**：编写 [`start_s1_web.sh`](../start_s1_web.sh) 与 [`start_s1_camera.sh`](../start_s1_camera.sh)，通过控制机千兆有线口连通机器人 `x86`（`192.168.0.10:5141`）并确认常驻相机推流（`head_rgbd`、`left_wrist_rgbd`、`right_wrist_rgbd`）。
2. **V1（云端 API 基线）**：通过 [`test_cloud_vlm_api.py`](../test_cloud_vlm_api.py) 连续对 `Qwen/Qwen3-VL-32B-Instruct` 发送 10 次实机相机图请求，并建立只读日志审计脚本 [`audit_gate2_jsonl.py`](../audit_gate2_jsonl.py)。

### 2.2 实测结果
- 控制机有线直连 RTT：`x86` **`0.112 ms`**，Jetson AGX Orin（实测 61 GiB RAM）**`0.644 ms`**，原文档所述局域网 GPU 推理机 `10.11.12.166` 不可达。
- `Qwen/Qwen3-VL-32B-Instruct`（[`gate2_vlm_api_bench.jsonl`](../artifacts/runs/gate2_vlm_api_bench.jsonl)）：`10/10` 解析合法、`0` 错误，但 RTT Mean **`6899.7 ms`**、Max **`24962.4 ms`**。

### 2.3 分析与结论
- 有线本地端侧（控制机 ↔ x86 ↔ Orin）亚毫秒级 RTT 表明**本地高频状态读取与视觉前置逻辑几乎零通信瓶颈**；真正约束闭环响应上限的是云端大稠密模型（`32B`）的高方差推理长尾（高达 `25 s`），从第一性原理上否定了“云端 1 Hz 无条件连续控制”的可行性。

---

## 三、双臂多技能闭环切换与安全护栏演进（V2–V9）

### 3.1 迭代内容与关键机制演进
1. **V2（零力示教与首次 5 步闭环）**：构建 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py)、[`sdk_primitives.py`](../qwen_rua_sdk/sdk_primitives.py) 与零力示教脚本 [`arm_teach_mode.py`](../qwen_rua_sdk/arm_teach_mode.py)，录制 `pick_left_corn`、`pick_left_banana`、`pick_right_can`、`pick_right_bread`、`place_*_basket` 与 `tabletop_ready`（[`tabletop_waypoints.json`](../qwen_rua_sdk/tabletop_waypoints.json)），确立 `CLEARANCE_Z = 1.12 m` 高位平移规范。
2. **V3 → V4（禁用 `[dx, dy]` 改离散方向词）**：V3 允许 VLM 直接输出 `[dx, dy]` 坐标偏移并用 `32B` + 多视角纠偏，导致系统性“后退发散”与 `3/5` 超时（`45129.4 ms`，单步 `sdk_exec` 高达 `53.4 s`）。V4 彻底禁止 VLM 输出原始坐标，改为离散方向词本地限幅映射，第 1 步即成功抓起玉米（`65.645 -> 66.304`），验证**坐标解耦消除了后退发散**；但 32B 多轮高空对齐仍耗时 `171.2 s` 并第 2 步报错。
3. **V5（切换 `Qwen3-VL-8B-Instruct` + Fast-Plane 快平面）**：对比验证 `32B` 全超时后切用 `8B-Instruct` + `--fast-local-align --single-view --vlm-width 480 --skip-ready-return`（云端仅管高层技能切换，关闭高空多轮循环），并在下位机引入 **抬臂前夹爪检测（`gripper_before_lift`）+ 原地微抬 `0.07 m` 快重试（`fast_inplace_retry`）**。单步云端 RTT 降至 **`1773.12 ms`**，玉米 `8991.35 ms` 顺利入篮。
4. **V6 → V7（7 步跨臂切换 + `--held-max 90` + 录像 + TTS 拆解）**：
   - 增加 `depends_on_pick` 依赖跳过，空抓超过 2 次后自动打印 `[FAILURE-DETECTED]` 跳过对应 `place_*` 防空放。
   - V6 中香蕉已抓起（`82.138`）却被旧阈值 `held_max=78.0` 误杀导致滞留左手；V7 调高默认 `--held-max 90.0`（结合空爪实测 `93.5–97.8`、硬玉米 `65.6–72.3`、圆面包 `60.3–86.4`、软香蕉 `79.7–85.7`、红罐 `~45.2`），随后单步成功放香蕉入篮，并加入 `15 fps` 头部相机后台自动录像 `HeadCameraVideoRecorder` 与 TTS 子阶段精确计时。
5. **V8（双臂防碰撞主动避让）**：针对 V7 发现“左臂放完物停在中央篮上方未撤离导致撞/遮风险”，实现 `TabletopExecutor._ensure_other_arm_clear()`（`DUAL_ARM_MIN_XY_DIST = 0.24 m`、`CENTER_ZONE_Y_MARGIN = 0.20 m`、`SIDE_CLEAR_Y = 0.24 m`）及 `--skip-ready-return` 下放篮后侧移让位（`±0.24 m`）。
6. **V9 / V9b（防夹桌布安全 Z 底限 + `<5 ms` OpenCV XY 定位）**：设置 `GRASP_MIN_Z = 0.825` 与 `SAFE_GRASP_Z_BY_SKILL`，杜绝低位关节回放夹住桌布；引入 OpenCV HSV + `distanceTransform` 本地视觉 XY 定位 `detect_tabletop_item_xy()`；在 V9b 诊断更陡峭 5 点仿射出现向后过冲至 `0.575 m` 后，将仿射矩阵还原锁定为基于真实命中点的 4 点高精度矩阵（残差 `0.16–0.90 cm`）。

### 3.2 实测结果

#### (1) V2–V6、V7 单步与 V9b 全量逐轮实验实测表

| 阶段 | 日志文件 | 步数 | 路由命中 / 错 | 上行均值 | 云端 RTT (P50 / Mean / Max) | SDK 执行 Mean / Max | 核心实机表现与暴露问题 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **V2 Shadow** | [`shadow_decisions.jsonl`](../artifacts/runs/qwen_rua_shadow/shadow_decisions.jsonl) | 1 | `0` err | — | `5593.5 ms` (single) | — | 首次验证 `Qwen3-VL-32B` 经 ROS 现场读图+读取夹爪状态路由 |
| **V2 Suite** | [`tabletop_latency_bench.jsonl`](../artifacts/runs/qwen_rua_demo/tabletop_latency_bench.jsonl) | 7 | `4/6` / `2/7` | `163.17 KB` | `6726.6 / 13471.4 / 30454.7 ms` | `0.0 ms` (Shadow) | 验证 `1` 次护卫（`move_to_home -> right_arm_safe_lift`）；32B 超时 2 次 |
| **V2 闭环** | [`real_closed_loop_bench.jsonl`](../artifacts/runs/qwen_rua_demo/real_closed_loop_bench.jsonl) | 5 | `5/5` / `0/5` | `54.29 KB` | `2408.4 / 3736.9 / 6814.0 ms` | `7055.0 / 9704.8 ms` | 玉米(`68.195`)、红罐(`45.164`)入篮，`1` 次持物急停安全保护；缺失败重抓 |
| **V3 对齐** | [`real_closed_loop_v2_aligned.jsonl`](../artifacts/runs/qwen_rua_demo/real_closed_loop_v2_aligned.jsonl) | 5 | `2/5` / `3/5` | `53.99 KB` | `45111.8 / 28903.2 / 45129.4 ms` | `6138.8 / 20984.1 ms` | 多视角 + `32B` 严重超时（`3/5` 触 `45s` 上限）；高空执行显著拉长 |
| **V3 恢复** | [`real_corn_recovery.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_recovery.jsonl) | 2 | `2/2` / `0/2` | `53.93 KB` | `4839.6 / 4839.6 / 6975.5 ms` | `25819.1 / 30502.5 ms` | 玉米经重试抓实(`82.712`)并放置(`-0.05`)，但两步耗时 `>51 s` |
| **V3 腕部** | [`real_corn_wrist_recovery.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_wrist_recovery.jsonl) | 1 | `1/1` / `0/1` | `74.97 KB` | `2356.8 ms` (single) | `53369.7 ms` | `held=False` (`97.36`)：VLM 直出 `[dx, dy]` 坐标导致持续后退偏移 |
| **V4 方向词** | [`real_corn_discrete_dir.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_discrete_dir.jsonl) | 2 | `1/2` / `1/2` | `83.88 KB` | `3045.0 / 3045.0 / 5586.0 ms` | `85616.8 / 171233.6 ms` | **禁用 `[dx, dy]` 改离散方向词**后玉米抓起(`65.645 -> 66.304`)；但 `32B` 仍慢且步2报错 |
| **V5 对照** | [`real_corn_fast_place.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_fast_place.jsonl) | 2 | `2/2` err | `60.67 KB` | `22699.2 / 22699.2 / 30103.9 ms` | `0.0 ms` | `32B` 模型在夜间并发下 2/2 全超时报错 |
| **V5 快平面** | [`real_corn_fast_place_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_fast_place_8b.jsonl) | 1 | `0/1` err | `35.87 KB` | `1773.1 ms` (single) | `8991.4 ms` | 切 **`8B-Instruct`** + 快平面一举消除超时，玉米 `8.99 s` 干净入篮(`-0.05`) |
| **V6 全切** | [`real_full_switch_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_8b.jsonl) | 4 | `4/4` / `0/4` | `35.28 KB` | `1701.6 / 1701.9 / 1886.3 ms` | `12426.0 / 14814.9 ms` | 圆面包(`60.339->68.631`)入篮(`-0.114`)；香蕉实际抓起(`82.138`)被旧 `held_max=78` 误杀跳过 |
| **V7 单步** | [`real_banana_fast_place_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_banana_fast_place_8b.jsonl) | 1 | `0/1` err | `35.37 KB` | `3258.0 ms` (single) | `9008.5 ms` | 调高 `--held-max 90.0` 后滞留香蕉放篮(`-0.069`)，录得首条 MP4 (`140` 帧) |
| **V9b 诊断** | [`real_v9b_cleanup_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_v9b_cleanup_8b.jsonl) | 3 | `3/3` / `0/3` | `32.52 KB` | `2035.8 / 1986.2 / 2434.5 ms` | `14799.9 / 14807.0 ms` | TTS P50 `2198.90` / P95 `2512.05 ms`；过陡 5 点仿射过冲 `x=0.575` 碰倒红罐，已还原为 4 点仿射 |

#### (2) V7 / V8 / V9 闭环汇总与 TTS 拆解

| 版本 | 实机日志 | 路由命中 / 错误 | 物理抓放与安全保护实证 | Total TTS P50 / P95 (ms) | 云端思考 Mean (占比) | 中途本地调度 P50 / P95 / Mean (占比) | 校验录像 |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :--- |
| **V7** | [`real_full_switch_v2_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl) | `5/5 (100%)` / `0` | 玉米(重试1) + 圆面包双入篮 | **1561.02 / 1844.72** | `1493.34 ms` (`95.4%`) | `71.79 / 91.27 / 72.30 ms` (`4.6%`) | [`014452_full_switch.mp4`](../artifacts/runs/videos/20261212_014452_full_switch.mp4) (`668` 帧) |
| **V8** | [`real_full_switch_v3_guard_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl) | `4/4 (100%)` / `0` | 圆面包入篮 + `[DUAL-ARM GUARD]` `1494.31 ms` 撤回左臂 (`y=0.196, dist=0.236 m`) | `4004.24 / 12759.83` (`S7` 14.1 s 抖动) | `6278.74 ms` (`99.1%`) | `55.36 / 71.60 / 58.79 ms` (`0.9%`) | [`020014_full_switch.mp4`](../artifacts/runs/videos/20261212_020014_full_switch.mp4) (`865` 帧) |
| **V9** | [`real_v9_cleanup_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_v9_cleanup_8b.jsonl) | `6/6 (100%)` / `0` | **零夹桌布**；圆面包 + 香蕉(0 次重试命中)双入篮 + `[DUAL-ARM GUARD]` | **1385.97 / 2757.58** (切换 P50 `1353.26`) | `1547.02 ms` (`93.1%`) | `95.92 / 156.29 / 103.70 ms` (`6.2%`) | [`020815_cleanup.mp4`](../artifacts/runs/videos/20261212_020815_cleanup.mp4) (`892` 帧) |

*(另存 V7 单步香蕉放篮校验视频 [`20261212_013923_single_shot.mp4`](../artifacts/runs/videos/20261212_013923_single_shot.mp4)，`140` 帧。)*

**V7 中途本地调度子阶段拆解（`t_local_sched_ms`，全部 5 步）**：

| 子阶段 | 物理含义 | Mean (ms) | P50 (ms) | P95 (ms) | 占 Total TTS 比 |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `t_state_ms` | 读取 ROS 左右夹爪关节状态 | `27.56` | `27.43` | `28.23` | `1.76%` |
| `t_cam_ms` | 订阅 `head_rgbd` 最新压缩帧 | `26.31` | `20.27` | `46.45` | `1.68%` |
| `t_trigger_ms` | 事件触发判定（帧差/状态变化） | `16.32` | `16.17` | `17.49` | `1.04%` |
| `t_inter_step_ms` | 循环切换间隙 | `2.05` | `0.45` | `7.14` | `0.13%` |
| `t_parse_guard_ms` | JSON 校验 + 双臂安全守卫 | `0.05` | `0.04` | `0.09` | `0.00%` |
| `t_encode_ms` | 缩图与编码复用 | `0.01` | `0.01` | `0.02` | `0.00%` |
| **合计 `t_local_sched_ms`** | — | **`72.30`** | **`71.79`** | **`91.27`** | **`4.6%`** |

### 3.3 深入分析
- **切换开销结构瓶颈**：在双平面快切架构下，本地读爪/取图/安全判定全链耗时稳定在 **`55–104 ms`（仅占 Total TTS 的 `0.9%–6.2%`）**，**`93.1%–99.1%` 的切换耗时完全来自云端网络与推理思考**。这意味着要压缩任务切换延迟，必须做云端模型选型与调用频次控制，而不是压缩本机串口/ROS。
- **确定性本地微闭环的必要性**：把细粒度抓握试探（微抬重试）、双臂防碰撞退避和最低安全 Z 限高下沉到本地快平面后，即便某臂抓取连续两次失败，系统也能依靠 `gripper_before_lift` 跳过下游步骤并立刻跨臂接续，不发生空放或撞篮。

#### 有效工程优化 vs. 实机踩坑对照总结

| 维度 | 早期踩坑做法（问题现象） | 经实机验证的有效工程解法 | 实测收益 |
| :--- | :--- | :--- | :--- |
| **云端模型与图像输入** | `32B` 模型 + 高清多图（长尾 `22.7–45.1 s`，深夜频发超时） | `Qwen3-VL-8B-Instruct`（及 MoE `30B-A3B`）+ `--single-view` + `480px`（`~34 KB`） | 单次 RTT 降至 `1.2–1.9 s`（`0` 超时），调用/流量同步瘦身 |
| **空间位置修正协议** | 允许 VLM 直出原始 `[dx, dy]` 偏移（坐标轴混淆导致持续后退） | 彻底禁出原始数值偏移，改离散方位词（`obj_pos_to_delta_xy`）+ 本地安全限幅 | 消除“后退发散”，一次性方向纠偏成功抓起玉米 |
| **抓握失败检测时机** | 抓空后仍完整抬高再由云端判断（单步浪费 `30–53 s` 且继续执行后续放篮） | 闭爪后、抬臂前直读 `gripper_before_lift` + 原地微抬重抓 + `depends_on_pick` 跳过 | 1 次微抬重试仅 `~5.9 s`；连续 2 次失手立即跳过下游放篮，零空放 |
| **软/硬物体持物阈值** | 固定 `held_max=78.0`（把软质毛绒香蕉 `82.1`、圆面包 `86.4` 误判为空爪） | 实测标定各态分布（空爪 `93.5–97.8`），将默认 `--held-max` 调整为 `90.0` | 香蕉(`85.6`)、圆面包(`86.3`)均一次精确判稳入篮，仍与空爪清晰分隔 |
| **跨臂停靠与视野** | `--skip-ready-return` 下左臂放篮后停在中央篮上方（`y≈0.196`），易撞右臂并遮挡视线 | `TabletopExecutor._ensure_other_arm_clear` + 放篮后横向侧撤至 `±0.24 m` | V8/V9 实机两次精准触发 `[DUAL-ARM GUARD]`（`~1.49 s` 安全退避） |
| **最低抓取高程与定位** | 回放贴桌关节位（`z=0.794–0.814`）易夹桌布；V9b 陡峭 5 点仿射过冲 `x=0.575` | 强制 `GRASP_MIN_Z=0.825` + `SAFE_GRASP_Z_BY_SKILL` 笛卡尔限高 + 4 点实测仿射（`rx<=0.50`） | 彻底消除夹桌布，V9 香蕉依靠本地视觉 XY 实现 `0` 次重试一次抓起 |

---

## 四、移动底盘真实机载 Wi-Fi 链路抖动实测（V10：M0–M3）

### 4.1 实验内容与方案 1 设计
- 为测得底盘运动时最真实的机载无线链路质量，同时确保不断控安全，搭建了**双网物理/路由隔离（方案 1）**：控制机 ↔ x86 走有线（WebUI 急停 + `5 Hz` 订阅 `/astribot_chassis/joint_space_states` + SDK `'safe'` 底盘运动）；Orin `wlan0` 独立接入 5 GHz 热点 `荣耀X50`，全部探测绑定 `wlan0`（`ping -I wlan0`、`curl --interface wlan0`），并在分析时以 `±350 ms` 对齐里程计切分为 **`stationary`** 与 **`moving`** 帧。
- 四大测试工况：**M0**（60 s 静止基线 2.5 m）、**M1**（60 s `±90°` 对称防缠线摆动）、**M2**（90 s `250 Hz set_joints_velocity` 本体系 `±0.50 m` 直线往返）、**M3**（60 s 远端 `-70 dBm` 弱信号 + 多手机共存）。

### 4.2 全工况实测结果

#### (1) Wi-Fi PHY、HTTPS 探针与云端 `Qwen3-VL-8B`（`97.19 KB`）

| 工况 | RSSI P50 / min / max (dBm) | TX P50 / min (Mbps) | HTTPS total P50 / P95 / max (err) | VLM 8B RTT P50 / P95 / max (ok/n) | Orin CPU% / 功耗均值 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **M0** (60 s 静止) | `-57.0 / -58.0 / -56.0` | `117.0 / 87.8` | `216.5 / 266.5 / 298.5 ms` (`0/31`) | `2436.1 / 3445.7 / 3746.0 ms` (`6/6`) | `9.2% / 17160 mW` |
| **M1** (`±90°` 转向) | `-56.0 / -60.0 / -50.0` | `117.0 / 117.0` | `212.7 / 249.0 / 269.6 ms` (`0/31`) | `2377.5 / 2768.2 / 2771.5 ms` (`6/6`) | `8.2% / 17148 mW` |
| **M2** (`±0.5 m` 平动) | `-59.0 / -62.0 / -55.0` | **`117.0 / 58.5`** | **`223.1 / 493.1 / 607.5 ms`** (`0/46`) | `2617.8 / 4149.4 / 4154.4 ms` (`8/8`) | `8.5% / 17183 mW` |
| **M3** (弱信号拥塞) | **`-70.0 / -70.0 / -68.0`** | **`29.3 / 6.0`** | `213.2 / 278.3 / 423.5 ms` (`0/31`) | `2088.6 / 2150.1 / 2154.2 ms` (`6/6`) | `8.9% / 17174 mW` |

#### (2) 5 Hz Ping RTT 丢包与静止 vs. 移动切片对比

| 工况 | 目标 / 状态切片 | 发/收 (丢包率) | RTT ms (P50 / P95 / P99 / max) | 相邻抖动 ms (P50 / P95 / max) |
| :--- | :--- | :---: | :---: | :---: |
| **M0** | 1 跳网关 (`192.168.194.154`) | `299/299 (0.00%)` | `2.0 / 4.2 / 6.1 / 9.0` | `0.6 / 2.8 / 7.1` |
| **M1** | 1 跳 (`stationary` / `moving`) | `299/299 (0.00%)` | `2.0/4.1/5.6` → `2.2/4.8/7.8` | `0.5/2.9` → `0.7/3.4` |
| **M2** | **1 跳全段** / (`stationary` → **`moving`**) | `449/445` (**`0.89%`**) | 全段 P99 **`105.2`**, max **`264.0`** (`moving`: **`2.0/6.2/264.0`**) | `stationary` P95 **`2.8`** → **`moving` P95 `55.3`** (**`19.8×`**) |
| **M2** | 公网 (`223.5.5.5`, `stationary` → **`moving`**) | `449/447 (0.45%)` | `38.9/73.3/141.0` → **`40.8/107.4/572.0`** | `16.3/51.7` → **`19.7/148.3`** |
| **M3** | 1 跳网关 (`-70 dBm`) | `299/299 (0.00%)` | `2.5 / 5.7 / 54.4 / 69.1` | `0.8 / 7.4 / 67.3` |
| **M3** | 公网 (`223.5.5.5`, `-70 dBm`) | `299/298 (0.33%)` | `36.4 / 80.2` / **P99 `684.2` / max `1298.0`** | `15.0 / 52.6 / 1257.1` |

### 4.3 深入分析与工程踩坑复盘
1. **平动瞬间对本地无线链路的冲击远高于原地转向**：原地 `±90°` 转向仅带来 `10 dB` 方位角 RSSI 起伏（1 跳 max 仅 `7.8 ms`）；而直线往返虽 RSSI P50 尚有 `-59.0 dBm`，移动瞬间已触发 MCS 降档（`58.5 Mbps`）、**`0.89%` 1 跳丢包**、**相邻抖动 P95 `19.8×` 放大（`2.8 -> 55.3 ms`）与 `264.0 ms` 尖刺**，足以击穿传统单步遥操/VLA 控制周期，证明**机载本地 Action Chunking 与超时停机保护不可或缺**。
2. **弱信号速率塌缩效应**：M3（`-70 dBm`）TX 速率塌缩至 `29.3 / 6.0 Mbps`，公网 P99 飙升至 **`684.2 ms`（max `1298 ms`）**；但 `~97 KB` 级事件触发 VLM 高层路由在 M0–M3 共 `26/26 (100%)` 稳定成功，表明事件触发大周期高层决策对无线抖动高度钝感。
3. **关键现场修复**：解决 Orin 系统时间默认滞留在 1970 年导致的 TLS 证书验证失败（[`run_mobility_phase.py`](../mobility_jitter/run_mobility_phase.py) 自动校时 `< 0.01 s`）、关闭踢出热点 `Astribot-office` (`reason 404`)、消除方案 1 网线缠绕（`±90°` 摆动回正误差仅 `-0.062°`）、对齐 `250 Hz set_joints_velocity` 本体系直行（往返回原点误差 `0.0228 m`）。

---

## 五、强信号 (`-54 dBm`) vs. 弱信号 (`-65 dBm`) × 多远端 Agent × `B1 / Ours` 完整无线对照（V11, V12, V14）

### 5.1 实验内容与物理无线条件
- 所有对照组均在 **零机械臂/底盘运动** 下完成，全部云端请求强制经 Orin `wlan0` 热点 `荣耀X50`（`5745 MHz`）转发，固定一致的 `_build_system_prompt()`、`480px` JPEG（V11/V12 单图 ~`33.5 KB`，V14 实时 3 相机多图 ~`70.6 KB`）与 `apply_tabletop_guard()`，彻底排除“输入分辨率不对等稻草人”。
- **Orin `wlan0` 2 Hz 物理链路实测对比**：
  - **弱信号端**：RSSI P50 **`-65.0` 至 `-64.0 dBm`**（min **`-91.0 dBm`**），TX P50 **`58.5 Mbps`**，RX P50 `117.0–234.0 Mbps`，CPU 均值 `8.04%–8.43%`，功耗 `17097.2–17151.8 mW`。
  - **强信号端**：RSSI P50 **`-54.0` 至 `-53.0 dBm`**（min `-86.0 dBm`），TX P50 **`234.0 Mbps`**（**`4.0×` 跃升**），RX P50 **`351.0 Mbps`**，CPU 均值 `7.80%–8.59%`，功耗 `17117.8–17201.4 mW`。

### 5.2 V11：跨远端 Agent 20 步 Shadow 强弱对照总表（单图 `480px`）

> GATE-2 Phase 1 退出门槛：`20` 步全部完成、预期技能命中率 `>= 90%`、`0` 云端/解析错误。

| 远端 Agent 模型 | 无线工况 | 命中率 | 错误 | Gate | RTT P50 / P95 / Mean / Max (ms) | 握手 P50 | 输出 Token | `>5s` / `>15s` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3-VL-30B-A3B-Instruct`** *(MoE)* | 弱 (`-66 dBm`) | **20/20 (100%)** | 0 | **PASS** | **`1265.99 / 1299.29 / 1277.99 / 1819.67`** | `135.24 ms` | `56.0` | **0 / 0** |
| **`Qwen3-VL-30B-A3B-Instruct`** *(MoE)* | 强 (`-54 dBm`) | **20/20 (100%)** | 0 | **PASS** | `1888.67 / 3552.90 / 2131.07 / 4036.42` | `169.55 ms` | `55.0` | **0 / 0** |
| **`Qwen3-VL-8B-Instruct`** *(基线)* | 弱 (`-65 dBm`) | **20/20 (100%)** | 0 | **PASS** | `1587.79 / 2975.86 / 1884.17 / 5028.93` | `141.53 ms` | `54.1` | `1 / 0` |
| **`Qwen3-VL-8B-Instruct`** *(基线)* | 强 (`-54 dBm`) | **20/20 (100%)** | 0 | **PASS** | `2218.97 / 3979.61 / 2375.28 / 4575.17` | `173.87 ms` | `57.5` | `0 / 0` |
| **`Qwen3-VL-32B-Instruct`** *(大稠密)* | 弱 (`-66 dBm`) | **20/20 (100%)** | 0 | **PASS** | `6030.87 / 7890.74 / 5928.74 / 8483.36` | `383.95 ms` | `58.9` | `14 / 0` |
| **`Qwen3-VL-32B-Instruct`** *(大稠密)* | 强 (`-54 dBm`) | **20/20 (100%)** | 0 | **PASS** | `4705.88 / 7771.42 / 4945.64 / 7866.81` | `251.14 ms` | `59.8` | `9 / 0` |
| **`Qwen3-VL-8B-Thinking`** *(推理型)* | 弱 (`-65 dBm`) | 19/20 (95%) | **1** (`45s`) | **FAIL** | `5377.38 / 31419.70 / 11065.85 / 45002.13` | `447.17 ms` | **`638.2`** | `12 / 4` |
| **`Qwen3-VL-8B-Thinking`** *(推理型)* | 强 (`-54 dBm`) | 18/20 (90%) | **2** (`45s`) | **FAIL** | `9659.59 / 45001.46 / 15948.81 / 45001.96` | `556.09 ms` | **`703.7`** | `16 / 8` |

### 5.3 V12：受控 `B1`（1 Hz 周期轮询）vs. `Ours` 强弱对照总表（`60 s`, `6` 事件）

> 统一使用 `480px` JPEG；`B1` 每秒固定发 1 次自然语言请求；`Ours` 事件触发 + `max_inflight=1` 单槽合并 + Hard Skill-ID + `apply_tabletop_guard`。

| 模型 | 无线工况 | 模式 | 调用 | 上行总流量 | 降幅（调用/流量） | 错误 | 峰值并发 | RTT P50 / P95 / Max (ms) | 陈旧 / 乱序 | OOD | 规范命中 | Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`8B-Instruct`** | 弱 (`-65 dBm`) | **B1** | 60 | 1964.0 KB | 1x / 1x | 0 | **5** | `1046.51 / 2423.91 / 4407.84` | **3 / 4** | 100% | 0/60 (0%) | Baseline |
| **`8B-Instruct`** | 弱 (`-65 dBm`) | **Ours** | **6** | **209.88 KB** | **10.0x / 9.36x** | 0 | **1** | `2805.78 / 4204.62 / 4609.67` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |
| **`8B-Instruct`** | 强 (`-53 dBm`) | **B1** | 60 | 1964.0 KB | 1x / 1x | 0 | **3** | `1053.97 / 1993.96 / 2957.80` | **4 / 1** | 100% | 0/60 (0%) | Baseline |
| **`8B-Instruct`** | 强 (`-53 dBm`) | **Ours** | **6** | **211.70 KB** | **10.0x / 9.28x** | 0 | **1** | `4874.07 / 6866.70 / 7050.29` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |
| **`30B-A3B`** | 弱 (`-65 dBm`) | **B1** | 60 | 1964.2 KB | 1x / 1x | 0 | **3** | `1008.38 / 2163.89 / 2641.30` | **2 / 0** | 100% | 0/60 (0%) | Baseline |
| **`30B-A3B`** | 弱 (`-65 dBm`) | **Ours** | **6** | **209.90 KB** | **10.0x / 9.36x** | 0 | **1** | `2879.89 / 3720.16 / 3792.08` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |
| **`30B-A3B`** | 强 (`-54 dBm`) | **B1** | 60 | 1964.2 KB | 1x / 1x | 0 | **3** | `1041.95 / 2046.48 / 2242.30` | **2 / 2** | 100% | 0/60 (0%) | Baseline |
| **`30B-A3B`** | 强 (`-54 dBm`) | **Ours** | **6** | **211.72 KB** | **10.0x / 9.28x** | 0 | **1** | `2355.98 / 2548.96 / 2575.36` | **0 / 0** | **0%** | **6/6 (100%)** | **PASS** |

### 5.4 V14：强信号 3 视角（`head + left_wrist + right_wrist`, ~`70.6 KB`）跨模型 Shadow（6 步含安全护卫）

| 远端 Agent | 视角 | 命中 / 错误 | TTS P50 / P95 / Mean (ms) | Cloud P50 (ms) | Local Sched P50 | Think/Sched 占比 | 握手 P50 | Orin RSSI / TX P50 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3-VL-30B-A3B-Instruct`** | `3` | **6/6 (100%)** / `0` | **`1859.85 / 2616.77 / 1949.72`** | **`1703.17`** | `142.55 ms` | `92.6% / 7.4%` | `155.41 ms` | `-53.5 dBm / 234.0 Mbps` |
| **`Qwen3-VL-8B-Instruct`** | `3` | **6/6 (100%)** / `0` | `2239.80 / 3309.36 / 2471.40` | `2092.06` | `146.68 ms` | `94.0% / 6.0%` | `161.43 ms` | `-53.0 dBm / 234.0 Mbps` |
| **`Qwen3-VL-32B-Instruct`** | `3` | **6/6 (100%)** / `0` | `5897.19 / 8412.97 / 6284.91` | `5751.49` | `145.19 ms` | `97.7% / 2.3%` | `473.34 ms` | `-54.0 dBm / 234.0 Mbps` |

### 5.5 深入分析
1. **Model-Agnostic 泛化与 MoE 架构红利**：三个非思考 `Instruct` 模型（`8B`、`30B-A3B`、`32B`）无论在单视角弱/强信号（均 `20/20`）还是实时 3 视角（均 `6/6`）下均零微调实现 **100% 技能命中**；其中 **`Qwen3-VL-30B-A3B-Instruct` (MoE)** 凭借少量激活参数在 V11 弱信号与 V14 三视角上均夺得最快且最稳延迟（3 视角 TTS P50 仅 `1859.85 ms`）。
2. **`Thinking` 模型超时失败并非 Wi-Fi 引起**：即使从 `-65 dBm / 58.5 Mbps` 切至 `-54 dBm / 234 Mbps` 强信号，`8B-Thinking` 仍超时 **`2` 次**（`45001 ms`，输出膨胀至 **`703.7` token**），证实显式 CoT 长链思考与高频快切路由之间存在根本性的时间尺度冲突。
3. **改善 Wi-Fi 无法拯救 `B1` 的结构性缺陷**：在 `-53.5 dBm / 234 Mbps` 强信号下，1 Hz 周期轮询 `B1` 仍因云端 RTT `>1 s` 产生 `max_inflight=3`、每 60 s `2–4` 条跨事件陈旧回复、`1–2` 条乱序回复以及 `100%` 自由文本 OOD（`E4` 持物急停下直接建议松爪放物）；唯独 `Ours` 的事件触发 + 单槽串行 + Hard Skill-ID + 安全守卫从机制上同时根治带宽浪费、状态污染与持物风险。
4. **稀疏热点的冷握手工程瓶颈（新发现）**：当 `Ours` 以 `10 s` 稀疏间隔发短连接时，弱/强信号手机热点上的 DNS/连接冷唤醒会把握手 P50 推至 `504.7–1402.5 ms`（对比持续 1 Hz 发包的 `B1` 仅 `151.6–160.9 ms`）。生产环境若接入长连接池（HTTP keep-alive）与本地 DNS 缓存，即可消减这 ~`0.5–1.0 s` 冷启开销。

---

## 六、弱信号代理真机闭环 Task 1 诊断与 3 视角控制升级（V13）

### 6.1 实验内容与代码改动
- 新增 [`orin_wlan0_proxy.py`](../remote_agent_bench/orin_wlan0_proxy.py) 与 [`run_closed_loop_via_wlan0.py`](../remote_agent_bench/run_closed_loop_via_wlan0.py)，将控制机发出的桌面闭环流量经 Orin `wlan0`（`192.168.0.11:18080`）代理至云端并 2 Hz 同步采集 Wi-Fi PHY 与 Orin 功耗；新增 [`prepare_tabletop_pose.py`](../qwen_rua_sdk/prepare_tabletop_pose.py) 将底盘与躯干安全恢复至低位 `tabletop_ready`。
- 为解决 V10 移动底盘后车身相对桌沿后移 ~`7–8 cm` 以及抓手高度偏高导致的高空空抓问题，在 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py) 中实施 4 项调优：
  1. 下调 `GRASP_MIN_Z = 0.808`、`PRE_GRASP_ALIGN_Z = 0.95`、`SAFE_GRASP_Z_BY_SKILL`（`pick_right_can: 0.842`, `pick_left_corn: 0.815`, `pick_left_banana: 0.818`, `pick_right_bread: 0.810`）；
  2. 将 `detect_tabletop_item_xy()` 的远端 X 限幅放宽至 `0.56 m` 并叠加远桌透视补偿与 `+0.040 m` Y 偏移校准；
  3. 启用 3 视角联合路由与对齐（`--multi-view`，传 `head_rgbd + left_wrist_rgbd + right_wrist_rgbd`）；
  4. 将视觉对准协议改为无符号混淆的相对方位词映射（`obj_pos_to_delta_xy()`：VLM 报告 `left_of_gripper / right_of_gripper / ...`，本地确定性算方向并钳位防止误触篮筐）。

### 6.2 实测结果与诊断发现

| 运行标签 | 视角 / 上行均值 | 路由命中 / 错误 | TTS P50 / P95 (ms) | Cloud P50 / Local Sched P50 | 握手 P50 | RSSI P50 / TX P50 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`v13_task1_30b_a3b_wlan0`** (单视角) | `1` / `36.38 KB` | `2/2 (100%)` / `0` | `3142.80 / 3604.78` | `3056.49 / 65.43 ms` (`2.1%`) | `806.42 ms` | `-65.0 dBm / 29.3 Mbps` |
| **`v13_task1_30b_a3b_3cam_wlan0`** (3 视角) | `3` / `73.59 KB` | `2/2 (100%)` / `0` | `3122.31 / 3685.12` | `2928.15 / 169.03 ms` (`5.4%`) | `914.53 ms` | `-64.0 dBm / 58.5 Mbps` |

**诊断分析**：
1. **3 视角无线负载与强弱差**：3 视角单次请求平均上行从 `36.38 KB` 增至 `73.59 KB`（`2.02×`），弱信号（`-64 dBm / 58.5 Mbps`）下 `30B-A3B` TTS P50 为 `3122.31 ms`；当同为 3 视角的请求切换到 V14 强信号（`-53.5 dBm / 234 Mbps`）后，TTS P50 压缩至 **`1859.85 ms`（提速 `40.4%`）**，高载荷多视角场景对无线链路带宽与握手延迟明显敏感。
2. **物理空抓与对准反转踩坑复盘**：第 2 次诊断发现旧对齐提示词让 VLM 精确看见 `"yellow corn is left of gripper"` 却输出 `direction="right"` 导致误移向篮筐；改为 `obj_pos_to_delta_xy()` 后彻底消除了方向反转（`CL_step1_pick_corn` 精准定位于 `(0.5580, 0.2016)`），但因 V10 底盘移动后的真实桌面手眼坐标偏移与指尖深度仍有微小偏差，实抓未触发 `<90.0` 持物阈值，触发 `depends_on_pick` 安全跳过放置并等待白天人工近桌微调后统一闭环（3 条未成功的诊断录像已按规范清理，JSONL 与汇总均已留档）。

---

## 七、全局核心结论、后续规划与文件索引

### 7.1 六项核心实证结论
1. **双平面分离的有效性**：本地快平面调度仅耗 **`55–169 ms`（占 TTS `0.9%–7.4%`）**，即使扩展到 **3 相机同步取图**，本地开销依然仅 `~142–169 ms`；真正的切换瓶颈在于云端模型推理及弱信号稀疏连接握手（`92.6%–99.1%`）。
2. **Model-Agnostic 与 MoE 最优性**：`Qwen3-VL-30B-A3B-Instruct`（MoE）、`8B-Instruct`、`32B-Instruct` 均零微调实现 **100%** 技能路由，其中 **`30B-A3B` MoE** 在单/三视角下综合延迟最低；`Thinking` 模型因长 CoT 膨胀在强/弱信号均触 `45 s` 超时（**FAIL**）。
3. **事件触发相比 1 Hz 轮询的结构性压倒优势**：`Ours` 在弱/强信号均实现 **`10.0×` 调用降幅**与 **`9.28–9.36×` 上行压缩**，并将队列并发（`3–5 -> 1`）、跨事件陈旧（`2–4 -> 0`）、乱序（`1–4 -> 0`）与 OOD 自由文本（`100% -> 0%`）彻底清零。
4. **无线物理层的真实冲击边界**：连续平动引发 `19.8×` 本地无线抖动与 `264 ms` 尖刺，弱信号（`-70 dBm`）下 TX 塌缩至 `6–29.3 Mbps`、公网 P99 达 `684 ms`、3 视角 TTS P50 比强信号慢 `~1.26 s`（`40.4%`），稀疏唤醒还引发 `~0.5–1.0 s` 热点 DNS/TLS 冷握手开销。
5. **安全护栏工程定型**：`Hard Skill-ID`、`apply_tabletop_guard`（持物急停改安全抬升）、`depends_on_pick`（失败不空放）、`[DUAL-ARM GUARD]`（双臂防碰撞退避）、`GRASP_MIN_Z` 抗夹桌布与 `obj_pos_to_delta_xy` 均经全流程代码化与真机验证。

### 7.2 后续待完成（白天近桌阶段）
1. **红罐 / 玉米桌面手眼微调**：靠近桌面后使用 `--record-waypoint` 微调 `pick_left_corn` 与 `pick_right_can`（或校对 `HEAD_UV_TO_ROBOT_XY`），在 **3 视角（`head + left_wrist + right_wrist`）** 下一次性跑通 `Task 1` 完整闭环。
2. **弱/强信号闭环三模型落地**：在实机抓放调平后，补齐 `30B-A3B`、`8B-Instruct`、`32B-Instruct` 的真实闭合桌面多模型闭环对比，并可验证启用 HTTP keep-alive 长连接消除稀疏冷握手 `~0.8 s` 延迟。

### 7.3 专题分报告与核心产物入口
- 强弱信号对照总表（V11–V14）：[`remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md`](../remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md)
- 演进逐日时间线（V0–V14）：[`docs/EXPERIMENT_TIMELINE.md`](EXPERIMENT_TIMELINE.md)
- 双臂多技能切换专项总结（V2–V9）：[`qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md`](../qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md)
- 移动底盘 Wi-Fi 抖动专项总结（V10）：[`mobility_jitter/MOBILITY_JITTER_SUMMARY.md`](../mobility_jitter/MOBILITY_JITTER_SUMMARY.md)
- V11 跨模型 20 步基准总结：[`remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md`](../remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md)
- V12 `B1 vs. Ours` 对照总结：[`remote_agent_bench/B1_VS_OURS_SUMMARY.md`](../remote_agent_bench/B1_VS_OURS_SUMMARY.md)
- 精选已校验成功实机录像：[`020815_cleanup.mp4`](../artifacts/runs/videos/20261212_020815_cleanup.mp4)（V9 收篮）· [`020014_full_switch.mp4`](../artifacts/runs/videos/20261212_020014_full_switch.mp4)（V8 防碰撞）· [`014452_full_switch.mp4`](../artifacts/runs/videos/20261212_014452_full_switch.mp4)（V7 全切换）· [`013923_single_shot.mp4`](../artifacts/runs/videos/20261212_013923_single_shot.mp4)（V7 单步香蕉）
