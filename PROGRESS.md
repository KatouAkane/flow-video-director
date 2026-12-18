# PROGRESS — `flow-video-director`

- **当前阶段**：**`v0.4.0-w2`（`Wave Plus W1+W2 · G17/G18/G22/G23` + Windows 11 & RTX 5070 & Live CDP 双轨终审封版）**（2026-12-18）
  - **`G17`**：280+ 卡内容寻址 Dirty-Flag 增量 DAG（`universe_core.py`）、零 Blender 软 3D 硬表面舞台投影 + `180°` 越轴报警（`stage_3d_core.py`，`W_AXIS_180_CROSSED`）、12fps 芝居 + 24fps 运镜 + A-1 四道后期摄影与四点透视贴字合成器（`anime_compositor.py`），以及导演台只读 280 卡时间线面板（`universe_board.py`）；
  - **`G22` & `G23`**：0 积分全片动态分镜预演合成器（`g22_animatic.py`）、五轨 `FCPXML 1.9` 非编导出（`g22_fcpxml.py`，`V1_BG` / `V2_Char` ProRes 4444 Alpha / `V3_FX` ProRes 4444 Alpha / `A1_BGM_Ducked` / `A2_Dialogue`）及四仓 6 卡双人对白小剧场联调管线（`g23_cut_review.py` + `scripts/g23_stations/*`）；
  - **Windows 11 + RTX 5070 + Live CDP 双轨终审**：Windows 11 `.\check.ps1` 与 `check_portable.py` **293 项单测全绿**（为 `test_g17_anime_compositor.py` 补齐与 `G7`/`G12` 一致的 `ffprobe` 宿主机预检，`GITHUB_ACTIONS=true` 保持硬门禁）；RTX 5070 `render_pack` 实测 `codec == "h264_nvenc"` 与 G23 NVENC 压片通过；G23 回放与五轨包（Run `50201733065`）已下载落盘并逐轨 `ffmpeg` 校验完整；Live Chromium/Edge CDP 6 模式（Dark/Light × `16:9`/`9:16`/`1:1`）Dark 最小对比度 `5.68:1`、Light `4.56:1`、280 卡 + `W_AXIS_180_CROSSED` 零溢出、严格 CSP 完整；修复 `PROJECT_RULES.md` 遗留的“省略 `Model` 继承宿主”冲突与个人路径。
- **诚实实测边界**：G23 合成 6 卡回放 MP4 的主观双遍带声视听复核、官方 Apple FCPXML 1.9 DTD 校验及 DaVinci Resolve/剪映实机导入由仓主在本机完成；未发起真实付费 Seedance API 调用。
- **单一硬门禁**：Windows `powershell -NoProfile -ExecutionPolicy Bypass -File .\check.ps1` ｜ Linux `python3 -B scripts/check_portable.py`

## 里程碑清单
- [x] **`v0.1.0–v0.1.6`**｜Gate 0–3 引擎、`pack_01/02`、Studio 鉴权与 `sync-plugin.ps1` Tier-3 叶子热同步
- [x] **`v0.2.0`**｜`narrative_cut` 时空双锁、洋葱皮 HUD、`pack_03`、`colab_3d_v2v` 与本地 `:8188` 透明代理桥
- [x] **`v0.3.0`（`G1→G13` Stage 2 正式封版）**｜`studio_web` TS 模块化、Windows 原生 NTFS `NtCreateFile` 安全边界、`Pack_04` 1080p 带声口型成片、`scene_motion` 持久化、防重扣费账本与审批门控 `seedance_provider`（250 测试 PASS）
- [x] **`v0.4.0-w2`（`Wave Plus W1+W2 · G17/G18/G22/G23`）**｜280 卡增量 DAG、软 3D 舞台与越轴告警、2.5D A-1 合成器、0 积分 `Animatic` 预演、五轨 `FCPXML 1.9` 与四仓 6 卡联调（293 测试 + RTX 5070 NVENC + Live CDP 双轨终审 PASS）
