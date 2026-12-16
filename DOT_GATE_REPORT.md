# G1 · Flow Video Director v0.2.1 · Wave E2

影子仓库 `flow-video-director-dot`，分支 `dot/g1-stage1-protocols`，基线 `696600d`。仅限草稿审阅，不代表四仓 G1 已签收。未合并、未发布、未启动 GPU 或付费模型服务。

## 实现与边界

- `colab_burst.py` 解析同级 `comfy-scratch-studio-dot/src/shared/model-packs.ts`，读取 RAW_PACKS 字面值和共享 artifactKey；编译每个 bundle 时重载。可用 `FLOW_COMFY_MODEL_PACKS` 指定本地同名文件。无同级源码时使用原离线快照；指定了坏文件则明确报错。不执行 TypeScript、不下载权重。
- `quote_gate.py` 统一解析原有 Bunko 数组/字典、单卡 character 及 Comfy 扁平卡；保留 Unicode 公开 ID 与内部 ASCII ID 的映射，拒绝身份不明确的角色卡，限制原图为卡包内的相对路径。`ecosystem_links.vocal_dry_path` 单列人声，绝不替代主配乐。
- `audio_sync.py` 原生读取 `MuseWish/beat-grid/1`，保留 `impact_peaks_ms`、高潮切点和逐词注音。优先用显式时戳，缺拍时按四分音符 BPM 重建：120 BPM、6/8 时每拍 250 ms，第二小节从 1500 ms 开始。原生输入默认完整曲长，旧工程默认仍为 22 秒。剪映草稿添加独立双行文本轨和 `lyrics.srt`，保留原镜头字幕。
- 分镜接受 JSON 数组或 shots/timeline 包装对象，可传单个源文件或仅含一个 `*_timeline.json` 的目录。8/12/16 fps 的预览映射到 24 fps 输出，以 durationSec 而非 actualClipSec 为准。保留已有每镜 0.5–30 秒硬限制，不静默拉伸。默认 flow_inbox；报价审批和高额二次确认均为 false，不覆盖已有工程。
- 同源/Host 检查后的 `GET /api/health` 只返回服务常量。`POST /api/import-storyboard` 需要 X-Flow-Token，JSON 请求不超过 1 MiB，仅接收数据，无客户端读写路径；草稿写入 `work/imports/<id>/video_project.json`，不修改当前工程。

## 离线复现（示例，路径均为调用者提供的本地材料）

```text
python3 -B skills/flow-director/scripts/director_cli.py import-storyboard --storyboard /project/iris_timeline.json --out /project --project-id iris
python3 -B skills/flow-director/scripts/director_cli.py validate --plan /project/video_project.json
python3 -B skills/flow-director/scripts/director_cli.py audio-plan --bgm-project /project/beat_grid_storyboard.json --lyrics-srt /project/lyrics.srt
python3 -B scripts/check_portable.py
```

有多张角色卡时传 `--character-card`；一本书含多个角色时传 `--visual-dna` 与 `--character-id`。默认查找分镜旁的 beat_grid_storyboard.json、bgm_master.wav、vocal_dry.wav 和单张角色卡或 visual_dna.json。

## GitHub Actions · Dot Gate

