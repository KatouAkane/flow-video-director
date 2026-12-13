# `V020` Flow Video Director `v0.2.0` 总架构蓝图与三波次施工宪章

> **状态**：已通过 `/grill-me` 全分支拍板冻结（2026-12-13），作为 `V020-W1`、`V020-W2`、`V020-W3` 及 `R7` 红队终审的唯一上游架构契约。  
> **基线**：`v0.1.6`（`a644c06`，`93/93` 单测全绿，Tier-3 叶子文件级在线热同步已实机生效）。  
> **核心定位**：在严守账号零封号红线、本机零 `cv2` / 零外网新增 `pip` 依赖与 RTX 5070 Laptop（8GB VRAM · NVENC）硬件护栏的基础上，将 `flow-video-director` 从「TVC 微距宣传片 + 4K 循环壁纸双模引擎」升级为 **「多镜时空锁弧顶叙事短片（`narrative_cut`）· Studio 非破坏全闭环制片台 · Colab 3D 声明式运镜控机位与 2TB Google Drive 双模云端 ComfyUI 透明代理工作站（`colab_3d_v2v`）」** 的 `v0.2.0` 完整导演系统。

---

## 1. `/grill-me` 已冻结核心架构决策总表

| 决策域 | 冻结定案 | 核心约束与不可违背边界 |
| :--- | :--- | :--- |
| **D1. 总体版图与三单切片** | **一次冻结 `v0.2.0` 全量契约，拆分为 `W1`（纯后端）→ `W2`（视觉与动效包）→ `W3`（Colab 3D & 云端 ComfyUI 透明桥）三张高命中工单** | 每一波独立跑绿 `.\check.ps1`（既有 `93` 项单测零回归）；涉及前端 HTML/CSS/动效包的 `W2` 与 `W3` 必须加跑内置 `browser` 子代理深/浅双主题与 `16:9` / `9:16` / `1:1` 三画幅真机视觉验收。 |
| **D2. `narrative_cut` 时空双锁引擎** | **空间 `<= 1.18x` 微过扫锁弧顶靶心 + 时间鼓点窗内轮廓/动能连续切点搜索** | 100% 基于 `Pillow + NumPy + FFmpeg`（严禁引入 `cv2`）：① 空间锁支持纯 NumPy Sobel 梯度显著性弧顶/质心自动检测 + 手动归一化锚点覆盖，通过 `zoom in [1.00, 1.18]` 安全微过扫裁剪将各镜主体锚点锁死到全局目标屏幕坐标 `target_anchor_norm`（默认 `[0.5, 0.382]`），变换参数同步写入 `FFmpeg` 滤镜链与剪映草稿 `clip.{scale, transform}`；② 时间锁在相邻镜头 QA 可用窗口与 BPM 鼓点容差窗内，联合评估 ROI 边缘梯度余弦相似度与运动能量连续性，自动挑选最顺滑的 Match-Cut 进出帧。 |
| **D3. 叙事跨镜连戏与声画语法** | **单镜 `bunko` 角色绑定 + 首尾异帧/净尾帧一键接力 + 角色友好提示词编译 + J/L-Cut 与外挂字幕轨** | ① 单镜支持独立 `character_id`（解析 `bunko-illustrator` `visual_dna.json` 的 `locked_ref_image` 与 `palette_hex`）及 `start_ref_image` / `end_ref_image` / `relay_from_prev_tail`（从前镜 QA 截尾并去水印后的净尾帧自动提取接力首帧）；② 修正 `quote_gate.py` 提示词编译器：仅 `tvc_trailer` 注入 `"ZERO bare skin"`，`narrative_cut` 去除该硬编码以免误伤人物镜头，改为注入弧顶构图靶点、运镜连续方向及禁文字/禁水印硬约束；③ 支持单镜 `audio_lead_sec in [-0.30, 0.30]`（J-Cut 干声先入 / L-Cut 延后）与 `subtitle_line`（编译独立 `.srt` 及剪映 `text` 字幕轨，严禁交由视频模型画字）。 |
| **D4. Studio 非破坏后期轨道与异步任务** | **`work/processed/` 非破坏落盘 + `/api/job` 单线程异步进度 + 声明式跨工作区生态白名单** | ① 在线去水印（`clean-patch`）与无缝循环闭合（`close-loop`）一律输出至 `work/processed/<shot_id>.mp4`，净尾帧输出至 `work/relays/<shot_id>_tail.png`，**永久保留 `inbox/<shot_id>.*` 原始 `720p` 素材不被覆盖**；时间线编译器仅在 `processed.mtime_ns >= inbox.mtime_ns` 时优先选用后期片；② `code_motion_card` 支持单镜 `motion_pack` 覆盖并从 `typography` / `pack_config` 注入 `__configure` 直渲至 `inbox/<shot_id>.mp4`；③ 新增后台单工作线程 `/api/job`（阶段与百分比进度轮询），同时 100% 保持既有同步 `/api/*` 接口兼容；④ Studio 沙箱放行已在工程单 `plan` 内显式声明的本机 `muse-wish-studio` / `bunko-illustrator` 只读路径（仍硬拦 UNC、设备名、NTFS ADS 与未声明越界路径）。 |
| **D5. Studio 洋葱皮靶心 HUD 与 `pack_03`** | **监视器几何弧顶靶心/前镜洋葱皮叠影 + 新增 `pack_03_narrative_cinema` 100% MIT 电影叙事动效包** | ① Studio 监视器新增可切换「弧顶锁靶心拖拽 + 前镜尾帧洋葱皮半透明叠影（Onion-Skin Match）」与异步任务进度抽屉；② 新增第三套确定性离线动效包 `pack_03_narrative_cinema`（章节序幕卡 / 角色登场铭牌含 `bunko` 色板徽章 / 电影演职员尾卡），完整实现 `__seekFrame` / `__configure` / `__setRenderMode` / `__getTimelineMeta`，自适应 `16:9` / `9:16` / `1:1` 零溢出且零外网请求。 |
| **D6. `colab_3d_v2v` 声明式 3D 运镜管线** | **本机纯 NumPy 0 算力线框运镜秒预演 + Colab 无头 Blender（灰白模 / `.glb` / 预建 `.ply` 点云）双模输出** | ① 工程单支持声明式 `camera_rig_3d`（`orbit` / `dolly_in` / `crane_arc` / `turntable_macro` / `fpv_track` + 焦距/起止方位俯仰角）与场景源（内置几何灰模、`.glb`、预建 `.ply` 点云；不跑耗时的原始视频 COLMAP 从零训 3DGS）；② 本机纯 NumPy 透视投影秒出 `work/wireframe_preview/<shot_id>.mp4` 先验机位；③ Colab 无头 Blender 产出 `720p` 灰模运镜片（直供 V2V API 与「左 3D 线框 vs 右 4K 实拍」`--making-of` 花絮）+ 精确首/中/尾关键帧（含 Canny/Depth 通道）。 |
| **D7. 2TB Google Drive 双模云端 ComfyUI 与 `127.0.0.1:8188` 透明代理桥** | **全量 2TB Drive 持久化 +「批处理即焚 / 常驻远程工作站」双模 + 云端 256-bit 令牌门卫 & 本机 `:8188` 透明代理桥** | ① **全量 Google Drive 持久化**：底座、ControlNet、IP-Adapter 与 LoRA 统一存 `/content/drive/MyDrive/ComfyUI-Shared/`，文件名 100% 对齐 `comfy-scratch` 14 套底座 `ckptName`；启动仅验 `os.path.getsize == expected_bytes`（严禁对大模型算 SHA-256），并将当次激活底座高速拷入 `/content/nvme_cache/` 软链挂载消除 FUSE 读盘卡顿；② **双运行模式**：`one_shot_batch` 跑完 3D 关键帧上材质/超分即刻在 `finally` 执行 `runtime.unassign()`；`persistent_remote_backend` **不设激进短时强杀**，支持长时间反复调参出图，直到用户在 Studio / CLI 点击「收工同步 Drive 并销毁实例」（调用鉴权端点 `/__flow__/teardown` 刷盘并触发 `runtime.unassign()`）或进程异常退出时才在顶层 `finally` 销毁；③ **零改配置跨三插件共享**：云端隧道前置 256-bit Bearer 门卫防公网扫端口蹭卡，本机 `colab_bridge.py` 监听 `127.0.0.1:8188`（可改端口）透明转发 HTTP + `/ws` 去噪流并自动注令牌，让 `comfy-scratch`、`bunko-illustrator` 与本插件直接把云端 L4/A100 当本地大显卡无缝使用；④ `quote_gate.py` 统一汇总估算 Colab 预计 CU、垫图积分与 Flow 视频积分。 |

