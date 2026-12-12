# astribot_s1_deploy — Astribot S1 × Qwen VLM 多技能闭环切换实验仓

> 本仓库整理并归档 **Astribot S1 双臂机器人** 结合 **Qwen VLM 云端高层路由 + 本地快平面闭环控制** 的全部工程代码、调优经验、实验日志、现场图/视频产物，以及面向**人类研究者**与 **AI Agent** 的双套协作规范文档。

---

## 一、精选成功视频与核心结论速览

### 精选成功视频（已校验，可直接演示）

| 版本 | MP4 录像 | 规格 | 核心验证内容 |
| :--- | :--- | :---: | :--- |
| **V9 综合收篮** | [`artifacts/runs/videos/20261212_020815_cleanup.mp4`](artifacts/runs/videos/20261212_020815_cleanup.mp4) | `1280×720` · `15 fps` · `892` 帧 (`20M`) | **零夹桌布**（`GRASP_MIN_Z=0.825`）+ 本地视觉 XY（香蕉 `0` 重试抓起）+ `[DUAL-ARM GUARD]` 避让，圆面包与香蕉双入篮 |
| **V8 双臂防碰撞** | [`artifacts/runs/videos/20261212_020014_full_switch.mp4`](artifacts/runs/videos/20261212_020014_full_switch.mp4) | `1280×720` · `15 fps` · `865` 帧 (`20M`) | 实机触发 `[DUAL-ARM GUARD]` 撤回左臂后右臂放圆面包入篮，双臂安全分开停放 |
| **V7 全流程切换** | [`artifacts/runs/videos/20261212_014452_full_switch.mp4`](artifacts/runs/videos/20261212_014452_full_switch.mp4) | `1280×720` · `15 fps` · `668` 帧 (`15M`) | `5/5` 命中：玉米（1 次原地重抓）+ 圆面包双入篮，Total TTS **P50 `1561.02 ms` / P95 `1844.72 ms`** |
| **V7 单步香蕉** | [`artifacts/runs/videos/20261212_013923_single_shot.mp4`](artifacts/runs/videos/20261212_013923_single_shot.mp4) | `1280×720` · `15 fps` · `140` 帧 (`3.0M`) | `--held-max 90.0` 修复软质毛绒误判后，左臂滞留香蕉顺利放入编织篮 |

1. **核心目标**：在保留 Astribot S1 原生 `'safe'` 安全模式的前提下，实现跨左右双臂的多技能连续切换（抓取 → 放置 → 跨臂切换 → 原地故障恢复 → 双臂防碰撞让位 → 防夹桌布安全抓取），并精确度量多技能切换的 **TTS（Time-To-Switch）P50 / P95** 构成（云端思考 vs 中途本地调度）。
2. **V9 最新验证（`real_v9_cleanup_8b.jsonl`）**：`6/6 (100.0%)` 技能路由命中、`0/6` 错误，Total TTS **P50 = `1385.97 ms` / P95 = `2757.58 ms`**，云端思考 Mean `1547.02 ms`（`93.1%`），中途本地调度 Mean `103.70 ms`（`6.2%`，P50 `95.92 ms` / P95 `156.29 ms`）；收尾阶段已还原并锁定基于真实命中点的 4 点桌面仿射矩阵（`rx <= 0.50`）。
3. **V11–V14 强信号 (`-54 dBm`) vs. 弱信号 (`-65 dBm`) 完整无线对照组（[`remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md`](remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md)）**：
   - **V11 跨模型（[`REMOTE_AGENT_BENCH_SUMMARY.md`](remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md)）**：同一 Orin `wlan0` + `480px` 单图（`~33.5 KB`）20 步 Shadow 下，3 个非思考 `Instruct` 模型（`8B`、`30B-A3B`、`32B`）在弱/强信号下均以 **`20/20 (100%)`、`0` 错误**通过 GATE-2；`30B-A3B` MoE 最优（弱信号 P50/P95 `1265.99 / 1299.29 ms`，强信号 P50 `1888.67 ms`）；而 `8B-Thinking` 即使切至 `-54 dBm / 234 Mbps` 强信号仍触发 `2` 次 `45 s` 超时（`18/20`, **FAIL**），证明瓶颈在云端推理膨胀（`~704` token）。
   - **V12 受控 `B1 vs. Ours`（[`B1_VS_OURS_SUMMARY.md`](remote_agent_bench/B1_VS_OURS_SUMMARY.md)）**：即便在 `-53.5 dBm / 234 Mbps` 强信号下，1 Hz 轮询 `B1` 仍出现并发堆积（`max_inflight=3–5`）、跨事件陈旧回复（`2–4` 条）、乱序（`1–4` 条）及 `100%` OOD；`Ours` 在弱/强两工况下均实现 **`10.0×` 调用降幅**（`60 -> 6`）、**`9.28–9.36×` 上行压缩**（`1964 -> 209.9–211.7 KB`）、`0` 错误/`0` 陈旧/`0` 乱序与 **`6/6 (100%)`** 规范命中（**PASS**）。
   - **V13–V14 实时 3 视角（`head + left_wrist + right_wrist`, ~`71 KB`）**：强信号（`-53.5 dBm / 234 Mbps`）下 `30B-A3B`、`8B`、`32B` 全部 **`6/6 (100%)` 命中、0 错误**，其中 `30B-A3B` 3 视角 TTS P50 **`1859.85 ms`**（Local Sched P50 `142.55 ms` 占 `7.4%`），较弱信号同配置（`3122.31 ms`）提速 **`40.4%`**。
