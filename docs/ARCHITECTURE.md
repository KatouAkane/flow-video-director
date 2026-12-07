# ARCHITECTURE — `flow-video-director` 技术架构与心脏引擎契约（T000 冻结）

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
├── quote_gate.py        # Gate 0 & 静态风控拦截器 + 5块式Prompt编译器 + 离线导演台 director_board.html 生成器
├── frame_qa.py          # Gate 1 (深暗底抠图白边数值检测) & Gate 2 (相邻帧位移跳帧 + 12帧接触表 + 自动截尾 + 循环MSE)
├── clean_patch.py       # Gate 3: Clean Base Patch 环带线性亮度对齐 + 二维升余弦边缘羽化无损去水印
├── audio_sync.py        # NumPy 频谱提纯 Veo 原生干声 ASMR + 本地WAV/muse-wish-studio BPM 节拍网格对齐
├── colab_burst.py       # RTX 5070 8G 本地 vs Colab 路由判定 + 带 finally: runtime.unassign() 的云端包编译器
├── fast_assembler.py    # Python+FFmpeg NVENC 快轨合片器 + 720p->4K (-t 256) 超分调度 + --making-of 分屏花絮 + 剪映草稿导出
└── director_cli.py      # 统一 CLI 入口 (validate / quote / board / qa-frames / clean-patch / audio-plan / colab-pack / assemble)
```

---

## 3. 各模块精确算法与接口契约

### 3.1 `quote_gate.py`（静态红线拦截 + 事前报价门禁 + 5块式 Prompt & 离线导演台）

1. **`validate_project_plan(plan: dict) -> list[str]`**：
   - 校验必填字段、枚举值与工作区路径隔离（输出路径禁止落在 `.gemini/config/plugins` 或插件源码仓内）；
   - **安全红线静态扫描**：递归扫描整个 `plan` 的所有字符串值，一旦命中 `gflow-cli`、`ffroliva`、`/Applications/Editroom.app`、无头 `reCAPTCHA` 逆向标记、或非 `720p` 的 `native_download_res`（如 `"1080p"` 云端超分直导），立即返回含 `[REDLINE_VIOLATION]` 前缀的阻断错误列表。
2. **`estimate_quote(plan: dict) -> dict`**：
   - 计算每个镜头的预计消耗：
     - `static_4k_brand` / `code_motion_card`：若走本地图片/ComfyUI 则 `0` Flow 积分；若走 Flow `Nano Banana 2` 静帧按 `2` 积分/张 × `candidates_multiplier`；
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

1. **`apply_clean_base_patch(frame_rgb: np.ndarray, clean_base_rgb: np.ndarray, box_norm: tuple[float, float, float, float] = (0.86, 0.88, 0.995, 0.995), feather_px: int = 12, ring_px: int = 10) -> np.ndarray`**：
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

## 4. M2 阶段预留接口（由 Antigravity `Neon High` 接棒完成）

- `skills/flow-director/SKILL.md`：完整双模导演主控 SOP、`browser` 子代理操控 `flow.google.com` 交互剧本与 `research` 子代理审图提示词模板；
- `skills/flow-director/packs/pack_01_tvc_macro/` & `pack_02_product_launch/`：基于 `HTML + CSS + GSAP`（Apache-2.0 / MIT）的高审美商业字卡与产品宣传片 `50/60fps` 确定性帧渲染模板包及浏览器视觉验收。
