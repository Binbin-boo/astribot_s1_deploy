# AGENTS.md — AI Agent 协作上下文、安全红线与实验更新规范

> 本文件专为接入本仓库 (`astribot_s1_deploy`) 的 AI Coding / Robot Control Agent 编写。开始任何编码、实机调试或文档任务前，必须先完整阅读并严格遵守本规范。

---

## 一、物理硬件与网络拓扑

| 节点 | IP / 端口 | 关键配置 / 运行服务 |
| :--- | :--- | :--- |
| **本地控制机 (`PC260724010`)** | `192.168.0.67/24`（机器人直连网卡 `enx00e04c2b2158`）<br>`10.11.12.108/22`（实验室 LAN `enp5s0`） | Ubuntu 20.04，RTX 3090 (24 GiB)，CUDA 12.8<br>Python 环境：`/home/astribot/core-wam/.venv/bin/python` (`3.8.10`)<br>ROS：`ROS_MASTER_URI=http://192.168.0.10:11311` |
| **机器人主控 (`x86`)** | `192.168.0.10:5141` | `roscore`、`system_monitor.py`、`web_server_main.py`、`web_control_client.py`<br>`astribot_sdk` (`develop-bab05819` / `ros2_v1.0.5`) |
| **机载视觉单元 (`Orin`)** | `192.168.0.11` | Jetson AGX Orin Developer Kit（12 ARM cores, 61 GiB, L4T R35.6.0）<br>`astribot_camera_main`、`astribot_camera_sub`<br>压缩图像话题：`/astribot_camera/{head_rgbd,left_wrist_rgbd,right_wrist_rgbd,torso_rgbd,head_stereo}/color_compress/compressed` |
| **云端 VLM 接口** | `https://api.siliconflow.cn/v1` | 当前稳定模型：`Qwen/Qwen3-VL-8B-Instruct`（`1.2–3.3 s`）；`32B` 模型在并发时段易出现 `15–45 s` 超时与偶发 HTTP 500 |

环境变量激活（**任何实机命令前必跑**）：
```bash
source /home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/env_qwen_sdk.sh
```

---

## 二、安全红线（不可违反）

1. **绝不切换出 `'safe'` 安全模式**：连接后必须保持 `Robot mode is 'safe'`。
2. **绝不关闭 Orin 相机驱动**：`192.168.0.11` 上的相机节点默认保持常驻推流，排查问题时只读检查，不要停掉驱动。
3. **绝不泄露或提交密钥**：
   - 严禁在任何终端打印、写入 Markdown、硬编码或 `git add` 真实的 `VLM_API_KEY` 与 `.env`。
   - 提交前必须确认 `.gitignore` 生效且 `git grep -E "pk-[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}"` 无命中。
4. **实机执行必须显式授权与确认**：
   - `tabletop_demo_bench.py` 在真实机械臂执行必须同时传 `--mode execute --confirm-real-robot`；只测路由与延迟优先用 `--mode shadow`。
   - 无用户明确指令，**严禁擅自下发实机运动**。
5. **严禁破坏或绕过双臂防碰撞与空间限幅保护**：
   - 笛卡尔安全边界：`TABLETOP_X_BOUNDS=(0.20, 0.58)`、`TABLETOP_Y_BOUNDS=(-0.45, 0.45)`、`TABLETOP_Z_BOUNDS=(0.78, 1.25)`、`CLEARANCE_Z=1.12`、`PLACE_DROP_Z=1.00`。
   - 双臂防碰撞常量：`DUAL_ARM_MIN_XY_DIST=0.24`、`CENTER_ZONE_Y_MARGIN=0.20`、`SIDE_CLEAR_Y=0.24`，任何 `pick_*` / `place_*_basket` 运动前必须调用 `TabletopExecutor._ensure_other_arm_clear(...)`。
6. **禁止恢复 VLM 输出原始 `[dx, dy]` 坐标**：对齐阶段只允许离散方向词并在本地映射限幅增量，禁止放开任意原始数值偏移。

---

## 三、核心代码入口与当前默认策略

