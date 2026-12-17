# 整集导演台与增量渲染 DAG（24 fps）

原有 `video_project.json` 与报价门禁不变。独立的 `universe.json` 是整集时间线；它不是 Bunko / MuseWish 的四份跨仓 Wire JSON 中的任何一份。运行以下命令，增加只读整集栏（支持离线单页、回环 Studio）：

~~~powershell
python -B skills/flow-director/scripts/director_cli.py board --plan D:/work/episode/video_project.json --out D:/work/episode/board.html --universe universe.json
python -B skills/flow-director/scripts/director_cli.py serve --plan D:/work/episode/video_project.json --project-dir D:/work/episode --universe universe.json
~~~

DAG 默认显示「待渲染」。这两条 CLI 不接收未经验证的缓存索引，不触发渲染任务，不申请积分或改写工程。在只读导演台重导出、在 Studio 重启以加载新的整集描述。可信本地生产流程可传入由 `plan_universe` 制得、含已独立验证缓存的 Episode。

## 数据与增量边界

- 根对象：`schema_version: "1.0"`、`episode_id`、`fps: 24`、`engine_revision`（渲染器、配置及资产解析契约的 SHA-256）、`cuts`。最多 2048 卡，总时间码为 24 fps 的整帧。
- 每卡：`cut_id`、`tier`（`tier1_25d_puppet`、`tier2_k1k2_flf2v`、`tier3_krita_sakuga`）、`duration_frames`、`recipe`（有界 JSON 对象）、`assets`（逻辑角色 → 已核验素材 SHA-256）、`depends_on`（输入角色 → 上游卡 ID）、可选 `axis_warning`（`W_AXIS_180_CROSSED` 或 `null`）。空白轴线状态表示未标记，不表示通过。
- `cuts` 顺序只管放映次序。不把前一镜自动作为渲染依赖。在 280 张独立卡中改两张，只重新渲染这两张。真实依赖改动会沿 DAG 传递；剪辑挪位不会使无依赖卡失效。
- 若成片把绝对时间码、全片音轨片段或越轴状态烘进画面，必须把具体值加入每卡 recipe 或素材指纹，不能把它们留成只读展示字段。导演台的时间码与警告本身不进剪辑缓存键。
- 缓存索引是 render key → 成品 SHA-256，索引记录不是字节凭证。上层提供当前内容校验通过的摘要，`execute_pending` 再验证重用及新增成品，仅成功后才向调用方返回完整新索引。底层不读外部路径；渲染回调必须在经过项目校验的内容存储中将逻辑角色解析为素材，并且只在对应缓存原子发布后返回 SHA。
- Windows 8.3、目录重分析点及并发替换不由 DAG 判定。可选 CLI 路径只支持启动时选择的相对 JSON，按现有项目路径限制读取；对需跨平台句柄贯穿的部署，使用 `--universe -` 向启动进程传入已经通过平台项目读取器核验的字节。
- `tests/test_g17_universe.py` 运行冷/热规划，校验 280 卡、精确两次回调、配额及 <1.5 秒预算；`tests/test_g17_universe_board.py` 检查三画幅 × 双主题与回环 CSP。未运行相关门禁时，不把测试文件存在当作通过证据。
