# ARCHITECTURE — `flow-video-director` 技术架构与心脏引擎契约（v0.3.0 候选）

## 1. 本机运行环境基线（实测事实，严禁盲猜依赖）

- **操作系统 & Shell**：Windows 11 · PowerShell 5.1
- **GPU & 编码器**：`NVIDIA GeForce RTX 5070 Laptop GPU`（`8,151 MiB` VRAM，驱动 `610.62`，支持 `h264_nvenc` / `hevc_nvenc` 及 Vulkan）
- **Python 现成可用库**：Python 3 标准库 + **`PIL` (`Pillow`)** + **`numpy`** 已预装；**注意：`cv2` (`opencv-python`)、`moviepy`、`librosa`、`jsonschema` 未预装！**
  - **强制技术选型**：所有图像矩阵运算（接触表拼图、暗底白边检测、相邻帧像素位移跳帧检测、循环接缝 MSE、`Clean Base Patch` 亮度线性拟合 + 二维升余弦羽化遮罩）**必须 100% 基于 `numpy` + `Pillow` 实现**；音频频谱与节拍包络分析**必须基于 `stdlib wave` + `numpy.fft` 实现**；JSON Schema/结构校验使用纯 Python 确定性校验器，确保 **零新增 pip 依赖即可 100% 跑通全部核心逻辑与离线单测**。
- **外部多媒体二进制解析（`ToolResolver`）**：
  - `ffmpeg` / `ffprobe` 查找优先级：环境变量 `FLOW_FFMPEG_BIN` → `d:\ai\gemini\视频\.tools\ffmpeg\ffmpeg.exe` → 系统 `PATH` → 本机兜底发现路径 `D:\lenovo\Documents\oopz\ffmpeg.exe`；
  - `realesrgan-ncnn-vulkan.exe` 查找优先级：环境变量 `FLOW_ESRGAN_BIN` → `d:\ai\gemini\视频\.tools\realesrgan\realesrgan-ncnn-vulkan.exe` → 系统 `PATH`。

---

## 2. M1 心脏引擎模块划分（`skills/flow-director/scripts/`）

所有脚本既是可被测试直接 `import` 的高内聚纯 Python 模块，也可通过统一入口 `director_cli.py` 在命令行调用：

```text
skills/flow-director/scripts/
├── __init__.py
├── quote_gate.py        # Gate 0、输出路径、报价明细、bunko 原画与五段 Prompt
├── director_board.py    # 离线文件与 Studio 共用的单页 HTML、内联 CSS / SVG / JS
├── studio_server.py     # 回环地址上的工程服务、审批、质检和母带交付
├── pack_renderer.py     # 独立浏览器配置目录、CDP 逐帧截图与 image2pipe
├── frame_qa.py          # Gate 1 (深暗底抠图白边数值检测) & Gate 2 (相邻帧位移跳帧 + 12帧接触表 + 自动截尾 + 循环MSE)
├── clean_patch.py       # Gate 3: Clean Base Patch 环带线性亮度对齐 + 二维升余弦边缘羽化无损去水印
├── audio_sync.py        # NumPy 频谱提纯 Veo 原生干声 ASMR + 本地WAV/muse-wish-studio BPM 节拍网格对齐
├── colab_burst.py       # RTX 5070 8G 本地 vs Colab 路由判定 + 带 finally: runtime.unassign() 的云端包编译器
├── fast_assembler.py    # Python+FFmpeg NVENC 快轨合片器 + 720p->4K (-t 256) 超分调度 + --making-of 分屏花絮 + 剪映草稿导出
└── director_cli.py      # CLI 入口，参数见 skills/flow-director/SKILL.md
```

---

## 3. 各模块精确算法与接口契约

### 3.1 `quote_gate.py`（静态红线拦截 + 事前报价门禁 + 5块式 Prompt & 离线导演台）

1. **`validate_project_plan(plan: dict) -> list[str]`**：
   - 校验必填字段、枚举值与工作区路径隔离（输出路径禁止落在 `.gemini/config/plugins` 或插件源码仓内）；
   - **安全红线静态扫描**：递归扫描整个 `plan` 的所有字符串值，一旦命中 `gflow-cli`、`ffroliva`、`/Applications/Editroom.app`、无头 `reCAPTCHA` 逆向标记、或非 `720p` 的 `native_download_res`（如 `"1080p"` 云端超分直导），立即返回含 `[REDLINE_VIOLATION]` 前缀的阻断错误列表。
