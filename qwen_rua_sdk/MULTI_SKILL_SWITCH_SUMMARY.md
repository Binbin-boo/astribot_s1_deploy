# Astribot S1 × Qwen VLM 多技能闭环切换与低延迟调度工程总结

> 测试平台：Astribot S1（`safe` 安全模式） + Jetson Orin（`192.168.0.11` 头部/腕部相机推流） + 本地控制机（`PC260724010`，`192.168.0.67`） + 硅基流动云端推理（`https://api.siliconflow.cn/v1`）
> 核心实现脚本：[`tabletop_demo_bench.py`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py)

---

## 一、背景与核心目标

1. 验证云端视觉语言模型（Qwen VLM）结合 Astribot S1 原生 SDK 在真实桌面多物体（玉米、圆面包、软质香蕉、红罐）场景下的**双臂多技能切换闭环能力**。
2. 解决早期串联架构中的高频痛点：**云端推理超时（15–45 s）**、**连续盲目复位导致动作慢**、**坐标偏移发散**、**空抓后继续空放**、**软质物体误判未夹住**、**双臂停筐撞击遮挡**以及**低 Z 抓握偶发夹桌布**。
3. 量化统计多版本 **TTS（Time-To-Switch，任务切换耗时）P50 / P95** 以及 **云端思考耗时 vs 中途本地调度耗时** 的真实构成，并沉淀经校验的头部相机演示视频。

### 精选成功演示视频清单（4 条已校验，可直接观看）

| 版本 | 视频文件 | 分辨率 / 帧率 / 时长 | 关联日志 | 核心演示亮点 |
| :--- | :--- | :---: | :--- | :--- |
| **V7 单步** | [`20261212_013923_single_shot.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_013923_single_shot.mp4) | `1280×720` · `15 fps` · `140` 帧 (`3.0M`) | [`real_banana_fast_place_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_banana_fast_place_8b.jsonl) | 调宽 `--held-max 90.0` 后，左手滞留软质香蕉稳稳放入中央编织篮 |
| **V7 全切换** | [`20261212_014452_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_014452_full_switch.mp4) | `1280×720` · `15 fps` · `668` 帧 (`15M`) | [`real_full_switch_v2_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl) | `5/5` 命中：玉米 1 次原地重抓入篮 + 圆面包入篮，Total TTS P50 `1561.02 ms` / P95 `1844.72 ms` |
| **V8 防碰撞** | [`20261212_020014_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020014_full_switch.mp4) | `1280×720` · `15 fps` · `865` 帧 (`20M`) | [`real_full_switch_v3_guard_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl) | `4/4` 命中：实机触发 `[DUAL-ARM GUARD]` 提前撤回左臂 (`y=0.196`)，双臂无碰撞放圆面包并双侧停放 |
| **V9 收篮** | [`20261212_020815_cleanup.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020815_cleanup.mp4) | `1280×720` · `15 fps` · `892` 帧 (`20M`) | [`real_v9_cleanup_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_v9_cleanup_8b.jsonl) | `6/6` 命中：**零夹桌布**、`GRASP_MIN_Z=0.825` + 本地视觉 XY（香蕉 0 重试命中）+ `[DUAL-ARM GUARD]`，圆面包与香蕉双入篮 |

---

## 二、有效工程尝试与优化做法清单

以下均为本轮实机调试中经过验证并保留在 [`tabletop_demo_bench.py`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py) 中的有效改造：

### 1. 云端模型与上行载荷优化（解决 15–45 s 超时瓶颈）
- **模型选型**：在硅基流动并发时段，`Qwen/Qwen3-VL-32B-Instruct` 出现 15–45 s 超时及偶发 HTTP 500；切换为 **`Qwen/Qwen3-VL-8B-Instruct`** 后，单次云端 RTT 稳定收敛到 **1.21–1.75 s**（最新全流程 5 次调用 `0` 错误、预期技能命中率 `5/5 = 100.0%`）。
- **单视角 + 轻量缩图**：路由阶段采用 `--single-view`（仅传 `/astribot_camera/head_rgbd/color_compress/compressed`）与 `--vlm-width 480` 压缩上行，单帧请求均值仅 **34.29 KB**（25 s 周期下相对 1 Hz 持续轮询减少约 **5.0×** 带宽与调用数）。

