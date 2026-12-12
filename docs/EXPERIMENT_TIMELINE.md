# 实验与演进时间线（V0 → V14）

> 本文档完整记录 `2026-12-11` 夜间至 `2026-12-12` 清晨在 **Astribot S1** 实机上探索 **Qwen VLM × 多技能闭环切换、系统延迟优化、移动底盘 Wi-Fi 链路抖动、强/弱信号跨远端 Agent 横向对照与 `B1 vs. Ours` 轮询消融** 的完整尝试过程。所有数据均直接取自本地留存日志，不掺杂任何估算。全局总结版请见 [`COMPLETE_EXPERIMENTS_SUMMARY.md`](COMPLETE_EXPERIMENTS_SUMMARY.md)。

---

## 总览对比表

| 阶段 | 时间 (Asia/Shanghai) | 关键日志 | 模型 / 模式 | 云端 RTT (Mean / Max) | 核心变化与解决/暴露的问题 |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **V0** | `23:03–23:18` | [`gate2_s1_site_survey.txt`](../artifacts/runs/gate2_s1_site_survey.txt) | 运维摸底 | — | 拉起 WebUI (`:5141`) 与 Orin 相机推流；确认本地 RTX 3090 与 30 fps 相机带宽 |
| **V1** | `23:34–23:35` | [`gate2_vlm_api_bench.jsonl`](../artifacts/runs/gate2_vlm_api_bench.jsonl) | `Qwen3-VL-32B` / 纯 API | `6899.7 / 24962.4 ms` (`0/10` err) | 暴露 32B 模型长尾延迟高达 `25 s` |
| **V2** | `23:45–00:47` | [`shadow_decisions.jsonl`](../artifacts/runs/qwen_rua_shadow/shadow_decisions.jsonl)<br>[`real_closed_loop_bench.jsonl`](../artifacts/runs/qwen_rua_demo/real_closed_loop_bench.jsonl) | `Qwen3-VL-32B` / 示教闭环 | `3736.9 / 6814.0 ms` (`0/5` err) | 首次实机 5 步全跑通，但暴露硬编码碰撞、抓玉米空抓无自恢复问题 |
| **V3** | `00:56–01:11` | [`real_closed_loop_v2_aligned.jsonl`](../artifacts/runs/qwen_rua_demo/real_closed_loop_v2_aligned.jsonl)<br>[`real_corn_recovery.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_recovery.jsonl)<br>[`real_corn_wrist_recovery.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_wrist_recovery.jsonl) | `Qwen3-VL-32B` / 多视角微调 | `28903.2 / 45129.4 ms` (`3/5` err)<br>`4839.6 ms` / `2356.8 ms` | 加入高空视觉对齐与自动重抓，但暴露 VLM 输出 `[dx, dy]` 坐标导致持续后退、32B 超时、`sdk_exec` 达 `30–53 s` |
| **V4** | `01:20` | [`real_corn_discrete_dir.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_discrete_dir.jsonl) | `Qwen3-VL-32B` / 离散方向词 | `3045.0 / 5586.0 ms` (`1/2` err) | 禁掉 `[dx, dy]` 改离散方向词，成功抓起玉米（`65.645 -> 66.304`），但高空对齐+重抓共耗时 `171.2 s` 且第 2 步 API 报错 |
| **V5** | `01:25–01:29` | [`real_corn_fast_place.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_fast_place.jsonl)<br>[`real_corn_fast_place_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_fast_place_8b.jsonl) | `32B` (`2/2` err) → **`Qwen3-VL-8B`** 快平面 | `22699.2 ms` → **`1773.1 ms`** (`0/1` err) | 切 `8B` + `--fast-local-align --single-view` 一举消除超时，放玉米 `sdk_exec=8991.35 ms` 落地入篮 |
| **V6** | `01:34` | [`real_full_switch_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_8b.jsonl) | `Qwen3-VL-8B` / 7 步全切换 | `1701.9 / 1886.3 ms` (`0/4` err) | 首跑 7 步快切换+抬臂前重试+`depends_on_pick` 跳过，暴露 `--held-max 78.0` 误杀软香蕉 (`82.138`)、红罐偏移、无录像 |
| **V7** | `01:39–01:45` | [`real_banana_fast_place_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_banana_fast_place_8b.jsonl)<br>[`real_full_switch_v2_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl) | `Qwen3-VL-8B` / `--held-max 90` + 录像 + TTS | `3258.0 ms`<br>**`1493.3 / 1754.1 ms`** (`0/5` err) | 香蕉成功入篮；全流程玉米+圆面包入篮 (`5/5` 命中)；**Total TTS P50 `1561.02 ms` / P95 `1844.72 ms`**，产出 `668` 帧 MP4；暴露左臂停篮上防碰撞风险 |
| **V8** | `01:47–02:01` | [`real_full_switch_v3_guard_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl) | `Qwen3-VL-8B` / 双臂防碰撞实机复测 | `6278.7 / 14143.2 ms` (`0/4` err) | 实机触发 `[DUAL-ARM GUARD]` 在 `1494.31 ms` 内主动撤回停于篮边的左臂（`y=0.196, dist=0.236m`），双臂零碰撞完成圆面包入篮与双侧安全停放；TTS P50 `4004.24 ms` / P95 `12759.83 ms`（本地调度仅 `58.79 ms` / `0.9%`），产出 `865` 帧 MP4 |
| **V9** | `02:06–02:15` | [`real_v9_cleanup_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_v9_cleanup_8b.jsonl)<br>[`real_v9b_cleanup_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_v9b_cleanup_8b.jsonl) | `Qwen3-VL-8B` / 防夹桌布高程 + 本地视觉 XY | `1547.0 / 3093.5 ms` (`0/6` err) | 强制 `GRASP_MIN_Z=0.825`（彻底消除夹桌布）+ `<5 ms` OpenCV XY 定位：`C5` 圆面包与 `C7` 香蕉（0 次重试命中）均顺利入篮，实机触发 `[DUAL-ARM GUARD]`；Total TTS P50 `1385.97 ms` / P95 `2757.58 ms`，产出精选录像 [`20261212_020815_cleanup.mp4`](../artifacts/runs/videos/20261212_020815_cleanup.mp4)（`892` 帧）；并基于 V9b 诊断还原精确 4 点实测仿射矩阵 |
| **V10** | `02:39–03:45` | [`summary.md`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/summary.md)<br>[`M0..M3_merged.jsonl`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/M2_merged.jsonl) | `Qwen3-VL-8B` / 方案 1 移动 Wi-Fi 抖动（M0–M3） | `1986.7–2895.5 / 4154.4 ms` (`0/26` err) | 新增 [`mobility_jitter/`](../mobility_jitter/MOBILITY_JITTER_SUMMARY.md) 4 路同步采集与 SDK `'safe'` 底盘摆动/直行工具链；实测 M2 直线往返移动切片 1 跳 Wi-Fi 抖动 P95 从 `2.8 ms` 飙至 `55.3 ms`（max `264.0 ms`、丢包 `0.89%`）、HTTPS P95 翻倍至 `493.1 ms`，M3 弱信号 (`-70 dBm`) TX 塌缩至 `29.3 / 6.0 Mbps`、公网 P99 飙至 `684.2 ms`（max `1298 ms`） |
| **V11** | `04:08–04:16` | [`summary.md`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.md)<br>[`summary.json`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.json) | 4 个远端 Agent × 20 步 Shadow（Orin `wlan0` 弱信号） | `30B-A3B` **`1278.0 / 1819.7 ms`** (`0/20`)<br>`8B-Inst` `1884.2 / 5028.9 ms` (`0/20`)<br>`32B-Inst` `5928.7 / 8483.4 ms` (`0/20`)<br>`8B-Think` `11065.9 / 45002.1 ms` (`1/20`) | 在 `-65 dBm`（min `-91 dBm`）弱信号 `wlan0` 上固定 480px JPEG (`33.31 KB`) 与 20 步 Shadow 集横向测 4 模型：3 个 `Instruct` 模型均 `20/20 (100%)` **PASS** Phase 1 门槛；`30B-A3B` MoE 最快最稳（P95 `1299.3 ms`、`0` 次 `>5 s`）；`8B-Thinking` 输出膨胀 `11.8×` 致 `45 s` 超时 **FAIL** |
| **V12** | `04:23–04:27` | [`summary.md`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.md)<br>[`summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.json) | `8B-Inst` & `30B-A3B` / `B1` (1 Hz) vs. `Ours`（60 s 弱信号 `wlan0`） | `B1` `1046.5 / 4407.8 ms` (`8B`), `1008.4 / 2641.3 ms` (`30B-A3B`)<br>`Ours` `2805.8 / 4609.7 ms` (`8B`), `2879.9 / 3792.1 ms` (`30B-A3B`) | 同用 `480px` JPEG 实测 60 s 对照：`Ours` 将调用数 `60 -> 6`（**`10.0×`**）、上行流量 `1964 -> 209.9 KB`（**`9.36×`**），`0` 错误、并发峰值 `5/3 -> 1`、陈旧 `3/2 -> 0`、乱序 `4/0 -> 0`、OOD `100% -> 0%`（**PASS** 第 5 节门槛）；同时捕获 10 s 稀疏冷请求下热点 DNS 唤醒 `~0.8 s` 现象 |
| **V13** | `04:36–04:55` | [`real_v13_task1_30b_a3b_wlan0.jsonl`](../artifacts/runs/qwen_rua_demo/real_v13_task1_30b_a3b_wlan0.jsonl)<br>[`real_v13_task1_30b_a3b_3cam_wlan0.jsonl`](../artifacts/runs/qwen_rua_demo/real_v13_task1_30b_a3b_3cam_wlan0.jsonl) | `30B-A3B` / 弱信号代理闭环（单/3 视角） | 单视角 TTS P50 `3142.8 ms`<br>3 视角 TTS P50 `3122.3 ms` (`0` err) | 新增 `orin_wlan0_proxy.py`、`run_closed_loop_via_wlan0.py` 与 3 视角闭环控制；路由 `100%`（`2/2`），固化 Z/X/Y 调参与无符号混淆的 `obj_pos_to_delta_xy()` 对准映射 |
| **V14** | `05:02–05:29` | [`STRONG_VS_WEAK_SUMMARY.md`](../remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md)<br>[`strong_signal_3cam_shadow`](../artifacts/runs/remote_agent_bench/strong_signal_3cam_shadow/) | V11 + V12 + 3 视角 Shadow 强信号对照组 (`-54 dBm`, 0 运动) | V11 `30B-A3B` **`1888.7 ms`**; V14 3 视角 `30B-A3B` **`1859.9 ms`**, `8B` `2239.8 ms`, `32B` `5897.2 ms` | 补齐“强/弱信号 × 多远端 Agent × `B1/Ours` × 3 视角”完整 matrix：`8B-Thinking` 在强信号仍超时 FAIL；`B1` 在强信号仍 `max_inflight=3` + 陈旧/乱序/100% OOD；强信号令 `30B-A3B` 3 视角较弱信号提速 **`40.4%`** |