2. **`estimate_quote(plan: dict) -> dict`**：
   - 计算每个镜头的预计消耗：
     - `static_4k_brand` / `code_motion_card` 使用 `local` 为 0 分，`nano_banana_2` 和 `nano_banana_3` 均按 2 分/张 × `candidates_multiplier` 估算。
     - `flow_macro_video` / `flow_loop_wallpaper`（`flow_browser` / `flow_inbox`）：默认 `Veo 3.1 - Fast / Lite` `720p` 按 **`10` 积分 / 段** × `candidates_multiplier`（对齐实测：单条壁纸 `10` 积分，5 镜商业片 `x1~x2` 约 `50–100` 积分）；
     - `volcengine_seedance`：按 `Seedance 2.0 mini 720p` `¥0.50 / 秒`（4 秒起计费 = `¥2.0 / 段` × `candidates_multiplier`）；
     - `gemini_veo_api`：按量 USD 估算（默认 `$0.35 / 秒` × `duration_sec` × `candidates_multiplier`）。
   - 输出字典包含：`total_flow_credits`、`total_cny`、`total_usd`、`pool_ratio_pct`、`requires_double_confirm`（`total_flow_credits > single_run_confirm_threshold`，默认 `200`）、`can_proceed`（仅当 `approved_by_user == True` 且无红线违规时为 `True`）及格式化 Markdown 报价表。
3. **`compile_veo_prompt(shot: dict, mode: str) -> str`**：
   - 对 `live_wallpaper`：自动生成 `@bei351009016` 锁死静态机位无缝循环英文提示词（强制含 `Strictly locked-off static camera, zero camera movement, zero pan, zero zoom` 与 `returning naturally to the exact initial frame`）；
   - 对 `tvc_trailer`：将 `prompt_5block` 编译为 `@369Serena` 5 块式标准提示词，自动按 `texture_class` 校验反常识冲突（如固态厚酪禁止混入稀液态气泡水花词，强制附带 `ZERO bare skin / no text / no watermarks` 与干声 ASMR 控音后缀 `Pure close-up dry ASMR foley ONLY, strictly NO background music, NO piano, NO voices`）。
4. **`render_director_board_html(plan: dict, quote: dict, out_path: Path) -> Path`**：
   - 输出零外部依赖离线 HTML 导演板（含报价摘要、每个镜头的编译后 Prompt 一键复制按钮、首尾同帧标记、原生 `720p` 下载警示与 `inbox/` 期望文件名如 `S01.mp4`）。

### 3.2 `frame_qa.py`（深暗底验白边 + 相邻帧位移抓隐性跳帧 + 12 帧接触表截尾 + 循环接缝 MSE）

1. **`audit_cutout_dark_matte(rgba_image_path: Path, dark_bg_rgb=(17, 17, 17)) -> dict`**：
   - 读取 RGBA PNG，提取半透明过渡边缘环带（`16 <= alpha <= 240`），计算该边缘像素的亮度均值 `edge_luma_mean` 与高白边比例 `halo_ratio`（`alpha in [16, 180]` 且 `RGB 均 > 215` 的像素占比），同时铺在 `#111111` 深暗底上导出 `*_dark_matte_check.jpg` 供 `research` 子代理复核；若 `halo_ratio > 0.08` 判定 `PASS=False`（白边超标）。
2. **`analyze_frame_sequence(frames: list[np.ndarray], fps: float, target_window_sec: float | None = None, check_loop_seam: bool = False) -> dict`**：
   - 输入一列 RGB `uint8` 帧数组 `(H, W, 3)`（可由内存合成单测直传，或由 `extract_video_frames_ffmpeg` 解码本地 MP4 传入）：
   - **逐帧灰度位移**：转浮点亮度 $Y_t = 0.299 R + 0.587 G + 0.114 B$，计算 $d_t = \text{mean}(|Y_t - Y_{t-1}|)$（$t = 1 \dots N-1$）；
   - **隐性跳帧检测（`zahT3` Step-Jitter）**：以滑动窗口（半径 3，长度 7）计算局部中位数 $m_t = \text{median}(d_{\max(1, t-3) \dots \min(N-1, t+3)})$；若 $m_t > 0.5$ 且 $d_t / m_t > 1.85$，记为跳帧点 `jitter_frame_indices`（若跳帧间隔呈周期 4 等规律亦能精确捕获），同时检测突变崩坏点（硬切或尾部崩坏 $d_t > \max(18.0, 3.2 \cdot \text{median}(d))$）；
   - **零积分最佳窗口自动截尾（Tail Trimmer）**：在请求的目标时长窗口 $L = \text{round}(\text{target\_window\_sec} \times \text{fps})$ 内，寻找**优先前段、零崩坏点、跳帧数最少且位移方差最稳**的连续子区间 `[best_start_frame, best_end_frame]`（换算为 `trim_start_sec`, `trim_end_sec`）；
   - **首尾无缝循环校验（`check_loop_seam=True`）**：计算首帧 $Y_0$ 与末帧 $Y_{N-1}$ 的 `seam_mse` $= \text{mean}((Y_0 - Y_{N-1})^2)$，对比序列常态帧间均方误差中位数 `median_step_mse`；当 `seam_mse <= max(4.0, 2.5 * median_step_mse)` 时标记 `loop_seamless = True`，否则给出建议交叉溶解帧数 `recommend_crossfade_frames`。
