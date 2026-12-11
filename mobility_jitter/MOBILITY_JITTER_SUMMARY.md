# 移动底盘 Wi-Fi 链路抖动实验总结（V10：M0–M3 全工况实测）

> 本文档整理并归档 **Astribot S1** 在 **方案 1（有线控底盘兜底 + Orin 机载 `wlan0` 真实 Wi-Fi 探测）** 下的 4 路同步采集工具链、底盘受控运动脚本、实测汇总数据（`M0 ~ M3`）及工程踩坑复盘。所有数据均直接取自 [`artifacts/runs/mobility_jitter/run_scheme1_honorx50/summary.md`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/summary.md) 与对应 `*_merged.jsonl` 原始日志。

---

## 一、实验拓扑与方案 1 网络隔离设计

为了在真机移动过程中**零断控风险**地测出真实机载 Wi-Fi 链路质量，本轮采用 **双网物理/路由隔离（方案 1）**：

| 节点 / 接口 | 地址与角色 | 流量绑定规则 |
| :--- | :--- | :--- |
| **控制机 (`PC260724010`) ↔ `x86`** | `192.168.0.75/24` (`enx00e04c2b2158`) ↔ `192.168.0.10:5141` | 专门负责 WebUI 急停/兜底、ROS1 `/astribot_chassis/joint_space_states` 订阅与 SDK `'safe'` 模式底盘运动控制 |
| **Orin 有线 (`eth0`)** | `192.168.0.11/24` | 保持常驻相机推流与控制机 SSH/SCP 调度，不承载任何外网探测流量 |
| **Orin 无线 (`wlan0`, `rtl88x2ce`)** | `192.168.194.215/24` → 5 GHz 热点 `荣耀X50`（ch149 / `5745 MHz`, BSSID `72:b4:53:b8:ab:41`, 网关 `192.168.194.154`） | **所有探测流量强制绑定 `wlan0`**：`ping -I wlan0`、`curl --interface wlan0` |

> **路由实测发现**：因 `荣耀X50` 为手机蜂窝热点，与实验室有线内网 `10.11.12.0/22` 隔离，经 `wlan0` 访问 `10.11.12.108` 与 `10.11.12.39` 均为 `100%` 丢包；因此 [`run_mobility_phase.py`](run_mobility_phase.py) 自动探测并切至 **`192.168.194.154`（纯 1 跳 Wi-Fi 网关）+ `223.5.5.5`（公网上行链路）**。

---

## 二、代码架构与安全设计

