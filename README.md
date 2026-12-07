# Flow Video Director · 合规商业大片与 4K 动态壁纸导演台

> **版本**：`v0.1.0`（`T000` 架构冻结）  
> **硬件靶向**：Windows 11 + **NVIDIA GeForce RTX 5070 Laptop GPU（8GB VRAM · Blackwell `NVENC`）** + 弹性 Colab（`L4 22.5G` / `A100 80G`）安全卸载  
> **许可证合规**：100% `MIT` / `Apache-2.0` 洁净室架构

## 核心能力（v1 双核主力）

1. **`tvc_trailer`（产品/开源项目首发宣传片 & 商业微距 TVC）**：
   - **三层物理隔离**：4K 静帧抠图锁死品牌 Logo、UI 与排版文字零畸变 → **Antigravity 内置可视浏览器直控官方 `flow.google.com`**（或离线 `director_board.html` 导演卡 + 官方付费 API 扩展槽）拍微距流体/高质感镜头 → `Python + FFmpeg NVENC` 快轨或 `HTML/CSS/GSAP` 可插拔动效包（`pack_01` / `pack_02`）直出 `50/60fps` 成片，并支持按需导出剪映分层草稿。
2. **`live_wallpaper`（4K 零漂移无缝循环动态壁纸 / 小说动态插画）**：
   - 支持直读 `bunko-illustrator` 的 `locked_ref_image` 或本地无水印高清原画 → Flow 首尾同帧锁死**必导原生 `720p`**（避开云端 1080p 超分帧间抖动） → **`Clean Base Patch` 原画角落亮度线性匹配 + 余弦边缘羽化回贴无损去水印** → 本机 5070 `realesrgan-ncnn-vulkan (-t 256)` 零爆显存超分至 `4K`（带 `--preview` 2 秒 Lanczos 快档）。
3. **四道 0-Token 确定性门禁 & 一鱼两吃**：
   - 开拍前搜原作者开源库 + **强制积分/费用报价熔断（`>200` 积分二次确认）**；
   - 深暗底抠图白边检测（主会话图像缓存隔离，仅派只读 `research` 子代理审图，最多返修 1 轮）；
   - **相邻帧像素位移抓隐性跳帧** + **12 帧接触表自动截尾救废片** + 首尾无缝循环 `MSE` 校验；
   - 纯 `NumPy` 频谱平坦度/谐波比筛除混入杂音或钢琴声的脏 Veo 原声，联动 `muse-wish-studio` `project.json` 节拍网格混音至 `-14 LUFS`，支持 `--making-of` 一键导出分屏幕后对比花絮。

## 目录拓扑

- 插件研发源码：`d:\ai\gemini\Software Engineering\projects\flow-video-director\`
- 全局插件镜像：`C:\Users\lenovo\.gemini\config\plugins\flow-video-director\`（通过 `.\sync-plugin.ps1` 同步）
- 默认成片资产隔离区：`d:\ai\gemini\视频\projects\<project_id>\`（便携二进制位于 `d:\ai\gemini\视频\.tools\`）
- 单命令回归门禁：`python -m unittest discover -s tests -p "test_*.py" -v`
