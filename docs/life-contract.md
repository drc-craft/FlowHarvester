# life.json v1 · 角色行为契约

C2 已在角色库接入编辑、校验与发布。运行态逻辑由 MochiDesk 管理。配套 [Schema](life.schema.json) 使用 JSON Schema Draft 2020-12。[完整示例](life.example.json) 的动作取自仓库 L1 完整生活包。

## 文件边界与加载

- 皮肤包内的 `life.json` 是 UTF-8 JSON 对象，`version` 固定为整数 1。字段区分大小写，拒绝未声明字段。预设和意图使用小写字母开头的标识符，后续允许小写字母、数字、下划线，至多 64 字符。动作 ID 原样匹配，禁止当作路径拼接。
- `skin.json` 管媒体与几何。默认区域在 `interaction.zones`，动作覆盖在 `poses[id].zones`。缺省继承，显式 null 禁用。先命中 1-bit HitMask，再按实际视频矩形消除留白、位移和缩放，镜像时还原 x = 1 − x。在未镜像最终画布上以归一化 [xmin, ymin, xmax, ymax] 判定，优先级为 special、tail、head、belly、普通身体。无区域沿用旧命中逻辑。
- `life.json` 管反应参数和意图。高频状态（情绪余温、戳击时间、冷却、剧本游标、短期记忆）由运行端按用户与皮肤隔离，需持久化时另存运行时用户数据目录，绝不回写皮肤包。不得在本文件存凭据、窗口原文或聊天记录。
- 运行端只读加载。旧皮肤无文件时沿用兼容行为。未知版本、解析失败或校验失败时整份拒绝，热加载保留同皮肤上次有效版本，首次失败回退兼容行为。不得静默迁移或补写。未来扩展通过新版本协商。

## 选择性格

`presets` 至少含一套完整参数，`active_preset` 必须是其中的键。直接读取选中项全部字段，无隐藏系数、继承或二次倍率。示例提供官方基准 classic、aloof、focus、relaxed。自定义时可复制整套另起键名。下表范围含端点，所有数量均为整数，开关只收 JSON 布尔值。

| 字段 | 取值 | 生效含义 |
| --- | --- | --- |
| name | 非空文本 | 展示名称 |
| idle_wait_seconds | 1–3600 秒 | 启动或最后一次本地交互结束后，允许自动行为前的等待 |
| poke_window_seconds | 1–60 秒 | 首次有效戳击开启的固定计数窗口 |
| warn_hits | 1–49 次 | 首次达到时警告 |
| angry_hits | 2–50 次 | 达到时炸毛，必须严格大于 warn_hits |
| grudge_minutes | 0–1440 分钟 | 炸毛后的记仇时长，0 表示只播瞬时反应 |
| head_pat_comfort | 开关 | 允许温柔摸头立即哄好 |
| roam_cooldown_minutes | 1–1440 分钟 | 两次自主漫游启动之间的最短间隔 |
| ide_do_not_disturb | 开关 | IDE 专注时暂停漫游、自动剧本与主动搭话 |
| ai_proactive | 开关 | 允许自主发起 AI 搭话，仍需用户端授权 |
| ai_interval_minutes | 5–1440 分钟 | 两次主动请求间隔，关闭主动搭话时也须合法 |
| mute_audio | 开关 | 屏蔽角色音效和语音，文字仍可见 |
| stay_quiet | 开关 | 只做安静动作，禁止主动气泡、语音与主动 AI 请求 |

兼容旧版的九个可选字段按 Rust 默认值解释，读取时不回写。greeting_enabled（问候）、break_reminders（休息提醒）、daily_rhythm（日常节奏）、presence_enabled（在场感）和 allow_roam（漫游）默认开启，late_night_sleep（深夜睡觉）默认关闭。persona_prompt 默认为空字符串，上限 2000 字。example_dialogues 默认空数组，最多 10 组，每组仅含 user 和 assistant 两个非空白字符串，各不超过 120 字。touch_lines 默认空对象，可逐项配置 poke、warn、angry、grudge、comfort、head、belly、tail、special，每条最多 60 字。示例采用官方四套预设和工作台 L1 动作 ID。

所有预设都要校验。stay_quiet 与 ai_proactive 不可同时开启。静默时仍可回应用户主动提问，回复音频受 mute_audio 及用户全局设置约束。用户端更严格的静音、隐私与免打扰设置始终优先。

## 输入与计时