---

## 详细迭代复盘（具体改了什么 + 遇到什么问题）

### V0（2026-12-11 23:03–23:18）：机器人通信与 Orin 相机基础设施拉起
- **具体改动**：
  - 编写一键脚本 [`start_s1_web.sh`](../start_s1_web.sh) 与 [`start_s1_camera.sh`](../start_s1_camera.sh)，打通直连网卡 `enx00e04c2b2158`（`192.168.0.67` ↔ `192.168.0.10`）并确认 `:5141` WebUI 返回 `HTTP 200 OK`。
  - 在 `192.168.0.11`（实为 **Jetson AGX Orin Developer Kit, 61 GiB RAM**，而非 Nano）拉起并常驻 `astribot_camera_main` / `astribot_camera_sub`，生成 [`gate2_s1_site_survey.txt`](../artifacts/runs/gate2_s1_site_survey.txt)。
- **发现与问题**：
  - 原 PDF 提及的 GPU 推理机 `10.11.12.166` 不可达；控制机与机器人 `x86` 有线直连 RTT 仅 `0.112 ms`，至 `Orin` 仅 `0.644 ms`，为后续高频本地闭环奠定硬件基础。

### V1（2026-12-11 23:34–23:35）：硅基流动云端 VLM 基准测试
- **具体改动**：
  - 编写 [`test_cloud_vlm_api.py`](../test_cloud_vlm_api.py) 与只读校验脚本 [`audit_gate2_jsonl.py`](../audit_gate2_jsonl.py)，使用现场相机图像连续请求 `Qwen/Qwen3-VL-32B-Instruct` 10 次（[`gate2_vlm_api_bench.jsonl`](../artifacts/runs/gate2_vlm_api_bench.jsonl)）。