---

## 2. Schema `v0.2` 增量契约（100% 向后兼容 `v0.1.6`）

`schemas/project_plan.schema.json` 保持 `additionalProperties: false` 严格白名单，所有新增字段均为可选或新枚举分支，确保现有 `example_tvc_trailer.json`、`example_live_wallpaper.json` 及 `93` 项单测零修改通过：

1. **顶层增量属性**：
   - `mode`：枚举扩为 `["tvc_trailer", "live_wallpaper", "narrative_cut", "colab_3d_v2v"]`；
   - `narrative_arc_lock`（`object`，可选）：
     - `enabled`（`boolean`，`narrative_cut` 默认 `true`）
     - `target_anchor_norm`（`[tx, ty]`，`0.05..0.95`，默认 `[0.5, 0.382]`）
     - `max_zoom`（`number`，`1.0..1.18`，默认 `1.14`）
     - `match_cut_weight`（`number`，`0.0..1.0`，默认 `0.6`）
   - `colab_workspace`（`object`，可选）：
     - `lifecycle_mode`：`enum ["one_shot_batch", "persistent_remote_backend"]`（默认 `"one_shot_batch"`）
     - `gpu_tier`：`enum ["colab_l4", "colab_a100"]`（默认 `"colab_l4"`）
     - `drive_shared_root`：`string`（默认 `"/content/drive/MyDrive/ComfyUI-Shared"`）
     - `preload_pack_ids`：`array[string]`（对齐 `comfy-scratch` `packId`，启动时预热至 `/content/nvme_cache`）
     - `local_bridge_port`：`integer`（`1024..65535`，默认 `8188`）
