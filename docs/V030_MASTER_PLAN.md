# `V030` Flow Video Director `v0.2.1 → v0.3.0` 总架构蓝图（TS 前端重铸 · 四级算力金字塔 · AI 原生轻量「类 AE」多图层合成台）

> **状态**：2026-12-15 经 `/grill-me` 全分支拍板冻结，隶属全工作区总蓝图 `../../../docs/SE_MASTER_ROADMAP.md` 战线 2C。
> **当前基线**：`v0.2.0`（`2ca9299`，`128/128` 单测全绿）；许可证定位升级为 **`All Rights Reserved` 个人/工作室私享终局成片总装厂**。
> **核心跃迁**：
> 1. **彻底去屎山重铸（选项 2+）**：废除 `director_board.py`（1,056 行 Python 字符串硬拼 HTML/JS），重铸为独立强类型 **TypeScript + Canvas2D/WebGL2 前端 `studio_web/`**（`esbuild` 零依赖静态直出，单文件 `<= 800` 行，与 `Comfy` / `MuseWish` / 第 5 仓共享工业级 UI Token 与时间轴原语）；并将 `pack_renderer.py` 升级为 **CDP 内存管道直喂 `FFmpeg stdin` 零临时 PNG 落盘直出 `4K 60fps NVENC`**。
> 2. **四级算力省积分金字塔（省下 `75%+` 商业视频额度）**：无缝统合 Tier 0 本机 0 积分类 AE 60fps 动效 + Tier 1 本机 8G `Wan 2.2 TI2V-5B` 首尾帧超分 4K + Tier 2 云端 `:8188` `Wan 2.2-S2V-14B`（Apache-2.0 真唱干声驱动角色演唱） + Tier 3 `Google Flow (Veo 3.1) Ingredients` 食材包与国内免代理 **火山方舟 `Seedance 2.0 / 2.5` 官方 API**（内置「首尾帧插值 vs 多参考图 Omni-Ref」互斥自动路由防 400 报错，统一受 Gate 0 人民币/积分双报价硬门禁保护）。
> 3. **内置 AI 原生轻量「类 After Effects」多图层合成台（`Flow Motion Compositor`）**：JSON 声明式场景树（AI 可直写、人工可拖拽精修），支持 **2.5D Z 轴多平面 35mm 摄像机（支持巨幅标题穿插在人物立绘背后、背景前面）**、**多图层关键帧 & 贝塞尔速度曲线编辑器（Graph Editor）**、以及**直接绑定 `MuseWish` 鼓点峰 `impact_peaks_ms` 与 `vocal_dry.wav` 干声包络的 `wiggle` 震屏、双层动漫 `Fake Deep Glow` 辉光、击打方向模糊/RGB 色散与二次元三态立绘对口型**！

---

## 1. 四波次递进施工宪章（`Wave E2` → `V030-F0` → `V030-F1` → `V030-F2`）

### Wave E2（`v0.2.1` 轻量协议先行单）｜跨四仓开放协议咬合与云底座单源化
- **核心交付**：
  1. **云底座单源同步**：`colab_burst.py` 改为自动解析同步 `dsh-plugin-comfy-scratch` 的精选底座目录（消除双份手工维护漂移）；
  2. **双格式角色卡 + `MuseWish/beat-grid/1` 精准时钟**：兼容 `.character-card.json` 与 `visual_dna.json`；原生消费 `beat_grid_storyboard.json`（修正 `6/8` 复拍子四分音符时钟，提取毫秒级 `impact_peaks_ms` 鼓贝斯峰、`section_cuts[].climax` 与 `words[]` 三语注音生成双行卡拉 OK 字幕及剪映草稿轨）；
  3. **`import-storyboard` & 联邦探针**：一键将 Comfy 分镜导出包转为 `video_project.json`，同时补齐跨平台 Linux 门禁 `scripts/check_portable.py` 与标准 `/api/health` 联邦探针。

### Wave F0（`V030-F0` 去屎山基座重铸单）｜`studio_web/` 全 TS 前端重铸 & CDP→FFmpeg 零落盘内存压片管道
- **推荐编队**：云端 `Dot` 阵型 B（`5 路 git worktree + 1 红队` = `6 × GPT-6.3 Astra Ultra/Persistent`）
- **核心交付**：
  1. **剥离并重写 `studio_web/`（TypeScript + `esbuild`）**：将 `director_board.py` 瘦身为纯 JSON 状态装饰器（`<= 300` 行），新建 `skills/flow-director/studio_web/src/{types, state, monitor-hud, timeline, inspector, job-drawer}/` 强类型前端并预编译为纯净无外部 CDN 静态包，100% 继承既有洋葱皮弧顶靶心 HUD、Gate 2 灯箱与暗/亮双主题 WCAG AA `>= 4.5:1`；
  2. **零临时盘写放大逐帧管道（`pack_renderer.py`）**：通过无头 Chromium CDP 捕获帧字节流直接经内存管道写入 `ffmpeg -f image2pipe -i - ... -c:v h264_nvenc`（无 NVENC 自动回退 `libx264`），消除数千张 PNG 落盘 I/O 瓶颈，渲染提速 `35%+` 且零 SSD 写磨损。

