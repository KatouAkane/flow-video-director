# PROJECT_RULES — `flow-video-director` 项目宪法（v0.4 · Wave Plus W2 契约冻结）

> **定位**：面向 Antigravity（Windows 11 + **NVIDIA GeForce RTX 5070 Laptop GPU 8GB VRAM · NVENC**）的**零封号 Google Flow 商业大片（`tvc_trailer`）、4K 无缝循环动态壁纸（`live_wallpaper`）、叙事连戏（`narrative_cut`）、3D 运镜（`colab_3d_v2v`）与 24fps 番剧整集预演导演插件**（仓库源码遵循根目录 `PolyForm Noncommercial License 1.0.0`，第三方依赖与动效包坚持 MIT/Apache-2.0 洁净室合规，见 `THIRD_PARTY_NOTICES.md`），松耦合打通 `muse-wish-studio`、`bunko-illustrator` 与 `dsh-plugin-comfy-scratch`。

---

## 1. 宿主形态与目录物理隔离红线（Antigravity Plugin Spec）

1. **标准包结构**：源码维护于 `<WORKSPACE_ROOT>/projects/flow-video-director/`，通过 `sync-plugin.ps1` 一键镜像至 `~/.gemini/config/plugins/flow-video-director/`：
   ```text
   flow-video-director/
   ├── plugin.json                        # 仅含官方白名单顶层字段 (name/displayName/version/description/logo/suggestedPrompts)
   ├── assets/logo.svg                    # >=128x128 10%留白高对比方形图标
   ├── rules/AGENTS.md                    # 纯 Markdown 无 frontmatter 常驻制片与风控铁律
   ├── docs/ARCHITECTURE.md               # T000 冻结接口、数学公式与 CLI 契约
   ├── schemas/project_plan.schema.json   # 视频工程单源真值 video_project.json Schema
   ├── skills/flow-director/
   │   ├── SKILL.md                       # 导演主控工作流与双模式 SOP (M2 完备)
   │   ├── packs/                         # Apache-2.0/MIT HTML+CSS+GSAP 可插拔动效剪辑包 (pack_01, pack_02)
   │   └── scripts/                       # 0-Token Python 心脏引擎 (M1 核心)
   └── tests/                             # 纯离线确定性回归单测 (Pillow + NumPy + stdlib wave)
   ```
2. **产出物零污染隔离**：所有制片工程、分镜单、Flow `720p` 原始素材、12 帧接触表、去水印帧与 `4K` 成片默认统一写入 **`<VIDEO_PROJECTS_ROOT>/<project_id>/`**（便携二进制存放于 `<VIDEO_TOOLS_ROOT>`，亦支持 `--out <repo>/assets/video/`）；**严禁**写入本源码库或 `~/.gemini/config/plugins/`。
3. **生命周期禁令**：严禁脚本直接篡改 `~/.gemini/config/config.json`；交付后统一引导通过 `[flow-video-director](customization://flow-video-director)` 管理。

---

## 2. 账号风控生死红线与视频生成三通道

1. **静态 100% 封杀无头逆向爬虫**：
   - 在代码、提示词与配置校验器中**永久硬拦截 `gflow-cli`（`ffroliva/gflow-cli`）及任何后台无头代签 `reCAPTCHA` / 抓取浏览器 Cookie 调私有网页接口的工具**，保护主力付费 Google 账号（`Pro` / `Ultra 20x`）零连坐封号风险；
   - 同样静态拦截任何写死 macOS 独占路径（如 `/Applications/Editroom.app`）的不可运行配置。
2. **合规双通道 + 官方 API 扩展槽（`provider` 适配器）**：
   - **`flow_browser`（默认主力）**：由 Antigravity 内置可视 `browser` 子代理操作用户已手动登录的官方 `https://flow.google.com/`（强制直下原生 `720p`，严禁点云端 `1080p` 超分导出）；
   - **`flow_inbox`（离线无痛兜底）**：生成零依赖单文件交互式 `director_board.html`（一镜一卡一键复制 5 块式 Prompt + 首尾参考帧预览），自动监听并纳管用户拖入 `inbox/` 的 `.mp4`；
   - **`official_api`（标准付费接口槽）**：预留官方按量 API 适配器契约（`gemini_veo_api` / `volcengine_seedance`，如 `Seedance 2.0 mini 720p` 约 `¥2/4s`），统一走同一套事前报价门禁。

---

## 3. 四道 0-Token 确定性 QA 硬门禁与 100% MIT/Apache-2.0 合规

1. **Gate 0 — 搜开源优先 + 事前积分/费用强制报价熔断（`quote_gate.py`）**：
   - 复刻外部参考片前，必须先检索原作者是否已在 GitHub / 社区公开源码或分镜（避免盲目逐帧逆向浪费 90% 积分）；
   - 任何镜头送入 Flow 或官方付费 API 前，必须生成确定性报价单（镜头数、模型档位、`x1/x3` 抽卡倍率、预计总积分/金额、占月度 `1,000` 或 `25,000` 池比例）；**未经人工确认严禁开拍，单次预计 `> 200` Flow 积分触发显式高额二次确认**。
2. **Gate 1 — 静帧锁品牌与深暗底验白边（`max_retries = 1` 硬熔断）**：
   - 商业 TVC / 产品宣传片中的所有品牌 Logo、UI 截图、包装文字与定版 KV **严禁交给视频模型直接生成**，必须走 `4K` 静帧抠图铺 `#111111` 深暗底检测边缘白边残影 + 字体样张对比；
   - **主会话 TTFT 缓存隔离（与 `rules/AGENTS.md` 铁律 3 及全局配额路由对齐）**：主会话严禁 `read_file(*.png/*.jpg)`，视觉核验一律派发只读 `research` 子代理（**显式指定 `Model="pro"` 或快速验边 `Model="flash"`，避免省略 `Model` 参数继承宿主 `Carbon` 3× 计费**）返回纯文本结论；每道视觉门禁最多返修 **1 轮**，未达标立即挂起交人工。