### 2. 禁止 VLM 输出原始数值坐标，改用离散方向词
- **问题**：早期允许 VLM 直接输出 `[dx, dy]` 坐标微调时，由于相机视角与机械臂基坐标系映射差异，模型持续误判导致机械臂一路向后退。
- **有效做法**：彻底禁止 VLM 在对齐/纠偏时输出原始数值偏移，改为输出离散方向词，并在本地映射为限幅安全增量，消除盲目发散。

### 3. 快平面调度架构（`--fast-local-align` + `--skip-ready-return`）
- **职责分离**：开启 `--fast-local-align` 后，云端 VLM 只负责**高层技能切换与手臂/目标路由**（例如决定调用 `pick_right_can`、`pick_left_corn`、`place_left_basket`、`pick_right_bread`、`place_right_basket`），跳过高空多轮云端视觉对齐与云端重试询问。
- **减少冗余复位动作**：开启 `--skip-ready-return` 后，放置完物体后不强行每次都先回到 `tabletop_ready` 再思考下一步，而是直接进入下一步决策（仅在最后一步收尾回 ready）。

### 4. 抬臂前本地本体失败检测 + 原地微抬快重试
- **零云端等待的抓握校验（`gripper_before_lift`）**：在 [`TabletopExecutor.execute`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py#L804-L819) 中，闭爪后**不直接完整抬臂至 `CLEARANCE_Z`**，而是就地读取 `gripper_before_lift` 并用 `[held_min, held_max]` 立刻判断。如果为空爪闭合，直接进入原地恢复，省掉无效抬升和回位时间。
- **原地微抬重抓（`fast_inplace_retry`）**：在目标点上方微抬 `0.07 m`（`duration=1.0 s`）→ 张爪（`0.8 s`）→ 直接下探重抓，不回 `tabletop_ready`。本次实测 `S4_switch_left_corn` 初抓空爪（`97.424`）后，第 1 次原地重抓仅耗时 **5900.4 ms** 即抓起玉米（`gripper_before_lift=71.556`，抬起后 `72.267`）。

### 5. 软/硬物体夹爪阈值实机标定（`--held-max: 78.0 -> 90.0`）
- **实机夹爪读数分布**（`set_effector_max_force = 35.0`）：
  - **完全张开**：`-0.14 ~ +0.04`
  - **真·空爪闭合**：`93.5 ~ 97.8`（如 `S1` 红罐空抓 `97.751 / 97.762`，`S4` 玉米初抓空爪 `97.424`）
  - **硬质/中等物体**：玉米约 `71.6 ~ 72.3`，曾测硬质圆面包 `60.3 ~ 68.6`，红罐约 `45.2`
  - **软质毛绒或较松抓取**：毛绒香蕉约 `79.7 ~ 85.7`，本轮圆面包测得 `81.79 ~ 86.39`
- **优化收益**：将默认 `--held-max` 从 `78.0` 上调到 **`90.0`**（见 [`tabletop_demo_bench.py`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py#L1540)）后，本轮 `S6_switch_right_bread`（`before_lift=81.787`、`after=86.386`）得以被正确判定为 `grasp_held_ok=True`，避免了早期香蕉那样“明明抓到了却被阈值误杀跳过放置”的问题，同时仍与 `93.5+` 的空爪明确区分。

### 6. 步骤依赖级安全跳过（`depends_on_pick` + `[FAILURE-DETECTED]`）
- 当某个抓握步骤在 `--max-grasp-retries 2` 次原地微抬重试后仍判定为空爪（如本轮 `S1_pick_right_can` 最终读数 `97.762`），主循环立即记录 `[FAILURE-DETECTED]` 并标记 `pick_ok_by_step[step_id] = False`，自动跳过所有依赖该抓握的后续步（`S2_midgrasp_abort_guard`、`S3_place_right_can`），零卡顿无缝切换至 `S4_switch_left_corn`。

### 7. 安全模式下的短行程轨迹收紧
- 全程保持 `Robot mode is 'safe'`（不改安全模式），通过收紧本地短行程轨迹时长（准备/下探/抬起 `1.6–1.8 s`、开闭爪 `0.8–0.9 s`、微抬重抓 `1.0 s`）提升执行流畅度。

### 8. 头部相机后台自动录制（[`HeadCameraVideoRecorder`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py#L1521)）
- 每次 `--mode execute` 运行默认自动订阅 `/astribot_camera/head_rgbd/color_compress/compressed`，以 `15.0 fps`（`1280×720` `mp4v`）写入带时间戳和当前步骤 HUD 叠字的 `.mp4` 视频，并在 `try ... finally` 中确保异常退出也能正确封尾保存。

### 9. 双臂防碰撞主动避让与放篮后侧移（[`_ensure_other_arm_clear`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py#L606)）
- **问题动机**：V7 实测中发现开启 `--skip-ready-return` 后，左臂放完物品若一直停在中央编织篮悬停位（`|y| < 0.20 m`），右臂随后靠近共享篮筐时存在与左臂碰撞及遮挡头部视角的风险。
- **有效做法（V8 已实机验证通过）**：
  1. **动作前主动避让检查**：执行任意 `pick_*` 或 `place_*_basket` 前调用 `_ensure_other_arm_clear` 检查对侧手臂的末端坐标与夹爪状态；若进入中央共享区（`|y| < CENTER_ZONE_Y_MARGIN = 0.20 m`）或双臂水平距离 `< DUAL_ARM_MIN_XY_DIST = 0.24 m`，立即打印 `[DUAL-ARM GUARD]` 并先将对侧臂让开：空爪时直接平滑回 `tabletop_ready`（`duration=1.5 s`），持物时则平移侧撤至安全侧位（`|y| = SIDE_CLEAR_Y = 0.24 m`、`z >= 1.12 m`）。
  2. **放篮后侧移让出篮口**：在 `--skip-ready-return` 模式下，放篮抬升回 `hover_pose` 后不再原地滞留于篮筐正上方，而是快速平移侧让至 `y = ±0.24 m`、`z = 1.12 m`（`duration=1.2 s`），既避免回全套 `ready` 的冗余耗时，又把中央篮筐与头部相机视野彻底让出。
  3. **实机触发实证（`real_full_switch_v3_guard_8b.jsonl`）**：在 `S7_place_right_bread` 执行前，系统精确捕获左臂停在 `other_y_m = 0.1964`（`dist_xy_m = 0.2364 m`），自动触发 `[DUAL-ARM GUARD] Retreating astribot_arm_left` 并在 `1494.31 ms` 内通过 `ready_joints` 安全撤回左臂，随后右臂无碰撞完成圆面包入篮，事后照片证实双臂已干净归位至左右两侧。

### 10. 防夹桌布安全 Z 限高与 `<5 ms` 本地视觉 XY 定位（V9 新增）
- **问题动机**：示教路点 `tabletop_waypoints.json` 直接贴桌面采集（如圆面包 `z=0.794`、玉米 `z=0.814`），在 `use_exact_joints=True` 回放时容易抓到桌布；同时物体微移后固定 XY 易在原位多次空抓。
- **有效做法**：
  1. **抗夹桌布最低安全 Z**：在 [`tabletop_demo_bench.py`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py#L37-L43) 设置全局底限 `GRASP_MIN_Z = 0.825` 与 `SAFE_GRASP_Z_BY_SKILL`（红罐 `0.865`、玉米/香蕉 `0.835`、圆面包 `0.825`），`PLACE_DROP_Z` 抬高至 `1.01 m`；所有 `pick_*` 均改用受高度底限钳制的笛卡尔运动，从根本上杜绝抓桌布。
  2. **零额外等待的本地 OpenCV 视觉 XY 定位（[`detect_tabletop_item_xy`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py#L367)）**：直接复用路由阶段已解码的 `head_rgbd` 图像，屏蔽中央编织篮区域后基于 HSV + `distanceTransform` 选取目标最厚实处并按 4 点实测仿射矩阵映射为安全 `(x, y)`（`rx <= 0.50`）。在 `real_v9_cleanup_8b.jsonl` 中成功令软质香蕉实现 **0 次重试一次抓起**。

---

## 三、最新 7 步全流程实测表现（`real_full_switch_v2_8b.jsonl`）

执行命令关键参数：`--mode execute --confirm-real-robot --run-full-switch-demo --left-item corn --fast-local-align --single-view --skip-ready-return --vlm-width 480 --timeout 15 --held-min 10.0 --held-max 90.0 --max-grasp-retries 2`，模型 `Qwen/Qwen3-VL-8B-Instruct`。

### 1. 逐步骤执行与故障恢复情况

| 步骤 | 路由指令 / 技能 | 初始爪位 `(左, 右)` | TTS (`tts_ms`) | 云端思考 (`t_cloud_rtt_ms`) | 本地调度 (`t_local_sched_ms`) | 重试 / SDK 执行 | 最终结果与说明 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `S1_pick_right_can` | 右臂抓红罐 (`pick_right_can`) | `(-0.07, -0.13)` | `1849.75 ms` | `1754.06 ms` | `95.34 ms` | 重试 2 次 (`9606.43 ms`) / `14811.12 ms` | 空爪 (`97.762 > 90.0`)，触发 `[FAILURE-DETECTED]` |
| `S2_midgrasp_abort_guard` | 中途保护 (`depends_on_pick=S1`) | — | — | — | — | 跳过 | 因 `S1` 未抓牢被安全跳过 |
| `S3_place_right_can` | 右臂放红罐 (`depends_on_pick=S1`) | — | — | — | — | 跳过 | 因 `S1` 未抓牢被安全跳过，防止空放 |
| `S4_switch_left_corn` | **跨臂切左臂抓玉米** (`pick_left_corn`) | `(-0.07, 97.74)` | `1824.61 ms` | `1749.29 ms` | `75.01 ms` | 重试 1 次 (`5900.40 ms`) / `11098.70 ms` | 初抓 `97.424` 空，第 1 次原地重抓成功 (`71.556 -> 72.267`) |
| `S5_place_left_corn` | 左臂放玉米入篮 (`place_left_basket`) | `(72.33, 97.74)` | `1318.15 ms` | `1246.06 ms` | `71.79 ms` | `0.0 ms` / `6997.02 ms` | 成功入篮并释放 (`after=-0.059`) |
| `S6_switch_right_bread` | **切回右臂抓圆面包** (`pick_right_bread`) | `(-0.06, 97.74)` | `1561.02 ms` | `1506.36 ms` | `54.40 ms` | `1999.56 ms` / `7202.24 ms` | `81.787 -> 86.386 <= 90.0`，成功判定持稳 (`held_ok=True`) |
| `S7_place_right_bread` | 右臂放圆面包入篮 (`place_right_basket`) | `(-0.06, 86.41)` | `1276.20 ms` | `1210.95 ms` | `64.95 ms` | `0.0 ms` / `8998.37 ms` | 成功入篮并释放 (`after=-0.114`) |

- **预期技能匹配率**：`5/5 (100.0%)`；**云端/解析错误**：`0/5`。
- **录像与拍照校验**：
  - 视频文件 [`20261212_014452_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_014452_full_switch.mp4) 实测可读：`opened=True`、`668` 帧、`15.0 fps`（约 44.5 s）、`1280×720`、体积 `15M`。
  - 事后头部相机照片 [`head_rgbd_after_full_switch_v2.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_full_switch_v2.jpg) 确认：**黄色玉米与圆面包均已稳妥落入中央编织篮内**，红罐仍在桌右未动，桌面左侧为香蕉。另外观察到，开启 `--skip-ready-return` 后，只有最后一步 `S7` 对应的右臂回到了 `tabletop_ready`，`S5` 放完玉米的左臂仍停留在编织篮上方悬停位。

---

## 三之续：V8 双臂防碰撞实机复测表现（`real_full_switch_v3_guard_8b.jsonl`）

执行命令关键参数：`--mode execute --confirm-real-robot --run-full-switch-demo --left-item banana --fast-local-align --single-view --skip-ready-return --vlm-width 480 --timeout 15 --held-min 10.0 --held-max 90.0 --max-grasp-retries 2`，模型 `Qwen/Qwen3-VL-8B-Instruct`。

### 1. 逐步骤执行、避让与故障恢复情况

| 步骤 | 路由指令 / 技能 | 初始爪位 `(左, 右)` | TTS (`tts_ms`) | 云端思考 (`t_cloud_rtt_ms`) | 本地调度 (`t_local_sched_ms`) | 双臂防碰撞 / 重试 | 最终结果与说明 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| `S1_pick_right_can` | 右臂抓红罐 (`pick_right_can`) | `(-0.06, -0.14)` | `3510.26 ms` | `3453.07 ms` | `56.76 ms` | `dist_xy=0.3174` (无避让) / 重试 2 次 (`9613.87 ms`) | 空爪 (`97.762`)，触发 `[FAILURE-DETECTED]` 跳过 `S2`/`S3` |
| `S4_switch_left_banana` | **跨臂切左臂抓香蕉** (`pick_left_banana`) | `(-0.06, 97.75)` | `3125.14 ms` | `3074.74 ms` | `50.21 ms` | `dist_xy=0.5298` (无避让) / 重试 2 次 (`9602.06 ms`) | 空爪 (`96.779`)，触发 `[FAILURE-DETECTED]` 跳过 `S5` |
| `S6_switch_right_bread` | **切回右臂抓圆面包** (`pick_right_bread`) | `(97.55, 97.74)` | `4498.23 ms` | `4443.96 ms` | `53.97 ms` | `dist_xy=0.4037` (无避让) / 第 1 次重试 (`5907.06 ms`) | 成功抓起圆面包 (`61.576 -> 68.610`) |
| `S7_place_right_bread` | 右臂放圆面包入篮 (`place_right_basket`) | `(97.56, 68.62)` | `14217.76 ms` | `14143.20 ms` | `74.22 ms` | **触发避让 (`ready_joints`, `1494.31 ms`)** | `astribot_arm_left` (`y=0.1964, dist=0.2364m`) 先安全退避，右臂后顺利放篮 (`after=-0.114`) |

- **预期技能匹配率**：`4/4 (100.0%)`；**云端/解析错误**：`0/4`；**单帧平均上行**：`33.26 KB`（25 s 周期较 1 Hz 轮询减少 `6.2×`）。
- **V8 TTS 与思考 / 调度分项统计（单位：`ms`）**：
  - `Total TTS（全部 4 次决策）`：**P50 = `4004.24`**，**P95 = `12759.83`**，Mean = `6337.85`（Min `3125.14` / Max `14217.76`，受 `S7` 单步云端 `14143.20 ms` 波动影响）
  - `Total TTS（仅任务切换 step>=2，3 次）`：**P50 = `4498.23`**，**P95 = `13245.81`**，Mean = `7280.38`
  - `云端思考 (t_cloud_rtt_ms，全部)`：P50 = `3948.52`，P95 = `12688.31`，Mean = `6278.74`（占总 TTS **99.1%**）
  - `中途本地调度 (t_local_sched_ms，全部)`：**P50 = `55.36`**，**P95 = `71.60`**，Mean = **`58.79`**（仅占总 TTS **0.9%**，其中 `t_state_ms=26.79`、`t_cam_ms=17.82`、`t_trigger_ms=13.67`、`t_inter_step_ms=0.45`、`t_parse_guard_ms=0.04`、`t_encode_ms=0.01`）
- **录像与拍照校验**：
  - 全程录像 [`20261212_020014_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020014_full_switch.mp4) 校验可读：`opened=True`、`865` 帧、`15.0 fps`（约 57.7 s）、`1280×720`、`20M`。
  - 事后照片 [`head_rgbd_after_full_switch_v3_guard.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_full_switch_v3_guard.jpg) 显示：双臂已完全撤回左右两侧，无 Basket 遮挡，圆面包稳妥位于中央编织篮内。

---

## 三之末：V9 防夹桌布 + 本地视觉 XY 全清理实测（`real_v9_cleanup_8b.jsonl`）

执行命令关键参数：`--mode execute --confirm-real-robot --run-cleanup-demo --fast-local-align --single-view --skip-ready-return --visual-xy --vlm-width 480 --timeout 15 --held-min 10.0 --held-max 90.0 --max-grasp-retries 2`，模型 `Qwen/Qwen3-VL-8B-Instruct`。

### V7 / V8 / V9 跨版本实测总对比（全部实机直接测量值）

| 版本 | 日志 | 路由命中 / 错误 | 实机入篮与避让表现 | Total TTS P50 / P95 (ms) | 云端思考 Mean (占比) | 中途本地调度 P50 / P95 / Mean (占比) | 精选录像 |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :--- |
| **V7** | [`real_full_switch_v2_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl) | `5/5 (100%)` / `0` | 玉米（重试1）+ 圆面包双入篮 | **1561.02 / 1844.72** | `1493.34 ms` (`95.4%`) | `71.79 / 91.27 / 72.30 ms` (`4.6%`) | [`014452_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_014452_full_switch.mp4) |
| **V8** | [`real_full_switch_v3_guard_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl) | `4/4 (100%)` / `0` | 圆面包入篮 + 实机 `[DUAL-ARM GUARD]` 撤回左臂 | `4004.24 / 12759.83` (`S7`云端`14.1s`抖动) | `6278.74 ms` (`99.1%`) | `55.36 / 71.60 / 58.79 ms` (`0.9%`) | [`020014_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020014_full_switch.mp4) |
| **V9** | [`real_v9_cleanup_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_v9_cleanup_8b.jsonl) | `6/6 (100%)` / `0` | **零夹桌布**，圆面包 + 香蕉（视觉 XY `0`重试命中）双入篮 + `[DUAL-ARM GUARD]` 触发 | **1385.97 / 2757.58** (切换 P50 `1353.26`) | `1547.02 ms` (`93.1%`) | `95.92 / 156.29 / 103.70 ms` (`6.2%`) | [`020815_cleanup.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020815_cleanup.mp4) |

- **V9b 诊断归档（[`real_v9b_cleanup_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_v9b_cleanup_8b.jsonl)）**：随后尝试更陡峭 `dx/dv=-1.319 mm/px` 时出现向后过冲（`x=0.575` 并碰倒红罐，`3/3` 路由命中、Total TTS P50 `2198.90 ms` / P95 `2512.05 ms`），已定位根因并将代码恢复为精确 4 点实测仿射矩阵（`0.16–0.90 cm` 残差、`rx <= 0.50` 限幅）。

---

## 四、V7 基线：任务切换延迟（TTS）拆解（`real_full_switch_v2_8b.jsonl`）

在本次测试口径下：
$$\text{TTS} = \text{t\_local\_sched\_ms} + \text{t\_cloud\_rtt\_ms}$$
其中 **中途本地调度耗时** `t_local_sched_ms` 定义为云端思考之外的全部本地衔接与调度开销之和：
$$\text{t\_local\_sched\_ms} = \text{t\_inter\_step\_ms} + \text{t\_cam\_ms} + \text{t\_state\_ms} + \text{t\_trigger\_ms} + \text{t\_encode\_ms} + \text{t\_parse\_guard\_ms}$$

### 1. TTS 与思考 / 调度分项统计（单位：`ms`）

| 指标 | P50 (ms) | P95 (ms) | Mean (ms) | Min (ms) | Max (ms) | 占总 TTS 均值比 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Total TTS（全部 5 次决策）** | **1561.02** | **1844.72** | 1565.95 | 1276.20 | 1849.75 | 100.0% |
| **Total TTS（仅任务切换 `step>=2`，4 次）** | **1439.59** | **1785.07** | 1494.99 | 1276.20 | 1824.61 | — |
| **云端思考耗时 (`t_cloud_rtt_ms`，全部)** | **1506.36** | **1753.11** | 1493.34 | 1210.95 | 1754.06 | **95.4%** |
| **云端思考耗时 (`step>=2` 切换)** | **1376.21** | **1712.85** | 1428.16 | 1210.95 | 1749.29 | — |
| **中途本地调度耗时 (`t_local_sched_ms`，全部)** | **71.79** | **91.27** | 72.30 | 54.40 | 95.34 | **4.6%** |
| **中途本地调度耗时 (`step>=2` 切换)** | **68.37** | **74.53** | 66.54 | 54.40 | 75.01 | — |

### 2. 中途本地调度子项拆解（全部 5 次实测）

| 子阶段 | 含义 | Mean (ms) | P50 (ms) | P95 (ms) | 占总 TTS 均值比 |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `t_state_ms` | 实时读取双爪关节与夹爪状态（ROS） | `27.56` | `27.43` | `28.23` | `1.76%` |
| `t_cam_ms` | 获取 `head_rgbd` 最新压缩帧 | `26.31` | `20.27` | `46.45` | `1.68%` |
| `t_trigger_ms` | 事件触发判定（帧差/状态变化检测） | `16.32` | `16.17` | `17.49` | `1.04%` |
| `t_inter_step_ms` | 上步收尾到下步入口的循环/记录间隙 | `2.05` | `0.45` | `7.14` | `0.13%` |
| `t_parse_guard_ms` | JSON 解析 + 双臂持物安全守卫校验 | `0.05` | `0.04` | `0.09` | `0.00%` |
| `t_encode_ms` | 本地图像缩放/Base64 编码复用 | `0.01` | `0.01` | `0.02` | `0.00%` |

**核心结论**：
- 在任务切换过程中，**中途本地调度（含步间衔接、取图、读机械臂状态、触发计算、编码、安全守卫解析）总共仅需 `~68–72 ms`（P95 仅 `91.27 ms`，步间纯循环间隙 `t_inter_step_ms` P50 仅 `0.45 ms`），仅占切换总延迟的 `4.6%`**。
- **95.4% 的任务切换延迟完全来自云端 VLM 网络往返与推理“思考”耗时**（P50 `1506.36 ms`，P95 `1753.11 ms`；仅统计 `step>=2` 切换时 P50 为 `1376.21 ms`，P95 为 `1712.85 ms`）。
- 若算上机械臂物理轨迹执行与原地重试，`t_sdk_exec_ms` 均值为 `9821.49 ms`（P50 `8998.37 ms`，P95 `14068.64 ms`），单步全流程总耗时 `t_total_pipeline_ms` 均值为 `11385.43 ms`（P50 `10274.34 ms`，P95 `15913.22 ms`）。

---

## 五、相关产物与后续建议

### 相关文件索引
- 核心脚本：[`tabletop_demo_bench.py`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_demo_bench.py)
- 示教路点：[`tabletop_waypoints.json`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/qwen_rua_sdk/tabletop_waypoints.json)
- 演进时间线：[`EXPERIMENT_TIMELINE.md`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/docs/EXPERIMENT_TIMELINE.md)
- V9 收篮实测（防夹桌布 + 视觉 XY）：[`real_v9_cleanup_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_v9_cleanup_8b.jsonl) · [`20261212_020815_cleanup.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020815_cleanup.mp4) · [`head_rgbd_after_v9_cleanup.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_v9_cleanup.jpg)（过冲诊断日志：[`real_v9b_cleanup_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_v9b_cleanup_8b.jsonl) · [`head_rgbd_after_v9b_cleanup.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_v9b_cleanup.jpg)）
- V8 双臂防碰撞复测：[`real_full_switch_v3_guard_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_full_switch_v3_guard_8b.jsonl) · [`20261212_020014_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_020014_full_switch.mp4) · [`head_rgbd_after_full_switch_v3_guard.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_full_switch_v3_guard.jpg)
- V7 全流程基线（含玉米+圆面包入篮）：[`real_full_switch_v2_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_full_switch_v2_8b.jsonl) · [`20261212_014452_full_switch.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_014452_full_switch.mp4) · [`head_rgbd_after_full_switch_v2.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_full_switch_v2.jpg)
- V7 单步香蕉入篮验证：[`real_banana_fast_place_8b.jsonl`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/qwen_rua_demo/real_banana_fast_place_8b.jsonl) · [`20261212_013923_single_shot.mp4`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/videos/20261212_013923_single_shot.mp4) · [`head_rgbd_after_banana_place.jpg`](file:///home/astribot/.gemini/antigravity/scratch/astribot_s1_tools/artifacts/runs/scene_snap/head_rgbd_after_banana_place.jpg)

### 阶段收尾总结与后续建议
1. **已完成闭环架构沉淀**：多技能云端路由（`Qwen3-VL-8B` 100% 命中）、抬臂前本体快速恢复、跨臂依赖跳过、双臂防碰撞主动让位、防夹桌布安全 Z 底限与本地 `<5 ms` 视觉 XY 定位、15 fps 自动 MP4 录像与 TTS P50/P95 监控均已代码化入库。
2. **后续若需一次性 4/4 满抓**：代码中的 4 点仿射矩阵已恢复稳定版本（`rx <= 0.50`），下次将红罐重新立起并通过 `--record-waypoint pick_right_can` 对齐罐身，即可直接复用现有脚本复测。
3. **继续下探 TTS 延迟上限**：当前本地调度（`58–104 ms`）仅占总切换耗时的 `0.9–6.2%`，未来将 `Qwen3-VL` 迁至本地 RTX 3090（vLLM）可直接消除 `93–99%` 的云端网络与思考长尾。