3. **`build_contact_sheet_12(frames: list[np.ndarray], fps: float, out_jpg: Path, cols: int = 4, rows: int = 3) -> Path`**：
   - 均匀采样最多 12 帧，使用 `Pillow` 拼成 `4×3` 接触表，每格左上角绘制帧序号与秒数角标（如 `#04 1.20s`），保存为高清 `.jpg`。

### 3.3 `clean_patch.py`（`Clean Base Patch` 原画角落亮度对齐 + 二维升余弦羽化无损去水印）

1. **`apply_clean_base_patch(frame_rgb: np.ndarray, clean_base_rgb: np.ndarray, box_norm: tuple[float, float, float, float] = (0.86, 0.88, 0.995, 0.995), feather_px: int = 12, ring_px: int = 10, max_shift_px: int = 4) -> np.ndarray`**
   - 若 `clean_base_rgb` 分辨率与 `frame_rgb`（如 `720p`）不同，先用 `Image.Resampling.LANCZOS` 将无水印原画等比缩放到与 `frame_rgb` 完全一致的 `(W, H)`；
   - 将归一化水印区域 `(x0, y0, x1, y1)` 映射为像素框 `[px0, py0, px1, py1]`，并向外扩展 `feather_px` 作为补丁区 `P`，再向外扩展 `ring_px`（不含 `P` 内部水印核心区）作为干净参考环带 `R`；
   - **逐通道线性亮度/色温对齐**：在参考环带 `R` 上对 R/G/B 各通道拟合仿射变换 $\hat{B}_c = a_c \cdot B_c + b_c$，其中斜率 $a_c = \text{clip}(\sigma(F_{R,c}) / \max(\sigma(B_{R,c}), 1.0), 0.75, 1.35)$，截距 $b_c = \mu(F_{R,c}) - a_c \cdot \mu(B_{R,c})$，消除 Flow 视频编码造成的轻微全局伽马/亮度偏移；
   - **二维升余弦（Raised-Cosine）平滑羽化遮罩**：在补丁区 `P` 内构造边缘宽度为 `feather_px` 的平滑权重矩阵 $\alpha \in [0, 1]$（核心区 $\alpha = 1$，向外经 $0.5 \cdot (1 - \cos(\pi \cdot d / \text{feather\_px}))$ 平滑衰减至 `0`），输出 `out = round((1 - alpha) * frame + alpha * aligned_base)`（`uint8` 裁剪至 `[0, 255]`）；
   - 提供批处理函数 `patch_frame_directory(...)` 支持对整段序列帧执行零闪烁去水印。

### 3.4 `audio_sync.py`（Veo 干声 ASMR 频谱提纯 + `muse-wish-studio` / 本地 WAV 节拍对齐）

1. **`evaluate_asmr_purity(pcm_mono: np.ndarray, sample_rate: int) -> dict`**：
   - 对单声道归一化浮点 PCM 信号分帧（如 `2048` 点 Hann 窗，50% 重叠）做 `np.fft.rfft` 功率谱分析；
   - 计算 `200 Hz – 4000 Hz` 乐音核心频段的 **频谱平坦度（Spectral Flatness = 几何均值 / 算术均值）** 与 **窄带谐波峰值能量占比（Tonal Peak Ratio）**；
   - 纯净水花/切割/气泡干声 ASMR 具有宽带瞬态高平坦度特征，而误混入的钢琴/弦乐/人声具有持续强窄带谐波峰：当持续多帧谐波集中度过高（`tonal_contamination_score > 0.62`）时判定 `is_clean_asmr = False` 并标记自动静音剔除该轨原声。