| 脚本 | 运行位置 | 职责与核心设计说明 |
| :--- | :---: | :--- |
| [`orin_wifi_probe.py`](orin_wifi_probe.py) | Orin (`192.168.0.11`) | 纯 Python 3.8 标准库 5 线程并发采集器：<br>1. `wifi_phy` (`2 Hz`)：`iw dev wlan0 link` 解析 `rssi_dbm`、`tx/rx_bitrate_mbps`、`bssid`、`freq_mhz`；<br>2. `ping` (`5 Hz`/目标)：`LC_ALL=C ping -n -I wlan0 -i 0.2`，记录 `rtt_ms`、相邻包 `jitter_ms = \|rtt_t - rtt_{t-1}\|` 与 `ping_summary` 丢包率；<br>3. `https_probe` (`0.5 Hz`)：`curl --interface wlan0` 请求 `/v1/models`，拆解 `dns_ms` / `tcp_ms` / `tls_ms` / `ttfb_ms` / `total_ms`；<br>4. `vlm_e2e`：均布发送 74 KB 实机头图（约 `97.19 KB` JSON 上行）请求 `Qwen/Qwen3-VL-8B-Instruct`，通过 `0600` 临时 curl 配置文件传参鉴权并在 `finally` 删除，**绝不出现在命令行或日志中**；<br>5. `tegrastats` (`2 Hz`)：读取 CPU 平均占用率与 AGX Orin 功耗轨（`VDD_GPU_SOC` / `VDD_CPU_CV` / `VIN_SYS_5V0` / `VDDQ_VDD2_1V8AO`）。 |
| [`run_mobility_phase.py`](run_mobility_phase.py) | 控制机 | 一键编排单阶段实验：加载 `.env` → 自动校准 Orin 时钟（误差 `< 0.01 s`）→ 自动发现 `wlan0` 可达 ping 目标 → 启动本地 ROS1 `/astribot_chassis/joint_space_states` `5 Hz` 记录线程 → 通过 `SSH_ASKPASS` + stdin 传入凭据运行 `orin_wifi_probe.py` → 拉回 JSONL 按统一 `ts_ms` 归并排序并自动调用汇总分析。 |
| [`analyze_mobility_jitter.py`](analyze_mobility_jitter.py) | 控制机 | 计算全段 P50 / P95 / P99 / min / mean / max 指标、BSSID 漫游切换次数，并将 `wifi_phy` / `ping` 按 `±350 ms` 最近邻匹配底盘 `chassis_state`，自动切分 **`stationary`（`v_lin <= 0.015 m/s` 且 `v_ang <= 0.03 rad/s`）vs. `moving`** 对比切片，输出 `summary.md` / `summary.json`。 |
| [`sdk_chassis_rotate.py`](sdk_chassis_rotate.py) | 控制机 | 安全底盘旋转脚本（保留 `'safe'` 模式、`--confirm-real-robot` 必传、`use_wbc=False, add_default_torso=False`）：提供 `trial15`（`-15° → 0°` 试转）、`m1_pm90`（`0° → +90° → 0° → -90° → 0°` 防缠线对称摆动，净转角 `0°`）与 `m1_180` 模式。 |
| [`sdk_chassis_linear.py`](sdk_chassis_linear.py) | 控制机 | 安全底盘直行往返脚本：采用与 WebUI 同源的 **250 Hz `set_joints_velocity([astribot.chassis_name], [[vx, 0.0, 0.0]])`** 本体系前后速度控制 + 里程计投影闭环停距 + `0.6 s` 零速刹车（强制钳位在 `[-0.50, +0.50] m`，退出/中断必发零速并 `stop_robot()`），提供 `trial_lin15`（`+0.15 m → 0 m`）与 `m2_pm05`（3 趟 `±0.50 m` 往返）。 |

---

## 三、M0–M3 全工况实测数据汇总

### 1. Wi-Fi PHY、轻量 HTTPS 与云端 Qwen3-VL-8B

| 工况 | RSSI (dBm) P50 / min / max | TX Mbps P50 / min | BSSID (切换) | HTTPS total ms P50 / P95 / max (err) | VLM 8B RTT ms P50 / P95 / max (ok/n) | Orin CPU% / 功耗均值 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **DRYRUN** (10 s 干跑) | `-57.0 / -57.0 / -57.0` | `234.0 / 175.5` | `1 (0)` | `240.9 / 259.7 / 263.5` (`0/6`) | `2710.7 / 2710.7 / 2710.7` (`1/1`) | `9.1% / 17226 mW` |
| **M0** (60 s 静止基线, 2.5 m) | `-57.0 / -58.0 / -56.0` | `117.0 / 87.8` | `1 (0)` | `216.5 / 266.5 / 298.5` (`0/31`) | `2436.1 / 3445.7 / 3746.0` (`6/6`) | `9.2% / 17160 mW` |
| **M1** (60 s `±90°` 对称转向) | `-56.0 / -60.0 / -50.0` | `117.0 / 117.0` | `1 (0)` | `212.7 / 249.0 / 269.6` (`0/31`) | `2377.5 / 2768.2 / 2771.5` (`6/6`) | `8.2% / 17148 mW` |
| **M2** (90 s `±0.5 m` 直线往返) | `-59.0 / -62.0 / -55.0` | **`117.0 / 58.5`** | `1 (0)` | **`223.1 / 493.1 / 607.5`** (`0/46`) | `2617.8 / 4149.4 / 4154.4` (`8/8`) | `8.5% / 17183 mW` |
| **M3** (60 s 远端弱信号+多机共存) | **`-70.0 / -70.0 / -68.0`** | **`29.3 / 6.0`** | `1 (0)` | `213.2 / 278.3 / 423.5` (`0/31`) | `2088.6 / 2150.1 / 2154.2` (`6/6`) | `8.9% / 17174 mW` |

