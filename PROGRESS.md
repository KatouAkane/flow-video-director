# PROGRESS — `flow-video-director`

- **当前阶段**：`M2` 导演主控 SOP + 双 MIT 代码动效包 + 双主题导演台已完成双轨验收并镜像部署 → 已生成 `R1` 全仓只读红队盲审单（派发 Codex `GPT-6.2 Astra + 高`）
- **单命令门禁**：`python -m unittest discover -s tests -p "test_*.py" -v`（36/36 通过，`<1.1s`，零 `cv2` / 零外网依赖）

## 里程碑清单

- [x] **`T000`｜顶层需求收敛（`/grill-me` 9 分支拍板）+ 标准插件骨架 + `PROJECT_RULES.md` / `ARCHITECTURE.md` / `project_plan.schema.json` 冻结**（2026-12-07）
- [x] **`M1`｜0-Token Python 心脏引擎（`quote_gate` / `frame_qa` / `clean_patch` / `audio_sync` / `colab_burst` / `fast_assembler` / `director_cli` + 31 项离线单测）** — *Codex `Astra` 交付，`Carbon High` 盲审 `PASS`（0 P0 / 0 P1 / 3 P2，归档于 `20261208-0019-M1-CORE-ENGINE-core-engine`）*（2026-12-08）
- [x] **`M2`｜消化 M1 3 项 P2 + `SKILL.md` 双主线导演 SOP + `pack_01/02` 50/60fps MIT 离线动效包 + `director_board.html` 亮/暗双主题打磨 + 双轨（36 单测 / 10 CLI 子命令 / 浏览器视觉 QA）验收 + `sync-plugin.ps1` 部署** — *Antigravity `Neon XHigh` + Browser QA `PASS`（0 控制台报错）*（2026-12-08）
- [ ] **`R1`｜全仓异构红队盲审（Codex `AUDIT` · `GPT-6.2 Astra + 高`）与 `v0.1.0` 封版**
- [ ] **`v0.2`（后续规划）｜`narrative_cut`（跨镜头几何锁弧顶）+ `colab_3d_v2v`（Colab 无头 Blender / 3DGS → Flow V2V）**