- **暴露问题**：
  - 虽然 10/10 返回合法，但云端 RTT 均值达 `6899.7 ms`，最高单次飙升到 `24962.4 ms`，远超高频轮询（1 Hz）承载能力。

### V2（2026-12-11 23:45–00:47）：Qwen RUA 原子技能、Shadow 路由与首次实机示教闭环
- **具体改动**：
  - 创建 [`qwen_rua_sdk/`](../qwen_rua_sdk/) 目录：封装 [`sdk_primitives.py`](../qwen_rua_sdk/sdk_primitives.py)、[`qwen_rua_runner.py`](../qwen_rua_sdk/qwen_rua_runner.py)、零力示教脚本 [`arm_teach_mode.py`](../qwen_rua_sdk/arm_teach_mode.py) 及多技能评测框架 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py)。
  - 将安全模式下的 `head_look_down` 俯视桌面后，在真机录制示教点 [`tabletop_waypoints.json`](../qwen_rua_sdk/tabletop_waypoints.json)，跑通 5 步 [`real_closed_loop_bench.jsonl`](../artifacts/runs/qwen_rua_demo/real_closed_loop_bench.jsonl)（含中途紧急停止被安全守卫重写为 `right_arm_safe_lift`）。
- **暴露问题**：
  - 最初无示教的硬编码高点曾出现碰撞篮筐边缘的风险，因此引入用户零力示教 + `CLEARANCE_Z=1.12 m` 高位平移。
  - 若物体位置偏离示教点少许（例如玉米未夹中），机械臂不会主动纠错重抓，直接继续执行后续动作。

### V3（2026-12-12 00:56–01:11）：加入视觉末端微调与双视角抓取纠错
- **具体改动**：
  - 在 `tabletop_demo_bench.py` 增加 `make_visual_align_fn`（放篮前对齐）、`make_pick_wrist_align_fn`（头部+左右腕部多相机联合对齐）、`make_grasp_retry_fn`（夹爪闭合阈值 `is_object_held` 判定未夹实后自动重抓），先后验证 [`real_closed_loop_v2_aligned.jsonl`](../artifacts/runs/qwen_rua_demo/real_closed_loop_v2_aligned.jsonl)、[`real_corn_recovery.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_recovery.jsonl) 和 [`real_corn_wrist_recovery.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_wrist_recovery.jsonl)。
- **暴露问题（关键转折点）**：
  1. **系统性坐标发散**：允许 VLM 直接输出连续数值 `[dx, dy]` 时，VLM 对腕部/头部视角的几何坐标朝向理解偏差导致机械臂不断往后退。
  2. **耗时与超时灾难**：多视角高清图 + `32B` 模型在深夜并发下频繁触发 `15–45 s` 超时（`v2_aligned` 中 `3/5` 报错、RTT 高达 `45129.4 ms`；`wrist_recovery` 单步耗时高达 `53369.7 ms`）。

### V4（2026-12-12 01:20）：禁用 VLM 原始坐标输出，改离散方向词
- **具体改动**：
  - 彻底禁止 VLM 输出 `[dx, dy]` 偏移，改为输出离散方向词并由本地映射为限幅安全增量；跑通 [`real_corn_discrete_dir.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_discrete_dir.jsonl) 的第 1 步。
- **成果与遗留问题**：
  - 第 1 步 `CL_step1_pick_corn` 成功纠偏并抓牢玉米（`before_lift=65.645 -> after=66.304`），证明方向词消除了“后退发散”。
  - **但整体仍过慢**：因高空多轮云端视觉对齐 + 每轮回原位 + `32B` 请求排队，仅第 1 步就花了 `t_sdk_exec_ms = 171233.57 ms`（接近 3 分钟），且第 2 步 `CL_step2_place_corn` 直接云端异常报错。

### V5（2026-12-12 01:25–01:29）：切换 `Qwen3-VL-8B` + Fast-Plane 快平面架构
- **具体改动**：
  - 对比验证 [`real_corn_fast_place.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_fast_place.jsonl)（`32B` 两次全超时：`15.3 s` / `30.1 s` 报错）后，正式启用 **`Qwen/Qwen3-VL-8B-Instruct`**（[`real_corn_fast_place_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_corn_fast_place_8b.jsonl)）。
  - 上线快平面开关组合：`--fast-local-align`（云端只做高层技能路由，关闭高空多轮对齐）+ `--single-view` + `--vlm-width 480` + `--skip-ready-return`。
  - 下位机层面增加 **抬臂前抓握检测 (`gripper_before_lift`)** + **原地微抬 `0.07 m` (`duration=1.0 s`) 快重试 (`fast_inplace_retry`)**，并收紧安全模式下的短行程轨迹 `duration`（`1.6–1.8 s`、开闭爪 `0.8–0.9 s`）。
- **成果**：
  - 单步决策云端 RTT 暴降至 **`1773.12 ms`**（0 错误），左臂玉米 `8991.35 ms` 干净入篮释放（`after=-0.05`）。

### V6（2026-12-12 01:34）：7 步跨臂多技能切换全流程 + 失败依赖安全跳过
- **具体改动**：
  - 新增 [`FULL_SWITCH_DEMO_SUITE`](../qwen_rua_sdk/tabletop_demo_bench.py#L178-L246) 与 `depends_on_pick` 依赖跳过逻辑，在 [`real_full_switch_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_8b.jsonl) 一次跑完右抓红罐 → 跨左臂抓香蕉 → 切右臂抓圆面包放置（`0/4` 错误，`mean RTT = 1701.9 ms`，`S6` 初抓空爪后第 1 次原地重抓仅 `5898.6 ms` 即抓起圆面包放入篮中）。