3. **Gate 2 — 相邻帧像素位移抓隐性跳帧 + 12 帧截尾救废片 + 循环接缝校验（`frame_qa.py`）**：
   - 对每段 `720p` 原始视频计算逐帧灰度平均绝对位移序列 $d_t = \text{mean}(|I_t - I_{t-1}|)$，自动识别周期性倍步跳帧（如每 4 帧出现 $> 1.8\times$ 局部中位数的隐性卡顿）及尾部崩坏区间；
   - 均匀抽取 12 帧合成带时间戳标尺的 `contact_sheet.jpg`，并自动裁出前段零跳帧、零崩坏的最佳连续时间窗（**0 积分救回尾部穿帮镜头**）；
   - 对 `live_wallpaper` 首尾同帧模式，强制计算首帧与末帧接缝 `MSE`（均方误差），超阈值自动执行微距交叉溶解或裁齐循环点。
4. **Gate 3 — `Clean Base Patch` 原画角亮度匹配羽化无损去水印（`clean_patch.py`）**：
   - 针对锁死机位 / 首尾同帧 `720p` 视频角落默认水印，严禁使用模糊涂抹滤镜（会导致帧间闪烁糊块）；
   - 必须从本地无水印高清原画裁取对应归一化坐标区域，利用水印框外围干净环带（Ring）逐帧拟合线性亮度增益 $y = a \cdot x + b$，再通过二维升余弦（Raised-Cosine）羽化遮罩回贴，实现 **零糊块、零帧间闪烁** 去水印。
5. **仓库协议与依赖/动效包洁净室合规**：
   - 仓库源码采用根目录 `LICENSE` 的 **`PolyForm Noncommercial License 1.0.0`**（创作者自制视频/工程归属豁免见 `THIRD_PARTY_NOTICES.md`）；第三方依赖与内置高阶代码动效包严格坚持 100% `MIT` / `Apache-2.0` 洁净室合规，严禁引入 `GPL` / `AGPL` 或商业席位受限框架（如 `wrong-nebula/forma`）。

---

## 4. RTX 5070 Laptop（8G + NVENC）硬件护栏与 Colab 安全卸载

1. **8GB 显存防溢出与 NVENC 硬编铁律**：
   - 本机调用 `realesrgan-ncnn-vulkan` 执行 `720p → 4K` 超分时，**强制锁死 `-t 256` 分块参数**（峰值显存 `~2GB`，严禁整帧无分块把 8G 笔记本显存挤进共享内存）；
   - 本地 `FFmpeg` 压片默认探测并启用 **`h264_nvenc` / `hevc_nvenc`** 硬件编码（无 NVENC 环境自动平滑回退 `libx264`），同时提供 `--preview` 2 秒极速预览档（`lanczos + cas` 滤镜免跑 AI 超分）。
2. **Colab 弹性算力安全自毁协议（`colab_burst.py`）**：
   - `<= 300` 帧默认走本机 5070 极速闭环；当帧数 `> 300` 或执行 `> 8GB` 显存重任务时，由 `colab_burst.py` 编译云端任务包（兼容 `google-colab-cli` / `colab-mcp`）；
   - **静态强制不变量**：生成的任何 Colab Python 脚本必须满足 ① Google Drive 模型缓存仅校验文件名与字节大小（严禁对大模型算 SHA-256）；② 顶层执行体强制包裹 `try: ... finally: runtime.unassign()`，确保哪怕异常崩溃也 100% 自动销毁云端 GPU 实例防漏点。

---

## 5. 跨插件生态协同、一鱼两吃与路线图

1. **生态松耦合接口**：
   - 支持可选传入 `--bgm-project <MUSEWISH_DATA_ROOT>/projects/<id>/project.json` 读取 `muse-wish-studio` 的原创音频与 `bpm` 节拍网格自动对齐切镜点（亦支持普通本地 `.mp3/.wav` 能量包络测拍或纯静音壁纸）；
   - 内置纯 `NumPy` 频谱平坦度/窄带谐波检测器，自动剔除混入钢琴/背景乐杂音的脏 Veo 原声轨，仅保留干净干声 ASMR（水花/切割咔嚓声）与 BGM 混音并标准化至 **`-14 LUFS`**；
   - 支持可选读取 `bunko-illustrator` 的 `visual_dna.json`（提取 `locked_ref_image` 与色板）直通动态立绘壁纸管线。
2. **一鱼两吃（`--making-of`）**：支持一键并行渲染一支「左/上：无水印原画或 12 帧质检分镜表 vs 右/下：实景 4K/50fps 成片」的分屏幕后花絮短片，供直接发 X / 小黑盒技术帖获客。
3. **单一硬门禁验证命令**：
   - **Windows 本机**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\check.ps1`
   - **Linux 云端沙盒（`Dot` / CI）**：`python3 -B scripts/check_portable.py`
   - （零外部网络、零 `cv2` 依赖、零 `__pycache__` 残留，基于 `Pillow + NumPy + stdlib` 100% 离线确定性通过）。
4. **版本演进规划**：
   - **`v0.1`（已完成）**：`tvc_trailer`（宣传片/商业 TVC）+ `live_wallpaper`（4K 无缝动态壁纸）双核闭环；
   - **`v0.2`（已完成）**：扩展 `narrative_cut`（跨镜头几何弧顶锁定多镜叙事短片）与 `colab_3d_v2v`（声明式 3D 运镜与双模云端 ComfyUI 透明代理桥）。