### Wave F1（`V030-F1` 四级算力金字塔单）｜混合省积分路由、Flow Ingredients 食材包、火山 `Seedance 2.5` 防冲突 API 与云端 `Wan-S2V`
- **推荐编队**：云端 `Dot` 阵型 B（`6 × GPT-6.3 Astra Ultra/Persistent`）
- **核心交付**：
  1. **单工程四级算力混合路由（`provider_tier` per shot）**：
     - `tier0_local_ae_60fps`（0 积分，走内置类 AE 合成器与代码动效包）；
     - `tier1_local_comfy_wan5b`（0 积分，调度本机 `:8188` `Wan 2.2 TI2V-5B` `480p/540p` 首尾帧微动效 + 8GB 显存礼让 `/v1/free` → 自动串接 `realesrgan -t 256` 超分 4K）；
     - `tier2_cloud_comfy_s2v`（调度云端 `:8188` 透明桥运行 Apache-2.0 **`Wan 2.2-S2V-14B`**，输入单张锁脸角色图 + `MuseWish` 裁切段落 `vocal_dry.wav` 直驱角色半身/全身演唱表演，或 `Wan 2.2 14B FLF2V`）；
     - `tier3_commercial_hero`（商业重头戏镜头，严格过 `Gate 0` 事前积分 + 人民币双币报价熔断，未经人工 `approved_by_user = true` 严禁发包）。
  2. **Google Flow (`Veo 3.1`) Ingredients 食材包导出器**：将镜头绑定的角色三视图原画卡、去白边透明立绘、核心器物与场景参考图自动打包为结构化 `flow_ingredients/` 清单与五段式镜头词，并支持按镜头设置原生音频保留策略（`keep_veo_dialogue` / `keep_asmr_foley` / `mute_for_mv`）；
  3. **国内免代理火山方舟 `Seedance 2.0 / 2.5` 官方 API 适配器（`seedance_provider.py`）**：密钥仅读环境变量或 `~/.flow-director/providers.json`（严禁入工程单）；**编译器静态强制互斥路由**——当镜头同时具有首尾锁脸帧（`start_ref_image` + `end_ref_image`）时自动走 `Keyframe Interpolation` 载荷（剥离 `reference_images`），当无尾帧锁死且需多图保角色时走 `Omni-Reference` 载荷，从根源杜绝 Seedance API 混传 `400` 错误！

### Wave F2（`V030-F2` 旗舰成片王牌单）｜第五模式 `music_mv_pv` + AI 原生轻量「类 AE」多图层合成台（`Flow Motion Compositor`）+ `pack_04`
- **推荐编队**：云端 `Dot` 阵型 B（`6 × GPT-6.3 Astra Ultra/Persistent`）+ 本机 Antigravity 内置浏览器 `16:9 / 9:16 / 1:1` 视觉终审
- **核心交付**：
  1. **JSON 声明式类 AE 场景合成内核（`comp_layers[]`）**：
     - **2.5D Z 轴多平面虚拟摄像机（35mm/50mm FOV）**：支持远景背景层（`Z < -200` 景深柔化）、**人物背后巨幅动态字卡层（`-200 < Z < 0` Alpha Track Matte 遮罩纵深穿插）**、中景 Comfy 零白边角色立绘层（`Z = 0`）、前景花瓣/雨丝/光斑氛围粒子层（`Z > 0` 近景虚化），单摄像机推拉摇移自动解算真实多平面视差；
     - **可视化多图层时间轴 & 贝塞尔速度曲线编辑器（Cubic-Bezier Graph Editor）**：支持 `Position (X,Y,Z)`、`Scale`、`Rotation`、`Opacity`、`Blur` 与混合模式（`Normal / Add / Screen / Multiply`）打关键帧，内置日系新刊 PV / ボカロ MV 灵魂缓动预设（极速甩入急停 `Expo-Snap`、弹性冲击、呼吸悬停）与可拖拽贝塞尔控制柄；
     - **音频驱动表达式与全局调节层（Adjustment Layer）**：无需手 K 数百关键帧，直接绑定 `MuseWish` `impact_peaks_ms` 鼓点瞬态峰与 `vocal_dry.wav` 包络驱动：① `wiggle(freq, amp)` 摄像机打击震屏；② **双层动漫辉光（Fake Deep Glow：紧核高光 + 宽泛 Screen 柔光）**；③ 强拍瞬间 2~3 帧方向模糊 + RGB 色散分离 + 胶片颗粒与电影黑边；
  2. **0-Token 干声驱动二次元三态立绘对口型与眨眼合成器**：读取 `MuseWish` `vocal_dry.wav` 逐帧 RMS 与频谱开口度包络，驱动 Comfy 产出的角色「闭口 / 半张 / 张口 + 周期自然眨眼」透明立绘差分层，本机 0 积分秒出 60fps 丝滑唱歌镜头；
  3. **`pack_04_anime_book_pv` 番剧与轻小说新刊发售 PV 专属模板集**：预置角川/电击文库风新刊发售 PV（竖排台词冲击幕、角色登场色板铭牌、章节金句卡）与全曲动态歌词 MV 多套可拆解为 `comp_layers[]` 自由二次编辑的类 AE 母版，跑通 `R8` 全仓红队终审后封版 **`v0.3.0`**。