2. **单镜 `shots[*]` 增量属性**：
   - `kind`：枚举扩为 `["static_4k_brand", "flow_macro_video", "flow_loop_wallpaper", "code_motion_card", "flow_narrative_video", "colab_3d_v2v_shot"]`；
   - `motion_pack`（`string`，可选）：单镜覆盖顶层 `motion_pack`（支持 `pack_01_tvc_macro` / `pack_02_product_launch` / `pack_03_narrative_cinema` / `fast_ffmpeg`）；
   - `pack_config`（`object`，可选）：透传给动效包 `window.__configure(config)` 的自定义键值对象；
   - `character_id`（`string`，可选）：单镜覆盖绑定 `bunko-illustrator` `visual_dna.json` 中的角色 ID；
   - `start_ref_image` / `end_ref_image`（`string`，可选）与 `relay_from_prev_tail`（`boolean`，默认 `false`）；
   - `arc_anchor_norm`（`[ax, ay]` 或 `[ax, ay, radius]`，可选）：手动指定当前镜头主体弧顶归一化坐标；省略时在 `narrative_cut` 下由 `narrative_lock.py` 自动提取梯度显著性质心；
   - `audio_lead_sec`（`number`，`-0.30..0.30`，默认 `0.0`）：J-Cut（负数，声音先入上一镜尾部）或 L-Cut（正数，声音延后进入）；
   - `subtitle_line`（`string`，可选）：外挂纯净台词/旁白字幕（仅进 `.srt` 与剪映字幕轨，绝不拼入生图/生视频 Prompt）；
   - `camera_rig_3d`（`object`，`colab_3d_v2v_shot` 必填）：
     - `scene_source`：`enum ["procedural_blockout", "glb_asset", "ply_pointcloud"]`
     - `asset_path`：`string`（`glb_asset` / `ply_pointcloud` 时必填）
     - `preset`：`enum ["orbit", "dolly_in", "crane_arc", "turntable_macro", "fpv_track"]`
     - `fov_deg`（`18..90`，默认 `35`）、`yaw_start_deg` / `yaw_end_deg`、`pitch_start_deg` / `pitch_end_deg`、`distance_start` / `distance_end`
     - `stylize_mode`：`enum ["textured_direct", "comfy_controlnet", "cloud_image_model"]`（默认 `"comfy_controlnet"`）

---

## 3. 三波次递进施工路线图（`V020-W1` → `V020-W2` → `V020-W3` + `R7`）

### Wave 1：`V020-W1`｜Schema `v0.2`、时空双锁 `narrative_lock.py`、叙事连戏语法与 Studio 非破坏异步后端（纯后端零 UI 破坏）
- **推荐路由**：Codex `GPT-6.2 Astra + 高` → Antigravity `Carbon High` 代码轨盲审
- **交付范围**：
  1. **Schema `v0.2` 与 `quote_gate.py` 升级**：扩展 `project_plan.schema.json` 与 `validate_project_plan`；新增 `schemas/example_narrative_cut.json`；修正 `prompt_blocks`（`narrative_cut` / `colab_3d_v2v` 不硬拼 `"ZERO bare skin"`，注入构图锚点、运镜衔接与禁字硬约束）；支持单镜 `character_id`、`start_ref_image`/`end_ref_image`/`relay_from_prev_tail` 及 `colab_workspace` CU 预估；
  2. **新增 `skills/flow-director/scripts/narrative_lock.py`（纯 `NumPy + Pillow`）**：实现 Sobel 梯度显著性弧顶自动检测、手动 `arc_anchor_norm` 覆盖、`<= 1.18x` 安全微过扫裁剪变换求解（`compute_arc_lock_transform`）、相邻镜头鼓点容差窗内 ROI 边缘余弦相似度 + 运动动能连续性切点优选（`optimize_narrative_cut_points`），以及净尾帧提取器（`extract_clean_relay_tail`）；
  3. **`fast_assembler.py` 叙事合片与剪映同步**：支持 `work/processed/<shot_id>.mp4` 时间戳新鲜度优先解析；将 `arc_transform` 接入 `assemble_timeline` `FFmpeg` `scale+crop` 滤镜与剪映草稿 `clip.{scale, transform}`；支持 `audio_lead_sec` J/L-Cut 音轨混流与 `subtitle_line` 导出 `output/subtitles.srt` + 剪映 `text` 字幕轨；放行工程单已声明的跨盘生态只读路径；
  4. **`studio_server.py` 与 `director_cli.py` 全闭环接口**：新增后台单工作线程任务管理器（`POST /api/job`、`GET /api/job` 及 `/api/state` 进度摘要），支持在线非破坏 `clean-patch`、`close-loop`、`extract-tail`、`arc-lock`、`render-pack`（单镜 `motion_pack` + `typography`/`pack_config` 直渲 `inbox/`）与 `making-of`，同时保持既有同步接口与 `93` 项单测 100% 兼容。

