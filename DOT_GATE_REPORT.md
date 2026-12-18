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

## G7 / Flow F1–F2：离线规划、本地打包与预演

代码验收：`09da4b3b965545c922dc8072576b691d17775a00`，[Draft #3](https://github.com/KatouAkane/flow-video-director-dot/pull/3) 未合并。精确 [push #231](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49871782260) / [Draft #232](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49871794403) 各运行 217 项（198 通过、19 项平台条件跳过）；TypeScript 和生成 JS/CSS 逐字节门禁通过。两次均实际运行合成素材的沙箱 Chromium：F1 四次请求，Pack_04 两次请求，三个本地产物的 SHA-256 与文件一致；未启用时页面没有入口或后台请求，旧报价、QA 和两条 Board GET 路径保留。

### F1：四级离线规划，只有手动 Ingredients ZIP

- Tier 0 是 60 fps 本地代码计划；Tier 1 的 Wan2.2 5B 只接首帧，遇到尾帧拒绝而不静默丢弃；Tier 2 区分 14B 语音驱动与独立的首尾帧计划；Tier 3 的 Veo 3.1 Lite Ingredients 固定 720p/8 秒、16:9 或 9:16。Seedance 2.0/2.5 只生成离线描述，按型号验证互斥参考模式，不发送调用。
- Gate 0 将项目、当前方案与素材 SHA、日期和费率依据、各币种上限绑定，缺价不按零价，修改、过期、跨范围或重放均不沿用审批。超过配置阈值与 200 积分中的较小值须单独确认；确认只准一次本地打包，不准上传或消费。
- 受保护的同源 Studio 路由和实际 ZIP 由 [push #155](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49853510822) / [Draft #156](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49853546671) 验证；最终 Board 测试验证了报价、两次明确确认，以及一次交付的真实 ZIP 中核准图片字节与清单；打包测试另核对五段提示词与署名。仅显式注入受信本地来源和合成费率；未验证真实费率、供应商账户、上传、消费或生产部署。

### F2：Pack_04 本地 CPU 预演

- 严格场景和确定性采样验证了 35/50 mm 镜头、深度/Alpha 遮罩、6/8 触发与仅干声唇形。参考 3 秒样片走实际 Linux CPU libx264：横屏 64×36、60 fps、180 帧，PTS 0–179000；竖屏 36×64、50 fps、150 帧，PTS 0–178800（时间基均为 1/60000，所有帧核对）。冲击位横屏为 15/45/90（零基帧号 45 对应 750 ms），竖屏为 13/38/75。样片视频不封装音频；字幕和清单是独立文件。
- 第一对参考运行 #143/#144 的横屏输入 RGB 一致，但跨任务 MP4 与解码 SHA 不同；各自重启可复现，竖屏一致。只固定参考路径的标量色彩转换与单线程、禁汇编、bitexact x264 设置后，[push #145](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49850768669) / [Draft #146](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49850785126) 的两种方向都在相同 Linux/编码构建下对齐。该结果不证明跨构建一致，也不定位具体 SIMD 指令。
- 实际本地所有者 CLI [push #183](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49858781351) / [Draft #184](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49858797805) 和当前快照受保护 Studio 路由 [push #193](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49861445599) / [Draft #194](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49861461906) 均验证两种方向逐帧 PTS、解码和成片哈希，并精确核对 `preview.mp4`、`lyrics.srt`、`preview.json`。最终双门禁同构建观测的横/竖屏 MP4 SHA-256 分别以 `27996bba`、`14bd8048` 开头，解码以 `703895e6`、`923274de` 开头。当前预审后须另行明确确认，发布不覆盖；Board 只读有限名称和哈希，不提供受保护本地路径或成片下载。

范围：未验收 Windows、GPU、音频混封、进阶特效或通用 Bézier 编辑器。F2 仅证明所测 Linux 合成样片与本地流程，不改变 G4 性能项的 `not_comparable`。

### G7 补充：离线运镜草稿与可选双层辉光

- **运镜草稿**（`a39e24df230eb75367a9f4af92076ab88b439bff`）：[push #261](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49882440641/job/153721588278) 与 [Draft #262](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49882455721/job/153721632040) 均通过。TypeScript 和生成产物逐字节校验通过：JS 62,244 B、CSS 15,130 B。真实 Chromium 在 1280×800 深色和 460×840 浅色窗口均验证键盘、指针、Bézier 反求 x、35/50 mm、精确帧定位及刷新重置。仅使用内置合成几何，离线预览，不保存、不改变分镜，也不输入 Pack_04。每次 201 项通过（去重后 199 项），19 项 Windows 专属测试跳过。
- **Fake Deep Glow**（`d423890e7e63ea49086f6ed8b0fdd4026b725f0d`）：[push #265](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49884802297/job/153729754589) 与 [Draft #266](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/49884812910/job/153729982893) 均通过。仅为 F2 CPU 参考驱动增加一个显式全帧调整：从受透明度和遮罩约束的高光生成独立的窄亮核与宽光晕。独立像素断言验证两层扩散、透明及暗部、画面边缘和超预算拒绝；逐层辉光及其他未实现特效仍拒绝。
- 同一 Linux/FFmpeg 8.0.1-3ubuntu2 构建上，辉光样片在实际编码、解码和新进程复跑中一致：64×36、35 mm、60 fps 的 6 帧时间戳为 0–5000；36×64、50 mm、50 fps 的 5 帧为 0–4800。两组逐帧校验，时间基均为 1/60000，仅视频。开启辉光改变 RGB、MP4 与解码帧；显式零强度与不启用效果逐字节一致。对照 `a39e24d`，原 F2、Pack_04、所有者 CLI 和受保护 Studio 的八条无辉光校验记录完全一致，覆盖原 RGB/成片/解码与适用的字幕、清单 SHA-256。每次 205 项通过（去重后 203 项），19 项 Windows 专属测试跳过。

两项均只用合成内容，留在未合并的 [Draft #3](https://github.com/KatouAkane/flow-video-director-dot/pull/3)。辉光未接入 Board 或 Pack_04 默认预演；未验收真实素材、4K、Windows、GPU、外部提供方或其他进阶特效。以上不是性能测试，G4 主基准仍为 `not_comparable`。


## G18 Wave 1 保底验收（2026-12-18 JST）

- 四仓交叉基线：Bunko `bdc5a527c10b002481cb62bd1ece395cd1df8b03`；Comfy `74fc28fc4fbecffdc59ae1693fc2c840952da817`；MuseWish `772bd799a40767123e2d05437df57ad4af869536`；Flow `56ed31619a5cda1fbd1b979ba00e6883d42af393`。本节是报告补记，不替代这些已跑产物的原始收据。
- [G18 联跑](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50115394130) 17 步退出 0，收录 38 项输入；加固复跑的 MP4、原 WAV/PCM16、ASS/VTT 均逐字节一致。[回放包](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50115394130/artifacts/17145581772) 为合成数据，保留至 2026-12-25 02:38 JST，不是永久归档。
- 画面审计：1280×720、24 fps、288 帧、12 秒；PTS 首尾 0 / 287000（1/24000）。Iris 运动/口型取样第一句约 0.33–0.92 秒，第二句约 4.50–5.79 秒；另一路 Twin 不应驱动 Iris（核对线索，非主观观测）。黑板连续可读性、光包边缘观感仍待原生验看。
- 波形审计：独立 WAV 24 kHz 双声道 PCM16，288000 采样帧；闪避 -7.5000 dB，原 WAV -14.0 LUFS / -4.1 dBTP；MP4 AAC 的 1197 个 40 ms 窗（10 ms 步进）最低相关 0.99808、最差绝对增益差 0.172 dB。计量不替代试听。
- **原生双遍视听未执行**：云端控制界面未提供可供助手直接接收的连续有声回放。本保底封存按指令采用画面/波形量化替代，不宣称已看完或听完，也不把它算作真机验收。
- 同线程 Top-10 / Fix-Top-3：① 子进程超时与清理（已修）；② 局部掉音、增益/尾长异常（已修）；③ 输入篡改/发布前分支漂移（已修）；④ 主观原生 AV；⑤ 源 WAV 与交付 AAC 响度不可混称；⑥ 工具链版本重现；⑦ Windows 11 真机；⑧ 实际 GPU/桌面绘图软件；⑨ preflight 结构化故障报告；⑩ 单镜头及占位字幕的覆盖限制。前三项修复以已链接复跑为证，未修改 Wire A–D。

## G23 Wave 2 机器验收记录

- 六卡专用联跑：[50201733065](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50201733065)，四站实际退出码均为 0。Flow 同源普通 [Dot Gate 50201733072](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50201733072) 另行全绿。验收绑定下列实现 SHA；本档案提交不改实现。
- 准确来源：Bunko `1f31d4a787d14777edcafa06a78c2afe137fdb52`；Comfy `027c69ece2590c4dc79e4f1e94f9f4f6bc5bbd7d`；MuseWish `d0291c999dd268875e7a35e47ce9bb4225bfdeb2`；Flow `5b59c4a53410d501ae7e888998316340cf231274`。Flow 的 G22 先行基线 `2f94dd18504d51c37ee155b3e20a6f553d38b5a0`。
- [合成回放与五轨工程](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50201733065/artifacts/17184538458)：12 秒、24 fps、288 帧；回放 MP4 SHA-256 `0653eb7601a596cd94921da1e97308e0e4c2a42952165d834380b2b47defc8bc`，五轨包 `132f0e30356db0f471aa3c0ff674785fda4697da3a03bc273e9d4d302e52115c`。外层 GitHub artifact 由 Actions 保留至 2026-12-25 10:32 JST，不是永久文件库。
- 同线程 Fix-Top-3：① 从真实四仓入口、校验实时分支与完整有界收据；修复首轮 Flow 将 Job 的切段 ID 读错，复跑四站 exit 0。② 验实际 B/姿势/像素，单层改动、13 PNG 未改、Twin 清单相同，前两卡各 28 帧检验说话者与闭口听者。③ 验三个实际渲染平面与同钟的两条 Muse 前母带 PCM，不复用扁平轨；独立解码查 Alpha/起点/长度，另以原主混输出预演。
- Top-10 余项：真实机位越轴（第 3、5 卡）、黑板/字幕读得清的主观验收、FCPXML 模式及实机导入、连续有声回放、Krita/Win11/NVENC 真机、整集与性能棘轮、制品留存。第 1 帧段黑板投影与字幕像素检查不是实机双遍回放。
- **验收口径：2026-12-18 10:40 JST，仓主同意按本轮机器量化证据收口与封存，原生两遍带声视听及官方 FCPXML 1.9 DTD 校验待本机终审补验。** 官方 Apple 1.9 DTD 未取得可信固定拷贝，未实际验证；macOS/Windows 非编导入、桌面 Krita、Windows 11/RTX5070 以及 G21 同机 24 次双模棘轮未验。只交合成、未使用付费 API，没有 main 或 G18 修改。最终报告分支以各自精确 SHA 的实际门禁为准。
