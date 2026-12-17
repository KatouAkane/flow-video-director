# PROGRESS — `flow-video-director`

- **当前阶段**：**`v0.3.0`（`G1→G12→G13` Stage 2 全面收官 + Windows 11 & RTX 5070 & 真机浏览器双轨终审封版）**（2026-12-17）——交付 Windows 原生 NTFS `FILE_ID_INFO`/`NtCreateFile` 安全句柄边界与非覆盖原子发布（`_windows_pv_fs.py`，Windows 11 真机 `5/5` 拒绝 8.3 短名/软硬链接/宽权限）、`Pack_04` 1080p60/1080p50 干声三态口型驱动 + MuseWish 单母带 AAC 合成管线（`pv_film*.py`）、在线 Studio 鉴权逐镜运镜曲线版本化持久化（`scene_motion.py`，离线 `file://` 保持纯只读）、本地防重扣费原子账本（`flow_jobs_ledger.py`，修复 Windows CPython 3.12 `os.replace` 后 `lstat`/`fstat` `st_ctime_ns` 语义差异）及人工审批门控 Seedance 提供方适配（`seedance_provider.py`）；Windows 11 `250` 项单测 + RTX 5070 `h264_nvenc` 实片 + 双主题三画幅浏览器视觉验收（对比度 `>=4.56:1`）全绿。
- **诚实实测边界**：未发起真实付费 Seedance API 网络请求；Windows 本地账本声明为进程重启级原子替换（不宣称掉电级 NTFS 元数据持久证明）；本机若未安装 `ffprobe.exe`，`test_g12_pv_film` 编码探针按与 `G7` 一致的预检规则跳过（Ubuntu CI 已跑通全帧 `ffprobe` 解码证据）。
- **单一硬门禁**：Windows `powershell -NoProfile -ExecutionPolicy Bypass -File .\check.ps1` + `npm.cmd run flow:check` ｜ Linux `python3 -B scripts/check_portable.py`（零 `cv2` / 零外网依赖 / 零字节码残留）

## 里程碑清单

- [x] **`T000`｜顶层需求收敛（`/grill-me` 9 分支拍板）+ 标准插件骨架 + `PROJECT_RULES.md` / `ARCHITECTURE.md` / `project_plan.schema.json` 冻结**（2026-12-07）
- [x] **`M1`｜0-Token Python 心脏引擎（`quote_gate` / `frame_qa` / `clean_patch` / `audio_sync` / `colab_burst` / `fast_assembler` / `director_cli` + 31 项离线单测）** — *Codex `Astra` 交付，`Carbon High` 盲审 `PASS`*（2026-12-08）
- [x] **`M2`｜消化 M1 3 项 P2 + `SKILL.md` 双主线导演 SOP + `pack_01/02` 50/60fps MIT 离线动效包 + 双主题导演台 + 镜像部署**（2026-12-08）
- [x] **`R1~R6`｜全仓红队审计与 `sync-plugin.ps1` Tier-1/Tier-2 事务恢复加固 + `55/55` 回归单测 + `v0.1.0` 封版** — *独立只读验收 `PASS`*（2026-12-08）
- [x] **`v0.1.5`（`V015-REWORK`）｜全栈升级：本地 `studio_server`（同源 Token 鉴权 + Windows 早退请求体安全排空 + 在线 Gate 2 质检灯箱）、双主题精密光学 NLE 导演台（按镜头类型门控水印 HUD + WCAG AA `>=5.77:1`）、无头浏览器 `pack_renderer`、`pack_01/02` 三画幅（`16:9`/`9:16`/`1:1`）逐帧精修台与卖点矩阵抽屉 + `87/87` 单测** — *Codex `GPT-6.2 Sol` 修复 + `Carbon High` 双轨复审 `PASS`*（2026-12-12）
- [x] **`v0.1.6`（`V016-TIER3-HOTSYNC`）｜`sync-plugin.ps1` Tier-3 叶子文件级事务热同步与五阶段崩溃恢复（支持 Antigravity 运行期递归持有 `skills/` 目录句柄下零停机原子热更新）+ `93/93` 单测** — *Codex `GPT-6.2 Astra` 构建 + `Carbon High` 盲审 `PASS` 并实机热部署*（2026-12-13）
- [x] **`V020-PLAN`｜`v0.2.0` 全分支 `/grill-me` 架构收敛与三波次施工宪章冻结（`docs/V020_MASTER_PLAN.md`）**（2026-12-13）
- [x] **`V020-W1`｜Schema `v0.2` + 时空双锁 `narrative_lock.py` + 叙事连戏/J-L Cut/外挂字幕 + Studio `work/processed` 非破坏异步后端 + `108/108` 单测** — *Codex `GPT-6.2 Astra` 构建 + `Carbon High` 盲审 `PASS`*（2026-12-13）
- [x] **`V020-W2`｜Studio 洋葱皮靶心 HUD + 非破坏后期交互台 + `pack_03_narrative_cinema` 三画幅电影动效包 + `115/115` 单测** — *Codex `GPT-6.2 Astra` 构建 + `Carbon High` 代码/浏览器双轨盲审 `PASS`*（2026-12-13）
- [x] **`v0.2.0`（`V020-W3` 收官）｜`colab_3d_v2v` 声明式 3D 运镜（0 算力纯 NumPy 线框预演 + 无头 Blender 编译器）+ 2TB Drive 14 底座双模云端 ComfyUI + 本机 `127.0.0.1:8188` HTTP/`/ws` 透明鉴权代理桥 + `128/128` 单测** — *Codex `GPT-6.2 Astra` 构建 + `Carbon High` 双轨终审 `PASS` 并实机热同步*（2026-12-13）
- [x] **`v0.3.0-g9`（`G1→G4→G7 已验子集→G9` 收官）｜`studio_web` TS 模块化重铸 + Bunko/Comfy/MuseWish 开放协议桥 + F1 Ingredients 手工包/Gate 0 锁 + F2 本地 Cubic Bézier 运镜草稿台与 `Pack_04` 2.5D 合成内核 + RTX 5070 `h264_nvenc` 实片验证 + `PolyForm` 防商用协议封版（`222` 测试 PASS）** — *Dot `6×6.3 Astra` 构建 + `Carbon High` Windows/浏览器双轨终审 `PASS`*（2026-12-17）
- [x] **`v0.3.0`（`G12→G13` Stage 2 正式封版）｜Windows 原生 NTFS `NtCreateFile` 安全落盘与跨进程租约 + `Pack_04` 1080p 带声口型成片管线 + Studio 逐镜运镜曲线持久化 + 防重扣费原子账本 `flow_jobs_ledger` 与审批门控 `seedance_provider`（`250` 测试 + 双轨终审 PASS）** — *Dot `6×6.3 Astra` 构建 + `Carbon High` Windows 11/浏览器双轨终审 `PASS` 并热同步*（2026-12-17）