1. 本地点击、拖拽、右键、摇晕、隐私遮挡和手动预览有一票否决权。立即中止自动移动、剧本、自动气泡和语音，清空余下步骤，丢弃旧请求的迟到结果。先处理本地事件，结束后重新等待。鼠标移向角色时留在原地，禁止根据鼠标接近触发避让。IDE 专注时可在边缘或窗口顶沿安静陪伴，不追逐光标。
2. 每次命中实体且未形成拖拽的普通主键点击计一次，跨身体区域合计。第一次在 t₀ 计 1，窗口为 [t₀, t₀ + poke_window_seconds)，后续点击不延长。到期先清零再接收新点击。达到警告阈值触发 warn，余温为 warned，计数继续。达到炸毛阈值触发 angry，立即清零并从该次点击起记仇。记仇期间不累计或延长，期满回到 calm。窗口自然到期清除 warned。
3. 允许哄好时，Shift 温柔摸头命中 head 可触发 comfort，立即清零并结束警告或记仇。温柔手势不计戳击。拖拽、手动预览和隐私遮挡清除连戳与警告，不缩短既有记仇。换角色、切预设或重新启动清空连戳与余温，禁止跨角色继承。
4. 等待和冷却按单调经过时间计算。漫游与剧本分别从实际启动起算，主动 AI 从发出请求起算，失败、打断均不退还冷却。启动或重设性格后首次主动 AI 需等满间隔，首次漫游和剧本只需满足闲置等待与触发条件。免打扰期间冷却照走，不积攒补发次数。退出专注先重算闲置等待。
5. 自动行为由运行端统一裁决。交互中、未等够或免打扰时禁止启动。满足条件后优先延续当前剧本，再选新剧本、漫游、普通待机。不得并行抢占姿态。AI 只提供建议，不可绕过这些门槛。允许单次选择 stay_quiet，放弃冒泡。

## 意图、世界书与微剧本

`intents` 将意图映射为语义说明 description 和有序、不重复、非空的 pose_ids。每个 ID 都必须存在于目标皮肤的 `skin.json.poses` 键集中。所有动作引用统一要求 intent，可附 pose_id 指定该意图池中的一个动作。未指定时按顺序取首个可播放动作。运行时指定媒体失效则回退同池，其次回退皮肤默认待机，禁止改写引用。模型输出解析失败时放弃动作链，仅在允许发言时展示有效短文本。

`reactions` 必须为 idle、warn、angry、comfort 各提供一个引用。idle 是普通待机，其他三项对应上面的本地反应。意图由角色自行命名，禁止依靠某一角色的私有动作名判断人格。

世界书和剧本共用非空 when。已给条件全部匹配才命中，省略维度不限。按当前用户本地时间计算半开时段。

| 条件 | 枚举 |
| --- | --- |
| foreground | ide、browser、media、game、other（含未知） |
| period | morning [06,12)、afternoon [12,18)、evening [18,22)、night [22,次日06) |
| mood | calm（平静）、warned（警告中）、angry（记仇中） |

- 顶层可选数组 `codex` 最多 40 条，缺省时不补写。每条必填标题 `title`（1–60 字）、触发词数组 `triggers`（1–12 个词，每词 1–32 字）和正文 `content`（1–400 字），均不接受纯空白文本。可选布尔值 `enabled` 默认 true。可选动作引用 `suggest` 必须指向已定义的 `intent`，若指定 `pose_id` 则须属于该意图。条目不接受其他字段。
- `lorebook` 按数组顺序取首个命中项。仅在已有对话请求中附加 note，可用 suggest 提供倾向动作。未命中不注入，不因匹配单独发请求。文本只作背景，不执行命令。
- `routines` 按数组顺序选择首个命中且冷却完成的剧本。name 去首尾空白后唯一，独立 cooldown_minutes 取 5–1440。steps 顺序执行 2–8 步，每步含 action 与 duration_seconds（1–120 秒），可带最多 60 字符的非空短句 line。总秒数不得超过冷却分钟数乘 60。每步前复核条件，失配即结束，不恢复中断链。三个数组均可为空。

## 验证入口

安装 `requirements-dev.txt` 后执行 `.venv\Scripts\python.exe -B -m unittest tests.test_life_contract`。离线函数 `backend.life_contract.validate_life(doc, pose_ids)` 接收已解析对象及调用方提供的动作 ID 集合。先验证 Schema，再校验所有预设、阈值、互斥开关、剧本名称与总长、意图池和指定 ID。只通过 Schema 不足以判定可加载。测试以仓库模板作为独立 ID 集合，不读取真实皮肤。