4. **V10 移动底盘 Wi-Fi 抖动实测（[`mobility_jitter/MOBILITY_JITTER_SUMMARY.md`](mobility_jitter/MOBILITY_JITTER_SUMMARY.md)）**：完成方案 1 下 `M0`（静止基线）→ `M1`（`±90°` 转向）→ `M2`（`±0.50 m` 直线往返）→ `M3`（`-70 dBm` 弱信号+多机共存）4 路同步采集；实测 M2 平动切片 1 跳 Wi-Fi 抖动 P95 从 `2.8 ms` 飙升至 **`55.3 ms`**（RTT max `264.0 ms`、丢包 `0.89%`）、HTTPS P95 翻倍至 **`493.1 ms`**，M3 弱信号 TX 速率跌至 `29.3 / 6.0 Mbps`、公网 P99 飙至 `684.2 ms`，而 `Qwen3-VL-8B` 26/26（`100%`）稳定返回（`2.1–4.1 s`）。
5. **V7 / V8 参考基线**：
   - **V7（[`real_full_switch_v2_8b.jsonl`](artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl)）**：`5/5 (100.0%)`，Total TTS P50 = `1561.02 ms` / P95 = `1844.72 ms`（云端思考 95.4%，本地调度 P50 `71.79 ms` / P95 `91.27 ms` 仅占 4.6%）。
   - **V8（[`real_full_switch_v3_guard_8b.jsonl`](artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl)）**：`4/4 (100.0%)`，首次实机验证 `[DUAL-ARM GUARD]` 避让；中途本地调度 P50 `55.36 ms` / P95 `71.60 ms`（0.9%），受单步云端 `14.14 s` 长尾影响 P95 TTS 为 `12759.83 ms`。

---

## 二、文件结构与目录职责