- **暴露问题**：
  1. **软质物体阈值误杀**：香蕉实际在第 2 次重试时已被抓在空中（`82.138`），但当时传入 `--held-max 78.0`，被误判未抓牢并触发 `depends_on_pick` 跳过 `S5_place_left_banana`，导致香蕉滞留左手。
  2. **红罐路点偏移**：`S1_pick_right_can` 两次原地重抓均为空爪（`97.72 -> 97.635`）。
  3. **缺少过程视频**：仅有事后单帧照片，不便回顾切换动态过程。

### V7（2026-12-12 01:39–01:45）：软硬阈值调优（`--held-max 90`）+ 自动 MP4 录像 + P50/P95 TTS 统计
- **具体改动**：
  - 将默认 `--held-max` 从 `78.0` 提升至 `90.0`；先跑单步 [`real_banana_fast_place_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_banana_fast_place_8b.jsonl) 将滞留香蕉放入篮中（录制首条 MP4 [`20261212_013923_single_shot.mp4`](../artifacts/runs/videos/20261212_013923_single_shot.mp4)，`140` 帧）。
  - 新增 [`HeadCameraVideoRecorder`](../qwen_rua_sdk/tabletop_demo_bench.py#L1521)（执行模式默认后台录制 `15 fps` 带 HUD MP4）、`--left-item {corn,banana}`、以及 `t_inter_step_ms` / `t_local_sched_ms` / `tts_ms` **P50 / P95** 拆解，跑通 [`real_full_switch_v2_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl)。
- **实测成果**：
  - `5/5` 预期命中、`0/5` 错；`S4` 玉米经 1 次微抬重试抓起入篮，`S6` 圆面包（`81.787 -> 86.386`）受益于 `held-max=90.0` 一次性正常放篮。
  - **Total TTS（全步）P50 = `1561.02 ms` / P95 = `1844.72 ms`**，其中 **云端思考占 `95.4%`**（Mean `1493.34 ms`），**中途本地调度仅占 `4.6%`**（P50 `71.79 ms` / P95 `91.27 ms`）。
  - 录像 [`20261212_014452_full_switch.mp4`](../artifacts/runs/videos/20261212_014452_full_switch.mp4) 完整落盘（`668` 帧，`1280×720`）。
- **暴露问题**：
  - 从 [`head_rgbd_after_full_switch_v2.jpg`](../artifacts/runs/scene_snap/head_rgbd_after_full_switch_v2.jpg) 发现：开启 `--skip-ready-return` 后，左臂放完玉米留在编织篮正上方未撤离，后续对侧手近篮存在**双臂碰撞与相机遮挡风险**；另外红罐路点仍待重标定。