### 2. 5 Hz Ping RTT 与相邻包抖动

| 工况 | 目标 | Sent / Recv | Loss % | RTT ms (P50 / P95 / P99 / max) | 相邻抖动 ms (P50 / P95 / max) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **M0** | `192.168.194.154` (1跳) | `299 / 299` | `0.00%` | `2.0 / 4.2 / 6.1 / 9.0` | `0.6 / 2.8 / 7.1` |
| **M0** | `223.5.5.5` (公网) | `300 / 299` | `0.33%` | `41.0 / 87.5 / 114.4 / 173.0` | `14.9 / 65.5 / 151.8` |
| **M1** | `192.168.194.154` (1跳) | `299 / 299` | `0.00%` | `2.0 / 4.6 / 5.6 / 7.8` | `0.6 / 3.0 / 6.1` |
| **M1** | `223.5.5.5` (公网) | `300 / 299` | `0.33%` | `39.6 / 77.1 / 92.7 / 292.0` | `18.1 / 58.3 / 262.4` |
| **M2** | `192.168.194.154` (1跳) | `449 / 445` | **`0.89%`** | `2.0 / 5.2 / 105.2 / 264.0` | `0.7 / 7.9 / 262.1` |
| **M2** | `223.5.5.5` (公网) | `449 / 447` | `0.45%` | `40.2 / 99.3 / 297.9 / 572.0` | `18.9 / 116.6 / 547.8` |
| **M3** | `192.168.194.154` (1跳) | `299 / 299` | `0.00%` | `2.5 / 5.7 / 54.4 / 69.1` | `0.8 / 7.4 / 67.3` |
| **M3** | `223.5.5.5` (公网) | `299 / 298` | `0.33%` | `36.4 / 80.2 / 684.2 / 1298.0` | `15.0 / 52.6 / 1257.1` |

### 3. 底盘运动切片（静止帧 vs. 移动中帧）

| 工况 | 底盘帧数 (静止 / 移动) | 切片状态 | RSSI P50 (n) | 目标 | Ping RTT P50 / P95 / max (n) | 抖动 P50 / P95 |
| :--- | :---: | :---: | :---: | :--- | :---: | :---: |
| **M1** | `172 / 131` | `stationary` | `-56.0 (72)` | `192.168.194.154` | `2.0 / 4.1 / 5.6 (166)` | `0.5 / 2.9` |
| **M1** |  | `moving` | `-56.0 (49)` | `192.168.194.154` | `2.2 / 4.8 / 7.8 (133)` | `0.7 / 3.4` |
| **M2** | `125 / 324` | `stationary` | `-59.0 (52)` | `192.168.194.154` | `2.0 / 3.9 / 7.5 (124)` | `0.5 / 2.8` |
| **M2** |  | **`moving`** | `-59.0 (129)` | `192.168.194.154` | **`2.0 / 6.2 / 264.0 (321)`** | **`0.8 / 55.3`** |
| **M2** |  | `stationary` | `-59.0 (52)` | `223.5.5.5` | `38.9 / 73.3 / 141.0 (122)` | `16.3 / 51.7` |
| **M2** |  | **`moving`** | `-59.0 (129)` | `223.5.5.5` | **`40.8 / 107.4 / 572.0 (325)`** | **`19.7 / 148.3`** |

---