| 路径 | 面向读者 | 目标与职责说明 |
| :--- | :--- | :--- |
| [`docs/COMPLETE_EXPERIMENTS_SUMMARY.md`](docs/COMPLETE_EXPERIMENTS_SUMMARY.md) | **全员必读** | **全部实验一站式总报告（V0 → V14）：实验内容、全量实测数值与系统/无线/安全性深度分析** |
| [`README.md`](README.md) | **给人看** | 仓库总览、文件导航、环境部署与快速复现命令手册 |
| [`AGENTS.md`](AGENTS.md) | **给 Agent 看** | 硬件/网络拓扑、安全红线、关键代码入口与“每次实验必更新文档+代码”强制规范 |
| [`docs/EXPERIMENT_TIMELINE.md`](docs/EXPERIMENT_TIMELINE.md) | 人 / Agent | 从 V0 到 V14 的完整时间线：每次具体改了什么、真实数据对比及每版暴露的问题 |
| [`qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md`](qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md) | 人 / Agent | 多技能切换、快平面恢复、TTS P50/P95 拆解与双臂防碰撞专项总结 |
| [`mobility_jitter/MOBILITY_JITTER_SUMMARY.md`](mobility_jitter/MOBILITY_JITTER_SUMMARY.md) | 人 / Agent | V10 移动底盘 Wi-Fi 抖动（M0–M3）架构说明、踩坑复盘与全工况指标总表 |
| [`remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md`](remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md) | 人 / Agent | **V11–V14 强信号 (`-54 dBm`) vs. 弱信号 (`-65 dBm`) × 多远端 Agent × `B1 / Ours` × 3 视角总对照** |
| [`remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md`](remote_agent_bench/REMOTE_AGENT_BENCH_SUMMARY.md) | 人 / Agent | V11 弱/强信号 `wlan0` 跨远端 Agent 横向对照与 20 步 Shadow 门槛总结 |
| [`remote_agent_bench/B1_VS_OURS_SUMMARY.md`](remote_agent_bench/B1_VS_OURS_SUMMARY.md) | 人 / Agent | V12 弱/强信号 `wlan0` `B1` (1 Hz 公平轮询) vs. `Ours` 60 s 对照总结 |
| [`remote_agent_bench/`](remote_agent_bench/) | 远端 Agent 基准 | V11 跨模型基准、V12 `B1 vs. Ours` 套件，以及 V13/V14 Orin `wlan0` 闭环/Shadow 代理 (`orin_wlan0_proxy.py` / `run_closed_loop_via_wlan0.py`) |
| [`mobility_jitter/`](mobility_jitter/) | 移动采集套件 | `orin_wifi_probe.py`（Orin 5 线程探测）、`run_mobility_phase.py`（ROS+Orin 同步编排）、`analyze_mobility_jitter.py`（切片统计）与 `'safe'` 底盘自动控制脚本（`sdk_chassis_rotate.py` / `sdk_chassis_linear.py`） |
| [`qwen_rua_sdk/tabletop_demo_bench.py`](qwen_rua_sdk/tabletop_demo_bench.py) | 核心代码 | 桌面多技能闭环主程序（快平面调度、本地抓握重抓、依赖跳过、MP4 录像、TTS P50/P95、双臂防碰撞守卫） |
| [`qwen_rua_sdk/sdk_primitives.py`](qwen_rua_sdk/sdk_primitives.py) | 核心代码 | Astribot S1 安全原语封装、工作空间限幅、只读 ROS 快照与 `is_object_held` 判定 |
| [`qwen_rua_sdk/qwen_rua_runner.py`](qwen_rua_sdk/qwen_rua_runner.py) | 核心代码 | 早期 Qwen RUA → SDK 运动原语执行器与 Shadow 路由基线脚本 |
| [`qwen_rua_sdk/arm_teach_mode.py`](qwen_rua_sdk/arm_teach_mode.py) | 工具脚本 | 双臂零力示教工具（250 Hz `torque=0` + 安全限位） |
| [`qwen_rua_sdk/tabletop_waypoints.json`](qwen_rua_sdk/tabletop_waypoints.json) | 标定数据 | 实机示教录制的桌面抓取/放置/ready 关节与笛卡尔路点 |
| [`qwen_rua_sdk/env_qwen_sdk.sh`](qwen_rua_sdk/env_qwen_sdk.sh) | 环境脚本 | 一键激活 ROS1 Noetic、`.venv`、`ROS_MASTER_URI` 与 `.env` 中的 VLM 凭据 |
| [`start_s1_all.sh`](start_s1_all.sh) | **联合运维脚本** | **一键合并拉起 `192.168.0.10:5141` Web 服务 + Orin (`192.168.0.11`) 相机驱动，支持 `--open` / `--diagnose-video` / `--view` / `--restart-camera` / `--status`** |
| [`start_s1_web.sh`](start_s1_web.sh) | 运维脚本 | 单独配置直连网卡并拉起 `192.168.0.10:5141` S1 Web 服务 |
| [`start_s1_camera.sh`](start_s1_camera.sh) | 运维脚本 | 单独启动并守护 Orin (`192.168.0.11`) 头部/腕部压缩相机推流 |
| [`test_cloud_vlm_api.py`](test_cloud_vlm_api.py) | 基准脚本 | 直连云端 OpenAI 兼容 VLM 接口做实机相机图 10 次 RTT 基准测试 |
| [`audit_gate2_jsonl.py`](audit_gate2_jsonl.py) | 审计工具 | 只读校验 Gate-2 JSONL 日志完整性与 SHA-256 摘要 |
| [`artifacts/runs/`](artifacts/runs/) | 实验产物 | 全部实验 JSONL 日志（`qwen_rua_demo/`、`qwen_rua_shadow/`、`mobility_jitter/`）、现场拍照（`scene_snap/`）与 MP4 录像（`videos/`） |
| [`.env.example`](.env.example) / [`.gitignore`](.gitignore) | 仓库安全 | VLM 凭据模板与密钥隔离规则（真实 `.env` 已被严格忽略，禁止入库） |