### Wave 2：`V020-W2`｜Studio 洋葱皮靶心 NLE 工作台与 `pack_03_narrative_cinema` 三画幅电影动效包
- **推荐路由**：Codex `GPT-6.2 Astra + 高`（带精确 UI Design Tokens 与三画幅边界约束）→ Antigravity `Carbon High` 代码轨 + 内置 `browser` 子代理（Dark/Light + `16:9` / `9:16` / `1:1`）双轨视觉验收
- **交付范围**：
  1. **`director_board.py` Studio 升级**：监视器叠加可切换「弧顶靶心十字拖拽 + 前镜净尾帧洋葱皮叠影对比滑杆」；单镜卡片接入非破坏后期工具栏（在线去水印 / 循环闭合 / 提尾帧接力 / 动效包直渲）与后台 `/api/job` 实时阶段进度条；展示 J/L-Cut、角色色板胶囊与外挂字幕预览；
  2. **新增 `skills/flow-director/packs/pack_03_narrative_cinema/`**：100% MIT 纯离线确定性电影叙事字卡包（序幕章节卡 `act_prelude`、角色铭牌卡 `character_plate` 自动渲染 `bunko` `palette_hex`、演职员谢幕卡 `credits_outro`），接入 `pack_renderer.py` `PACK_IDS`，覆盖 `16:9` / `9:16` / `1:1` 三画幅容器查询防溢出与 `50/60fps` 逐帧渲染单测。

### Wave 3：`V020-W3`｜`colab_3d_v2v` 声明式 3D 运镜、2TB Drive 双模云端 ComfyUI 与 `127.0.0.1:8188` 透明代理桥 + `R7` 红队封版
- **推荐路由**：Codex `GPT-6.2 Astra + 高` 施工 → Codex `GPT-6.2 Astra/Sol + 高` `R7` 全仓异构红队盲审 → Antigravity `Carbon High` 终验、打 `v0.2.0` Tag 与 Tier-3 在线热同步
- **交付范围**：
  1. **新增 `skills/flow-director/scripts/camera_rig_3d.py`**：本机纯 `NumPy + Pillow` 3D 透视投影秒出 `720p` 线框运镜预览（零外部 3D 依赖）+ Colab 无头 Blender 脚本编译器（支持几何灰白模、`.glb`、预建 `.ply` 点云，同步输出 `clay_720p.mp4` 供花絮/V2V 及首/中/尾 Canny/Depth/RGB 关键帧）；新增 `schemas/example_colab_3d_v2v.json`；
  2. **升级 `colab_burst.py` + 新增 `colab_bridge.py`**：支持 2TB Google Drive `/content/drive/MyDrive/ComfyUI-Shared` 全量持久化（对齐 `comfy-scratch` 14 套底座 `ckptName`，`os.path.getsize == expected_bytes` 校验 + 激活底座拷入 `/content/nvme_cache` 软链提速）；同时支持 `one_shot_batch`（跑完即 `runtime.unassign()`）与 `persistent_remote_backend`（云端 256-bit Bearer 门卫 + `/__flow__/teardown` 显式收工刷盘销毁 + 异常退出兜底 `finally: runtime.unassign()`）；本机 `colab_bridge.py` 提供 `127.0.0.1:8188` HTTP + RFC 6455 `/ws` 透明注令牌代理桥，并在 Studio 顶栏集成云端连接状态与一键「收工同步 Drive 并销毁实例」按钮；
  3. **更新 `SKILL.md`、`ARCHITECTURE.md`、`README.md` 与 `plugin.json` (`0.2.0`)**，跑通 `R7` 全仓红队审计与双轨终验后封版热部署。
