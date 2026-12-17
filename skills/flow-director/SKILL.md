---
name: flow-director
description: >-
  面向 Windows 11 + RTX 5070 Laptop (8GB NVENC) 的零封号 Google Flow 商业大片（tvc_trailer）
  与 4K 零漂移无缝循环动态壁纸（live_wallpaper）、时空双锁叙事（narrative_cut）与 3D 运镜（colab_3d_v2v）的 v0.3.0 导演技能。内置 Gate 0~3 四道 0-Token
  确定性门禁（事前积分报价熔断、深暗底抠图白边检测、相邻帧像素位移抓隐性跳帧与 12 帧截尾、
  Clean Base Patch 环带线性亮度羽化无损去水印）、内置 browser 子代理操控官方 https://flow.google.com/
  直导原生 720p 交互剧本、flow_inbox 离线导演台兜底、只读 research 子代理审图缓存隔离模板、
  50/60fps MIT 代码动效剪辑包，以及与 muse-wish-studio（BPM 节拍网格）和 bunko-illustrator
  （visual_dna.json locked_ref_image）的松耦合联动。
---

# Flow Video Director · v0.3.0 四模式导演主控（`flow-director`）

本技能统筹 **`tvc_trailer`（商业微距 TVC / 开源产品与桌面软件首发宣传片）** 与 **`live_wallpaper`（4K 零漂移无缝循环动态壁纸 / 小说动态立绘）** 双主线制片，所有计算型质检、去水印、频谱筛音与硬件编码均由本地 0-Token Python 引擎 `scripts/director_cli.py`（仅依赖 Python 3 标准库 + `Pillow` + `NumPy`，零 `cv2`）完成。

---

## 一、制片生死红线与环境基线

1. **账号安全绝对红线**：
   - **静态 100% 封杀**：严禁安装、推荐或调用 `ffroliva/gflow-cli`、任何后台无头代签 `reCAPTCHA`、抓浏览器 Cookie 调私有接口的逆向脚本，以及写死 macOS 独占路径（如 `/Applications/Editroom.app`）的流程。
   - **强制原生 `720p`**：在官方 `https://flow.google.com/` 下载视频时**必须选择原生 `720p`**，严禁点击云端 `1080p` 超分导出（避免帧间线条抖动与浪费积分）；4K 放大统一由本地 `realesrgan-ncnn-vulkan -t 256` 或合规 Colab 接管。
