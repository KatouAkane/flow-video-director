# PROGRESS — `flow-video-director`

- **当前阶段**：**`v0.3.0-g9`（`G1→G4/F0→G7/F1/F2 已验子集→G9` 云端重铸 + Windows 11 双轨终审封版 + `PolyForm-Noncommercial-1.0.0` 协议加固）**（2026-12-17）——完成 `studio_web` 全 TS 模块化导演台、开放协议桥（`stage1.py`）、F1 Flow Ingredients 手工素材包与 Gate 0 绑定、F2 本地预览 Cubic Bézier 运镜曲线草稿台（修复 `#flow-scene-draft` 输入框/滑块与 SVG 比例）、`Pack_04` 合成引擎及去个人绝对路径净化；RTX 5070 Laptop 实测 `render_pack` 真实硬件编码 `codec="h264_nvenc"`；Windows 11 `222` 项测试 + `flow:check` + 双主题三画幅浏览器视觉验收全绿。
- **诚实未签边界**：`Pack_04` owner CLI 安全描述符落盘（`pv_project_fs.py`）显式限定 Linux（Windows 安全失败关闭）；F1 远端供应商真机联调、运镜持久化回写、全尺寸带声成片与剪映导出留待后续波次。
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
