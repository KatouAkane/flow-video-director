# Flow Video Director · v0.3.0 四模式导演台

> **硬件靶向**：Windows 11 + **NVIDIA GeForce RTX 5070 Laptop GPU（8GB VRAM · Blackwell `NVENC`）** + 弹性 Colab（`L4 22.5G` / `A100 80G`）安全卸载  
> **许可证**：插件、Python 管线与 Studio Web Board 采用 [PolyForm Noncommercial 1.0.0](LICENSE)。前三个 HTML 动效包各自采用 MIT，见 [第三方声明](THIRD_PARTY_NOTICES.md)。

## v0.3.0 候选验收范围

- Studio：已选工程可在本机同源鉴权下保存当前镜头的运镜关键帧与 Cubic-Bézier；导出的 `file://` 导演台仍只读，不能保存。
- Pack_04：见 [三秒 1080p 成片手册](docs/PACK_04_FILM.md)。`render-pv` 先审阅再确认，两个画幅均生成 H.264 + AAC；只把 MuseWish `bgm_master.wav` 混入成片，`vocal_dry.wav` 仅控闭/半开/张口。旧预演保持静音。不是整歌导出或 NVENC 测试。
- Seedance：具备本地 Gate 0 凭据绑定、互斥模式规划、异步适配器与账本的离线测试；无实时价格、真实请求或扣费验证。未配置的可信宿主不开放付费请求。
- 工程交接：Ubuntu 使用合成项目、Chromium 与真实 FFmpeg；Windows Server 2022 另验本地 NTFS 目录句柄和原子不覆盖。两项是独立证据，不等于在 Windows 11/RTX 5070 上跑通真实素材、NVENC 成片或 Tier-3 热同步。本候选未发布 Release。

## 核心能力

1. **`tvc_trailer`（商业微距 TVC / 开源项目与桌面软件首发宣传片）**：
   - **三层物理隔离**：4K 静帧抠图铺 `#111111` 深暗底验白边锁死品牌 Logo/UI → Antigravity 内置可视 `browser` 子代理直控官方 `https://flow.google.com/`（强制直导原生 `720p`，严禁云端 `1080p` 超分与无头逆向爬虫；未登录可无痛回落至亮/暗双主题离线 `director_board.html` + `inbox/`）→ `Python + FFmpeg NVENC` 快轨或三套 100% MIT 离线确定性动效包直出 `50/60fps` 成片，并支持导出剪映分层草稿。
2. **`live_wallpaper`（4K 零漂移无缝循环动态壁纸 / 小说动态立绘）**：
   - 支持直读 `bunko-illustrator` 的 `visual_dna.json`（`characters[].locked_ref_image` + `palette_hex`）或本地无水印 4K 原画 → Flow 首尾同帧锁死直导原生 `720p` → Gate 2 接缝 `MSE` 与跳帧质检 → Gate 3 **`Clean Base Patch`** 原画角环带线性亮度对齐 + 二维升余弦羽化无损去水印 → 本机 RTX 5070 `realesrgan-ncnn-vulkan (-t 256 -s 4)` 分块超分至 4K（`>300` 帧自动经 `colab-pack` 生成顶层带 `finally: runtime.unassign()` 的云端卸载包）。
3. **四道 0-Token 确定性门禁 & 一鱼两吃**：
   - **Gate 0（`validate` / `quote`）**：搜开源优先 + 静态红线拦截 + 事前精确积分/费用报价熔断（`>200` Flow 积分须 `double_confirmed: true` 二次确认）；
   - **Gate 1（`qa-cutout`）**：深暗底抠图白边数值检测（`halo_ratio <= 0.08`）+ 主会话图像缓存隔离（仅派只读 `research` 子代理省略 `Model` 审图，`max_retries = 1`）；
   - **Gate 2（`qa-frames`）**：逐帧灰度位移捕获周期倍步跳帧 + 12 帧接触表 0 积分自动截尾救废片 + 循环接缝 `MSE` 校验；
   - **Gate 3（`clean-patch`）**：环带线性亮度匹配 + 升余弦羽化零闪烁去水印；
   - **生态配乐与一鱼两吃（`audio-plan` / `assemble --making-of`）**：纯 `NumPy` 频谱筛除混入钢琴/乐音杂音的脏 Veo 原声，联动 `muse-wish-studio` `project.json` BPM 节拍网格压至 `-14 LUFS`，一键输出分屏幕后对比花絮。