1. [原基线 #1](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49606615176) 缺少 pip 缓存清单。新增与既有依赖一致的 requirements.txt。
2. [第一次修复 #2](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49608015820/job/152769253299) 进入用例，但 Linux 运行器缺少 FFmpeg，镜像安装测试也未保护实际源码根。第二次修复只安装 Ubuntu 系统 FFmpeg，并将 GitHub checkout 追加到现有 FLOW_PROTECTED_ROOTS 保护机制。未删测试、未改触发和权限。
3. [第二次修复 #3](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49608640419/job/152771513258) 通过：128 项，19 项平台跳过，失败 0。
4. [协议集成 #14 · af39703](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49612112351/job/152783969438) 通过：136 项，117 项通过、19 项平台跳过、失败 0。新增 `tests/test_stage1_protocols.py` 的 8 项均实际执行，含 Iris 共用字节样本的工程 JSON、节拍 JSON、16 kHz 单声道 1.5 秒 BGM/干声 WAV 指纹、双语字幕微秒轨、CLI、受保护 HTTP 导入与目录重载。Python/PowerShell AST、CLI 冒烟和无残留检查均通过。

5. [插件版本 #15 · 6a48c4a](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49612445476) 通过。独立对照 Comfy 源码的静态核验结果为 18 个底座、34 条模型引用、24 条唯一路径；该检查不是跨仓 Python 运行。

6. [补充 Unicode 身份映射 #17 · 3ff959d](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49613056897/job/152787382722) 通过：137 项，118 项通过、19 项平台跳过、失败 0；原有用例未改动。该提交为报告前最后一版代码。

最新提交及草稿 PR 的检查状态以 [分支 Actions](https://github.com/KatouAkane/flow-video-director-dot/actions?query=branch%3Adot%2Fg1-stage1-protocols) 为准。GitHub 报告旧 Actions 的 Node 20 弃用警告；未擅自升级 Action 主版本。

## 未验证与回滚

- 以上为 Linux CI、共用文件夹具和独立目录结构核对，不是把另外三仓签出在同一运行器上执行的四仓端到端验收。未运行 Windows 专项、实际剪映客户端、GPU、Colab 或付费提供方；未测试真实用户素材。
- 本变更仅在独立分支上。若不采用，关闭草稿 PR 即可，不需要更改默认分支。

---

# G4 · Flow Video Director · F0

仅供 [Draft PR #2](https://github.com/KatouAkane/flow-video-director-dot/pull/2) 审阅。分支为 `dot/g4-flow-f0`，以 G1 `d464eac` 为基线；以下功能证据取自 `b27bee3`。**F0 的功能门禁已通过，端到端渲染提速目标仍未验证。** 未合并、未发布，也未把未验证项当作通过。

## 实现与复现

- `director_board.py` 从 1,087 行减至 116 行（物理行）。Python 单独负责校验、投影与 SSR 模板；页面以惰性 JSON 注入状态，再由 12 个 TypeScript 模块挂载浏览器行为。最长模块 213 行。保留单文件离线 HTML、原 Studio 路径与安全边界、G1 导入/6/8 节拍/字幕与原生时长、Gate 0 报价规则。浏览器不需要 npm、CDN 或外部脚本。
- 锁定 TypeScript 5.9.3、esbuild 0.28.2 及依赖。`npm run flow:check` 执行严格类型检查，并逐字节比较提交的内联 IIFE（36,974 B）和按原顺序合成的 CSS（15,130 B）；两件产物携带同一源码指纹 `21fdd5dcf8f15eb5a8e77a45bba920859d99735c3df1fecc7335486fadb67bad`。正式工作流没有临时制品上传步骤。
- 保持 G1 已有的 CDP 帧捕获 → FFmpeg stdin 流式路径：普通 MP4 渲染不先落逐帧 PNG，显式帧导出不变。真实 Linux FFmpeg 验证了 libx264/H.264 软件回退、帧数与顺序，并通过 9:16、1:1 小样；不等于已验证硬件 NVENC 或 Windows。

## 实际功能证据

[Push #114](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49751315149) 与 [Draft #115](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49751326316) 同一提交双绿：各 127 项通过、19 项 Windows NTFS/目录联接专项跳过、0 失败。G4 门禁要求实际沙盒内 Chromium，不能以跳过代替通过。

- 用真正导出的离线 HTML 和本机回环 Studio，分别在 1280×800、460×840 下测试深浅主题。两轮各 16 组真实 CSSOM 抽样：受测正常文字最小对比度深色 6.728:1、浅色 4.929:1，均高于 4.5:1；受测页面宽度和灯箱边界均无溢出。这不是全站无障碍认证。
- 实际验证弧顶两种中点取偶情况、指针拖动、洋葱皮和键盘切换。标准三项锚点包含半径 `.2`，真实拖拽后由 Studio 保存新 x/y，磁盘计划中的半径保持 `.2`。
- 本机合成工程以超过 200 积分的报价验证 Gate 0：拒绝第二个确认不会写盘，接受完整二次确认只产生一次本机保存。Gate 2 运行真实 FFmpeg 质检任务，打开 12 帧接触表并用 Escape 关闭。未使用真实用户素材、付费提供方或外部算力。

## 渲染性能：不计分

同一合成 `pack_02_product_launch` 实际走完整 CLI：1280×720、60 fps，从第 120 帧起输出 60 帧；同机同编码路径，预热后每臂交错跑 3 次。两条臂各自重跑的解码帧就已不一致，因此主基准为 `not_comparable`，不计算提速比例，**没有证据达成 35%**，也未采纳此次提速试验的候选优化。两轮门禁各自验证了隔离捕获序列和同输入双编码的逐字节一致性；这些控制没有复现完整 CLI 的漂移，也不能替代主基准。

额外的[同 CLI、非计时探针 #118](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49752604045/job/153267522712) 在独立试验分支运行。G1 与 F0 各重跑两次，进入 FFmpeg 前的原始 PNG 各有 9/60 帧不同，首次分别在第 151、153 帧；解码结果分别有 30、31 帧不同。四个成片都保留 60 帧、1 秒和 0 至 59/60 秒的精确时间戳；同一成片重复解码一致。差异在编码前已出现，具体的捕获差异原因尚未定位；探针不计入速度成绩，也没有修改正式渲染行为。

尚未验收 Windows、真实 GPU/NVENC、剪映客户端、外部提供方及实际 4K 硬件吞吐。F0 功能证据可供后续独立工作使用，不会把性能项改成通过。