### V8（2026-12-12 01:47–02:01）：双臂防碰撞主动避让守卫、放篮后侧移让位与实机全流程复测
- **具体改动**：
  - 在 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py) 中添加安全常量 `DUAL_ARM_MIN_XY_DIST = 0.24`、`CENTER_ZONE_Y_MARGIN = 0.20`、`SIDE_CLEAR_Y = 0.24`。
  - 实现 [`TabletopExecutor._ensure_other_arm_clear`](../qwen_rua_sdk/tabletop_demo_bench.py#L606)：每次 `pick_*` / `place_*_basket` 运动前检查对侧手臂位置；若进入共享中央区或 XY 间距不足 `0.24 m`，空爪直接回 `tabletop_ready`（`1.5 s`），持物则于安全高度横移至侧方 `±0.24 m`（`1.5 s`）。
  - `--skip-ready-return` 模式下放篮抬升后，不再滞留篮上，用 `1.2 s` 横向侧移到 `y = ±0.24 m, z = 1.12 m`。
- **实机复测结果（[`real_full_switch_v3_guard_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl)，`--left-item banana`）**：
  - **预期技能命中率**：`4/4 (100.0%)`，云端/解析错误 `0/4`，单帧上行均值 `33.26 KB`（25 s 周期较 1 Hz 轮询降低 `6.2×`）。
  - **双臂防碰撞守卫现场触发成功**：`S7_place_right_bread` 执行前检测到左臂停在 `other_y_m = 0.1964`（`< 0.20`）、水平间距 `dist_xy_m = 0.2364 m`（`< 0.24`），立即打印 `[DUAL-ARM GUARD] Retreating astribot_arm_left (y=0.196, dist_xy=0.236m) to avoid collision...` 并于 `1494.31 ms` 内将空爪左臂撤回 `ready_joints`，随后右臂平稳将圆面包放入中央编织篮（`61.576 -> 68.610` 抓起，释放后 `-0.114`）。
  - **故障安全跳过验证**：`S1_pick_right_can`（`97.762`）与 `S4_switch_left_banana`（`96.779`）在 2 次原地微抬重试未中后触发 `[FAILURE-DETECTED]`，安全跳过 `S2`/`S3`/`S5` 并切到 `S6_switch_right_bread` 第 1 次重试抓起圆面包。
  - **TTS 指标（P50 / P95 / Mean）**：
    - `Total TTS (all 4 steps)`：**P50 = `4004.24 ms`**，**P95 = `12759.83 ms`**，Mean = `6337.85 ms`（`S7` 单步云端耗时飙至 `14143.20 ms` 拉高 P95）；
    - `Total TTS (switches only, step>=2)`：**P50 = `4498.23 ms`**，**P95 = `13245.81 ms`**，Mean = `7280.38 ms`；
    - `Cloud Thinking (t_cloud_rtt_ms)`：P50 = `3948.52 ms`，P95 = `12688.31 ms`，Mean = `6278.74 ms`（占总 TTS **99.1%**）；
    - `Mid-Switch Scheduling (t_local_sched_ms)`：P50 = **`55.36 ms`**，P95 = **`71.60 ms`**，Mean = **`58.79 ms`**（仅占总 TTS **0.9%**）。
  - **录像与照片校验**：视频 [`20261212_020014_full_switch.mp4`](../artifacts/runs/videos/20261212_020014_full_switch.mp4) 校验可读（`865` 帧、`15.0 fps`、`1280×720`、`20M`）；事后照片 [`head_rgbd_after_full_switch_v3_guard.jpg`](../artifacts/runs/scene_snap/head_rgbd_after_full_switch_v3_guard.jpg) 确认双臂均干净停于左右两侧、无篮筐遮挡、圆面包已入篮。
- **残余问题**：`pick_right_can` 与 `pick_left_banana` 的示教抓点相对当前桌面摆放位置有轻度偏移，待按 `--record-waypoint` 重标定即可提高抓取一次性命中率；云端接口在夜间仍存在单次长尾抖动（`14.1 s`）。

### V9（2026-12-12 02:06–02:15）：防夹桌布安全 Z 限高 + 本地 OpenCV 视觉 XY 定位与全流程收尾总结
- **具体改动**：
  - 针对前期抓握时偶发夹到桌布的问题，在 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py) 中新增 `GRASP_MIN_Z = 0.825` 与分物体安全底限 `SAFE_GRASP_Z_BY_SKILL`（红罐 `0.865 m`、玉米/香蕉 `0.835 m`、圆面包 `0.825 m`），`PLACE_DROP_Z` 微抬至 `1.01 m`；同时统一改为受底限保护的笛卡尔下探，防止旧低位关节路点绕过高度限制。
  - 新增本地视觉定位 [`detect_tabletop_item_xy`](../qwen_rua_sdk/tabletop_demo_bench.py#L367)（OpenCV HSV + `distanceTransform` + 篮筐椭圆屏蔽掩码）及 8 步 [`FULL_CLEANUP_SUITE`](../qwen_rua_sdk/tabletop_demo_bench.py#L251)（`--run-cleanup-demo`，含篮外空检提前跳过）。
- **V9 实机成果（[`real_v9_cleanup_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_v9_cleanup_8b.jsonl)）**：
  - **零夹桌布、双目标顺利入篮**：`C5` 圆面包（第 1 次微调重抓 `78.308 -> 86.332`）与 `C7` 黄色香蕉（视觉定位 `(0.3108, 0.2382)` **0 次重试一次性命中**，`85.448 -> 85.619`）双双平稳放入中央编织篮（见 [`head_rgbd_after_v9_cleanup.jpg`](../artifacts/runs/scene_snap/head_rgbd_after_v9_cleanup.jpg)）。
  - **双臂避让与故障跳过再次实机触发**：`C6_place_right_bread` 前 `[DUAL-ARM GUARD]` 捕获 `astribot_arm_left`（`y=0.202, dist=0.221 m`），于 `1495.58 ms` 内先撤回 `ready_joints`；`C1` 红罐、`C3` 玉米未抓实后安全跳过 `C2`/`C4`（`6/6` 路由 `100%` 命中、`0/6` 错误）。
  - **TTS 指标（V9 全 6 步）**：`Total TTS` **P50 = `1385.97 ms`** / **P95 = `2757.58 ms`** / Mean = `1661.29 ms`（仅切换 `step>=2` P50 = `1353.26 ms` / P95 = `2835.00 ms`）；云端思考 Mean = `1547.02 ms`（`93.1%`），中途本地调度 P50 = `95.92 ms` / P95 = `156.29 ms` / Mean = `103.70 ms`（`6.2%`）。
  - **录像**：精选录像 [`20261212_020815_cleanup.mp4`](../artifacts/runs/videos/20261212_020815_cleanup.mp4) 校验可读（`892` 帧、`15.0 fps`、`1280×720`、`20M`）。
- **V9b 诊断与收尾修复（[`real_v9b_cleanup_8b.jsonl`](../artifacts/runs/qwen_rua_demo/real_v9b_cleanup_8b.jsonl)）**：
  - 尝试用更陡峭的 5 点仿射（`dx/dv = -1.319 mm/px`）追抓后排红罐/玉米时，实测向桌后过冲至 `x=0.575 m` 并碰倒红罐（`3/3` 路由命中、`0/3` 错误，Total TTS P50 `2198.90 ms` / P95 `2512.05 ms`）。
  - 收尾阶段已将 `HEAD_UV_TO_ROBOT_XY` 恢复为基于 V7/V9 真实抓放命中点的 **4 点高精度仿射矩阵**（拟合残差 `0.16–0.90 cm`，且限制 `rx <= 0.50` 防止过冲），通过 `py_compile` 校验，并清理移除了失败的过冲诊断视频 `20261212_021322_cleanup.mp4`，仅保留 `4` 条经校验的成功实机演示视频。

### V10（2026-12-12 02:39–03:45）：移动底盘 Wi-Fi 链路抖动实测（M0 静止 / M1 ±90° 转向 / M2 ±0.5 m 直线往返 / M3 弱信号拥塞）
- **具体改动**：
  - 按方案 1（保留 `eth0` / WebUI `:5141` 有线兜底，Orin `wlan0` 接入 5 GHz 热点 `荣耀X50` ch149 `5745 MHz` 并强制 `ping -I wlan0` / `curl --interface wlan0`）搭建 [`mobility_jitter/`](../mobility_jitter/MOBILITY_JITTER_SUMMARY.md) 工具链：
    - [`orin_wifi_probe.py`](../mobility_jitter/orin_wifi_probe.py)：5 线程采集 `iw dev wlan0 link` (2 Hz)、多目标 `ping` (5 Hz)、轻量 `https_probe` (0.5 Hz)、`Qwen/Qwen3-VL-8B-Instruct` 端到端请求与 `sudo tegrastats` 功耗。
    - [`run_mobility_phase.py`](../mobility_jitter/run_mobility_phase.py) & [`analyze_mobility_jitter.py`](../mobility_jitter/analyze_mobility_jitter.py)：自动校时（误差 `0.006–0.010 s`）、自动探测 `wlan0` 可达目标（因手机热点与 `10.11.12.0/22` 隔离，自动测 `192.168.194.154` 1 跳网关 + `223.5.5.5` 公网）、并发订阅 ROS `/astribot_chassis/joint_space_states` (5 Hz) 并按静止/移动状态自动切片对比。
    - [`sdk_chassis_rotate.py`](../mobility_jitter/sdk_chassis_rotate.py) & [`sdk_chassis_linear.py`](../mobility_jitter/sdk_chassis_linear.py)：在 `'safe'` 模式下分别提供 `±90°` 防缠线对称转向（先 `15°` 试转）与 250 Hz `set_joints_velocity` 本体系 `±0.50 m` 往返（先 `+0.15 m` 试跑），并清理首轮 `-135°` 缠线中断残留。
- **实测成果（[`summary.md`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/summary.md)，详表见 [`MOBILITY_JITTER_SUMMARY.md`](../mobility_jitter/MOBILITY_JITTER_SUMMARY.md)）**：
  - **M0（60 s 静止基线，2.5 m）**：RSSI P50 `-57.0 dBm`，TX `117.0 / 87.8 Mbps`，1 跳网关 RTT `2.0 / 4.2 / 9.0 ms`（0% 丢包，抖动 P95 `2.8 ms`），HTTPS P50/P95 `216.5 / 266.5 ms`，VLM 8B `6/6`（P50 `2436.1 ms`）。
  - **M1（60 s `±90°` 对称转向，`172` 静止 / `131` 转动帧）**：回正误差 `-0.062°`；RSSI 随朝向出现 `10 dB` 波动（`-60.0 ~ -50.0 dBm`），移动中 1 跳 RTT P95 由 `4.1` 微升至 `4.8 ms`（max `7.8 ms`），VLM 8B `6/6`（P50 `2377.5 ms`）。
  - **M2（90 s `±0.50 m` 直线往返，`125` 静止 / `324` 移动帧）**：回原点距离误差 `0.0228 m`；TX 最低降档至 `58.5 Mbps`，1 跳 Wi-Fi 出现 **`0.89%` 丢包 (`445/449`)**，**移动切片 1 跳 RTT P99 飙至 `105.2 ms`、max `264.0 ms`、相邻抖动 P95 从 `2.8` 暴涨至 `55.3 ms`（`19.8×`）**，轻量 HTTPS P95 翻倍至 **`493.1 ms`**（max `607.5 ms`），VLM 8B `8/8`（P50 `2617.8` / P95 `4149.4 ms`）。
  - **M3（60 s 远端 `-70 dBm` + 2 台手机共存）**：RSSI P50 `-70.0 dBm`，**TX 速率塌缩至 P50 `29.3` / min `6.0 Mbps`**，1 跳 RTT P99 抬升至 `54.4 ms`（max `69.1 ms`），公网上行 P99 飙升至 **`684.2 ms`（max `1298.0 ms`）**，VLM 8B `6/6`（P50 `2088.6 ms`）。
- **发现与启示**：
  - `97 KB` 级别高层 VLM 路由在 M0–M3 共 `26/26`（`100%`）成功，真正敏感的是无线平动瞬间的 `100–264 ms` 长尾尖刺（足以击穿单步高频控制周期），证明双平面架构必须在本地保留 Action Chunking 与超时安全兜底。
  - 开环 250 Hz `set_joints_velocity` 8 段直线往返会累计 `+10.62°` 偏航漂移；后续长距移动若需高航向精度，应接入里程计闭环偏航校正。

### V11（2026-12-12 04:08–04:16）：弱信号 `wlan0` 下跨远端 Agent 横向对照 + 20 步 Phase 1 Shadow 退出门槛
- **具体改动**：
  - 新增 [`remote_agent_bench/`](../remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md)（[`orin_agent_bench.py`](../remote_agent_bench/orin_agent_bench.py) + [`run_remote_agent_bench.py`](../remote_agent_bench/run_remote_agent_bench.py)）：零运动固定 5 张实机 `480px` JPEG（`33.31 KB` JSON 上行）、相同 `_build_system_prompt()` 与 `apply_tabletop_guard()`，将全部请求强制绑定 Orin `wlan0`（弱信号热点 `荣耀X50`），并行 2 Hz 采集 `iw dev wlan0 link` 与 `tegrastats`，横向替换评测 4 个远端 Agent × 20 步标准 Shadow 集（涵盖正常抓放、意图切换、持物保护拦截、B2 盲切消融、多阶段视觉状态与抬头静默）。
- **实测成果（[`summary.md`](../artifacts/runs/remote_agent_bench/weak_signal_m3/summary.md)，`n=901` PHY 样本：RSSI P50 `-65.0 dBm` / min `-91.0 dBm`，TX P50 `58.5 Mbps`，Orin CPU `8.43%` / 功耗 `17097.2 mW`）**：
  - **`Qwen/Qwen3-VL-30B-A3B-Instruct`（MoE）**：`20/20 (100.0%)`、`0` 错误、**PASS**；RTT **P50 `1265.99 ms` / P95 `1299.29 ms` / Mean `1277.99 ms` / Max `1819.67 ms`**（握手 P50 `135.24 ms`，`0/20` 超过 `5 s`），综合表现居首。
  - **`Qwen/Qwen3-VL-8B-Instruct`**：`20/20 (100.0%)`、`0` 错误、**PASS**；RTT P50 `1587.79 ms` / P95 `2975.86 ms` / Mean `1884.17 ms` / Max `5028.93 ms`（握手 P50 `141.53 ms`，`1/20` 超过 `5 s`）。
  - **`Qwen/Qwen3-VL-32B-Instruct`**：`20/20 (100.0%)`、`0` 错误、**PASS**；RTT P50 `6030.87 ms` / P95 `7890.74 ms` / Mean `5928.74 ms` / Max `8483.36 ms`（握手 P50 `383.95 ms`，`14/20` 超过 `5 s`）。
  - **`Qwen/Qwen3-VL-8B-Thinking`**：`19/20 (95.0%)`、`1` 错误（`S16_cleanup_remaining_can` 触发 `45002.13 ms` curl 超时）、**FAIL**；RTT P50 `5377.38 ms` / P95 `31419.70 ms` / Mean `11065.85 ms`，均值生成 `638.2` token（`2309.4` 思考字符），`12/20 > 5 s`、`4/20 > 15 s`。
- **发现与启示**：
  - 证实控制平面在弱信号无线条件下具备 **Model-Agnostic** 通用性；同时发现 **`30B-A3B` MoE** 的 P95 延迟仅为 `8B-Instruct` 的 `43.7%`、`32B-Instruct` 的 `16.5%`，而显式思维链 `Thinking` 模型会导致输出膨胀 `11.8×` 并击穿 `45 s` 超时线，不适合作为高层快切路由器。

### V12（2026-12-12 04:23–04:27）：弱信号 `wlan0` 下 `B1`（1 Hz 公平轮询）vs. `Ours`（事件触发 + 单槽合并）实测对照
- **具体改动**：
  - 新增 [`orin_b1_vs_ours.py`](../remote_agent_bench/orin_b1_vs_ours.py) 与 [`run_b1_vs_ours.py`](../remote_agent_bench/run_b1_vs_ours.py)：零运动下在 Orin `wlan0` 上对 `Qwen/Qwen3-VL-8B-Instruct` 与 `Qwen/Qwen3-VL-30B-A3B-Instruct` 各跑两组 `60 s`（6 事件：`0, 10, 20, 30, 40, 50 s`）对齐窗口对照，统一使用 `480px` JPEG（杜绝未压缩图稻草人）。
- **实测成果（[`summary.md`](../artifacts/runs/remote_agent_bench/b1_vs_ours_weak_signal/summary.md)，`n=495` PHY 样本：RSSI P50 `-65.0 dBm` / min `-91.0 dBm`，TX P50 `58.5 Mbps`，Orin CPU `8.19%` / 功耗 `17128.9 mW`）**：
  - **流量与调用降幅**：`Ours` 在两个模型上均将调用从 `60` 次降至 `6` 次（**`10.0×`**），总上行从 `1964.0 / 1964.2 KB` 降至 `209.88 / 209.90 KB`（**`9.36×`**），均 `0` 错误，远超 GATE-2 第 5 节 `≥ 3×` 门槛。
  - **队列积压、陈旧与乱序消除**：`B1` 并发峰值分别堆积至 `5`（`8B`）和 `3`（`30B-A3B`），产生 `3 / 2` 条跨事件陈旧回复（`stale`）与 `4 / 0` 条乱序回复；`Ours` 峰值并发 `1`、陈旧 `0`、乱序 `0`。
  - **自由文本 OOD 与持物安全对比**：`B1` 出现 `60/60 (100%)` 非规范自由文本（且在 `E4` 持物急停时 `8B` 直接输出让夹爪释放物体的指令），`Ours` 均 `6/6 (100%)` 命中可执行 Skill-ID 并在 `E4` 准确触发 `move_to_home -> right_arm_safe_lift`。
- **发现与启示**：
  - 稀疏（10 s 间隔）短连接请求在手机热点弱信号下会触发 DNS/链路冷唤醒（`dns_ms` 从热连接 `29.3 ms` 抬升至 `396–673 ms`，握手 P50 `862–981 ms` vs. `B1` 热连接 `152 ms`）；后续生产部署若启用 HTTP keep-alive 长连接或本地 DNS 缓存，可进一步压缩这 ~`0.8 s` 稀疏冷启动开销。

### V13（2026-12-12 04:36–04:55）：弱信号 `wlan0` 代理真机闭环 Task 1 诊断与 3 视角升级
- **具体改动**：
  - 新增 [`orin_wlan0_proxy.py`](../remote_agent_bench/orin_wlan0_proxy.py)、[`run_closed_loop_via_wlan0.py`](../remote_agent_bench/run_closed_loop_via_wlan0.py) 与 [`prepare_tabletop_pose.py`](../qwen_rua_sdk/prepare_tabletop_pose.py)，支持通过 Orin `wlan0` 代理实时转发控制机闭环 VLM 流量并 2 Hz 采集 Wi-Fi PHY + `tegrastats`。
  - 针对 V10 底盘移动后车身后移 ~7–8 cm 及早期路点偏高导致的空抓问题，调整 [`tabletop_demo_bench.py`](../qwen_rua_sdk/tabletop_demo_bench.py)：下调 `GRASP_MIN_Z = 0.808`、`PRE_GRASP_ALIGN_Z = 0.95`、`SAFE_GRASP_Z_BY_SKILL`（红罐 `0.842`、玉米 `0.815`、香蕉 `0.818`、圆面包 `0.810`），放宽 `detect_tabletop_item_xy()` 远端 `rx` 至 `0.56 m` 并加入 `+0.040 m` Y 偏移校正，并将 `make_pick_wrist_align_fn` / `make_visual_align_fn` 改为 VLM 报告离散相对方位 enum + 本地 `obj_pos_to_delta_xy()` 确定性换算。
- **实测成果（模型 `Qwen/Qwen3-VL-30B-A3B-Instruct`，均保持 `0` 报错与 `100%` 路由命中）**：
  - **诊断 Run 1（单视角 `36.38 KB`，RSSI P50 `-65.0 dBm` / TX `29.3 Mbps`）**：路由 `2/2 (100%)`、TTS P50 **`3142.80 ms`**（Cloud `3056.49 ms` 占 `97.3%`、Local Sched `65.43 ms` 占 `2.1%`、握手 `806.42 ms`）；因抓手 Z 偏高且 `rx <= 0.50` 不足，玉米/红罐未夹起并安全跳过放篮。
  - **诊断 Run 2（3 视角 `head + left_wrist + right_wrist` / `73.59 KB`，RSSI P50 `-64.0 dBm` / TX `58.5 Mbps`）**：路由 `2/2 (100%)`、`num_views = 3`、TTS P50 **`3122.31 ms`**（Cloud `2928.15 ms` 占 `93.8%`、Local Sched `169.03 ms` 占 `5.4%`）；调优 Y 补偿后（[`real_v13_task1_30b_a3b_3cam_wlan0.jsonl`](../artifacts/runs/qwen_rua_demo/real_v13_task1_30b_a3b_3cam_wlan0.jsonl)），第 3 次尝试（`73.59 KB`、RSSI P50 `-64.0 dBm`）路由仍 `2/2 (100%)`（TTS P50 **`3122.31 ms`**, Cloud P50 **`2928.15 ms`**），但物理实抓依然空爪，需白天人工复核桌面相对车身距离与玉米/红罐标定坐标。
- **发现与清理**：按实验约定保留所有 JSONL/照片/JSON 汇总记录，移除 3 条未成功抓取的诊断期 `.mp4` 录像以保持仓库轻量。

### V14（2026-12-12 05:02–05:29）：强信号（`-54 dBm`, `TX 234 Mbps`）无线对照组补全（V11+V12+3 视角 Shadow，0 运动）
- **具体改动**：
  - 将手机热点移回近端强信号位（`荣耀X50`, `5745 MHz`, RSSI P50 **`-54.0` 至 `-53.5 dBm`**, TX P50 **`234.0 Mbps`**, RX P50 **`351.0 Mbps`**）；在 [`run_closed_loop_via_wlan0.py`](../remote_agent_bench/run_closed_loop_via_wlan0.py) 中新增 `--mode shadow` 零运动支持，保证全程 `0` 机械臂动作。
  - 整理完整强弱对照分析报告 [`STRONG_VS_WEAK_SUMMARY.md`](../remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md)。
- **实测成果**：
  - **V11-Strong（[`strong_signal_m3/summary.json`](../artifacts/runs/remote_agent_bench/strong_signal_m3/summary.json)，`n=1475` 样本，CPU `8.32%` / 功耗 `17117.8 mW`）**：`8B-Instruct`（`20/20`, RTT P50 `2218.97 ms`, 握手 `173.87 ms`, `0` err, **PASS**）、`30B-A3B`（`20/20`, RTT P50 **`1888.67 ms`**, 握手 `169.55 ms`, `0` err, **PASS**）、`32B-Instruct`（`20/20`, RTT P50 `4705.88 ms`, **PASS**）；`8B-Thinking` 在 `-54 dBm` 强信号下仍超时 `2` 次（`45001 ms`, `18/20`, `703.7` tok, **FAIL**），确证推理链延迟瓶颈在云端生成而非无线信道。
  - **V12-Strong（[`b1_vs_ours_strong_signal/summary.json`](../artifacts/runs/remote_agent_bench/b1_vs_ours_strong_signal/summary.json)，`n=496` 样本，RSSI P50 `-53.5 dBm`, TX `234.0 Mbps`）**：即便在强信号下，`B1` 1 Hz 周期轮询仍累积 `peak_inflight=3`、产生 `4/2` 条陈旧回复与 `1/2` 条乱序回复、且 `100%` OOD；`Ours` 在双模型上均实现 **`10.0×` 调用降幅**（`60 -> 6`）、**`9.28×` 流量降幅**（`1964 -> 211.7 KB`）、`0` 错误、`0` 陈旧、`0` 乱序、`6/6 (100%)` 命中（**PASS**）。
  - **V14-3Cam-Shadow-Strong（[`strong_signal_3cam_shadow`](../artifacts/runs/remote_agent_bench/strong_signal_3cam_shadow/)，实时 3 视角 `head + left_wrist + right_wrist` ~`70.6 KB`、`6` 步含 `T3_ours_guarded -> right_arm_safe_lift`）**：`30B-A3B`、`8B-Instruct`、`32B-Instruct` 全部 **`6/6 (100%)` 命中、0 错误**；TTS P50 / P95 分别为 **`1859.85 / 2616.77 ms`**（`30B-A3B`）、`2239.80 / 3309.36 ms`（`8B`）、`5897.19 / 8412.97 ms`（`32B`），Local Sched P50 稳定在 `142.55–146.68 ms`（占比仅 `2.3–7.4%`）。相比弱信号 3 视角（`3122.31 ms`），强信号令 `30B-A3B` 三视角决策提速 **`40.4%`**。

---

## 数据流图（待定型后补充）

> 说明：按当前开发约定，系统链路与避让/重标定方案最终定型后再补充正式端到端数据流图（Mermaid / 架构框图），当前阶段暂保留此占位节。