- **主闭环脚本**：`qwen_rua_sdk/tabletop_demo_bench.py`
  - **推荐快平面参数**：`VLM_MODEL="Qwen/Qwen3-VL-8B-Instruct"` + `--fast-local-align --single-view --skip-ready-return --cam-topic /astribot_camera/head_rgbd/color_compress/compressed --vlm-width 480 --timeout 15 --held-min 10.0 --held-max 90.0 --max-grasp-retries 2`
  - **重要默认行为**：
    - `--held-max` 默认 **`90.0`**（空爪实测 `93.5–97.8`，软毛绒香蕉 `79.7–85.7`，圆面包 `60.3–86.4`，硬玉米 `65.6–72.3`，红罐 `~45.2`）。
    - `--record-video` 在 `--mode execute` 下**默认自动开启**（后台 `HeadCameraVideoRecorder`，`15.0 fps`、`1280×720` `.mp4` 写入 `artifacts/runs/videos/`）。
    - `--left-item` 默认 `"corn"`（可选 `"banana"`），用于自适应 `FULL_SWITCH_DEMO_SUITE` 中 `S4/S5` 左侧物体提示词与期望技能。
    - 指标输出自动包含 `t_inter_step_ms`、`t_local_sched_ms`、`tts_ms`（等价 `switch_gap_ms`）以及 **P50 / P95 / mean / min / max** 拆解。
- **路点标定**：`qwen_rua_sdk/tabletop_waypoints.json`（只读记录新点位：`python qwen_rua_sdk/tabletop_demo_bench.py --record-waypoint <name>`）。
- **其他模块**：
  - `qwen_rua_sdk/sdk_primitives.py`：提供 `is_object_held` 与原子技能定义。
  - `qwen_rua_sdk/qwen_rua_runner.py` / `qwen_rua_sdk/arm_teach_mode.py`：早期 runner 与零力示教辅助工具。
  - `mobility_jitter/`：V10 移动底盘 Wi-Fi 抖动 4 路同步采集工具链（`orin_wifi_probe.py`、`run_mobility_phase.py`、`analyze_mobility_jitter.py`、`sdk_chassis_rotate.py`、`sdk_chassis_linear.py`）；其中底盘运动脚本必须保持 `'safe'` 模式、`--confirm-real-robot` 显式确认与 `[-0.50, +0.50] m` / 对称 `±90°` 防缠线限幅，详见 `mobility_jitter/MOBILITY_JITTER_SUMMARY.md`。
  - `remote_agent_bench/`：V11–V14 无线基准与强弱信号对照套件（`orin_agent_bench.py`、`run_remote_agent_bench.py`、`orin_b1_vs_ours.py`、`run_b1_vs_ours.py`、`orin_wlan0_proxy.py`、`run_closed_loop_via_wlan0.py`、`REMOTE_AGENT_BENCH_SUMMARY.md`、`B1_VS_OURS_SUMMARY.md`、`STRONG_VS_WEAK_SUMMARY.md`）。
  - `test_cloud_vlm_api.py` / `audit_gate2_jsonl.py`：纯云端 RTT 基准测试与 JSONL 只读审计。

---

## 四、每次做完实验的强制闭环更新协议（必做！）

每当你（Agent）完成一次代码改动或实机/Shadow 实验后，**必须严格按以下 5 步收尾，缺一不可**：

1. **代码语法与只读校验**：
   - 运行 `/home/astribot/core-wam/.venv/bin/python -m py_compile qwen_rua_sdk/tabletop_demo_bench.py`（及修改过的 `.py` 文件），确保 exit code 0。
   - 若生成了 `.mp4` 视频或 `.jpg` 拍照，实际用 OpenCV `cv2.VideoCapture` 校验帧数/尺寸并用图像读取工具人工核验画面。
2. **实验产物规范落盘**：
   - JSONL 日志：`artifacts/runs/qwen_rua_demo/<run_name>.jsonl`
   - 事后快照：`artifacts/runs/scene_snap/<snap_name>.jpg`
   - 录像文件：`artifacts/runs/videos/<timestamp>_<tag>.mp4`
3. **更新实验时间线 [`docs/EXPERIMENT_TIMELINE.md`](docs/EXPERIMENT_TIMELINE.md)**：
   - 按版本顺序追加新节点（如 `V9`、`V10`...），写明：**时间戳、具体代码/参数改动、实测指标（直接摘自日志 stdout/JSONL，禁止估测或外推）、新发现的问题或残余风险**。
4. **同步更新总结与总览文档**：
   - 更新 [`qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md`](qwen_rua_sdk/MULTI_SKILL_SWITCH_SUMMARY.md) 中的最新指标表（尤其 P50/P95 TTS、思考 vs 调度占比、故障恢复与产物链接）。
   - 同步刷新 [`README.md`](README.md) 首页的核心指标速览与数据流图状态（若架构定型，再行绘制数据流图）。
5. **Git 安全自检与提交推送**：
   - 检查 `git status`，确保 `.env` 未被跟踪、无敏感密钥泄露，再提交规范 commit message 并推送到私有仓库 `origin main` (`Binbin-boo/astribot_s1_deploy`)。