---

## 三、快速复现指南

### 1. 环境准备（仅需首次或重启后执行）
```bash
# 1) 一键联合启动机器人 Web 服务 + Orin 相机驱动（推荐）
bash start_s1_all.sh --open
# 常用辅助参数：bash start_s1_all.sh --status | --diagnose-video | --restart-camera | --no-camera | --view
# 或分别执行：bash start_s1_web.sh && bash start_s1_camera.sh

# 2) 配置 API 密钥（切勿提交 .env）
cp .env.example .env
# 编辑 .env 填入真实 VLM_API_KEY

# 3) 激活环境（Python 3.8.10 .venv + ROS1 + astribot_sdk + .env）
source qwen_rua_sdk/env_qwen_sdk.sh
```

### 2. 0 动作 Shadow 验证 / 路点录点
```bash
# 只读录制某个抓握/放置路点（如重标定右臂红罐）
python qwen_rua_sdk/tabletop_demo_bench.py --record-waypoint pick_right_can

# Shadow 模式干跑基准（不动真机）
VLM_MODEL="Qwen/Qwen3-VL-8B-Instruct" python qwen_rua_sdk/tabletop_demo_bench.py --mode shadow --run-suite
```

### 3. 实机 7 步跨臂全流程切换（含自动 MP4 录像与 TTS 统计）
```bash
VLM_MODEL="Qwen/Qwen3-VL-8B-Instruct" python qwen_rua_sdk/tabletop_demo_bench.py \
  --mode execute --confirm-real-robot --run-full-switch-demo --left-item corn \
  --fast-local-align --single-view --skip-ready-return \
  --cam-topic /astribot_camera/head_rgbd/color_compress/compressed \
  --vlm-width 480 --timeout 15 --held-min 10.0 --held-max 90.0 --max-grasp-retries 2 \
  --snapshot-out artifacts/runs/scene_snap/head_rgbd_after_full_switch.jpg \
  --out artifacts/runs/qwen_rua_demo/real_full_switch_8b.jsonl
```

### 4. 移动工况 Wi-Fi 抖动 4 路同步采集（V10）
```bash
# 在同一目录下分阶段采集 M0/M3（静止/弱信号 60s），自动校时 + 合并底盘 ROS 并生成 summary.md
OUT_DIR=artifacts/runs/mobility_jitter/run_scheme1_honorx50
python mobility_jitter/run_mobility_phase.py --phase M0 --duration 60 --out-dir "$OUT_DIR"

# （可选）先做 15° 试转 / 0.15 m 试行，再并发执行 M1 (±90° 转向) 或 M2 (±0.5 m 直线往返)
printf "yes\n" | python mobility_jitter/sdk_chassis_rotate.py --mode trial15 --confirm-real-robot
printf "yes\n" | python mobility_jitter/sdk_chassis_linear.py --mode trial_lin15 --confirm-real-robot

# 离线重算汇总表
python mobility_jitter/analyze_mobility_jitter.py --run-dir "$OUT_DIR"
```

---

## 四、系统数据流图（占位）

> **当前状态（占位）**：由于双臂防碰撞避让与红罐路点重标定仍在迭代中，系统控制架构与最终多模态闭环方案定型后，再于此处补充正式的数据流图（Mermaid / 架构图）；当前阶段各版链路变化见 [`docs/EXPERIMENT_TIMELINE.md`](docs/EXPERIMENT_TIMELINE.md)。

---

## 五、推荐阅读顺序
1. **人类协作者**：建议优先通读全量总结 [`docs/COMPLETE_EXPERIMENTS_SUMMARY.md`](docs/COMPLETE_EXPERIMENTS_SUMMARY.md)（包含 V0–V14 所有内容、结果与分析）→ 按需查阅 [`docs/EXPERIMENT_TIMELINE.md`](docs/EXPERIMENT_TIMELINE.md)（演进细节）、[`remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md`](remote_agent_bench/STRONG_VS_WEAK_SUMMARY.md)（强弱信号无线对照）、[`qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md`](qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md)（双臂切换与 TTS）及 [`mobility_jitter/MOBILITY_JITTER_SUMMARY.md`](mobility_jitter/MOBILITY_JITTER_SUMMARY.md)（底盘 Wi-Fi 抖动）。
2. **AI Agent 协作者**：务必优先读取 [`AGENTS.md`](AGENTS.md)，严格遵守安全红线与每次实验后的文档/代码同步更新协议。