2. **`load_beat_grid(muse_wish_json: Path | None = None, wav_path: Path | None = None, duration_sec: float = 22.0) -> dict`**：
   - 若提供 `muse-wish-studio` 的 `project.json`：解析其中的 `bpm`（支持顶层 `bpm`、`tempo` 或 `meta.bpm`，默认兜底 `120`）与段落起止拍点，生成精确到毫秒的 `beat_times_sec` 与强拍 `downbeat_times_sec`，以及音频导出文件路径；
   - 若提供普通 `.wav`（或经 `ffmpeg` 解码为临时 WAV）：用纯 `numpy` 计算短时能量包络一阶正差分（Onset Envelope）提取瞬态鼓点峰值时间列 `beat_times_sec`；
   - 提供 `snap_cuts_to_beats(cut_times: list[float], beat_times: list[float], max_shift_sec: float = 0.18) -> list[float]` 将分镜切点吸附到最近鼓点。

### 3.5 `colab_burst.py`（RTX 5070 vs Colab 路由 + 防漏点自毁脚本编译器）

1. **`decide_compute_route(total_frames: int, estimated_vram_gb: float = 2.2, requested_target: str = "auto") -> dict`**：
   - `requested_target != "auto"` 时尊重显式指定；
   - `auto` 模式下：若 `estimated_vram_gb <= 7.2` 且 `total_frames <= 300`，返回 `"local_5070"`（附理由：免网盘上传等待，本机 `-t 256` + `NVENC` 最快）；若 `total_frames > 300` 或 `estimated_vram_gb <= 21.0`，返回 `"colab_l4"`；超 `21.0 GB` 返回 `"colab_a100"`。
2. **`generate_colab_job_bundle(job_spec: dict, out_dir: Path) -> dict`**：
   - 在 `out_dir` 生成 `colab_runner.py` 与 `job_manifest.json`；
   - **两条硬性代码生成不变量（单测 AST / 正则必测）**：
     1. Drive 模型缓存在 `colab_runner.py` 中仅核对 `os.path.getsize(p) == expected_bytes`，**严禁调用 `hashlib.sha256` 读取几十 GB 权重**；
     2. 主执行入口必须严格采用顶层 `try: ... finally:` 结构调用 `runtime.unassign()`（兼容 `from google.colab import runtime` 异常安全导入），保证无论任务成功或抛错崩溃，100% 触发实例释放销毁。

### 3.6 `fast_assembler.py`（RTX 5070 NVENC 快轨合片 + `-t 256` 4K 超分 + 一鱼两吃花絮 + 剪映草稿）

1. **编码器与超分命令构建（纯函数可单测，实跑调 `subprocess`）**：
   - `build_upscale_command(...)`：构建 `realesrgan-ncnn-vulkan.exe` 参数列表，**硬锁 `["-t", "256", "-s", "4"]`**（动漫壁纸默认模型 `realesr-animevideov3`，商业写实默认 `realesrgan-x4plus`）；`preview=True` 时跳过外部超分改走 FFmpeg `scale=3840:2160:flags=lanczos,cas=0.4`（或对应竖屏 `2160:3840`）；
   - `build_ffmpeg_assemble_command(...)`：支持探测 `h264_nvenc` / `hevc_nvenc`（不可用时自动退回 `libx264 -pix_fmt yuv420p`），音频混流挂载 EBU R128 `loudnorm=I=-14:TP=-1.5:LRA=11`；
   - `build_making_of_command(before_media, after_media, out_mp4, aspect_ratio)`：一键生成「左原画/接触表 vs 右实景成片（竖屏为上下或左右并排带标签）」的 `--making-of` 一鱼两吃分屏对比视频 FFmpeg 命令；
   - `export_jianying_draft_minimal(plan: dict, resolved_clips: list[dict], out_draft_dir: Path) -> Path`：零第三方重依赖直接输出结构清晰的剪映专业版兼容草稿 JSON（`draft_content.json` + `draft_meta_info.json`，含视频轨、静帧字卡轨、纯净 ASMR 轨与 BGM 轨时间微秒轴 `1s = 1_000_000us`）。

---

## 4. 导演台与本地媒体处理

### 4.1 质检、修补与闭环