2. **目录物理隔离与工具预检**：
   - 默认成片资产根目录：`d:\ai\gemini\视频\projects\<project_id>\`（便携二进制存放于 `d:\ai\gemini\视频\.tools\`，亦支持业务项目 `--out <repo>/assets/video/`）；**严禁**写入本源码仓或 `~/.gemini/config/plugins/`，**严禁**修改 `~/.gemini/config/config.json`。
   - **首次开拍前在插件根目录（源码仓或安装态镜像均已随包分发 `setup_tools.ps1`）运行工具链体检**：
     ```powershell
     .\setup_tools.ps1 -CheckOnly
     ```
3. **主会话 TTFT 图像缓存隔离与返修熔断**：
   - 主会话**严禁**直接 `read_file(*.png/*.jpg)` 查看深暗底验边图、12 帧接触表或去水印抽帧；
   - 一律派发只读 `research` 子代理（默认指定 `Model="pro"` 或快速验边 `Model="flash"`，避免省略 `Model` 参数继承宿主 `Carbon` 3× 计费）返回纯文本坐标与结论，且每道视觉门禁**最多返修 1 轮（`max_retries = 1`）**，二次不通过立即暂停交人工决策。
4. **硬件防爆显存与 Colab 自毁锁**：
   - 本机 RTX 5070 Laptop（8GB VRAM）执行 `realesrgan-ncnn-vulkan` 强制锁死 `-t 256 -s 4`；压片默认探测启用 `h264_nvenc` / `hevc_nvenc`（无 NVENC 自动退回 `libx264`）；
   - `<= 300` 帧且显存估算 `<= 7.2 GB` 走本机 5070；`> 300` 帧或重任务走 `colab-pack`，生成脚本顶层必须带 `try ... finally: runtime.unassign()` 且仅以 `os.path.getsize` 校验模型（零 `sha256`）。

---

## 二、Gate 0~3 与 `director_cli.py` 全子命令契约

所有命令在插件根目录（或使用 `scripts/director_cli.py` 绝对路径）下执行，成功返回 JSON 至 stdout（退出码 `0`），红线违规或校验失败返回 stderr（退出码 `2`；`qa-cutout` 白边超标返回退出码 `1`）。

| 门禁 / 环节 | 子命令与精确参数 | 核心职责与通过判据 |
| :--- | :--- | :--- |
| **Gate 0 · 校验** | `python -B skills/flow-director/scripts/director_cli.py validate --plan <plan.json> [--out <out_dir>]` | 校验 `project_plan.schema.json`、显式白名单提供方与镜头类型必填项（含 `watermark_box_norm` 坐标顺序）、中英文红线扫描（爬虫/抓 Cookie/1080p/源码仓与插件目录隔离）与 `solid_cream` 液体词冲突 |
| **Gate 0 · 报价** | `python -B skills/flow-director/scripts/director_cli.py quote --plan <plan.json>` | 计算 Flow 积分 / CNY / USD / 月度池占比；有效阈值锁顶 `<= 200` Flow 积分（超额须 `double_confirmed: true`）；模板默认 `approved_by_user: false`，仅人工确认后 `can_proceed: true` |
| **离线导演台** | `python -B skills/flow-director/scripts/director_cli.py board --plan <plan.json> --out <proj>/director_board.html` | 生成零外网、亮/暗双主题交互导演板（报价卡 + 编译后 5 块式 Prompt 一键复制 + 参考帧缩略图 + `inbox/<shot_id>.mp4` 落盘清单） |
| **Gate 1 · 验白边** | `python -B skills/flow-director/scripts/director_cli.py qa-cutout --image <rgba.png> [--clean-out <clean.png>] [--out <proj>/qa/cut_dark_matte_check.jpg]` | 可选逆白底解预乘与邻域色彩恢复，铺 `#111111` 深暗底复测白边，`halo_ratio <= 0.08` 判定 `passed: true` |
| **Gate 2 · 跳帧/截尾/接缝** | `python -B skills/flow-director/scripts/director_cli.py qa-frames --video <raw.mp4> --fps <fps> [--window <sec>] [--check-loop-seam] [--contact-sheet <proj>/qa/sheet.jpg]` | 逐帧灰度位移捕获周期倍步跳帧（`>1.85x` 局部中位数）与尾部崩坏，自动计算 0 积分最佳截尾窗 `[trim_start_sec, trim_end_sec]`，导出 `4x3` 接触表；开启 `--check-loop-seam` 校验首尾 `seam_mse` |
| **Gate 3 · 无损去水印** | `python -B skills/flow-director/scripts/director_cli.py clean-patch --frames-dir <raw_frames/> --clean-base <clean_base.png> [--box 0.86 0.88 0.995 0.995] [--feather 12] [--max-shift 4] --out <patched_frames/>` | 从无水印高清原画裁取对应角区，仅用干净环带搜索整数位移并逐通道对齐亮度 + 二维升余弦羽化回贴，零糊块、零帧间闪烁 |
| **配乐节拍网格** | `python -B skills/flow-director/scripts/director_cli.py audio-plan [--bgm-project <muse_wish/project.json>] [--wav <bgm.wav>] [--duration 22.0]` | 读取 `muse-wish-studio` `project.json` 的 `bpm`/段落或纯 `NumPy` 提取 WAV 鼓点，输出 `beat_times_sec` 与 `downbeat_times_sec` |
| **Colab 安全打包** | `python -B skills/flow-director/scripts/director_cli.py colab-pack --job-spec <job_spec.json> --out <proj>/colab_bundle/` | 编译 `colab_runner.py` + `job_manifest.json`（含本机裸跑 `ImportError` 诊断、字节大小校验、顶层 `finally: runtime.unassign()`） |
| **快轨合片 / 预览 / 花絮** | `python -B skills/flow-director/scripts/director_cli.py assemble --input <in_or_ffconcat> --out <out.mp4> [--audio <bgm.wav>] [--mix-original] [--aspect-ratio 16:9\|9:16\|1:1] [--resolution 720p\|1080p\|4k] [--fps 24\|30\|50\|60] [--hevc] [--preview \| --making-of <ref_media>] [--cpu]` | 自动带 `-y` 幂等覆盖并统一校验本地 `.ffconcat` 清单（支持带空格 Windows 绝对路径、禁用远端 URI）：`--preview` 走 2 秒 Lanczos+CAS 快检；常规压片显式套用 `--resolution` / `--fps`、`h264_nvenc` 与 `-14 LUFS`（传 `--mix-original` 且源有音轨时混入干净原声）；`--making-of` 按 `16:9`（1280×720）/ `9:16`（720×1280）/ `1:1`（1080×1080）输出分屏花絮 |
| **剪映草稿导出** | `python -B skills/flow-director/scripts/director_cli.py export-draft --plan <plan.json> --clips <clips.json> --out <proj>/jianying_draft/` | 导出零重依赖 `draft_content.json` + `draft_meta_info.json`（视频轨 / 字卡轨 / 纯净 ASMR 轨 / BGM 轨微秒时间轴） |

### 本地 Studio 与批处理

从插件根目录运行。`$Proj` 为源码仓外的制片工程，工程单存放在该目录内。

```powershell
$CLI = "skills/flow-director/scripts/director_cli.py"
$Plan = "$Proj\video_project.json"
python -B $CLI serve --plan $Plan --project-dir $Proj --port 8788
```

打开终端打印的回环地址，核对逐镜报价。`nano_banana_2` 和 `nano_banana_3` 静帧均按每候选 2 分估算。超过有效阈值须人工二次确认。点击时间轴定位分镜，拖动参考原画检查实线框、12 px 羽化区和 10 px 环带，环带为空时禁用保存。「保存」将坐标写回工程单。主题、视图、复制、归档与未提交坐标保存在本机浏览器。视频放在 `inbox/<shot_id>.mp4`，回到页面后可播放或质检。Studio 只使用工程内的文件，跨工程配乐可通过 CLI 编译。`Ctrl+C` 停止服务。

| 子命令（接在 `python -B $CLI` 后） | 结果 |
| --- | --- |
| `qa-audio --media <视频或WAV> [--sample-rate 16000] [--report <json>]` | WAV 直读，视频取第一音轨。无音轨、纯净干声、需静音三种状态分开报告 |
| `close-loop --frames-dir <dir> --fps <fps> --out <empty_dir> [--crossfade-frames K] [--min-loop-sec 1.5]` | 选最小接缝 MSE 区间并溶解尾帧，验证 `loop_seamless` 后输出 PNG 序列 |
| `bunko --visual-dna <visual_dna.json> --character-id <id>` | 提取锁脸原画绝对路径与角色色板 |
| `build-timeline --plan $Plan --project-dir $Proj [--out <dir>] [--max-shift-sec 0.18] [--render <mp4> [--preview]]` | 输出 `work/timeline.ffconcat` 与 `work/clips.json`。可选 `--bgm-project <json>`、`--wav <wav>` 或 `--beats <秒数...>` 之一。`--render` 按 clips 逐镜处理声音 |
| `upscale --frames-dir <dir> --out <dir> [--mode <模式>] [--allow-over-300]` | 本机固定 `-t 256 -s 4`。超过 300 帧默认阻断并提示 `colab-pack`，显式覆盖才在本机运行 |
| `render-pack --pack <包名> --out <帧目录或MP4> [--config <json>] [--fps <50或60>] [--aspect-ratio <比例>] [--width W --height H] [--start-frame 0] [--frames N]` | 本机 Edge / Chrome 逐帧渲染。可用 `FLOW_BROWSER_BIN` 指定浏览器。宽高须成对并符合画幅，MP4 使用偶数尺寸 |

> **补充引擎模块直调（按需在 Python 单行命令调用）**：
> - **脏 Veo 原声频谱提纯**：`audio_sync.evaluate_asmr_purity(pcm_mono, sample_rate)` —— 当 `tonal_contamination_score > 0.62`（混入钢琴/弦乐/人声）时返回 `is_clean_asmr = False, mute_original = True`，合片前自动静音剔除脏原声。
> - **切点吸附鼓点**：`audio_sync.snap_cuts_to_beats(cut_times, beat_times, max_shift_sec=0.18)`。
> - **本机 vs Colab 算力路由**：`colab_burst.decide_compute_route(total_frames, estimated_vram_gb, requested_target="auto")`。
> - **本地 4K 分块超分命令构建**：`fast_assembler.build_upscale_command(input_dir, out_dir, mode="live_wallpaper"|"tvc_trailer", preview=False)`（锁死 `realesrgan-ncnn-vulkan -t 256 -s 4`）。

---

## 三、主线 A：`tvc_trailer`（商业微距 TVC / 开源产品首发宣传片）端到端 SOP

### Step A0｜搜开源优先与分镜单编译（`video_project.json`）
1. 若用户指定了外部爆款参考片，**先用 `search_web` 检索原作者是否已公开 GitHub 仓库、分镜脚本或模板**，避免盲目逐帧抽卡浪费积分。
2. 在 `d:\ai\gemini\视频\projects\<project_id>\video_project.json` 编写工程计划（结构参见 `schemas/example_tvc_trailer.json`）：
   - 严格三层隔离：`static_4k_brand`（Logo/UI/产品静帧）、`code_motion_card`（字卡与特性卡）、`flow_macro_video`（高质感微距流体/物理镜头）；
   - 每个 `flow_macro_video` 镜头写清 `texture_class`（固态厚酪 `solid_cream` 严禁混入 `splash / bubbles / water waves`）、`native_download_res: "720p"` 及 5 块式 `prompt_5block`（镜头景别光影 + 主体材质 + 单一连贯动作 + 硬负向词 + 干声 ASMR 控音后缀）。

### Step A1｜Gate 0 校验与事前积分报价熔断
```powershell
$Proj = "d:\ai\gemini\视频\projects\<project_id>"
python -B skills/flow-director/scripts/director_cli.py validate --plan "$Proj\video_project.json" --out "$Proj"
python -B skills/flow-director/scripts/director_cli.py quote --plan "$Proj\video_project.json"
```
- 将输出的 Markdown 报价表（总积分、月度池占比、`CNY/USD` 预估）完整汇报给用户；
- **硬门禁**：用户未明确确认前，`quote_budget.approved_by_user` 必须保持 `false` 且**严禁开拍**；若预计总消耗 `> 200` Flow 积分，必须向用户显式二次确认后方可写入 `"double_confirmed": true`。

### Step A2｜三层物理隔离并行制作
1. **品牌静帧层（Gate 1）**：
   - 将 4K RGBA Logo / 桌面 UI 截图存入 `$Proj\input\`，执行深暗底白边数值检：
     ```powershell
     python -B skills/flow-director/scripts/director_cli.py qa-cutout --image "$Proj\input\brand_cutout.png" --out "$Proj\qa\brand_dark_matte_check.jpg"
     ```
   - 数值达标（`passed: true`）后，按第六节「模板 A」派发只读 `research` 子代理复核深暗底图与字体清晰度（`max_retries = 1`）。
2. **代码动效字卡层（50/60fps MIT 动效包）**：
   - 商业微距字卡选 `skills/flow-director/packs/pack_01_tvc_macro/index.html`（顶部 26% 安全排版区 + 暖琥珀扫光 + KV 定版）；
   - 开源/桌面软件首发宣传片选 `skills/flow-director/packs/pack_02_product_launch/index.html`（深色玻璃拟态 UI 框 + 高对比卖点徽章 + 分步特性卡 + GitHub 尾版）；
   - 通过 `window.__configure(cfg)`、`window.__setRenderMode(true)` 与 `window.__seekFrame(frame, fps)` 确定性逐帧渲染（详见第八节）。
3. **实拍微距层（Google Flow 原生 `720p`）**：
   - 主力通道：按第五节 `flow_browser` 剧本操控官方 `https://flow.google.com/` 直下原生 `720p` 至 `$Proj\inbox\<shot_id>.mp4`；
   - 兜底通道：运行 `director_cli.py board --plan "$Proj\video_project.json" --out "$Proj\director_board.html"` 走 `flow_inbox` 离线导演板。

### Step A3｜Gate 2 跳帧质检与 0 积分自动截尾
```powershell
python -B skills/flow-director/scripts/director_cli.py qa-frames `
  --video "$Proj\inbox\S02_amber_flow.mp4" `
  --fps 24 --window 2.0 `
  --report "$Proj\qa\S02_amber_flow.frames.json" `
  --contact-sheet "$Proj\qa\S02_contact_sheet.jpg"
python -B $CLI qa-audio --media "$Proj\inbox\S02_amber_flow.mp4" --report "$Proj\qa\S02_amber_flow.audio.json"
```
- 核对返回的 `jitter_frame_indices`、`collapse_frame_indices` 与 `[trim_start_sec, trim_end_sec]`；
- 按第六节「模板 B」派发只读 `research` 子代理审验 `S02_contact_sheet.jpg`（`max_retries = 1`）；
- 若仅末尾出现穿帮，直接使用 `[trim_start_sec, trim_end_sec]` 零积分截尾救片，无需重抽。

### Step A4｜音频提纯、节拍对齐与 NVENC 快轨交付（含一鱼两吃）
1. 将各镜视频、静帧或已渲染字卡以镜头号为文件名放入 `inbox/`。每镜可配 `qa/<shot_id>.frames.json` 和 `qa/<shot_id>.audio.json`。报告早于素材需重跑，未审核的原声默认静音。
2. 先按工程配乐配置编译时间线并渲染最多 2 秒预览。
   ```powershell
   python -B $CLI build-timeline --plan $Plan --project-dir $Proj --render "$Proj\output\preview_2s.mp4" --preview
   ```
3. 用 `--render` 按镜头静音标记混流，按工程帧率和 `target_resolution`（默认 `4k`）输出母带和分屏花絮。Studio 正式合片保存至 `output/master_<target_resolution>.mp4`。单独的 ffconcat 清单只能描述素材与入出点。
   ```powershell
   python -B $CLI build-timeline --plan $Plan --project-dir $Proj --render "$Proj\output\final_tvc.mp4"
   python -B skills/flow-director/scripts/director_cli.py assemble --input "$Proj\output\final_tvc.mp4" --making-of "$Proj\qa\S02_contact_sheet.jpg" --out "$Proj\output\making_of_split.mp4" --aspect-ratio 9:16
   ```
4. 若 `export_jianying_draft: true`，再执行 `export-draft` 导出剪映可精修分层草稿。

---

## 四、主线 B：`live_wallpaper`（4K 零漂移无缝循环动态壁纸）端到端 SOP

### Step B0｜锁定无水印 4K 原画
- 将用户提供的无水印 4K 原画（或从 `bunko-illustrator` `visual_dna.json` 提取的 `locked_ref_image`，见第七节）复制或引用至 `$Proj\input\clean_base_4k.png`。
- 编写 `$Proj\video_project.json`（参考 `schemas/example_live_wallpaper.json`）：必须设置 `"mode": "live_wallpaper"`、`"lock_same_first_last_frame": true`、`"native_download_res": "720p"` 与 `"watermark_box_norm": [0.88, 0.89, 0.992, 0.992]`（按实际水印坐标微调）。

### Step B1｜Gate 0 校验与报价确认
```powershell
python -B skills/flow-director/scripts/director_cli.py validate --plan "$Proj\video_project.json" --out "$Proj"
python -B skills/flow-director/scripts/director_cli.py quote --plan "$Proj\video_project.json"
```
- 经用户确认后进入拍摄（单条 `Veo 3.1 - Fast/Lite` `720p` 壁纸仅约 `10` Flow 积分）。

### Step B2｜Flow 首尾同帧锁死直下原生 `720p`
- 经 `flow_browser` 在 `https://flow.google.com/` 选择 **Frames-to-Video**，将同一张 `clean_base_4k.png` **同时上传为 First Frame 与 Last Frame**，粘贴 `compile_veo_prompt(shot, "live_wallpaper")` 生成的锁死静态机位提示词；
- 下载**原生 `720p`** 视频至 `$Proj\inbox\W01_loop.mp4`（未登录时改走 `director_cli.py board` 离线导演板）。

### Step B3｜Gate 2 跳帧与首尾接缝 `MSE` 质检
```powershell
python -B skills/flow-director/scripts/director_cli.py qa-frames `
  --video "$Proj\inbox\W01_loop.mp4" `
  --fps 24 --check-loop-seam `
  --contact-sheet "$Proj\qa\W01_contact_sheet.jpg"
```
- 核对 `loop_seamless`、`seam_mse` 与 `recommend_crossfade_frames`；若 `loop_seamless: false`，按推荐帧数在首尾做微距交叉溶解或裁齐循环点；
- 按第六节「模板 B」派发只读 `research` 子代理审验 `W01_contact_sheet.jpg`（检查面部/手指变形与机位漂移，`max_retries = 1`）。

### Step B4｜Gate 3 `Clean Base Patch` 原画角羽化无损去水印
1. 使用本地 FFmpeg 将 `inbox\W01_loop.mp4` 无损解帧至 `$Proj\work\raw_frames\%05d.png`；
2. 执行环带亮度线性匹配 + 二维升余弦羽化回贴（严禁使用模糊涂抹）：
   ```powershell
   python -B skills/flow-director/scripts/director_cli.py clean-patch `
     --frames-dir "$Proj\work\raw_frames" `
     --clean-base "$Proj\input\clean_base_4k.png" `
     --box 0.88 0.89 0.992 0.992 --feather 12 --max-shift 4 `
     --out "$Proj\work\patched_frames"
   ```
3. 抽检去水印后第 1 帧与中段帧（派只读 `research` 复核右下角无残影、无羽化色差）。

4. 若首尾不连续，执行 `python -B $CLI close-loop --frames-dir "$Proj\work\patched_frames" --fps 24 --out "$Proj\work\closed_frames"`。帧率应与解帧时一致，通过复测后将闭环输出作为下一步输入。

### Step B5｜RTX 5070 `-t 256` 分块超分 4K（或 Colab 自毁卸载）与合片
1. 按总帧数做算力路由（`colab_burst.decide_compute_route(total_frames)`）：
   - **`<= 300` 帧（默认本机 5070）** 执行 `python -B $CLI upscale --frames-dir "$Proj\work\patched_frames" --out "$Proj\work\upscaled_4k" --mode live_wallpaper`。如已闭环，输入改为 `closed_frames`。
   - **`> 300` 帧（Colab 弹性卸载）**：
     ```powershell
     python -B skills/flow-director/scripts/director_cli.py colab-pack --job-spec "$Proj\work\colab_job.json" --out "$Proj\colab_bundle"
     ```
     在 Colab 执行 `colab_runner.py`（自动校验权重字节数并在 `finally:` 100% 调用 `runtime.unassign()` 销毁实例）。
2. 使用 NVENC 封装严格 **4K（`3840×2160`）@ `60fps`** 成片（注：`1280×720` 经 `-s 4` 超分为 `5120×2880` 中间帧，由 `assemble --resolution 4k --fps 60` 用 Lanczos 精缩至标准 4K 并锁死帧率），用 `ffprobe` 验收尺寸与帧率，并一键产出分屏对比花絮：
   ```powershell
   python -B skills/flow-director/scripts/director_cli.py assemble --input "$Proj\work\upscaled_4k.ffconcat" --out "$Proj\output\wallpaper_4k_60fps.mp4" --aspect-ratio 16:9 --resolution 4k --fps 60
   ffprobe -v error -select_streams v:0 -show_entries stream=width,height,r_frame_rate,avg_frame_rate -of default=noprint_wrappers=1 "$Proj\output\wallpaper_4k_60fps.mp4"
   python -B skills/flow-director/scripts/director_cli.py assemble --input "$Proj\output\wallpaper_4k_60fps.mp4" --making-of "$Proj\input\clean_base_4k.png" --out "$Proj\output\wallpaper_making_of.mp4" --aspect-ratio 16:9
   ```

---

### 主线 C · `narrative_cut` 时空双锁叙事短片

1. 以 `example_narrative_cut.json` 建工程。按镜指定 `character_id` 与首尾参考图，运行 `validate`、`quote`，报价批准后拍摄。使用 `pack_03_narrative_cinema` 生成章节、角色铭牌或片尾字幕卡。
2. 质检并修补前镜，再用 `extract-tail` 导出净尾帧。Studio 可将其绑定到下一镜，打开洋葱皮对照轮廓。用 `arc-lock` 自动检测或拖动弧顶覆盖 `arc_anchor_norm`，检查目标 `[0.5, 0.382]` 与最高 1.18 倍过扫。
3. 通过 `build-timeline` 在质检窗口与鼓点容差内按轮廓和动能选切点。用 `audio_lead_sec` 调整 J/L-Cut，`subtitle_line` 导出 SRT 和剪映文字轨。预览后再合片、导出草稿。

### 主线 D · `colab_3d_v2v` 3D 运镜与 2TB Drive 工作站

1. 用 `example_colab_3d_v2v.json` 选择程序灰模、GLB 或 PLY。先跑线框预演并核对焦距、方位和俯仰。缺资产时的占位体仅供预演。确认报价和预计 CU 后才启动云端。
2. 导出 `flow_colab_studio.ipynb`，在私人 Colab 会话选择工程指定 GPU。把可信权重按 `job_manifest.json` 的 `preload_files` 放入 Drive 共享根，将 GLB/PLY 按文件名放入 `input/`。仅启用可信的 `custom_nodes`，GGUF 需要相应加载节点。
3. 批处理 `one_shot_batch` 自动跑 Blender、关键帧 ControlNet 工作流及超过 300 张的 `input/upscale/*.png` 超分，完成即释放。常驻 `persistent_remote_backend` 通过 Studio 填入隧道地址与一次性令牌，本地共享 `127.0.0.1:8188`。只断开本地会继续计费，收工须确认同步 Drive 并销毁实例。
4. 从 `output/<shot_id>/` 取灰模片、首中尾 RGB、Depth 和 Sobel。核准上材质后的首尾帧，送入 Flow Frames to Video，下载 720p 到 `inbox/` 走 Gate 2/3。灰模 MP4 可作为 `assemble --making-of` 的对照素材。

| 新命令 | 参数与用途 |
| --- | --- |
| `rig-preview` | `--plan PLAN --shot-id S02 --out VIDEO.mp4 [--blender-out DIR] [--preview-placeholder]`，各镜选独立输出目录保存三张 PNG |
| `colab-comfy` | `--plan PLAN --out DIR` 或 `--config JSON --out DIR`，可覆盖 `--lifecycle-mode`、`--gpu-tier`、`--drive-shared-root`、`--preload-pack-ids` |
| `colab-bridge` | `--remote-url URL [--port 8188]`，前台运行，Ctrl+C 仅断开 |
| `colab-teardown` | `--remote-url URL`，远程收工。与代理共用 `FLOW_COLAB_TOKEN` 或 `--token-stdin`，`--token` 会暴露在命令行历史中 |

## 五、`flow_browser` 交互剧本与 `flow_inbox` 离线导演台兜底

### 5.1 内置 `browser` 子代理操控 `https://flow.google.com/` 标准剧本
> **严格合规**：绝不使用任何 CLI 爬虫、Cookie 提取或 `reCAPTCHA` 绕过；仅通过 Antigravity 可视内置 `browser` 子代理操作用户已手动登录的官方网页。

1. **上传参考帧中转准备（仅图生视频 / 首尾同帧需要）**：
   - 将 `clean_base_4k.png` 复制为单文件名存入 `<Artifact Directory Path>/browser_sandbox/uploads/<filename>`（禁止直接把工作区绝对路径交给浏览器上传）。
2. **派发 `browser` 子代理（默认 `Model="flash"`）核心指令清单**：
   - 导航至 `https://flow.google.com/`；
   - **登录/验证停机条件**：若页面停留在 Google 登录页、账户确认页或出现 `reCAPTCHA` / 人机验证，**立即停止操作并向主代理汇报暂停**，由用户在可见浏览器窗口手动完成登录或验证后，再通过 `send_message` 恢复同一子代理会话；
   - 进入目标项目后，核对生成参数：
     - 模式：`tvc_trailer` 选 **Text-to-Video**（或参考图 **Frames-to-Video**）；`live_wallpaper` 选 **Frames-to-Video** 并将中转上传文件同时设为 **First Frame & Last Frame**；
     - 模型档位：按报价单指定选择 **`Veo 3.1 - Fast`** 或 **`Veo 3.1 - Lite`**；
     - 画面比例：严格对齐 `video_project.json` 的 `aspect_ratio`（`9:16` / `16:9`）；
     - 提示词：原样粘贴 `quote_gate.compile_veo_prompt(shot, mode)` 输出的完整英文 Prompt；
   - 等待生成完成后，在导出菜单中**明确点击原生 `720p` 下载（Original / 720p）**，**严禁点击 `1080p` 云端超分**；
   - 返回下载文件名、实际分辨率标识与最新截图路径供核验。
3. **归档入池**：将浏览器下载的 `.mp4` 移动并重命名为 `d:\ai\gemini\视频\projects\<project_id>\inbox\<shot_id>.mp4`，随即进入 Gate 2。

### 5.2 `flow_inbox` 离线导演台无痛兜底流程
当用户暂未在内置浏览器登录、网络受限或希望人工批量筛片时，立刻切换离线兜底：
1. 生成单文件交互式导演板（零外网依赖、支持浅色/深色主题切换）：
   ```powershell
   python -B skills/flow-director/scripts/director_cli.py board --plan "$Proj\video_project.json" --out "$Proj\director_board.html"
   ```
2. 引导用户在本地浏览器打开 `$Proj\director_board.html`：
   - 顶栏核对 Gate 0 积分报价与「必须直导原生 720p」红线提醒；
   - 逐镜点击 **「复制 Prompt」** 粘贴至 Flow 网页，参考卡片内的首尾帧缩略图与 `lock_same_first_last_frame` 标记；
   - 将下载好的 `720p` `.mp4` 严格按卡片底部标注文件名放入 `$Proj\inbox\<shot_id>.mp4` 并勾选卡片完成状态；
3. 用户回复「素材已入箱」后，立刻对 `$Proj\inbox\` 全量执行 Gate 2 质检。

---

## 六、只读 `research` 子代理审图标准提示词模板（`max_retries = 1`）

> **铁律**：主会话严禁 `read_file(*.png/*.jpg)`。调用 `invoke_subagent` 时必须设为 `TypeName="research"` 且显式指定 `Model="pro"`（或快速验边 `Model="flash"`，避免省略 `Model` 参数继承宿主 `Carbon` 3× 计费），单关视觉返修最多 **1 轮**，二次不通过立即暂停交人工决策。

### 模板 A｜Gate 1 深暗底抠图白边与品牌静帧复核
```text
你是只读视觉质检员（Gate 1）。请使用 read_file 检查以下深暗底合成检查图，仅返回纯文本 JSON 结论，不要修改任何文件：
- 检查文件：<PROJECT_DIR>/qa/<shot_id>_dark_matte_check.jpg
- 机器初检指标：halo_ratio=<值>（阈值 <= 0.08），passed=<True/False>

核查清单：
1. 边缘质量：主物体/Logo 在 #111111 深暗底上的轮廓是否存在肉眼可见的白边残影、灰雾毛刺或锯齿？
2. 品牌锁定：Logo 几何比例、笔画与小字是否锐利无变形、无乱码？
3. 安全排版区（如为 9:16 商业字卡）：画面顶部 26% 是否干净无遮挡？

严格按以下 JSON 格式回复（纯文本）：
{
  "gate": "Gate1_DarkMatte",
  "verdict": "PASS 或 FAIL",
  "halo_visible": false,
  "defects": ["精确位置(如右上角轮廓/标题第2字) + 现象描述"],
  "minimal_fix": "若 FAIL，给出最小成本修复建议（如收缩 alpha 1px 或重抠）"
}
```

### 模板 B｜Gate 2/3 12 帧接触表跳帧崩坏与去水印角落复核
```text
你是只读视觉质检员（Gate 2/3）。请使用 read_file 检查以下 4x3 接触表（及可选去水印抽帧图），仅返回纯文本 JSON 结论，不要修改任何文件：
- 接触表路径：<PROJECT_DIR>/qa/<shot_id>_contact_sheet.jpg
- （可选）去水印抽帧：<PROJECT_DIR>/work/patched_frames/00001.png 与中段帧
- 机器初检指标：jitter_frame_indices=<列表>，collapse_frame_indices=<列表>，推荐截尾窗=[<trim_start_sec>, <trim_end_sec>]，loop_seamless=<True/False/NA>

核查清单：
1. 物理与解剖一致性：全 12 格中是否有物体穿模、材质突变（如厚酪变稀水）、人物五官/手指变形或机位意外漂移？
2. 截尾救片核验：若后半段出现崩坏，机器推荐的 [trim_start_sec, trim_end_sec] 前段窗口是否完全干净可用？
3. 水印与角落复核（若提供去水印抽帧）：目标角区 watermark_box_norm 是否彻底消除水印且与周围背景亮度/色调无接缝？

严格按以下 JSON 格式回复（纯文本）：
{
  "gate": "Gate2_3_ContactSheet",
  "verdict": "PASS 或 FAIL",
  "bad_frame_labels": ["如 #10 2.40s 尾部流体撕裂"],
  "trim_window_usable": true,
  "watermark_clean": true,
  "recommended_action": "USE_TRIM | ADJUST_PATCH_BOX | RETRY_ONCE | ESCALATE_HUMAN",
  "notes": "简明依据"
}
```

---

## 七、跨插件生态松耦合联动命令

### 7.1 联动 `muse-wish-studio`（MIT 原创配乐 + BPM 节拍网格卡点）
1. 先用 `muse-wish` 技能生成或选用已有配乐工程 `d:\ai\gemini\音乐\projects\<music_id>\project.json`（确认四维声学门禁 `G1..G4` 通过并已导出 WAV）。
2. 在 `video_project.json` 写入 `ecosystem_links.muse_wish_project_json`，并调用 `audio-plan` 提取毫秒级节拍网格与段落时间：
   ```powershell
   python -B skills/flow-director/scripts/director_cli.py audio-plan `
     --bgm-project "d:\ai\gemini\音乐\projects\<music_id>\project.json" `
     --duration 22.0
   ```
3. 使用返回的 `beat_times_sec` / `downbeat_times_sec`（配合 `audio_sync.snap_cuts_to_beats(cuts, beats, max_shift_sec=0.18)`）对齐分镜切点，再将返回的 `audio_path` 传入 `assemble --audio <audio_path>` 自动完成 `-14 LUFS` 响度标准化混音；若暂无 `muse-wish` 工程，可直接传 `--wav <local.wav>` 自动提取瞬态鼓点。

### 7.2 联动 `bunko-illustrator`（`visual_dna.json` `locked_ref_image` 直通动态壁纸）
1. 读取目标小说书目的 `d:\ai\gemini\小说\projects\<book_id>\bible\visual_dna.json`，按 `characters[].id`（如 `hayakawa_sumino`）提取已锁脸的高清原画路径 `locked_ref_image` 与角色色板 `palette_hex`：
   ```powershell
   python -B $CLI bunko --visual-dna "d:\ai\gemini\小说\projects\book-01\bible\visual_dna.json" --character-id hayakawa_sumino
   ```
2. 若命令报告缺少 `locked_ref_image`，先回到 `bunko-illustrate` 完成角色原画卡锁脸。已锁脸时将其路径填入 `video_project.json`。
   - `ecosystem_links.bunko_visual_dna_json`: `"d:/ai/gemini/小说/projects/<book_id>/bible/visual_dna.json"`
   - `ecosystem_links.bunko_character_id`: `"<character_id>"`
   - `shots[0].clean_base_image`: `"<resolved_locked_ref_image_path>"`
   - 可将 `palette_hex` 主色同步作为动效包 `accentHex`，随即按第四节 `live_wallpaper` 流程跑通 4K 零漂移无缝动态立绘壁纸。

---

## 八、100% MIT 洁净室代码动效剪辑包（`packs/`）接入协议

插件内置两套零外网依赖、纯本地 `HTML + CSS + 确定性帧引擎 JS` 商业动效包，同时支持交互预览与 50/60fps 逐帧无头截图合成：

| 动效包路径 | 适用场景 | 默认帧率 / 时长 | 视觉特征 |
| :--- | :--- | :--- | :--- |
| `skills/flow-director/packs/pack_01_tvc_macro/index.html` | 商业微距 TVC 字卡、高端产品开场与 KV 定版 | `50 fps` · `8.0s`（400 帧） | 黑曜石微距质感、顶部 **26% 安全排版区**、45° 暖琥珀高光扫光、流体光带与居中 KV 定版 |
| `skills/flow-director/packs/pack_02_product_launch/index.html` | 开源项目 / 桌面软件首发宣传片 | `60 fps` · `10.0s`（600 帧） | 深色玻璃拟态 UI 画框、高对比卖点徽章与跳动指标、三步连线特性卡、GitHub 首发尾版 |

打开包内 `index.html`，使用空格播放或暂停、左右方向键单帧步进、场景刻度定位。展开「文案与色板」实时改字与 `#RRGGBB` 色值，复制 Typography JSON 后保存为工程内的配置文件。`Esc` 退出纯净预览或收起抽屉。

```powershell
python -B $CLI render-pack --pack pack_01_tvc_macro --config "$Proj\input\typography.json" --fps 50 --frames 200 --out "$Proj\inbox\S03_kv_outro.mp4"
```

### 统一确定性时间轴接口
- **URL 启动参数**：支持 `?aspect=9:16|16:9|1:1&render=1&frame=0&fps=50`（`render=1` 自动隐藏预览控制台与安全区辅线，进入纯画布满屏渲染态）。
- **`window.__configure(config)`**：热更新文案、色板与比例并立即重绘当前帧（`accentHex` / `secondaryHex` 严格只接受 `#RGB` / `#RRGGBB` 十六进制颜色，自动拒绝 URL 或非法 CSS 注入）：
  - **双包共有字段**：`headline`、`subline`、`accentHex`、`aspectRatio`（`"9:16" | "16:9" | "1:1"`）；
  - **`pack_01_tvc_macro` 专用字段**：`eyebrow`、`kvTagline`、`kvBadge`；
  - **`pack_02_product_launch` 专用字段**：`badge`、`repoSlug`、`version`、`installCmd`、`secondaryHex`、`features`（长度为 1–4 的卖点徽章数组，每项支持 `{ tag, title, desc }` 或纯标题字符串）。
- **`window.__setRenderMode(true | false)`**：切换无 HUD 干净渲染模式 / 交互式导演预览模式。
- **`window.__seekFrame(frame, fps)`**：**确定性核心接口** —— 严格按 `t = frame / fps` 同步计算全部位移、裁切、扫光、SVG 路径与计数插值（绝不依赖系统墙钟；省略 `fps` 继承当前帧率，显式传入 `<= 0` 或非有限值时统一确定性回退至包默认帧率），返回 `{ frame, fps, timeSec, progress, sceneId, durationSec }`。
- **`window.__getTimelineMeta()`**：返回 `{ packId, version, license, defaultFps, durationSec, totalFrames, aspectRatio, scenes }`。
- **逐帧合片衔接**：按 `frame = 0 .. totalFrames - 1` 逐帧调用 `window.__seekFrame(frame, fps)` 截图至 `$Proj\work\card_frames\%05d.png`，再用 `director_cli.py assemble` 编入时间线或经 `export-draft` 导入剪映字卡轨。
