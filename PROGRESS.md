# PROGRESS — `flow-video-director`

- **当前阶段**：**`v0.2.0` 四模式全栈导演台已封版热部署**（新增 `narrative_cut` 时空双锁叙事引擎、Studio 洋葱皮靶心与非破坏异步后期台、`pack_03_narrative_cinema` 三画幅电影动效包、`colab_3d_v2v` 0 算力线框预演与无头 Blender 编译器，以及 2TB Google Drive 双模云端 ComfyUI + 本机 `127.0.0.1:8188` 透明鉴权代理桥；`128/128` 单测 + 真机浏览器双轨验收 `PASS`）
- **单一硬门禁**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\check.ps1`（Python 3.12 下 `128/128` 单测全绿，零 `cv2` / 零外网依赖 / 零字节码残留）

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