- `qa-cutout --clean-out` 先归零透明噪声，再按覆盖率 `a = alpha / 255` 对可疑白底边缘做 `clip((RGB - (1-a)*255) / max(a, .08), 0, 255)`。先从 3×3、再从 5×5 窗口取 alpha ≥ 220 的前景样本，选最接近局部均值的实际颜色。低覆盖率或高白污染优先用前景恢复。对净化后的 PNG 重新测量暗底白边。
- 配准在干净环带 R 内比较去均值灰度 MSE。两个方向分别搜索 ±`max_shift_px` 整像素，同分取最短位移，0 禁用搜索。以同一偏移采样原画的环带与补丁，越界取最近边界像素，然后执行 §3.3 的通道增益和羽化。
- `make_seamless_loop_frames(frames, fps, crossfade_frames=None, min_loop_sec=1.5)` 返回 `(RGB帧列表, 复测报告)`。在首尾各四分之一段、最多各 1 秒内分条累积亮度 MSE，排除短于最短时长的区间，同分优先长区间。尾部 K 帧按 `(1-cos(π(i+1)/K))/2` 叠入入点前的帧，预留不足时延用首帧。默认约 120 ms，首尾已相同则跳过。复测 `loop_seamless` 后才输出连续 PNG。
- `audit_media_asmr_purity(media_path, sample_rate=16000)` 直读 8/16/24/32 位 PCM WAV 并合并声道，视频由 FFmpeg 解码第一音轨至临时单声道 PCM。缺音轨返回 `has_audio=false, is_clean_asmr=true, mute_original=false`。损坏的媒体返回解码错误。仪表里的纯净度为 `100 × (1 - tonal_contamination_score)`，用于判断持续谐波污染。
- `resolve_bunko_visual_dna(path, character_id)` 支持按 id 检索 characters 数组或映射。原画相对路径以 DNA 文件所在目录为基准，返回 `character_id`、`locked_ref_image` 绝对路径和原始 `palette_hex`。未锁脸或缺失角色时报错。

### 4.2 时间线与本地路由

`compile_project_timeline(plan, project_dir, out_dir=None, *, beat_times=None, bgm_project=None, wav_path=None, max_shift_sec=.18, sandbox=False)` 依照工程镜头顺序解析 `inbox/<shot_id>.*`，优先 MP4，兼容 MOV/MKV/WebM/AVI 与 PNG/JPEG/WebP/BMP。两个可选的报告源如下。

| 工程相对路径 | 用途 |
| --- | --- |
| `qa/<shot_id>.frames.json` | 按 `[trim_start_sec, trim_end_sec)` 裁剪，保留时长不超过可用窗口 |
| `qa/<shot_id>.audio.json` | 按 `has_audio`、`is_clean_asmr` 和 `mute_original` 决定原声轨，未经质检的原声默认静音 |

既有报告早于素材则要求重新质检。内部切点可吸附到显式秒数、muse 工程或 WAV 鼓点，移动前检查相邻两段都在各自可用窗口内。默认目录 `work/` 中的 `timeline.ffconcat` 为无 BOM UTF-8，经 `validate_ffconcat_manifest` 反读并比对媒体顺序。同期的 `clips.json` 数组记录媒体路径、源入出点、时间线起点、时长和声音策略。

`assemble_timeline` 使用编译后的 clips 逐段解码，统一画幅与帧率，补齐静帧时长，按段筛选原声并可选混入循环配乐。直接读取 ffconcat 只提供媒体与时间边界，按镜静音和混合静帧请走 `build-timeline --render` 或 Studio。预览最多 2 秒，720p Lanczos + CAS。正式交付采用工程 `target_resolution`（缺省 `4k`）与工程帧率，依次探测 h264_nvenc、hevc_nvenc，最后回退 libx264。

`upscale_frame_directory` 统计帧目录后调用 `decide_compute_route`。超过 300 帧默认返回退出码 2 并提示 `colab-pack`。显式 `--allow-over-300` 仍强制 `-t 256 -s 4`。本机先渲染到临时目录，检查数量与文件大小，再逐帧替换目标。

### 4.3 Studio 接口

`serve` 仅绑定 `127.0.0.1`。工程单放在 `--project-dir` 内。访问根路径取得单页和随机会话令牌，所有 API 都要求同一 `X-Flow-Token`。服务校验 Host 及存在的 Origin，不启用跨域访问。只按工程中的镜头号选取文件，拒绝工程外路径。写操作互斥，正文为不超过 8192 字节的 JSON 对象。工程单在外部被改动后必须重启服务以重新核对报价。

