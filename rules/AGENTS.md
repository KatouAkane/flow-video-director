# Flow Video Director — v0.3.0 四模式制片常驻铁律

当本插件启用并处理产品宣传片、商业微距 TVC、4K 无缝循环动态壁纸、小说角色动态立绘或 Google Flow 视频管线任务时，必须无条件遵守以下七条铁律：

1. **账号安全红线与通道铁律**：
   - **严禁**安装、建议或调用 `ffroliva/gflow-cli` 及任何后台无头代签 `reCAPTCHA` / 抓 Cookie 的非官方网页逆向工具，严禁输出 macOS 独占的 `/Applications/Editroom.app` 流程。
   - 默认通过 Antigravity 内置可视 `browser` 子代理操作用户已登录的官方 `https://flow.google.com/`（未登录则导出 `director_board.html` + 监听 `inbox/` 目录，或走显式配置的官方按量 API）；在 Flow 中**必须直导原生 `720p`**，严禁选云端 `1080p` 超分以防帧间线条抖动。

2. **搜开源优先与事前报价熔断（Gate 0）**：
   - 复刻任何爆款参考视频前，先检索原作者是否已公开 GitHub 仓库或分镜工程；
   - 消耗任何 Google Flow 积分或付费 API 前，必须先调用 `quote_gate.py` 输出精确积分/金额报价表（单次 `> 200` Flow 积分须二次确认），未获用户明确同意严禁开拍。

3. **静帧锁品牌与主会话图像缓存隔离（Gate 1）**：
   - 商业片/宣传片的品牌 Logo、软件 UI、标题排版严禁交由视频模型生成，必须用 `4K` 静帧抠图（深暗底验白边）+ `HTML/CSS/GSAP` 代码动效或 `FFmpeg` 矢量字卡合成；
   - 主会话**严禁**直接 `read_file(*.png/*.jpg)` 查看接触表或验边图，一律派发只读 `research` 子代理（默认指定 `Model="pro"` 或快速验边 `Model="flash"`，避免省略 `Model` 参数继承宿主 `Carbon` 3× 计费）返回纯文本质检坐标，且单关视觉返修最多 **1 轮** 即熔断交人工。

4. **相邻帧跳帧质检、12 帧截尾与 Clean Base Patch 去水印（Gate 2 & 3）**：
   - 每段原始视频必过 `frame_qa.py`：检测每 4 帧倍步隐性卡顿、生成 12 帧接触表并自动截取前段零穿帮最佳窗口（0 积分救废片），循环壁纸额外核验首尾接缝 `MSE`；
   - 锁死机位与首尾同帧 `720p` 视频去水印一律调用 `clean_patch.py`（裁本地无水印原画对应角落做环带线性亮度对齐 + 升余弦边缘羽化回贴），严禁糊块涂抹。

5. **RTX 5070 Laptop (8G + NVENC) 防爆显存与 Colab 自毁锁**：
   - 本机 `720p → 4K` AI 超分强制锁死 `realesrgan-ncnn-vulkan -t 256` 分块（护 8GB 显存），压片优先启用 `h264_nvenc` / `hevc_nvenc`（预览走 `--preview` 2 秒 Lanczos 快档）；
   - `> 300` 帧或 `> 8GB` 显存任务通过 `colab_burst.py` 卸载时，生成脚本顶层必须带 `try ... finally: runtime.unassign()` 自动销毁实例防漏点。

6. **产出目录物理隔离与生态松耦合**：
   - 所有视频工程与中间帧统一落盘至 `d:\ai\gemini\视频\projects\<project_id>\`（或用户显式指定的业务仓库 `assets/video/`），严禁写入 `~/.gemini/config/plugins/`；
   - 混音前用 `audio_sync.py` 频谱筛除混入钢琴/杂音的脏 Veo 原声，优先联动 `muse-wish-studio` `project.json` 节拍网格或本地音频压至 `-14 LUFS`，支持 `--making-of` 一键生成分屏幕后对比花絮。

7. **叙事与云端制片**
   - `narrative_cut` 用 `arc-lock` 锁构图、`extract-tail` 接力净尾帧。保持 `inbox` 原片，处理结果存到 `work`，字幕单独交付。
   - `colab_3d_v2v` 先用 `rig-preview` 定机位，再核准 Flow 积分和预计 CU。`colab-comfy` 只编译任务包。执行前核对 Drive 权重、节点来源和 GPU 档位。
   - 常驻模式只公开带鉴权的门卫，`colab-bridge` 仅监听回环。令牌不写进工程单或日志。断开本机不会释放 GPU，收工调用 `colab-teardown` 并核对运行时已停止。