## 内置 100% MIT 离线代码动效剪辑包（`skills/flow-director/packs/`）

三套动效包均零外部网络依赖、支持 `9:16` / `16:9` / `1:1` 响应式画布，并暴露统一确定性逐帧 API（`window.__seekFrame(frame, fps)`、`window.__configure(cfg)`、`window.__setRenderMode(bool)`、`window.__getTimelineMeta()`）：

- **`pack_01_tvc_macro`**（`50fps` · `8.0s`）：黑曜石微距流体商业字卡模板（顶部 26% 安全排版区、阳极氧化滑块层叠、45° 暖琥珀高光扫光、流体光带与居中 KV 定版）。
- **`pack_02_product_launch`**（`60fps` · `10.0s`）：开源项目/桌面软件首发宣传片模板（深色玻璃拟态 UI 画框、高对比卖点徽章、三步连线特性卡与 GitHub 首发尾版）。

- **`pack_03_narrative_cinema`** 支持章节序幕、角色登场铭牌和电影演职员尾卡。

## 叙事与 3D 运镜

`narrative_cut` 提供构图靶心、前镜洋葱皮、尾帧接力、鼓点匹配剪辑与独立字幕。示例见 `schemas/example_narrative_cut.json`。`colab_3d_v2v` 可先离线预演，再按报价启用云端。以下示例使用系统临时目录。

```powershell
$cli = "skills/flow-director/scripts/director_cli.py"
$plan = "schemas/example_colab_3d_v2v.json"
$out = Join-Path $env:TEMP "solar_archive"
python -B $cli validate --plan $plan
python -B $cli quote --plan $plan
python -B $cli rig-preview --plan $plan --shot-id S02 --out "$out/S02/preview.mp4" --blender-out "$out/cloud"
python -B $cli colab-comfy --plan $plan --out "$out/cloud"
```

将模型按清单放在 `MyDrive/ComfyUI-Shared`，授权后在 Colab 运行导出的 Notebook。默认常驻示例预热两套底座。批处理加 `--lifecycle-mode one_shot_batch`，另备 SDXL Union ControlNet，超分另备 UltraSharp。参考 [工作流与命令表](skills/flow-director/SKILL.md)。

Studio 顶栏可导出、连接和收工。CLI 使用临时环境变量 `FLOW_COLAB_TOKEN`，执行 `python -B $cli colab-bridge --remote-url $url`。本机插件共用 `127.0.0.1:8188`。退出代理后再执行 `python -B $cli colab-teardown --remote-url $url`，确认 GPU 实例已释放，清除令牌和 Notebook 输出。

## 常用 CLI 与部署命令

```powershell
# 1. 运行离线回归单测门禁（零 cv2 / 零外网）
python -B -m unittest discover -s tests -p "test_*.py" -v

# 2. 校验与报价示例工程 / 生成亮暗双主题离线导演台
python -B skills/flow-director/scripts/director_cli.py validate --plan schemas/example_tvc_trailer.json
python -B skills/flow-director/scripts/director_cli.py quote --plan schemas/example_tvc_trailer.json
python -B skills/flow-director/scripts/director_cli.py board --plan schemas/example_live_wallpaper.json --out "d:\ai\gemini\视频\projects\demo\director_board.html"

# 3. 镜像同步至全局 Antigravity 插件目录（不修改 config.json）
.\sync-plugin.ps1
```

## 目录拓扑

- 插件研发源码：`d:\ai\gemini\Software Engineering\projects\flow-video-director\`
- 全局插件镜像：`C:\Users\lenovo\.gemini\config\plugins\flow-video-director\`（管理入口：`[flow-video-director](customization://flow-video-director)`）
- 默认成片资产隔离区：`d:\ai\gemini\视频\projects\<project_id>\`（便携工具位于 `d:\ai\gemini\视频\.tools\`，可用 `.\setup_tools.ps1 -CheckOnly` 体检）
- 完整四主线导演 SOP：`skills/flow-director/SKILL.md`