| 方法和路径 | 请求与返回 |
| --- | --- |
| GET `/api/state` | 报价、各镜入箱状态、有效的质检报告 |
| GET `/api/media?shot_id=…`、`/api/sheet?shot_id=…` | 对应 MP4 或接触表 JPEG |
| POST `/api/approve` | 普通审批传 `{}`，超额须人工二次确认后传 `{"double_confirmed":true}`。校验并原子回写原工程单 |
| POST `/api/watermark` | `shot_id` 和 `watermark_box_norm`，按 720p 检查坐标及有效环带后回写 |
| POST `/api/qa` | `shot_id`，输出 frames、audio 两份报告和 `qa/<shot_id>_contact_sheet.jpg` |
| POST `/api/preview`、`/api/assemble`、`/api/export-draft` | 传 `{}`，编译时间线后分别返回 `output/preview.mp4`、`output/master_<target_resolution>.mp4`（默认 `4k`，预览固定 `720p`、最长 2 秒）、`jianying_draft/` 的路径 |
| GET `/api/preview` | 读取已生成的预览视频 |

### 4.4 动效包渲染

只加载三套包内的本地 index.html。优先使用 `FLOW_BROWSER_BIN`，其次本机 Edge/Chrome。通过临时独立配置目录和回环随机调试端口启动浏览器。标准库 WebSocket 封装为 `Transport.call(method, params) -> dict`。实测 Edge 支持 `Target.createTarget`、`Target.attachToTarget`、`Page.navigate`、`Emulation.setDeviceMetricsOverride`、`Runtime.evaluate` 与 `Page.captureScreenshot`。渲染前检查包名与画幅并等待字体就绪，逐帧核对 `__seekFrame` 返回的帧号、帧率及 PNG 尺寸。输出五位编号的 PNG，或向 FFmpeg 的 `image2pipe` 写入 PNG 流编码 50/60 fps MP4。

## 5. v0.2.0 时空双锁与 3D 运镜

`narrative_lock.py` 在质检窗口内用 Sobel 梯度、运动能量与节拍选切点。弧顶锁定采用 1.00 至 1.18 倍微过扫，FFmpeg 与剪映共享变换。Studio 仅在后期片时间戳不早于原片时优先读取 `work/processed/`。净尾帧位于 `work/relays/`。

`rig-preview` 以 Z 轴向上、水平视场角和 36 mm 传感器计算投影。Blender 与 NumPy 共享逐帧位姿，帧数为 `max(2, round(duration_sec * fps))`，关键帧索引为 0、N//2、N−1。GLB 预演使用 POSITION 局部包围盒，PLY 等距抽取最多 2500 个点。Studio 向 `POST /api/job` 提交 `rig-preview` 和 `shot_id`，轮询 `GET /api/job`，通过 `GET /api/media?shot_id=S02&variant=wireframe` 读取 `work/wireframe_preview/S02.mp4`，预演不参与合片。

## 6. Colab 与 Drive

`colab-comfy` 编译自包含 Notebook、runner、清单和逐镜 Blender 脚本。默认共享根为 `/content/drive/MyDrive/ComfyUI-Shared`，其下 `models`、`input`、`output`、`custom_nodes` 持久化。14 个 pack 共 18 个独立权重路径，预热清单按相对路径去重，选中项复制至 `/content/nvme_cache` 后软链，其他权重直接链接 Drive。首次从可信 HTTPS 源下载时，用独立 `--config` 中的 `weights` 按相对路径提供 `url` 和正整数 `expected_bytes`，通过大小检查后原子替换。未提供字节数的已备文件以 Drive 当前非零大小作为 NVMe 校验基准。

批处理使用内网 ComfyUI 的 `/prompt` 和 `/history`，默认读取第一个预热 checkpoint 和 `controlnet-union-sdxl-promax.safetensors`。可在配置中指定 `checkpoint`、`controlnet`、`upscaler` 和附加 API 格式 `workflows` 数组。预先放好权重和依赖节点。仅在专用工作区放入待处理的超分序列。

常驻模式通过临时 HTTPS 隧道只公开 Bearer 门卫。ComfyUI 监听云端回环 8188。`colab-bridge` 注入凭据，转发 HTTP 与 `/ws`，校验 DNS 结果和 TLS 证书，拒绝跟随重定向。Studio 的 `GET /api/colab` 只返回连接状态、监听地址、远端主机、GPU 档位与 Drive 状态。`POST /api/colab` 接受 `export-bundle`、`connect`（`remote_url`、`token`）、`disconnect`、`teardown`。关闭 Studio 只释放本机端口。收工用 `colab-teardown` 或面板触发远端停止、刷盘和顶层 `finally: runtime.unassign()`。突然断电或宿主强制终止时须另行确认实例和文件状态。
