# Mobility Jitter Summary

## 1. Wi-Fi PHY, HTTPS & Cloud VLM Overview

| Phase | RSSI (dBm) P50 / min / max | TX Mbps P50 / min | BSSIDs (Switches) | HTTPS total ms P50 / P95 / max (err) | VLM 8B RTT ms P50 / P95 / max (ok/n) | Orin CPU% / Power mW mean |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **DRYRUN** | -57.0 / -57.0 / -57.0 | 234.0 / 175.5 | 1 (0) | 240.9 / 259.7 / 263.5 (0/6) | 2710.7 / 2710.7 / 2710.7 (1/1) | 9.1% / 17226 |

## 2. Ping RTT & Adjacent-Packet Jitter (5 Hz)

| Phase | Target | Sent / Recv | Loss % | RTT ms (P50 / P95 / P99 / max) | Jitter ms (P50 / P95 / max) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **DRYRUN** | `192.168.194.154` | 50 / 50 | 0.00% | 2.0 / 4.0 / 4.9 / 4.9 | 0.4 / 2.2 / 2.9 |
| **DRYRUN** | `223.5.5.5` | 50 / 50 | 0.00% | 43.4 / 74.9 / 86.2 / 88.3 | 19.5 / 42.0 / 54.8 |

## 3. Chassis Motion Slicing (Stationary vs. Moving)

| Phase | Chassis Samples (Stat / Mov) | State | RSSI P50 (n) | Target | Ping RTT P50 / P95 / max (n) | Jitter P50 / P95 |
| :--- | :---: | :---: | :---: | :--- | :---: | :---: |
| **DRYRUN** | 55 / 0 | stationary | -57.0 (21) | `192.168.194.154` | 2.0 / 4.0 / 4.9 (50) | 0.4 / 2.2 |
| **DRYRUN** |  | stationary | -57.0 (21) | `223.5.5.5` | 43.4 / 74.9 / 88.3 (50) | 19.5 / 42.0 |
| **DRYRUN** |  | moving | - (0) | `192.168.194.154` | - / - / - (0) | - / - |
| **DRYRUN** |  | moving | - (0) | `223.5.5.5` | - / - / - (0) | - / - |

