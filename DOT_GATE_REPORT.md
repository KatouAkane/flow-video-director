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
