# PROGRESS — `flow-video-director`

- **当前阶段**：`M1` 0-Token Python 心脏引擎盲审通过并原子提交 → 待启动 `M2`（建议切换纯 `Gemini 4 Neon (High/XHigh)` + Browser Subagent）
- **单命令门禁**：`python -m unittest discover -s tests -p "test_*.py" -v`（31/31 通过，`0.84s`，零 `cv2` 依赖）

## 里程碑清单

- [x] **`T000`｜顶层需求收敛（`/grill-me` 9 分支拍板）+ 标准插件骨架 + `PROJECT_RULES.md` / `ARCHITECTURE.md` / `project_plan.schema.json` 冻结**（2026-12-07）
- [x] **`M1`｜0-Token Python 心脏引擎（`quote_gate` / `frame_qa` / `clean_patch` / `audio_sync` / `colab_burst` / `fast_assembler` / `director_cli` + 31 项离线回归单测）** — *Codex `Astra` 交付，`Carbon High` 盲审 `PASS`（0 P0 / 0 P1 / 3 P2，归档于 `20261208-0019-M1-CORE-ENGINE-core-engine`）*（2026-12-08）
- [ ] **`M2`｜`SKILL.md` 导演主控 SOP + `pack_01/02` HTML/CSS/GSAP 50fps 动效包 + `director_board.html` 浏览器视觉验收 + `sync-plugin.ps1` 部署**（顺手消化 M1 的 3 项 P2 建议）
- [ ] **`R1`｜全仓异构红队盲审（Codex `AUDIT`）与 `v0.1.0` 封版**
- [ ] **`v0.2`（后续规划）｜`narrative_cut`（`zahT3` 跨镜头几何锁弧顶）+ `colab_3d_v2v`（Colab 无头 Blender / 3DGS → Flow V2V）**