## 四、工程踩坑与核心结论

### 工程踩坑与现场修复记录
1. **Orin 系统时钟默认停在 1970 年**：导致访问 `https://api.siliconflow.cn` 触发 TLS 证书未生效失败及时间戳无法对齐。`run_mobility_phase.py` 已内置自动校时，实测全流程时钟偏差控制在 `0.006–0.010 s`。
2. **`Astribot-office` 断连循环（`reason 404`）**：`rtl88x2ce` 在关联完成 3 ms 后即被踢出；已关闭其 `autoconnect` 并切换至 5 GHz 热点 `荣耀X50`（ch149）。
3. **方案 1 单侧转角缠线风险**：首轮单侧转至 `-135°` 时网线缠住触发 `INFO: Driver crashes.`（已将半截残留目录清理），随后将 M1 改为对称摆动 `±90°`（`m1_pm90`，总方位覆盖仍为 `180°`），实测正转 `+90.009°`、反转 `-89.958°`、回正误差 `-0.062°`、XY 漂移 `0.00102 m`。
4. **底盘局部坐标与速度控制对齐**：`move_joints_position` 叠加 `yaw0` 旋转会导致斜向运动，查阅 x86 `node_robot_control.py` 后统一改为与 WebUI 同源的 `250 Hz set_joints_velocity([[vx, 0, 0]])` 本体系前后直行 + 里程计停距，实测 `±0.50 m` 往返回原点误差 `0.0228 m`（开环直行 8 段后累计 `+10.62°` 偏航漂移）。

### 核心网络结论
1. **连续平动对本地实时链路的冲击远大于原地转向**：M1 仅引发 `10 dB` 方位角 RSSI 波动（`-60 ~ -50 dBm`），1 跳 Wi-Fi max RTT 仍在 `7.8 ms`；而 M2 直线往返虽然 P50 仍为 `2.0 ms`，但**移动切片的 1 跳 RTT P99 飙至 `105.2 ms`、max 达 `264.0 ms`、相邻包抖动 P95 从 `2.8 ms` 暴涨至 `55.3 ms`（`19.8×`）并出现 `0.89%` 丢包**，同时把轻量 HTTPS P95 推高至 `493.1 ms`。
2. **弱信号触发速率降档与公网长尾爆炸**：M3（P50 `-70.0 dBm`）下 TX 速率从 `117.0 Mbps` 塌缩至 P50 `29.3 Mbps`（最低 `6.0 Mbps`），1 跳 Wi-Fi P99 抬升至 `54.4 ms`，公网上行 P99 飙升至 **`684.2 ms`（max `1298.0 ms`）**。
3. **对双平面架构的直接启示**：云端 `Qwen3-VL-8B` 在 M0–M3 共 `26/26` 请求 100% 成功（`2.1–4.1 s`），`97 KB` 级别高层指令几乎不受弱信号/移动带宽波动支配；但若将高频控制（如 VLA 单步闭环）放在无线端，移动瞬间的 `100–264 ms` 尖刺足以击穿控制周期，必须在机载/本地侧保留动作块缓存（Action Chunking）与安全超时停机兜底。

---

## 五、原始日志索引
- 干跑验证：[`DRYRUN_merged.jsonl`](../artifacts/runs/mobility_jitter/dryrun_verify/DRYRUN_merged.jsonl) · [`summary.md`](../artifacts/runs/mobility_jitter/dryrun_verify/summary.md)
- M0–M3 全套日志：[`M0_merged.jsonl`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/M0_merged.jsonl) · [`M1_merged.jsonl`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/M1_merged.jsonl) · [`M2_merged.jsonl`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/M2_merged.jsonl) · [`M3_merged.jsonl`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/M3_merged.jsonl)
- 自动汇总输出：[`summary.md`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/summary.md) · [`summary.json`](../artifacts/runs/mobility_jitter/run_scheme1_honorx50/summary.json)
