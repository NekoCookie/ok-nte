# 上游同步账本: 775e2bc

## 状态

**待完成 (`open`)。** 本账本覆盖从 `U=775e2bc` 同步的范围。当前 RU 基线和本地 LW 行为均完成验证后, 才能关闭账本。

## 范围与溯源

| 字段 | 值 |
| --- | --- |
| 合并基点 `B` | `7eee27f1b971e163e5aa20a051044bfd3d2d53fd` |
| 本地父提交 `L` | `2088fd047aab6bbb545b9903dea76e6b013fc836` |
| 上游父提交 `U` | `775e2bcfd7d54ea7d65576fd5a19abec2106db01` |
| 合并结果 `M` | `8479c315106d7c4bfecc0bd08ca4d77b347562b2` |
| 审计命令 | `.\\.venv\\Scripts\\python.exe tools\\audit_merge_provenance.py <M>` |
| 审计结果 | `101` 个本地独有路径保持不变; 3 个本地独有路径由显式合并决策修改; 0 个本地改动丢失; 12 个路径从合并基点被上游删除; 60 个路径双方均有修改 |
| 同步状态 | `open` |

本次上游范围包括场景坐标映射与新的面板位置结构, 礼物菜单重排与 OCR 调整, 深渊任务, 任务/UI 模块重构, Planner 与角色契约变更, 以及 v1.4.0 发布更新。本地 LW 行为必须在当前 RU 基线上重新表达, 不保留重复的旧运行路径。

## 合并前行为验收清单

| 编号 | LW 行为 | 触发条件与输入 | 预期结果或时序 | 必须保留的状态与副作用 | 自动回归 | 真实窗口场景 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B-01 | 场景与面板坐标映射 | 在支持的分辨率下打开主界面、地图、礼物、队伍或任务面板 | 新 UI 布局下, 相对坐标点击落到预期控件 | 不使用单一分辨率的硬编码坐标, 不残留过期 PositionMap 状态 | 场景/位置及相关任务测试 | 1080p/1440p 面板冒烟验证 | 待验证 |
| B-02 | 礼物菜单与姓名识别 | 游戏 UI 更新后打开手机菜单并执行送礼流程 | 菜单重排后仍能找到礼物入口; 收礼人/姓名 OCR 选中正确角色 | 不重复点击、不选错收礼人、不残留旧布局常量 | 礼物/布局及礼物任务测试 | 在重排菜单下完成一次真实送礼 | 待验证 |
| B-03 | 深渊任务与恢复 | 启动、暂停、恢复、传送或完成深渊关卡 | 站点/路线推进、确认处理和奖励领取正确 | 菜单/传送中断后保留关卡状态, 并正常退出 | 深渊任务测试 | 对一条已配置深渊路线进行冒烟验证 | 待验证 |
| B-04 | 日常任务失败隔离 | 某个日常子任务失败, 其他子任务尚未完成 | 记录失败, 不重跑或终止无关子任务 | 各任务结果与重试状态保持准确 | 日常流程测试 | 执行一次包含可恢复失败的日常流程 | 待验证 |
| B-05 | LW 战斗与 planner 行为 | 入战、切人、使用技能/终结技、严格路线或入场流程 | 当前 RU planner/动作契约与 LW 自定义角色和接力流程正常配合 | 不重复输入、不残留旧请求、不丢失切人、不访问 planner 私有状态 | 战斗 planner 与角色测试 | 完成一场包含技能、终结技和切人的实战 | 待验证 |
| B-06 | 声音触发与输入安全 | 后台游戏输出闪避/触发提示音 | WASAPI/系统输出捕获可重启, 退出时释放输入 | 不注入进程、不粘键、不让音频线程意外死亡 | 声音捕获/触发测试 | 有已知提示音时进行冒烟验证 | 待验证 |
| B-07 | 现有 LW 任务与资源 | 启动已配置的日常、粉爪、活动或自定义角色任务 | 本地扩展在新的 RU 模块布局下仍可用 | 不丢失用户配置、模板或自定义代码 | 全量测试及资源/配置扫描 | 对每个已配置且受改动影响的任务进行冒烟验证 | 待验证 |
| B-08 | 黑羽 E 与黯星接力 | 黑羽完成 E, 环合指示延迟, 辅助同时请求上场 | 最多等待 3 秒非时停时间, 环合就绪后优先切安魂曲; 超时或安魂曲死亡时解除路线 | 只有记录到黑羽/安魂曲环合才开启黯星; 普通切人不解除开局及终结技保留条件 | `TestBlackbirdReactionHandoff`, `TestDarkStarRoundSteps` | 实机 E 后环合指示延迟: 3 秒内安魂曲接到环合, 或路线超时且不误记黯星窗口 | 自动通过; 人工待验证 |

## RU 到 LW 契约迁移矩阵

| 编号 | RU 变更 | 本地调用点 | 旧契约 | 新契约 | 在当前 RU 基线上的 LW 迁移 | 回归 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C-01 | 场景坐标映射迁移到 `PositionMap`/`PanelPosition` | LW 场景/任务/UI 调用点 | 直接屏幕坐标和旧场景辅助方法 | 结构化面板位置及当前屏幕比例映射 | 调用点迁移到公开位置对象; 删除旧坐标副本 | 场景/任务测试 | 待验证 |
| C-02 | 礼物布局/OCR 和手机菜单流程变更 | `src/lw` 礼物/任务钩子及礼物调用点 | 旧菜单顺序和收礼人区域假设 | 当前图标/文本锚点及布局契约 | 仅通过当前礼物 API 保留 LW 行为 | 礼物测试 | 待验证 |
| C-03 | Planner 动作标签与请求生命周期变更 | LW planner/角色扩展 | 旧协作标签和请求收集时机 | 当前 `HIGH_PRIORITY`、`FieldClaim.strict` 及入场流程结果契约 | 所有 LW 调用点与消费者迁移到当前公开 API | Planner/角色测试 | 待验证 |
| C-04 | 角色与战斗模块重组 | LW 战斗/角色调用点 | 重构前的导入和生命周期钩子 | 当前 BaseChar/BaseCombatTask 与 planner 生命周期 | 重新接入 LW 适配器, 不复制 RU 实现 | 战斗测试 | 待验证 |
| C-05 | 任务/UI 模块与启动/运行时生命周期变更 | LW 任务/UI/启动钩子 | 旧注册和清理位置 | 当前任务注册与运行时服务契约 | 保留单一生产路径及 LW 扩展 | 任务/UI 测试 | 待验证 |
| C-06 | 资源、标签、模板与 i18n 变更 | LW 视觉/资源调用点 | 旧标签和资源路径 | 当前标签/模板/资源契约 | 合并必要的 LW 资源与当前 RU 资源 | 资源/配置测试 | 待验证 |
| C-07 | 当前环合契约上的后续修正 | `BlackbirdSubDps` | E 成功后只要下场就算开启黯星 | `for_entry_reaction()` 等待环合就绪; `lw_on_element_reaction(other)` 在确认环合后执行, 支持双向触发 | 完整 Q/E 入场动作结束后发布有时限的路线; planner 重复调度时保留待完成接力; 只有确认环合才更新主C终结技保留逻辑使用的窗口 | `TestBlackbirdReactionHandoff`, `TestDarkStarRoundSteps` | 自动通过; 人工待验证 |

## 实现决策

| 编号 | 修改路径 | 保留的 RU 基线 | 重新表达的 LW 行为 | 未保留重复路径的依据 | 提交 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| I-01 | `src/scene`、任务/UI、planner、角色、运行时及资源路径 | 当前 `PositionMap`/`PanelPosition`、任务/UI 模块布局、planner/动作生命周期、角色注册表、运行时服务及 `ok-script>=2.0.4` | 在 `src/lw` 重新接入 LW 钩子, 保留 LW 战斗/日常/礼物/globals 行为; 安魂曲固定接力显式设为无需等待, 同时保留 RU `for_switch()` 的等待语义 | 未恢复旧 RU 实现或 A/B 路径; 3 个本地独有文件的修改已记录为合并决策 | `8479c315106d7c4bfecc0bd08ca4d77b347562b2` | 已完成 |

## 合并后缺陷

2026-09-27 的合并后审查通过真实战斗日志、LW 修改的 RU 方法签名兼容性扫描、上游已移除但本地仍引用的 RU 类成员扫描, 以及被 `M` 回退的上游代码块扫描, 发现以下问题。这些记录修正了 I-01 中“未残留旧 RU 路径”的结论。

| 编号 | 关联行 | 缺陷 | 根因 | 当前 RU 基线上的修复 | 回归 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| D-01 | B-05, C-05 | OpenVINO 运行时服务从未启动; 日常流程卡在 `openvino_clear_cache()` | `Globals` 继承 `QObject` 却未初始化; ok-script 2 的 Qt 事件分发器静默丢弃无效 QObject 所属回调 | `Globals` 与 RU 一致, 不再继承 `QObject` | `TestGlobalsRuntimeStart` | 已修复 |
| D-02 | B-05, C-04 | LW 开局流程未接管时, `AutoCombatTask` 在入战时因 `TypeError` 停止 | LW 给 RU `switch_to_combat_start_char()` 增加了 `lw_opening_checked`; 上游随后增加了无参数的 `AutoCombatTask` 重写 | 恢复 RU 签名; 仅由 `begin_combat_session()` 控制一次性 LW 开局流程 | `TestUseUltimateConfig.test_combat_start_reaches_auto_combat_start_priority_override` | 已修复 |
| D-03 | B-05, C-03 | 严格路线切人存在重复运行路径 | RU `switch_step` 配合 `wait_for_turn=False` 已支持切入即完成, LW 仍保留 `requires_switch` | 删除 LW 字段、`wants_switch()` 和全部重复分支; 安魂曲使用 RU `for_switch(..., wait_for_turn=False)` | `TestRequiemZankouAxis`、planner 测试集 | 已修复 |
| D-04 | B-05 | 上游娜娜莉移除延迟的修改 (`ad49604`) 丢失 | 合并时该代码块保留了合并基点的入场流程 | 恢复 RU 入场流程; 保留 LW 终结技落地钩子 | 除 RU 一致性检查外暂无额外回归; 由 V-04 实战覆盖 | 已修复 |
| D-05 | B-05, C-04 | RU 代码中出现未标记的兼容回退 (`Zankou` 鼠标长按、`switch_next_char` 严格标记、咖啡入口) | 合并时为让不完整的测试替身通过而加入; 咖啡回退坐标实际指向补货按钮 | 恢复 RU 代码; 按当前契约补全测试替身 | `TestZankou`, `TestCombatStartSupport`, `TestDailyCoffee` | 已修复 |
| D-06 | B-01, B-07, C-01 | 不传区域的 `lw_find_confirm()` 与 999 火山篝火搜索抛出 `AttributeError` | RU 移除了 `BaseNTETask.main_viewport`; 两个 LW 调用点未迁移 | LW 调用点使用 `self.pos.screen.main_viewport.to_box()` | `test_find_confirm` | 已修复 |
| D-07 | B-07 | 粉爪路线 1 在“不使用避战角色”及 G 策略下执行了错误的 WP5 路线 | 上游重新编号路线 (`f32d585`); 合并后的分发和 LW G 路线仍使用旧编号 | 用户选择 RU G 路线: `HeistPathA` 与 `AutoHeistTask.perform_avoidance_action()` 恢复为 RU; 退役 LW G 后接 Shift 的路线 | `TestHeistPathA.test_run_path_maps_each_avoider_strategy_to_its_route` | 已修复 |

已审查并明确保留: LW 礼物入口 OCR 方案替代 RU 坐标方案, LW 排球回合/定位逻辑替代上游 `dcacb83`, 以及 LW 自有任务的图标。已存在且并非合并引入的问题: boss 血条短暂消失时, 战斗会重新锁定目标最多 3 秒, 可能使终结技落空。

## 验证证据

| 编号 | 行为行 | 命令或场景 | 证据 | 结果/状态 |
| --- | --- | --- | --- | --- |
| V-01 | B-04, B-05, B-07 | `.\\.venv\\Scripts\\python.exe -m unittest tests.TestCharImplDb tests.TestCombatPlanner tests.TestRequiemZankouAxis tests.TestSwitchNextDispatch` | 190 项测试通过 | 通过 |
| V-02 | B-01 至 B-07 | `.\\.venv\\Scripts\\python.exe -m unittest discover -s tests -p "*.py" -q` | 1015 项测试通过, 耗时 25.069 秒 | 通过 |
| V-03 | B-01 至 B-07 | `.\\.venv\\Scripts\\python.exe -m compileall -q src tests`; `git -c core.whitespace=cr-at-eol diff --check`; 对 `M` 执行溯源审计 | 所有命令通过; 审计已分类本地合并决策与上游删除 | 通过 |
| V-04 | B-01, B-02, B-03, B-05 | 脱敏的真实窗口冒烟场景 | 当前环境尚未执行; 需要更新后的游戏 UI 和人工交互 | 待验证 |
| V-05 | D-01 至 D-07 | 合并后修复完成后运行全量测试、`compileall` 和 `git diff --check` | 1017 项测试通过; D-01、D-02、D-06、D-07 的新增回归在修复前均失败 | 通过 |

## 2026-10-08 黑羽接力修正

本次在已记录的 RU 基线上修正本地行为。原 E 入场流程把后续目标交给普通评分选择, `switch_out()` 则在未发生环合时也把黯星记为已开启。B-08 与 C-07 记录修正后的验收条件和副作用契约。生产路径使用 RU 公开的有时限环合路线与既有确认环合钩子, 未新增 planner API 或另一套运行路径。

验证命令: `.\.venv\Scripts\python.exe -m unittest tests.TestBlackbirdSubDps
tests.TestCombatPlanner tests.TestRequiemZankouAxis tests.TestBuffSupportPlan -q`

288 项测试通过。新代码的真实窗口验证仍待完成。

## 2026-10-10 排球周赛中段流程

本次为当前 RU 基线上的新增 LW 行为, 不涉及新的上游合并。页面识别与推进集中在
`src/lw/volleyball_weekly.py`, `VolleyballTask` 只接入模式、菜单回调及比赛状态通知。
比赛继续使用当前发球、普通回合和扣球路径。默认模式仍为刷经验, 仅主动选择
`自动周赛` 时启用新流程; 没有更改颜色阈值或 NR 相关识别。

范围为已提供的中文小组赛页面、晋级冠军赛提示与七人选人布局。入口、冠军赛准备、淘汰赛及最终结算未提供,
不推断这些页面的操作或完成条件。`2/2` 和都市活力不足提示都不作为结束条件。
从小组赛准备页、选人面板、单场结算页或比赛中启动均有接线路径。

| 编号 | 行为与触发条件 | 当前契约及不可丢失的副作用 | 自动回归 | 人工验收场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| W-01 | 空槽进入小组赛准备页或选人面板 | 先点击第二行第三列残虹; 槽位名称和主控标签确认后才点击第一行第二列薄荷; 两个名称和身份全部确认后才收起面板开赛 | `TestVolleyballWeekly.test_selects_main_then_teammate_and_only_starts_after_role_verification`, OCR 标题/等级/标签位置测试 | 图示七人布局下连续选人并进入一场比赛; 残虹主控、薄荷队友, 无反选或重复选择; 面板收起后开赛 | 自动通过; 实机待验证 |
| W-02 | 已选部分或全部球员时启动/恢复 | 已选残虹需确认主控再补薄荷; 已选两人只打开面板确认身份, 不重复选择; 错误球员或身份停止且不点击开赛 | `test_prefilled_lineup_is_verified_and_reused_without_reselecting`, 缺失身份/槽位及错误阵容测试 | 残虹单人、完整阵容、薄荷先选三种初始状态; 前两种恢复, 第三种无开赛输入并提示清空阵容 | 自动通过; 实机待验证 |
| W-03 | 单场结算出现继续比赛 | 取消本局输入状态并点击继续比赛; 不使用普通模式的三颗星、下一关或重新开始规则; 本局重复结算只计数一次, 新比赛可再次计数; WIN/LOSE OCR 缺失不阻塞推进也不猜胜负 | `test_result_retries_count_once_and_new_match_can_count_again`, 不可读结果标题测试, 现有 `TestVolleyballTask` | 一场胜局和一场败局各结算一次; 在结算页延迟响应期间比赛总数不重复增加; 继续后进入下一场准备页 | 自动通过; 实机待验证 |
| W-04 | 点击无响应、加载或页面不可识别 | 已确认的菜单/加载状态不运行通用跳过和发球输入; 菜单 OCR 最多每 0.5 秒一次; 相同动作每 2 秒重试且最多 3 次; 无可推进页面/确认结果 45 秒后停止; 比赛 HUD 出现后清理菜单重试状态并恢复现有打球逻辑 | 限频、拒绝点击、有限重试、加载超时、比赛 HUD 恢复及周赛普通回合输入测试 | 短暂加载期间无菜单外输入; 刻意阻止一次点击可恢复; 持续无响应不超过 3 次点击; 未提供的页面停留不超过 45 秒加一次 OCR 耗时 | 自动通过; 实机待验证 |
| W-05 | 小组赛排名页底部中央变为继续比赛 | 排名标题和中央继续按钮同时识别, 且无选人面板遮挡时推进赛程; 不重新选人、不读取 WIN/LOSE、不增加比赛/胜负计数; 左下结算继续按钮仍走 W-03; 共用有限重试 | `test_ranking_continue_advances_without_selecting_players_or_counting_a_match`, `test_result_to_ranking_progression_does_not_count_the_same_match_again`, 中央按钮标题/遮挡门禁及有限重试测试 | 已完成两场的小组赛排名页点击中央继续按钮; 进入后续页面且已有比赛次数不变; 当前尚未提供点击后的页面 | 自动及截图识别通过; 实机点击待验证 |
| W-06 | 晋级冠军赛提示页 | 中央指定区域识别完整晋级冠军赛文字后点击右上角叉号, 不点中央空白或发送键盘; 同页共用 2 秒间隔、最多 3 次尝试; 清除阵容确认状态、不重新选人、不读取胜负、不增加计数; 关闭后等待下一页 | 晋级页 OCR 定位、有限关闭重试、未知/排名页不关闭、结算到排名到晋级不重复计数测试 | 小组赛点击继续后已实机进入晋级页; 用户确认右上角叉号为下一步; 更新后需验证一次关闭, 同页最多三次点击, 下页操作另按已识别流程推进 | 自动及截图识别通过; 更新后实机关闭待验证 |

接线契约: 周赛的非比赛回调返回 `True` 表示本轮由菜单/加载流程处理, 主循环复位本局
输入状态后等待下一帧, 同时保留 0.5 秒 OCR 节流。比赛中的短暂未知帧返回 `False`,
仍沿用当前发球断帧和提示恢复逻辑。确认比赛 HUD 才清理周赛菜单状态, 胜负与比赛
计数继续由现有结算 helper 消费, 不新增并行输入或另一套打球实现。

验证记录:

- `.\.venv\Scripts\python.exe -m unittest tests.TestVolleyballTask tests.TestVolleyballWeekly -q`: 65 项通过。
- `.\.venv\Scripts\python.exe -m unittest discover -s tests -p '*.py' -q`: 1132 项通过。
- 新模块、任务和两个测试文件的 `py_compile`, 以及 `git diff --check`: 通过。
- 五张提供的截图经 OpenVINO OCR, 按 1920x1080、2560x1440、3840x2160 缩放后共 15 个页面识别案例全部符合预期; 空槽、两名球员名称和身份标签均正确。缩放验证不替代原生分辨率实机验收。
- 未提交截图、OCR 原始样本或账号信息。未安装 ruff, 未运行其检查。

本行保持 `open`: 真实窗口中的打开面板、单人选择后行为、空白处收起、开赛和继续比赛
仍待验证, 后续页面需要新的截图与验收行。

### 排名页中央继续按钮修复

用户试跑后停在小组赛排名页, 中央按钮由开始比赛变为继续比赛。此前仅接受中央
开始比赛, 因而返回未知页面。现增加独立赛程推进状态, 按按钮所在区域区分推进赛程
与单场结算, 保持结算计数消费者的契约。此按钮无需再次核对上一轮阵容或打开选人面板。

本次验证: 排球及周赛专项 68 项通过; 新模块与测试的 `py_compile` 和
`git diff --check` 通过。新增截图在 1080p、1440p、2160p 三种缩放尺寸下经 OpenVINO OCR
均识别为赛程推进; 离线控制器均只请求点击中央继续按钮一次, 比赛次数保持零。
未运行真实窗口点击, 本次未重跑全量测试或未安装的 ruff, 未提交截图。

### 晋级冠军赛提示关闭修复

用户试跑确认排名页继续按钮已推进到晋级冠军赛提示。该页右上角叉号由用户确认
用于继续流程, 当前以中央完整晋级标题作为点击门禁, 仅在该页点击叉号的相对区域
`(0.94, 0.03, 0.972, 0.087)`。未知页面和小组赛排名页不复用关闭动作, 不推断关闭后的
冠军赛准备页或最终结算布局。

本次排球及周赛专项 72 项通过; `py_compile` 和 `git diff --check` 通过。晋级新截图及
原排名继续/小组准备截图在 1080p、1440p、2160p 三种缩放尺寸下共 9 例页面识别通过;
晋级离线动作的点击中心均落在右上角叉号, 比赛计数保持零。截图只用于本地验证,
未提交。未操作真实游戏窗口, 本次未重跑全量测试, ruff 未安装。

### 冠军赛对阵页补充

W-07: 用户补充冠军赛 1/3 对阵页, 左上冠军赛标题加底部开始比赛/继续比赛文本作为
门禁, 直接推进比赛, 不进入小组赛选人或增加结算计数; 复用当前有限重试与比赛输入。
`test_championship_actions_require_header_and_button` 与
`test_championship_starts_without_selecting_or_counting_players` 覆盖门禁、点击目标、
计数和有限重试。专项 74 项及语法、差异检查通过; 新截图离线 OCR 通过。
真实点击和最终结算仍待验证, 本次不重跑全量测试, 未提交截图。

### 冠军赛赛前选人修复

W-08: 冠军赛总览的开始按钮仅进入本轮准备页, 不能当作直接进入比赛。新增
四分之一决赛、半决赛和决赛标题识别, 复用小组赛的空槽检测、残虹先选主控、薄荷
后选队友、身份确认及收起面板后开赛路径; 扩大标题和底部动作区域以覆盖冠军赛布局。
即使本轮标题 OCR 缺失, 识别到球员槽或选人面板也不得走总览直接点击分支。

`test_knockout_rounds_use_player_selection_before_starting` 覆盖三种轮次及繁体标题下
完整选人到开赛, `test_unreadable_round_title_cannot_bypass_empty_slots_to_start` 覆盖
标题缺失的门禁。专项 76 项、语法及差异检查通过; 当前四分之一决赛截图离线识别为
双空槽准备页, 动作为打开第一个球员槽; 之前总览截图仍识别为总览。实机选人待验证,
未重跑全量测试, 未提交截图。

### 赛前展示跳过、发球恢复与 NR 诊断

本次继续沿用当前 RU 基线, 未合并新的上游。新增行为主体位于 `src/lw/`,
任务只接入配置、生命周期和识别/按键记录。没有调整现有蓝色提示颜色阈值,
扣球仍以提示稳定消失为时间锚点, 延迟 0.6 秒发送 K; 轻扣原因需要实际采样确认。

| 编号 | 触发条件与预期结果 | 状态及副作用契约 | 自动回归 | 人工验收与当前状态 |
| --- | --- | --- | --- | --- |
| W-09 | 周赛赛前展示出现右上角跳过图标 | 在相对区域匹配现有 `Labels.skip_dialog` 后点击图标, 复用有限重试; 不选人、不计胜负或比赛次数 | `TestVolleyballWeekly.test_intro_uses_real_skip_icon_and_does_not_count_or_select_players` | 用户截图与现有模板匹配约 0.998; 自动通过, 实机跳过待验证 |
| W-10 (已撤销, 由 W-13 替代) | 旧方案在发球 HUD 持续 10 秒后重试, 再过 10 秒停止 | 实机比赛推进时仍可显示发球 J/K, 此信号不足以证明停滞; 该恢复/退出实现和相应旧测试已移除 | 新契约和测试见 W-13 | 试跑触发误退出, 不能沿用此方案 |
| W-11 | 诊断开启时的发球、蓝色提示、普通回合按键及前后画面 | 默认开启本地诊断, 后台限队列写入, 每 50 毫秒最多采样一次, 每次运行最多 3000 组; 保存无损提示裁剪、球场/HUD 预览、颜色指标、输入结果和单调时钟; 不保存底部 UID, 不修改或自动检测 NR; 写入失败不阻断打球, 停止时关闭记录器 | `TestVolleyballDiagnostics` 的颜色保真、UID 排除、中文目录、独立图片缓冲、时刻/设置/按键记录、队列上限、禁用及失败路径、等待截止时间与线程退出测试 | 分别标注 NR 开启/关闭, 每次重启任务各打一场, 比较轻扣前后的颜色阈值、残影及输入延迟; 自动通过, NR 对照和性能实测待验证 |

专项验证使用 `tests.TestVolleyballTask`, `tests.TestVolleyballWeekly` 和
`tests.TestVolleyballDiagnostics`, 84 项通过; 修改文件的 `py_compile` 与差异检查通过。
本次不重跑无关全量测试; ruff 未安装。实际游戏操作与 NR 对照尚未执行,
保持账本 `open`; 用户截图和本地诊断样本不进入 Git。

### 总决赛准备页标题遗漏修复

W-12: 用户试跑停在冠军赛 3/3 准备页, 实际标题为总决赛。W-08 只覆盖决赛,
精确标题门禁未接受总决赛; 后续保护识别到决赛文字或球员槽后返回未知页面,
因此无法推进。新增总决赛及繁体總決賽归一化, 复用现有准备页流程。

| 编号 | 触发条件与预期结果 | 状态及副作用契约 | 自动回归 | 人工验收与当前状态 |
| --- | --- | --- | --- | --- |
| W-12 | 冠军赛 3/3 总决赛准备页, 空槽或已有薄荷/残虹 | 空槽仍先选残虹主控再选薄荷队友; 已有阵容打开残虹槽验证主控/队友, 确认并收起面板后开赛; 不读取胜负或增加比赛次数, 保留未知页面门禁 | `test_knockout_rounds_use_player_selection_before_starting` 的简繁体总决赛场景, `test_grand_final_reuses_prefilled_lineup_only_after_role_verification` | 用户截图缩放为 1080p/1440p/2160p 后使用配置相同的 ONNX OCR/OpenVINO; 原门禁三例均返回 unknown, 修复后三例均为 preparation 且双槽为薄荷/残虹, 离线动作均为打开残虹槽; 自动及截图验证通过, 实机确认到开赛待验证 |

排球三组专项 `tests.TestVolleyballTask`, `tests.TestVolleyballWeekly`,
`tests.TestVolleyballDiagnostics` 共 85 项通过; 修改源码及测试的 `py_compile` 和
`git diff --check` 通过。未重跑无关全量测试, 未操作真实游戏窗口, 未提交用户截图或日志。
本次只修改 LW 菜单标题与归一化, 不改变打球按键或阈值; 账本继续保持 `open`。

### 发球误退出、蓝色 SP 时序与冠军结算修复

本次继续使用当前 RU 基线, 行为主体仍位于 LW 模块, 任务保留必要的门禁和完成接线。
用户确认 Space 由游戏自动执行, 程序只使用蓝色 SP 信号决定 K 时机, 不新增 Space 输入。
诊断截图与日志只在本地验证, 不进入版本库。

| 编号 | 触发条件与预期结果 | 状态及副作用契约 | 自动回归 | 人工验收与当前状态 |
| --- | --- | --- | --- | --- |
| W-13 | 发球提示长时间亮起, 包括队友/对面发球等待 | 超过 10 秒只提示一次并记录诊断; 保留识别和原待发截止时间, 不根据超时重试 J/K 或抛异常; 外部停止仍走框架中断 | `TestVolleyballTask.test_waiting_service_never_replays_keys_or_stops_after_timeout`, 原未知帧截止时间和回合确认测试 | 13:57:56 的异常来自新加入的恢复/停止策略, 当前已删除该路径; 自动通过, 更新后实机长等待待验证 |
| W-14 | 正常比赛 HUD、同时亮起的发球/回合提示、奖励闪光或 HUD 消失 | 使用常驻 R/Z 灰白字形的上下限确认比赛 HUD, 避免全白奖励误触发; 接球提示明确亮起时不由发球提示抢占; HUD 消失取消待发发球 K; 不声称仅凭这些字形能够确认球权 | `TestVolleyballRecovery` 的 HUD 门禁、有效发球、同时亮起及待发取消测试 | 回放 1855 组 HUD 预览仍保留开启/关闭段的正常发球和回合, 奖励 824-829 不再进入发球; JPEG 预览存在压缩和缩放误差, 实机灰白阈值、队友/对面发球待验证 |
| W-15 | 已严格确认蓝色 SP 后颜色覆盖格数从 6 变成 5, 短暂变灰或重新亮起 | 保留原进入门禁; 已锁定提示用颜色核心及组件持续判据, 不依赖覆盖格数; 真正持续消失 0.6 秒后只发送 K; 重新亮起或画面/HUD 不可读则撤销消失时间; 总等待超过 1.6 秒取消本次 K, 进入有界恢复, 不用超时替代消失锚点 | `TestVolleyballRecovery` 的五格动画、重新亮起、未知帧、超时取消和线条拒绝测试, 原 K 后恢复测试 | 原 PNG 442-460 回放后 K 在首个真正变灰保存帧 452 后约 0.672 秒, 原方案为 0.063 秒; 自动及原图回放通过, 实机扣球结果待验证 |
| W-16 | 奖励指定区域同时识别获得冠军与世界积分 | 独立完成状态, 清理本局和待发按键, 主循环正常 return; 不关闭奖励页、不点击、不猜本局胜负、不重复增加统计; 普通赛程冠军图标不能满足双文本门禁 | `TestVolleyballWeekly` 的冠军图标拒绝与简繁体最终奖励正常返回测试 | 从已保存 court 预览还原相对区域, 1080p/1440p/2160p 的相同配置 ONNX OCR/OpenVINO 均识别 complete; 自动及截图通过, 实机正常完成待验证 |
| W-17 | 发球/等待/扣球诊断采样 | 每个样本的颜色指标由该样本实际保存的 cue 裁剪重算, 不记录上一帧旧指标; 保存格式、限量、队列和隐私裁剪继续沿用 | `TestVolleyballDiagnostics.test_enabled_frame_hook_records_hud_ratios_settings_and_key_outcome`, 原写入和队列测试 | 自动通过; 性能与实际颜色对照待验证 |

验证使用仓库虚拟环境。排球四组专项 94 项及全量 unittest discover 1161 项通过, 修改文件
`py_compile` 与 `git diff --check` 通过。ruff 未安装, 未运行。实际游戏操作尚未执行,
正常输入节奏与 NR 设置不变; 上述验收仍有实机待验证项, 账本继续保持 `open`。

### 日常异象单次自定义循环

本次沿用当前 RU 基线, 新的序列调度位于 `src/lw/anomaly_cycle.py`,
`AnomalyTask` 提取既有选定目标流程为共享入口, 不复制刷本、战斗或领取实现。
新增 `single_reward` 入口参数: 只领取一次单倍奖励, 不读取目标体力;
体力不足返回 `None`, 由 LW 调度器转换为日常成功结束; 识别失败返回 `False`,
异常及用户停止继续向外传播。原模式的体力目标、双倍领取和完成后切换契约不变。

| 编号 | 触发条件与预期结果 | 状态及副作用契约 | 自动回归 | 人工验收与当前状态 |
| --- | --- | --- | --- | --- |
| A-01 | 日常异象选择单次自定义循环, 配置异能1/2/3等序列 | 无历史进度时从第一项开始, 每项领取一次单倍奖励后切换, 末项后回到首项, 直到不足一次单倍体力; 隐藏并忽略目标体力与手动任务目标; 空/无效序列不输入; 领取失败保留原目标重试; 失败或停止不继续序列; 临时目标不写入持久化配置; 原循环保持原行为 | `tests.TestAnomalySingleCycle` 的轮换、混合类型、单倍、目标体力忽略、耗尽、失败重试、中断恢复、持久化及旧模式回归; `tests.TestAnomalyTask`, `tests.TestDailyRoutine` | 三组专项70项、py_compile及git diff --check通过; 实机验证待执行: 220体力、异能1/2/3应领取1/2/3/1/2各一次单倍, 余20正常结束并继续后续日常; 不提交截图/日志, 账本保持 open |
| A-02 | 软件关闭或电脑重启后再次执行单次自定义循环 | 每次成功领取后, 在退出副本/等待前通过日常配置存储写入最后成功项目及原下一项; 下次从当前序列中最后成功项目的下一项开始; 失败/耗尽不推进; 记录为隐藏配置, 不改写手动选定目标或原循环模式 | `test_progress_survives_config_reload_and_new_task_instances`, `test_success_is_saved_before_exit_even_when_manually_stopped`, `test_exhaustion_and_failure_do_not_advance_saved_progress` | 实际临时配置文件保存/重读自动通过; 5项序列最后成功第3, 新实例从第4/5开始; 实机关闭与重启验收待执行 |
| A-03 | 保存进度后新增、删除、重排循环序列 | 以项目标识而非下标记录; 最后项目仍存在时按新序列取其下一项; 最后项目被删时从记录的下一项继续; 两项都不在新序列时从首项开始; 空序列不清空记录且不输入 | `test_edits_use_new_successor_then_saved_next_then_first_item`, 原空序列门禁回归 | 新增、重排、删除最后项目、删除下一项、两项都删及只留一项共6场景自动通过; 实机编辑待验证 |

共享选定目标入口新增可选 `on_reward_claimed` 回调, 仅在领取成功后调用;
LW消费者通过日常配置视图的持久化赋值一次保存成对项目标识。旧模式不传回调,
不创建或更新该进度。配置文件是既有用户本地日常配置, 不引入新文件或账号数据。

本次未重跑无关全量测试; ruff未安装, 未运行。复用现有UI识别、战斗和普通输入,
不改变自动化安全边界, 不提交用户已有工作区改动。

### 日常项目预检失败隔离与输入保护诊断

本次沿用当前 RU 基线, 不合并新的上游。日常每项的主界面恢复原本在异常捕获之外,
影院失败后的下一项恢复超时会终止整个日常, 且该项未进入失败列表。现在将恢复纳入
该项异常边界, 记录失败并继续处理后续项; 继续复用已有按账号和失败项重试契约。
失败截图与最终主界面收尾通过 LW helper 降级记录, 不丢失项目结果。手动停止保持传播。

| 编号 | 触发条件与预期结果 | 状态及副作用契约 | 自动回归 | 人工验收与当前状态 |
| --- | --- | --- | --- | --- |
| DR-01 | 影院输入异常, 下一项主界面恢复超时, 后续领取可运行 | 影院及下一项进入失败列表, 后续项目完成且 pending 清空; 重试只执行失败两项, 不重复领取 | `TestDailyRoutineFailureIsolation.test_cinema_exception_and_next_preflight_timeout_do_not_stop_later_items` | 自动通过; 真实窗口恢复及后续日常待验证 |
| DR-02 | 保存失败截图或最终返回主界面发生普通异常 | 记录诊断失败, 保留已有项目成功/失败结果, 不阻断剩余项目或结果汇总; 最终收尾失败不把已完成项目改成失败 | `test_failed_screenshot_does_not_stop_remaining_items`, `test_final_main_recovery_failure_preserves_successful_results` | 自动通过; 实机待验证 |
| DR-03 | 在预检、子任务、失败截图或收尾时手动停止 | `TaskDisabledException` 原样传播, 不继续启动剩余项目 | `test_manual_stop_is_never_swallowed` | 自动通过 |
| DR-04 | Windows 拒绝 `BlockInput(True)` 或移动光标抛异常 | 保护失败给出节流日志, 保持原后台输入行为; 光标异常向任务传播且 finally 解除保护/尝试还原鼠标; 不声称全流程隔离物理输入 | `ProtectedOperationTest` | 自动通过; 本地日志可确认 SetCursorPos 错误, 无保护返回值证据, 根因和真实输入干扰待验证 |
| DR-05 | 日常任务运行时, 日常页顶部显示与实时触发页相同的信息卡 | 用户 12-13 要求。RU 日常页是自定义页, 没有框架 `TaskTab` 的信息卡; LW 在页面顶部插入同一张卡, 刷新、标题(运行中/已完成+已运行时长)、关闭按钮直接复用框架 `TaskTab` 方法, 行高沿用 `update_task_info_table_height`; 只跟随日常任务与切换账号任务, 结束后保留结果直到下次运行或手动关闭 | `TestRoutineTaskInfoCard.test_card_shows_the_running_routine_like_the_trigger_tab` | 自动通过; 实机待验证卡片位置与刷新 |
| DR-06 | 信息卡显示日常进度与后续项 | `do_run` 开始时写"进度 0/N", 每项开始写"进度 k/N"与"待执行"(之后的已选项, 无则"无"), 收尾写"N/N 已结束"; 换号第二轮或重试按轮数加"第2轮"前缀。RU `do_run`/`_execute_routine_item` 各一行 `[lw]` 钩子, 结果统计与失败契约不变 | `TestDailyRoutineFailureIsolation.test_progress_rows_follow_selected_items_and_finish`, `test_progress_of_a_second_pass_names_its_round` | 自动通过 |

专项 66 项通过; 测试截图目录隔离后再次全量 unittest discover, 当前 1177 项通过,
修改文件语法和差异检查通过。
ruff 未安装, 未运行; 未操作真实游戏窗口。账本仍为 `open`, 用户日志和截图不进入 Git。
全量测试暴露框架 debug 初始化清空实际截图目录的问题, 本地现场截图未能保留;
测试运行时已把截图与点击截图目录改为独立临时目录, 并使用文件哨兵和 `TestCD`
两项测试确认应用截图目录不再被测试清理。

## 深渊恢复与完成判定修正 (2026-10-15)

当前共享战斗基线上的新增验收, 不修改原 B/L/U/M 范围或同步完成状态。
只修改 `src/lw/abyss_ext.py`、`src/lw/combat_ext.py` 和对应回归,
复用 RU 公开 `retarget_turn_policy()`、`combat_end()` 和普通 UI 输入。

现场日志和截图确认两条故障链: 下行线仍有存活敌人时, `1/1` 被当作通关,
随后寻找不存在的乘务员而停止; 另一次战斗开场脱战异常跳过会话清理,
恢复等待的 sleep-check 再次抛出脱战异常, 现场为挑战失败页。
现场数据仅用于本地核对, 不进入 Git。

| 编号 | 触发条件与输入 | 预期结果与状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| AB-01 | 启动时在站点列表、详情、ESC 或挑战失败页 | 保留已打开页面; 列表选首个未满星站点, 详情开始挑战, ESC 继续; 失败进入原半场恢复, 不走 F1 全流程 | `TestAbyssStartStates` | 列表页启动后直接选站; 失败页启动后不退出/重置整关; 各执行一次 | 自动通过, 实机 open |
| AB-02 | 上/下行线怪物波次为 1/1, 敌人尚存; 或完成勾出现 | 波次仅保留为 HUD 数据, 不表示通关; 仅击败所有敌人的粉色勾触发半场完成; 步行期间完成或切换半场不误重启 | `TestAbyssParsing`, `TestAbyssStationLoop` | 三个小怪打死一个后不去找乘务员; 完成勾出现后下一轮处理转场/通关 | 自动通过, 实机 open |
| AB-03 | 战斗丢失目标, 或进入挑战失败画面 | 战斗期间启用 RU 转向重锁策略, 结束后还原; 失败直接点击底部重启文本, 不使用 ESC 图标偏移; 8 秒内验证失败页消失, 继续沿用半场重启预算; 步行中失败释放 W | `TestAbyssFailureAndRetarget`, `TestAbyssWalk`, `TestAbyssStationLoop` | 1080p/1440p/2160p 各一次失败重试; 下一次检测开始恢复, 按钮点击后 8 秒内关闭失败页 | 自动通过, 实机 open |
| AB-04 | LW 战斗开场动作脱战、普通异常或手动停止 | 开场前登记清理责任, finally 结束会话并清理战斗状态; 脱战正常交还任务流程, 普通异常与手动停止继续传播; 既有队伍重载不变 | `TestCombatSession` | 失败页退出战斗后恢复等待不再抛出遗留脱战异常; 手动停止后无新增战斗输入 | 自动通过, 实机 open |
| AB-05 | 非终点站乘务员对话首次仅识别到结束行程 | 不直接退出路线; 重新读取选项最多 5 秒, 识别到下一站后继续; 持续漏读明确停止, 不点击结束行程 | `TestAbyssLeaveStation`, `TestAbyssParsing` | 第11站结束后进入终点站详情; 第一次漏读下一站选项时仍能恢复 | 自动通过, 实机 open |

契约修正: 删除 `AbyssHud.finished` 这一错误的完成语义, 全部生产调用迁移至
击败所有敌人的勾选信号; 不保留旧属性别名。`lw_combat_run()` 的返回值仍为
`None`, 上层通过 HUD/失败页面决定后续控制流; 清理扩大到开场动作,
`NotInCombatException` 仍由会话捕获, 其他异常仍向上层传播。
另一次现场日志显示第11站满星后选择了结束行程, 路线仍有未打的终点站;
该路径不再把未识别到下一站选项兜底为结束。出口策略依旧返回选项字符串或
`None`, `None` 的消费者现在会限时重读, 不保留旧自动退出策略。
最终专项 `TestAbyssTask`、`TestCombatSession`、`TestTeamChangeCheck` 共 95 项通过。
最终全量 `.venv/Scripts/python.exe -m unittest discover -s tests -p "*.py"
--top-level-directory .` 共 1211 项通过; 四个修改 Python 文件的 `py_compile`
与 `git diff --check` 通过。ruff 未安装, 未运行。
未操作真实游戏窗口, 上述实机行保持 `open`。

## 安魂曲黯星中转首次 G 修正 (2026-10-15)

| 编号 | 触发条件与输入 | 预期结果与状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| RG-01 | 开局残虹切安魂曲, 黯星轮尚在准备, G 自动触发已开启且图标就绪 | 首次安魂曲中转动作内检测并按 G, 等待配置后摇后立即交给下一位; 不等第二次切入, 不放被保留的 Q/E 或补站场; 关闭、未就绪、模糊或无读数时不发 G | `TestRequiemSkill.test_dark_star_first_entry_triggers_ready_g_before_handing_over`, `TestBlackbirdSubDps`, `TestRequiemZankouAxis`, `TestCombatPlanner` | 开局第一次环合切入安魂曲, G 就绪时在中转离场前触发, 额外等待仅配置后摇 (默认 300ms); 实机待验证 | 自动通过, 实机 open |
| RG-02 | 早雾、黑羽之后安魂曲再次切入; 已检测到 G 就绪但首次输入未被游戏接受 | 同次上场内刷新帧确认, 清晰未就绪图标才记为确认触发; 仍就绪时总计最多 3 次普通 G 输入, 每次 50ms, 间隔至少配置后摇/150ms; 不明图标只轮询不盲按, 离场/动画/队伍画面消失停止补按, 手动停止传播 | `TestRequiemGInput`, 其余角色/planner 专项 | 连续模拟一次入场吞键, 在本次上场内完成补按; 日志区分输入尝试、图标确认和未确认; 默认后摇下总输入等待不超过 900ms, 模糊图标额外轮询不超过 200ms | 自动通过, 实机 open |

本地现场日志显示首次安魂曲切入命中黯星中转, 跳过了普通 entry 中的 G 检测,
约 19 秒后的下一次切入才记录 G 输入; 首次图标是否就绪没有日志证据。
中转现在在 action execute 内调用既有 G 检测, 保持 plan 构建/评分无输入副作用。
用户补充第二次出场也未触发, 对应日志在该次入场记录了按键尝试, 但原代码
在发送前就打印“按G触发”, 没有图标确认, 不能据此认定游戏实际接受;
具体吞键原因缺少现场逐帧证据, 不归因为某个动画或输入模式。
中转仍返回 `True`, 继续由 `should_force_off_field()` 和 planner 完成原有交接。
G 恢复逻辑统一放入 `src/lw/requiem_g_skill.py`, 角色只保留委托接线;
原 `_maybe_trigger_g_skill()` 返回值仍表示本轮已尝试输入, 不把它当作游戏生效证据。
双模板就绪门槛和开关不变, 后摇作为每次输入确认的最少等待 (下限 150ms),
对应配置说明同步更新; 不改变 planner 公开 API, 不覆盖 RU 基线。
已检查仓库未提供约定路径 `docs/combat_planner.md`, 本次不新增公开 API 文档。
专项 275 项通过, 最终全量 unittest discover 1219 项通过;
角色、G helper、配置任务和回归文件的 `py_compile` 与 `git diff --check` 通过。
ruff 未安装, 未运行; 未操作真实游戏窗口, 验收保持 `open`。

## 开局黄 E 环合等待修正 (2026-10-15)

当前 RU 基线上的 LW 开局行为修复, 不引入新的上游或 planner API。
现场两次从安魂曲环合切入残虹, 均已记录 1.30 秒入场冻结,
但随后命中黯星中转的跳过等待分支, 未识别到黄 E 后交给早雾。
记录冻结仅维护时间账目, 不能替代真实等待; 现场日志不进入 Git。

| 编号 | 触发条件与输入 | 预期结果与状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| ZO-01 | 开局黄 E 已开启, 安魂曲满环合切残虹, 黯星轮处于准备中转阶段 | 开局脚本按残虹配置的完整入场时长静默等待, 再清除 has_intro 并蓄力; 黄 E 就绪后发送并沿用图标确认; 不受普通中转跳过等待的角色策略影响; 无环合不新增等待 | `TestRequiemZankouAxis.test_opening_gold_skill_waits_through_dark_star_relay_entry`, 原环合/非环合/后续环合交接测试; 新回归在旧代码上失败, 修复后通过 | 连续两次安魂曲有环合开局, 残虹切入后先等配置时长 (现场 1.30 秒), 再完整蓄力并打黄 E, 最后交给黯星轮; 未识别到黄 E 仍沿用有界退出 | 自动通过, 实机 open |
| ZO-02 | 开局环合等待期间手动停止, 或普通轮转只需残虹中转 | 手动停止原样传播, 不发蓄力/黄 E 或继续切人, 不提前消费入场标志; 普通中转保持跳过入场攻击和切人冷却 | `test_stopping_during_opening_intro_does_not_charge_or_continue_switching`, `TestBlackbirdSubDps.test_relay_entry_skips_intro_attacks_and_switch_cooldown` | 入场等待中停止应无后续输入; 正常黯星中转不额外等待; 实机待验证 | 自动通过, 实机 open |

`_consume_opening_intro()` 只用于开局脚本, 仍返回 `None`, 消费者在返回后执行
蓄力或下一次切人; 现在直接使用角色的公开入场时长和可中断 sleep,
不调用允许提前返回的普通轮转 wait_intro。无额外攻击, 无新增配置开关,
不改变角色普通轮转策略或 UI/普通键鼠交互边界。源码和回归集中于 LW 模块及测试。

专项 `TestRequiemZankouAxis`、`TestBlackbirdSubDps`、`TestCombatSession` 共 143 项通过;
全量 `unittest discover -s tests -p "*.py" --top-level-directory .` 共 1221 项通过,
修改 Python 文件的 `py_compile` 与 `git diff --check` 通过。ruff 未安装, 未运行。
真实游戏窗口尚未操作, 同步账本继续保持 `open`。

## 三角色独立合轴参与 (2026-10-15)

沿用本账本当前 RU 基线, 不引入新的上游父提交或 planner 公开 API。
用户所指合轴是通过切人让普攻/重击后续由游戏继续执行, 环合判定独立保留。
新增 LW 公共参与策略与黑羽动作, RU 仅保留切人输入的最小 `[lw]` 接线。

| 编号 | 触发条件与输入 | 预期结果与状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-01 | 三角色开关的全部 8 种组合, 含死亡、外部实现、禁止切人 | 只认内置安魂曲/残虹主C/黑羽副C; 自身及至少一名存活队友开启才合轴; 两人或三人动态参与; 禁止切人时停用 | `TestCoaxisParticipants.test_all_eight_switch_combinations`, `test_dead_external_and_switch_disabled_roles_cannot_join`, `test_blackbird_can_replace_requiem_in_zankou_plan` | 每个双人组合及三人组合各完成 10 次有效交接, 没有因固定搭档缺席卡住; 验证尾段在切人后仍继续 | 自动通过, 实机 open |
| CA-02 | 三人无资源交接, 或辅助/环合就绪, 或动态关闭开关 | 同分按原 planner 较久未行动优先; 交接不发布固定切人/路线; 辅助资源与环合仍优先; 软件冷却豁免只对当前启用参与者, 保留真实入场许可 | `test_three_participants_are_served_by_normal_planner_tie_breaking`, `test_resource_and_reaction_choices_still_outrank_overlap`, `test_disabling_a_participant_removes_its_cooldown_exemption_immediately`, `TestCoaxisHandoff`, `TestCombatPlanner` | 无资源时 6 次调度覆盖三个角色; 辅助大招/环合就绪后下一次调度按原规则响应, 不被合轴锁定 | 自动通过, 实机 open |
| CA-03 | 黑羽普攻、重击、预输入后的切人; 声音闪避或手动停止 | 普攻/长按/尾段等待默认 .93/.8/.2 秒, 预输入后立即交还调度; 入场静默 .2 秒; 不补切人/冷却普攻; 声音闪避中止旧尾段; 停止或异常 finally 释放长按 | `TestBlackbirdOverlap` 的动作轨迹、声音中断、手动停止、入场与离场等待; `test_switching_to_an_overlap_role_does_not_add_an_attack`, `test_sound_dodge_confirmation` | 1080p/1440p/2160p 各验证一次; 黑羽连续 10 次预输入后切人尾段仍打出; 长按中停止后鼠标释放且无新增动作; 各形态时序待校准 | 自动通过, 实机 open |
| CA-04 | 黯星窗口内黑羽再次入场, 或队内无存活安魂曲 | 黑羽合轴不重放 Q/E, 不重开/延长窗口; 原爆发准备的入场约束保留; 无安魂曲时不等待不可能完成的黯星准备, 允许黑羽残虹独立合轴 | `test_window_allows_normals_without_replaying_qe_or_opening_another_window`, `test_reentry_does_not_extend_the_protected_window`, `test_burst_setup_still_controls_entry`, `test_blackbird_zankou_pair_does_not_wait_for_an_absent_requiem`, `TestBlackbirdSubDps` | 窗口内回场只输出合轴, 按原始时间到期; 无安魂曲队伍不出现 12 秒无效黯星准备等待 | 自动通过, 实机 open |
| CA-05 | 读取旧配置或导入旧预设 | 旧总开关迁移至安魂曲/残虹各自开关, 不覆盖已有独立设置, 黑羽默认关闭; 用户配置文件不进入 Git | `TestCoaxisConfigMigration`, `TestRequiemCombatConfigTask`, `TestConfigGroup` | 已有关闭设置升级后仍关闭, 界面三个开关可分别保存; 新黑羽需主动开启 | 自动通过, 实机 open |

契约迁移: 固定配对 helper 改为 `src/lw/coaxis.py` 的动态参与者查询;
Requiem、ZankouMainDps、BlackbirdSubDps、planner LW 接线与声音配置常量导入全部迁移。
已完成动作只保存“待交接”标志, 不再保存指定搭档; 离场、留场恢复和战斗结束清理标志。
共享长按 helper 改为角色无关名称, 返回 `(dodged, dodge_time, outcome)` 不变,
残虹继续原恢复流程, 黑羽在 `dodged=True` 时返回 `False` 且不排旧尾段。
切人循环输入 helper 返回 `False` 时只省去附带攻击, 数字切人键、确认、超时和记录仍继续。
不保留旧接口别名, 不引入工坊完整战斗流程或 `SleepChecks` 依赖。

全量 `unittest discover -s tests -p "*.py" --top-level-directory .` 共 1239 项通过;
最终角色/配置/声音/planner 专项 332 项通过, 修改的 18 个 Python 文件 `py_compile`
与 `git diff --check` 通过。ruff 未安装, 未运行。
未操作真实游戏窗口, 上述人工验收行及账本保持 `open`。

## 合轴关闭与开局环合资源修正 (2026-10-15)

本次继续使用当前 RU 基线。现场配置显示安魂曲参与合轴为关闭, 残虹与黑羽为开启;
日志里安魂曲执行普通 `double_4a` / `planner_field_time`, 没有执行合轴 action,
但普通主C的无资源站场评分仍让她加入轮转。修正的是该候选和补站场路径,
保留她的技能、G 检测和环合出场; 其他同类模板遵循同一参与策略。

现场安魂曲开局环合记录 1.30 秒入场冻结后, 两次等待均被中转分支直接返回;
三次 G 输入都发生在这段入场时间内, 图标始终就绪且无确认生效。
黑羽接环合后先中转到早雾是原资源顺序的一部分, 不改为在早雾前开 Q/E。
实际缺陷是提前开启的黯星窗口被当成已完成黑羽资源流程, 早雾 Q 后仍屏蔽黑羽 Q/E。
本次区分“窗口已开启”和“黑羽首轮资源流程已完成”, 不用普攻合轴强制触发环合。
不提交现场日志、配置或截图。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CE-01 | 安魂曲合轴关闭, 残虹/黑羽合轴开启 | 安魂曲无资源时不进入接棒、不补通用站场或免费技后普通 combo; 有技能或指定环合时正常入场; 旧交接标志不使 G 检测被跳过; 不足两人时恢复普通站场 | `TestCoaxisParticipants` 的 disabled_requiem 四项、normal_requiem_field_time 回归; `TestCoaxisHandoff`, `TestCombatPlanner` | 关闭状态下连续 10 次无资源交接仅残虹/黑羽参与; 安魂曲技能或环合至少各一次正常入场 | 自动通过, 实机 open |
| CE-02 | 残虹开局环合切安魂曲, 黯星中转, 提前入场技能开/关 | 不发入场普攻, 可中断地等待完整配置时长后检测并尝试 G; 默认 1.30 秒之前不发送 G; 确认和补按沿用既有上限, 停止不发 G 或继续切人 | `TestRequiemGInput.test_ring_relay_finishes_silent_intro_before_the_first_g_input`, `test_stopping_during_relay_intro_sends_no_g_or_switch`, `TestRequiemSkill` | 首次 G 输入不早于入场时长, 就绪时确认图标消费再离场; 窗口内停止无后续输入 | 自动通过, 实机 open |
| CE-03 | 安魂曲环合提前开黯星, 黑羽中转早雾, 随后早雾 Q | 中转不放黑羽 Q/E; 早雾 Q 后黑羽首轮资源仍可评分/切入并按既有打法执行, 不被窗口保护误屏蔽; 主C大招未就绪也先准备首轮增益, 保留原超时; 完成后回到正常窗口合轴保护; 首轮状态随队伍重载保留、战斗结束清理 | `test_ring_relay_waits_for_sakiri_q_then_blackbird_finishes_its_opening` 覆盖合轴开/关及主C大招就绪/未就绪四种组合; `test_first_blackbird_setup_state_survives_team_reload_and_resets_after_combat`, `TestBlackbirdSubDps` | 开局至少 3 次观察早雾 Q 先于黑羽 Q/E; 随后主C输出, 黑羽正常回场合轴不重复资源起手 | 自动通过, 实机 open |

契约: LW 参与策略新增团队查询, 角色用公开 RoleProfile/动作许可关闭无资源站场,
不改变角色静态定位或 planner 公开 API。安魂曲中转 `wait_intro` 从立即返回改为
静默等待传入时长, BaseChar 原早动/剩余等待逻辑继续消费同一时长;
G 的返回值仍仅表示已尝试, 不代表游戏生效。
黑羽新增战斗内 `opening_turn_complete`, 只有实际资源 entry 完成后更新,
单纯环合/中转不更新; 首轮资源流程仍在早雾增益准备之后, 不新增固定合轴路线。
复用 UI 识别和普通输入, 不更改安全边界及用户配置值。

最终角色/合轴/planner/session/声音专项 346 项通过;
全量 `unittest discover -s tests -p "*.py" --top-level-directory .` 共 1248 项通过,
修改的 10 个 Python 文件 `py_compile` 与 `git diff --check` 通过。
ruff 未安装, 未运行; 未操作真实游戏窗口, 上述人工验收行及账本保持 `open`。

## 早雾攒能预算起点修正 (2026-10-16)

本次现场推翻了 CE-03 对完整开局时序的自动验证充分性:
用户两场测试仍观察到黑羽先开 Q, 第一场随后安魂曲 Q, 最后才早雾 Q。
配置的早雾攒能上限为 3 秒, 原计时在早雾尚未上场时由阶段查询启动,
被残虹黄 E、安魂曲环合入场和 G 重试消耗。此前只测了没有前置耗时的阶段转换,
未覆盖较短预算和魔女打法, 不能作为该现场的通过证据。
当前基线不变, 现场日志和配置不进入 Git, CE-03 实机保持 open。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CE-04 | 早雾无本轮增益, 攒能上限 3 秒, 前置环合/G 等待 5 秒 | 黑羽仅中转, planner 下一次调度选择早雾; 早雾先 Q, 再执行黑羽 Q1Q2E 或 E+魔女强化E; 安魂曲 Q 在早雾增益前不允许执行 | 延迟场景的 `test_ring_relay_waits_for_sakiri_q_then_blackbird_finishes_its_opening`, 覆盖黑羽合轴开/关、主C大招就绪/未就绪、两种打法共 8 组合; 旧代码 8 组合均失败; `test_delayed_ring_keeps_requiem_ultimate_blocked_before_sakiri_q` | 相同 3 秒配置下连续 3 次开局, 环合后先早雾 Q, 再黑羽资源动作、主C Q; 未实际操作游戏, 待验证 | 自动通过, 实机 open |
| CE-05 | 早雾 Q 未就绪并实际开始攒能, 重复攒能或战斗内重载 | 预算从第一次攒能动作执行开始; 重复动作和重载不重置预算; 超时放行, 总准备上限继续生效; 黑羽入场优先 Q/E 仍不能绕过准备阶段 | `test_sakiri_only_spends_the_charge_budget_after_charge_input`, `test_sakiri_charge_is_capped`, `test_round_setup_is_capped`, `test_expected_blackbird_resources_cannot_bypass_sakiri_setup` | 上场前超过 3 秒仍先尝试早雾 Q; 真正攒能到配置上限后退出, 无无限等待; 实机待验证 | 自动通过, 实机 open |

契约: 黑羽的阶段查询不再写入早雾攒能起点;
早雾 `_charge_ultimate()` 在实际普攻前通过 LW 的 `start_sakiri_charge()` 开始预算,
返回 `True` 及原普攻副作用不变。`sakiri_wait_start` 加入战斗内导出/恢复字段,
与已有 round_start 共用墙钟及扣冻结口径。黑羽 Q/E 使用实时 `can_execute` 检查,
原有超时回退保留, 不修改 planner 公开 API 或用户配置值。

G 时序仅记录证据, 本次不调整: 当前是等满配置的 1.30 秒后识别并尝试输入,
300ms 为按后确认等待。现场两场首次 G 分别在确认切入约 1.90 秒、1.45 秒后,
第一场第三次补按后图标确认变化, 第二场三次后仍未确认。
这不足以区分按键未接受和图标延迟, 也不能证明 1.30 秒是 G 的最早可输入时机。
提前识别与输入许可是不同问题, 后续提速需要单独的真实窗口验证。

角色/合轴/planner/session 专项 317 项通过;
全量 `unittest discover -s tests -p "*.py" --top-level-directory .` 共 1251 项通过。
修改的 4 个 Python 文件 `py_compile` 与 `git diff --check` 通过。
ruff 未安装, 未运行; 本次未操作真实游戏窗口, 以上人工验收行及账本保持 `open`。

## 安魂曲免费技后续与合轴开关解耦 (2026-10-16)

用户现场发现关闭安魂曲合轴后, 免费技回退到早期主动闪避打断 A5。
原因是新普攻后续被合轴搭档条件包住, 无搭档时旧分支仍存在。
本次统一免费技成功后的普攻后续, 单独记录资源动作结束后的交接,
合轴开关只控制无资源的普攻/重击接棒; 旧主动闪避与整轮 combo 回退已删除。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CE-06 | 安魂曲参与合轴开/关, 免费技实际放出, 含另两人合轴 | 免费技后按配置普攻, 不主动发 Shift 打断 A5, 完成后让出站场; 不要求有合轴搭档; 不增加整轮空闲 combo; 自然声音闪避保留; 切走或无人可切时清理资源交接标志 | `TestRequiemSkill.test_free_skill_attacks_then_yields_without_a_scripted_dodge`, `TestCoaxisParticipants.test_disabled_requiem_finishes_free_skill_attacks_then_yields`, `TestRequiemZankouAxis` 免费技动作与中断回归, `TestCoaxisHandoff` 生命周期 | 关闭安魂曲合轴后连续 3 次免费技, 每次接普攻再切走, 无主动 Shift; 开启后同样验证, 声音触发闪避单独观察 | 自动通过, 实机 open |

`perform_requiem_free_skill_followup` 迁移全部生产/测试调用, 不保留旧 helper 别名。
动作返回值与异常传播不变; 单独资源交接标志由 LW mixin 初始化,
角色离场、切人无目标和状态重置清理。UI/普通输入边界与用户配置值不变。
专项 139 项通过; 全量 1251 项通过, 随后补充的资源交接冷却专项通过。
修改的 Python 文件 `py_compile` 与 `git diff --check` 通过。
ruff 未安装; 未操作真实游戏窗口, 账本保持 `open`。

## 安魂曲中转 G 提前识别与输入目标 (2026-10-16)

承接用户反馈: 1.30 秒应是按键目标, 识别可以提前。
原先 12:36 场确认切入到首次 G 约 1.90 秒, 其中进入角色流程延迟约 .09 秒,
中转判定/等待开始约 .28 秒, 一秒等待及其 sleep checks 返回约 1.34 秒,
最后 planner/G 识别又约 .19 秒。该日志不能证明第一次 G 太早。
本次修正串行叠加, 不提高原入场配置时长, 不修改按后 300ms 配置值。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CE-07 | 环合中转, 入场目标 1.30 秒, 切入到 perform 延迟 .09 秒, 初始处理 .28 秒, 每次识别 .17 秒, planner .30 秒 | 输入以切人确认+1.30秒为目标; 识别提前, planner在G尝试后执行; 不重复等待整段入场, 每次perform不重复确认/重试预算 | 扩充 `test_ring_relay_finishes_silent_intro_before_the_first_g_input` 覆盖提前技能开/关与识别零/非零耗时, 自动断言首次输入为确认切入+1.30秒且单次确认后不重复输入 | 连续3次开局记录切人确认与首次G的差值; 无声音/暂停干扰且识别可用时, 目标超时不超过.15秒, 尚未实机验证 | 自动通过, 实机 open |
| CE-08 | 首次图标未就绪但稍后就绪、角色切走、手动停止、准备已超时、G关闭 | 目标前复查图标, 角色变更/停止不输入; 已超时立即识别并输入, 不重等1.3秒; G关闭保留入场等待但不识别/输入; 图标过旧先刷新, 原3次补按上限不变 | `test_timed_g_rechecks_early_icon_before_the_target`, `test_timed_g_drops_ready_icon_if_character_changes_during_wait`, `test_stopping_during_relay_intro_sends_no_g_or_switch`, `test_late_g_preparation_does_not_wait_another_intro`, `test_disabled_timed_g_preserves_the_entry_wait_without_reading_or_input`, 原 G 确认/停止回归 | 入场等待时手动停止无后续输入; 声音闪避仍能打断等待; 关闭G正常交接; 识别/暂停超时不声称严格准点 | 自动通过, 实机 open |

RU 以原入口逻辑提取 `BaseChar.perform_intro()` 扩展点, 默认行为和后续 arc/planner/切人
生命周期不变。`_set_current_char()` 增加最小 [lw] 确认时钟接线,
LW mixin 初始化, reset 清理, 不复用离场冷却的 last_switch_time。
Requiem在中转入口调用LW helper, 只在当前perform内消费G尝试结果,
不在评分/计划构造中发输入。无需引入planner新概念或直接修改内部请求状态。
准备等待只跳过重复目标扫描, 不跳过executor停止/暂停或声音检查;
不能保证遇到识别变慢、声音动作或暂停时严格准点, 日志记录目标超时量。
按后仍用新帧确认和原有有界重试, 不将发键返回值当作游戏生效。

专项282项通过; 全量1256项通过, 修改的8个Python文件`py_compile`与`git diff --check`通过。
配置说明同步明确免费技后续不受合轴开关影响, 旧闪避参数仅用于手动测试;
G开关说明更新为提前识别与确认切入后的输入目标, 无配置值迁移。
ruff未安装; 未操作真实游戏窗口, 上述人工验收行及账本保持 `open`。

## 黑羽环合等待默认值修正

旧默认 0.2 秒没有环合时序标定依据, 改为与残虹一致的 1.3 秒;
重击松开后的普攻衔接间隔仍为 0.2 秒。配置键不变, 已保存的显式值保留,
已有配置若为 0.2 秒需在角色配置中调整, 不自动覆盖用户参数。
此项修订 CA-03 的入场等待预期, 其余攻击衔接时序不变。
配置说明固定保留本项目接入社区方案时的攻击初始参考值 .93/.8/.2 秒,
并明确环合等待是本项目新增参数, 旧 .2 秒未经标定, 不能归因于社区默认。
社区原稿未在仓库保存, 不将本项目接入初值冒充已复核的社区原始参数。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-06 | 黑羽与其他已启用参与者合轴, 未自定义入场等待, 环合切入 | 默认静默等待 1.3 秒且冻结记账一致, 不补普攻; 重击后衔接间隔仍为 0.2 秒 | `TestBlackbirdOverlap.test_entry_wait_and_finished_handoff_do_not_inject_normals` 及既有尾段动作回归 | 连续 3 次环合切入检查等待期间无攻击输入, 后续输入是否被游戏接受待验证 | 自动通过, 实机 open |

`unittest tests.TestCoaxisParticipants tests.TestBlackbirdSubDps tests.TestRequiemCombatConfigTask tests.TestConfigGroup`
共 125 项通过。未操作真实游戏窗口, 保留实机验收 open。

## 黑羽魔女形态分段合轴 (2026-10-16)

复核已导入的工坊原稿 `安残黑早合轴方案_Type-C_1.0.0/blackbird_type-c.py` 后确认:
CA-03 的“普攻 → 长按 → 预输入”只摘取了原稿时间参数, 丢掉了开大后跨站场的分段动作;
且合轴开启时魔女打法 Q1 后仍站场平A到强化E才离场, 与合轴冲突。
原稿环合等待确为 .2 秒, 上一节“.2 秒不能归因于社区默认”的结论有误, 默认值仍保持 1.3 秒。
本节以 CA-07~CA-09 取代 CA-03 的动作轨迹预期, CA-04 的窗口保护仅对魔女形态回场生效。
旧键“黑羽合轴普攻时长/长按时长/重击后普攻等待”退役, 由框架加载时移除。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-07 | 魔女打法, 黑羽合轴开启, 黑羽入场放 Q1 | Q1 后不执行站场平A等强化E, 开始魔女形态分段; 关闭合轴时保持原站场行为 | `test_witch_q1_starts_overlap_stints_instead_of_standing_on_field`, `test_ring_relay_waits_for_sakiri_q_then_blackbird_finishes_its_opening` 合轴开/关分支 | 开大后 3 次观察 Q1 后很快离场, 不再打满 5 段平A放强化E | 自动通过, 实机 open |
| CA-08 | 魔女形态内回场, 社区版/b站版切换, 声音闪避, 手动停止, 技能测试模式 | 社区版: Q1 站场补 1 次普攻, 随后 A1-A3, 之后每次 A→A→强化E→重击→预输入; b站版: A1-A3 并预输入 A4 与 A5→强化E→重击交替; 每段完成交还调度; 闪避中止并从 A1-A3 重来; 停止释放长按; 测试模式不放强化E | `test_community_stints_follow_the_workshop_script`, `test_bilibili_stints_alternate_a4_queue_and_a5_skill_heavy`, `test_dodge_during_charge_releases_input_and_restarts_the_string`, `test_manual_stop_during_charge_releases_input`, `test_skill_test_mode_keeps_the_normals_but_not_the_enhanced_skill` | 两版各连续 3 轮观察离场后预输入攻击继续, 回场接段正确; b站版默认时序由社区值推导, 需实机标定 | 自动通过, 实机 open |
| CA-09 | 魔女形态累计站场接近 11 秒, 或黯星准备轮需要黑羽 E; 无魔女形态时的无资源调度; 队伍重载 | 先 Q2 收尾再按原流程放 E; 离场时间不计魔女时长; 无魔女形态时不参与无资源接棒, 安魂曲/残虹继续两人合轴; 分段进度与已用时长随重载保留, 战斗结束清理 | `test_witch_stints_keep_q2_until_the_form_is_about_to_run_out`, `test_dark_star_round_closes_the_witch_form_with_q2_before_e`, `test_witch_time_only_counts_on_field_and_survives_reload`, `test_three_participants_are_served_by_normal_planner_tie_breaking`, `test_window_allows_normals_without_replaying_qe_or_opening_another_window` | 一次完整魔女形态内 Q2 不丢失; 黯星轮先 Q2 后 E; 未开大时三人轮转不出现黑羽空站场 | 自动通过, 实机 open |

全量 `unittest discover -s tests -p "*.py"` 1263 项通过。未操作真实游戏窗口, 保留实机验收 open。

### Q1 站场修正

Q1 跳过 A1/A2, 第一下普攻即 A3。合轴时 RU 黑羽 Q1 的 2.6 秒解冻连点会直接打掉 A3 之后的段数,
改由方案接管: 社区版从按 Q1 起静等 4.4 秒补 1 次普攻离场, 下次按原稿 a123;
b站版连点到按 Q1 起 4.65 秒(打出 A3 并预输入 A4)离场, 下次 A5 → 强化E → 重击。
冻结记账仍为动画结束后 2.6 秒。此项修订 CA-08 的 Q1 站场预期。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-10 | 魔女打法, 合轴开启, Q1 成功; 合轴关闭的 Q1; Q2 | 合轴 Q1 不执行 RU 2.6 秒连点, 按方案输入并离场, 冻结记账不变; 社区版下次 a123, b站版下次 A5; 合轴关闭或 Q2 保持 RU 解冻等待 | `test_overlap_q1_replaces_the_unfreeze_attacks_with_its_stint`, `test_community_stints_follow_the_workshop_script`, `test_bilibili_q1_attacks_through_a3_and_returns_for_a5` | b站版 3 次观察 Q1 后打出 A3 再离场且回场第一下为 A5; 4.65 秒为推导值需标定; 社区版 Q1 后约 4.4 秒补普攻 | 自动通过, 实机 open |

### 强化E识别与 Q2 后离场

实测(15:24~15:27 两人队)确认两版分段顺序、Q1 时长和 Q2 均按设计执行, 但强化E为固定时序盲按,
日志无法证明放出。用户确认强化E须打满 A5 才解锁, 锁定灰色/解锁点亮;
用两张实机截图验证现有技能框白色占比可区分(0% / 17.8%)。另社区版 Q2 后又尝试 Q1 报
“clicked ultimate but no effect”, 浪费约 1.4 秒。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-11 | 魔女形态分段的强化E步骤: A5 后点亮, 连段断开需补普攻, 始终锁定, 按后未熄灭, 技能测试模式 | 亮起立即按, 熄灭确认, 最多 3 次输入; 超时后 0.1 秒节拍补普攻至多 2 秒; 仍锁定或未确认时该段在强化E处结束, 不接重击/尾段(重击只接在强化E后); 测试模式只等待且不接重击 | `test_community_stints_follow_the_workshop_script`, `test_bilibili_q1_attacks_through_a3_and_returns_for_a5`, `test_normals_keep_clicking_until_the_enhanced_skill_lights`, `test_a_locked_enhanced_skill_ends_the_stint_without_the_heavy`, `test_an_unconfirmed_enhanced_skill_skips_the_heavy`, `test_enhanced_skill_is_pressed_again_until_the_icon_goes_out`, `test_skill_test_mode_keeps_the_normals_but_not_the_enhanced_skill` | 两版各 3 轮: 日志出现 “enhanced skill lit / confirmed”, 画面上强化E实际释放; 记录亮起耗时与是否出现 “still locked” | 自动通过, 实机 open |
| CA-12 | 魔女形态累计时长到期放 Q2, 非黯星开轮 | Q2 后直接交还调度, 不再尝试 Q1 | `test_q2_for_time_leaves_without_trying_q1_again` | Q2 后无 “clicked ultimate but no effect” | 自动通过, 实机 open |

### 黑羽测试开关: 队友不放大招

实测(15:58 两人队 b站版)两次回场补普攻约 2.8 秒强化E仍未解锁; 用户怀疑队友大招演出打断黑羽普攻段数。
新增默认关闭的测试开关, 共享 RU 路径仅在 `BaseChar.available` 加一行 `[lw]` 接线, 逻辑在 `src/lw/`。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-13 | “黑羽测试:队友不放大招”开/关, 队内有无黑羽副C | 开且有黑羽副C: 黑羽以外角色大招视为未就绪, 不评分不释放; 黑羽 Q1/Q2 不变; 关或无黑羽副C时与原行为一致 | `TestHoldTeamUltimatesForBlackbirdTest`, 全量回归 | 开启后整场仅黑羽放 Q; 对比强化E解锁耗时 | 自动通过, 实机 open |

### 强化E前改为连点

15:58 实测黑羽回场先点一下后静等最多 0.78 秒看图标, 强化E未解锁时画面表现为“发呆”。
用户确认重击只接在强化E后, E 前叠普攻不影响重击。两版强化E前改为 0.1 秒连点并盯图标,
删除“社区版A4到A5间隔/A5后等强化E最长、b站版A5后等强化E最长”, 等待上限改名
“黑羽回场连点等强化E最长”, 默认 2.8 秒(原 0.78 + 2 秒总时长不变)。此项修订 CA-08/CA-11。

| 编号 | 触发条件与输入 | 预期结果及状态/副作用 | 当前接口自动回归 | 真实窗口场景与阈值 | 状态 |
| --- | --- | --- | --- | --- | --- |
| CA-14 | 两版回场接强化E段, 图标即亮/延后亮/不亮/按后不灭, 技能测试模式 | 回场即 0.1 秒连点, 无静等; 亮起立即按并确认, 最多 3 次; 2.8 秒不亮或未确认则不接重击直接离场; 测试模式连点同样时长不按E | `test_normals_keep_clicking_until_the_enhanced_skill_lights`, `test_a_locked_enhanced_skill_ends_the_stint_without_the_heavy`, `test_an_unconfirmed_enhanced_skill_skips_the_heavy`, `test_enhanced_skill_is_pressed_again_until_the_icon_goes_out`, `test_skill_test_mode_keeps_the_normals_but_not_the_enhanced_skill`, 两版分段回归 | 残虹切黑羽后不再出现约 0.8 秒发呆; 日志 “lit after X s” 记录解锁耗时 | 自动通过, 实机 open |
| CA-15 | 黑羽只连点普攻的分段(含 Q1 段)途中强化E提前亮起 | 每下普攻前看图标, 提前亮就当场强化E → 重击(社区版接尾段普攻), 下一段按重击后阶段走; 测试模式不触发 | `test_an_early_lit_enhanced_skill_is_cast_during_the_plain_normals`, `test_an_early_lit_enhanced_skill_in_the_q1_stint_moves_on_to_a1`, `test_skill_test_mode_keeps_the_plain_normals_with_a_lit_icon` | 纯合轴时不再带着亮的E离场; 日志 “lit after N normals; casting it here” | 自动通过, 实机 open |
| CA-16 | b站版黑羽带预输入 A4 离场 | planner `reserve_actions` 保留队友 `ULTIMATE` 槽位, 黑羽离开 A5 阶段即释放; 社区版不保留 | `test_bilibili_reserves_teammate_ultimates_while_a4_waits_for_a5` | A4 预输入后的接手人只合轴不开大, 黑羽回场一两下普攻即亮强化E; E 重击后队友才开大 | 自动通过, 实机 open |
| CA-17 | 黑羽强化E图标判亮与放出确认 | 白色占比 `>= 0.08` 才算亮(RU 任一白点即亮会在切人时误判); 按后连续 `0.2s` 暗才算放出, 闪暗又亮回则补按 | `test_a_press_that_only_blinks_the_icon_is_pressed_again`, `test_a_faint_icon_below_the_lit_ratio_is_not_pressed`, 两版分段回归 | 日志 “icon 0.xxx” 记录入场/亮起/确认占比; 不再出现 E 亮着却记为已放 | 自动通过, 实机 open |
| CA-18 | 残虹切回黑羽时强化E图标闪亮一下(实际放不出) | 图标须连续亮 `0.3s` 才算亮, 短闪记日志后忽略; 连点普攻照常 | `test_a_switch_in_flash_of_the_icon_is_not_pressed`, 两版分段与提前亮回归 | 回场不再立刻按E; 日志 “flashed lit for X s” 给出闪烁时长, 用来核对 0.3s 是否够 | 自动通过, 实机 open |
| CA-19 | 黑羽强化E放出确认 | 优先认技能框冷却(`has_cd`), 读不到冷却才用连续 `0.2s` 变暗 | `test_the_cast_is_confirmed_by_the_cooldown_or_else_a_steady_dark_icon` | 日志 `confirmed by cooldown` 为主; 若总是 `by dark` 说明冷却读不到, 需回看 | 自动通过, 实机 open |
| CA-20 | 黑羽魔女形态期间队伍减员误判 | 被判移除的槽位角色 `lw_portrait_unreliable()` 为真(黑羽 in_ult)时不认减员 | `test_a_redrawn_portrait_state_rejects_the_shrink` | 实机曾因头像分0.42-0.48判 2->1, 丢掉黑羽和魔女状态, 回来后把 Q2 当 Q1 按, 表现为 Q1 后一直站场到 Q2; 修后日志 “portrait changed by its character state” | 自动通过, 实机 open |
| CA-21 | 黑羽合轴魔女 Q2 时机可调 | 新配置“黑羽魔女Q2提前量(s)”(默认4, 沿用 RU ULT_RETURN_LEAD_TIME), 累计站场达 15-提前量 放 Q2; 放 Q2 时记日志 | `test_witch_stints_keep_q2_until_the_form_is_about_to_run_out` | 调小后能多打一轮强化E且魔女形态不先结束 | 自动通过, 实机 open |
| CA-22 | 黑羽 Q1 演出刚结束、in_ult 未置位时的队伍减员误判 | 从按 Q1 起(`witch_q1_casting`)即视为头像改变, 不认减员 | `test_portrait_counts_as_redrawn_from_the_witch_q1_press` | 实机 20:54:28 Q1 段开头判 2->1, 识别回来后再按 Q 成了 Q2; 修后 Q1 段开头也出现 “portrait changed by its character state” | 自动通过, 实机 open |
| CA-23 | 黑羽魔女站场计时遇到慢切人 | 每段只计到黑羽最后一次输入(`mark_stint_end`), 之后切人耗时不计; ≥1s 记日志 | `test_a_slow_hand_off_after_the_stint_is_not_witch_time` | 实机 20:59:54 切残虹耗 5.4s 被算进魔女时间, 累计跳到 13.4s 回场即 Q2; 修后日志 “witch time excludes a X s hand-off” | 自动通过, 实机 open |
| CA-24 | 重开战斗时黑羽在场下 | RU 战斗结束只重置在场角色, 加载新队伍又会导入旧状态; 状态记所属 combat_session, 新一场不导入 | `test_witch_state_does_not_carry_into_a_new_combat` | 残虹在场时重开 Boss, 新一场黑羽不带魔女状态/已用时间; 丢弃时日志 “state from an earlier combat dropped” | 自动通过, 实机 open |
| CA-25 | 重开 Boss 的“确认退出/重新挑战”弹窗 | 通用配置开关“检测重新挑战弹窗结束战斗”(默认关); 战斗中每 0.5s OCR 画面中部, 同时见“重新挑战”“退出挑战”即 raise_not_in_combat; RU `BaseCombatTask.check_combat` 新增一行 `[lw]` 调用 `lw_check_restart_dialog` | `tests/TestRestartDialog.py` | 弹窗出现后日志 “restart dialog seen; this combat ends here”, 下一场按新战斗开始 | 自动通过, 实机 open |
| CA-26 | 黑羽 Q2 后的解冻等待 | RU 等大招进 CD(2s+4s, 期间普攻); Q2 后 Q1 能量可能已满不进 CD, 原地普攻约 6s 且时停记 8.6s。改为图标进 CD 或亮起即结束, 最长 2s | `test_q2_wait_ends_once_the_icon_is_lit_or_cooling` | Q2 后不再原地普攻 6s; Q2 后亮着的 Q1 是否能立即放待实机确认(15:25 曾按了无效) | 自动通过, 实机 open |
| CA-27 | 删除黑羽社区版合轴方案 | 去掉“黑羽合轴方案”下拉与社区版时序组, 只保留 b站视频打法; 时序键去掉“b站版”字样, `load_config` 用 `renamed_values` 把旧键值迁到新键 | `test_scheme_era_timing_values_carry_over`, 分段/配置分组回归 | 配置页只剩“黑羽合轴设置/黑羽合轴时序/副C与黯星协作”, 原b站版时序值保留 | 自动通过, 实机 open |
| CA-28 | 战斗中队伍减员误判(通用) | 被判移除的槽位里有程序认定的在场角色时不认减员; 分数阈值分不开(历史候选移除槽 0.3-0.7 多为误判, 两人队空槽也见 0.41-0.45) | `test_the_character_on_field_is_never_dropped` | 实机 21:27/21:28 安魂曲在场时头像分 0.31-0.34 被删(原因未明, 用户确认 G 不改头像), 残虹兜底平A到战斗结束; 修后日志 “is the character on field” | 自动通过, 实机 open |
| CA-29 | 黑羽 Q2 后 Q1 已充满 | 用户确认 Q1 亮了可立即放: Q2 后图标亮则接着走开大流程(E→Q1), 否则交还调度 | `test_q2_for_time_opens_the_next_witch_form_when_q1_is_lit` | Q2 后 Q1 亮时直接开下一轮魔女形态; 15:25 曾报 no effect, 需复核 | 自动通过, 实机 open |
| CA-30 | 三人合轴(黑羽+安魂曲+残虹)魔女期间 | 仅预输入 A4 离场的那段 `request_route`(E→重击后不发): 切一名搭档(coordinated_axis_partner, 离场最久者) → 等其打完本轮 → 切回黑羽; 两人队不发; Q2 后失效 | `test_queued_a4_routes_one_partner_and_straight_back`, `test_one_partner_needs_no_route` | 实机顺序为 黑羽→安魂曲→黑羽→残虹→黑羽, 不再出现连续两个搭档 | 自动通过, 实机 open |
| CA-31 | 合轴魔女 Q1 同时黯星开轮(三人队) | 黯星路线在“切安魂曲环合”后加“切回黑羽”, 并保留队友大招到黑羽打完 A5→E→重击; 路线有效期: 环合前 3s, 环合后到 A5 段结束 | `test_dark_star_q1_routes_requiem_then_straight_back_with_a4_queued` | 实机 22:03 Q1 后 黑羽→安魂曲→残虹→黑羽 丢 A4; 修后 Q1 后为 黑羽→安魂曲→黑羽 | 自动通过, 实机 open |
| CA-32 | 回黑羽路线与黯星轮步骤死锁 | A4 预输入待 A5 时 `lw_can_switch_in` 无论黯星轮哪一步都放行; 两条回黑羽路线加 5s 保底有效期 | `test_queued_a4_lets_her_back_in_whatever_the_round_step`, 黯星 Q1 路线测试 | 实机 22:10 FLAME 步拒绝黑羽切入, 路线锁住安魂曲循环入场等待+普攻到重开; 修后安魂曲环合后切回黑羽 | 自动通过, 实机 open |
| CA-33 | 回黑羽由严格路线改为严格回场请求 | CA-30/CA-31 的路线实机两次锁死安魂曲(22:10、22:15); 撤掉两条回黑羽路线, A4 待 A5 且不在场时 `FieldClaim.strict`, 黯星开轮路线恢复只含环合一步 | `test_queued_a4_claims_the_next_switch_after_one_partner`, `test_dark_star_q1_sends_requiem_with_a4_queued_and_ultimates_held`, 真实 planner 脚本: 等 A5 时安魂曲后决策为黑羽, E→重击后为残虹蓄焰 | 实机顺序 黑羽→一名搭档→黑羽, 无卡死 | 自动通过, 实机 open |
| CA-34 | 环合入场打断黑羽预输入(用户实测) | 等 A5 时 `round_allows_switch_in` 只放行残虹; 黯星开轮的 Q1 先交残虹合轴, 安魂曲环合路线推迟到 A5→E→重击之后 | `test_only_zankou_may_take_over_while_a4_waits`, `test_dark_star_q1_hands_off_to_zankou_and_opens_dark_star_after_the_heavy`, `test_dark_star_waits_for_the_heavy_stint`, 真实 planner 脚本 | 实机顺序 黑羽Q1预输入→残虹合轴→黑羽A5 E 重击→安魂曲环合黯星→… | 自动通过, 实机 open |
| CA-35 | 黑羽无魔女形态时残虹的合轴搭档 | 用户规则: 黑羽合轴开、残虹合轴开且黑羽不在魔女形态时, 安魂曲不管自身开关都作为合轴参与者(`coordinated_axis_team`); 黑羽进入魔女形态后恢复按开关 | `test_requiem_fills_in_for_zankou_while_blackbird_has_no_witch_form`, 旧“关闭不参与”用例改为在魔女形态下验证 | 黑羽 Q2 后残虹与安魂曲合轴, 不再残虹独自普攻 | 自动通过, 实机 open |
| CA-36 | 黑羽合轴时 Q1 被黯星保护期挡住 | 不在魔女形态且 Q1 就绪(早雾增益步除外): `lw_can_switch_in` 放行、`resource_turn_allowed` 放行 E/Q、入场走正常 E→Q1、`FieldClaim.high`; Q1 未好时保护期照旧 | `test_q1_goes_out_inside_dark_star_after_a_ready_e`, `test_a_ready_q1_claims_her_next_entry`, `test_without_q1_the_dark_star_window_still_keeps_her_out` | 黯星期间黑羽 Q1 一好即上场开大; 早雾增益步仍先早雾 | 自动通过, 实机 open |
| CA-37 | 黑羽合轴 Q1 遇早雾增益步 | 用户规则: 黑羽大招含 Q1/强化E/Q2 多段, Q1 不吃早雾增益损失小, 合轴优先; 去掉 CA-36 的早雾增益步例外 | `test_a_ready_q1_claims_her_next_entry`, 开局环合交接用例(合轴魔女打法直接 E→Q) | 早雾增益步 Q1 就绪也直接开大 | 自动通过, 实机 open |
| CA-38 | 黑羽合轴时环合已满 | 用户规则: 合轴魔女保持很久, Q2 结束时普通E 早已转好, 环合满不再跳过普通E(非合轴仍跳过); E 没放出但环合满仍记为本轮开黯星 | `test_a_full_cycle_does_not_hold_the_e_in_overlap` | 合轴下环合满时开大前照样放普通E | 自动通过, 实机 open |
| CA-39 | 黑羽魔女合轴遇黯星轮中转 | 实机: 早雾增益步里黑羽开大预输入 A4, 残虹与黑羽都执行 dark_star_relay 互相交棒、早雾因 A4 进不来, 死循环发呆。魔女合轴期间黑羽入场不中转, 作为 A4 接手人的残虹不中转 | `test_witch_overlap_plays_through_the_sakiri_step` | 不再互相切不出手 | 自动通过, 实机 open |
| CA-40 | 早雾增益步里黑羽 Q1 与早雾 Q 谁先 | 用户澄清: 不等早雾 Q 充能, 但早雾 Q 已就绪时早雾先; `q1_goes_now` 统一 E/Q 放行、切入、回场请求、入场判断 | `test_a_ready_q1_claims_her_next_entry`, 开局环合交接用例(早雾 Q 就绪仍先早雾) | 早雾 Q 好了先早雾再黑羽开大; 早雾 Q 没好黑羽直接开 | 自动通过, 实机 open |
| CA-41 | (已撤销) 切人确认被掉血误判 | 前提错误: 用户确认游戏里切残虹很快; Q1 后在场标记滞留在黑羽格子上, 拿标记否决血条变化反而拖住真实切人, 已 revert, 见 CA-43 | 删除 `TestSwitchHealthChange` | - | 已撤销 |
| CA-42 | 早雾 Q 下场识别漏判使黑羽抢先开大 | 实机 02:37/02:42: 早雾大招图标先读 0.73/0.77, 黑羽环合入场后读 0.65-0.68(RU 阈值 0.7)判未就绪, 黑羽跳过早雾直接开大; 同类 0.62-0.68 读数后早雾都能立即放出 Q。`sakiri_ultimate_ready`: 本场读到过就绪且之后早雾没放过 Q 则仍算就绪 | `test_a_sakiri_q_seen_ready_stays_ready_until_she_casts_it` | 早雾 Q 好时黑羽环合后先切早雾 | 自动通过, 实机 open |
| CA-43 | (已撤销) 黑羽魔女头像下按键后假定已切人 | 实机 03:07: 按键 0.38s 后假定切到残虹, 用户视角黑羽根本没切走, 残虹合轴输入打在黑羽身上; 标记与血条其实是对的, 已 revert; 改为切人诊断截图交用户判断(CA-45) | 删除 `TestSwitchMarkerUnreliable` | - | 已撤销 |
| CA-44 | 残虹合轴后切回黑羽时停攻 | 用户: 切回黑羽时程序停攻等确认, 黑羽像发呆、段数断。合轴搭档入场原本不补切人普攻; 残虹切回 A4 待 A5 的黑羽时, 切人按键期间每 0.1s 补普攻(`lw_switch_attack_interval`) | `test_back_from_zankou_to_a_queued_a4_attacks_through_the_switch` | 切回黑羽不再停顿 | 自动通过, 实机 open |
| CA-45 | 切人诊断截图(黑羽魔女) | CA-41/CA-43 两次凭日志推断切人结果都错; 改为开关`切人诊断截图(黑羽魔女)`: 切出/切入黑羽魔女形态时, 等待确认期间每 0.1s 存一帧(最多 3s), 确认后再存 0.6s, 后台线程写 JPEG 到 screenshots/switch_diag, 日志记每帧在场标记 4 格分数与血条变化, 交用户对照画面判断 | `TestSwitchDiag` | 用户看图判断 Q1 后切残虹是否被游戏接受 | 自动通过, 实机 open |
| CA-46 | 切人确认: 血条误变与标记提前读 | 诊断截图 03:24: 黑羽 Q1 段后按切残虹, 0.02-0.72s 六帧黑羽都在场、红色标记一直在她格子(0.25 对残虹 0.002), 两帧血条 21695/21695 相同, 但镜头贴白色模型使血条匹配变化, 程序误认已切人、停按键、残虹合轴输入打在黑羽身上。血条变化时标记明确在别的格子则不算(恢复 CA-41 判定); 用户要求加快确认: 切人开始时环合未满则按键 0.04s 后每帧读标记(环合满保留 RU 的 0.45s/0.35s, 环合光可能落在目标格) | `TestSwitchConfirm` | Q1 后切残虹被游戏拒绝时继续按键; 满血互切确认更快 | 自动通过, 实机 open |
| CA-47 | 魔女按轮数放 Q2 | 用户要求: 在提前量旁加“黑羽魔女打完几轮强化E重击放Q2”, 默认 2; 强化E 放出且重击段走完计一轮, 魔女形态开始/结束清零; 轮数到或站场到 15-提前量 谁先到按谁, 0=只按提前量 | `test_q2_goes_after_the_configured_enhanced_e_heavy_rounds`, `test_q2_rounds_zero_leaves_only_the_lead`, `test_a_heavy_after_a_cast_enhanced_e_counts_one_round` | 打完第二轮强化E+重击后下次上场放 Q2 | 自动通过, 实机 open |
| CA-48 | 打完到期的重击原地放 Q2 | 实机 03:46: 第 2 轮强化E+重击后先切早雾/安魂曲再回来放 Q2, 用户要求直接放。合轴段以重击收尾(下一段 A1, 无预输入)且 Q2 已到期时清掉交接、原地进入 Q2; 有锁定路线(黯星环合)时不抢 | `test_q2_goes_on_the_spot_once_the_due_heavy_is_done`, `test_a_queued_a4_never_takes_the_on_the_spot_q2` | 第二轮重击后直接 Q2 | 自动通过, 实机 open |
| CA-49 | 黑羽魔女切人键 0.1 秒重按 | 用户: Q1 段后游戏要等 A3 结束才接受切人, 重按越密越快切上; 切出/切入魔女形态时切人键重按间隔由 RU 的 0.15 秒改为 0.1 秒, 其他切人不变 | `src/combat/BaseCombatTask.py` `lw_switch_key_interval`; `tests/TestSwitchDiag.py` |
| CA-50 | 黑羽魔女站场段诊断截图 | 第二次 Q1 回场强化E不亮(用户确认游戏里也没亮), 两次日志里程序输入相同, 需看画面; 诊断截图开关开启时, 魔女形态每段站场(Q1段/A1-A4段/回场等强化E)每 0.1 秒存一帧(最多 4 秒), 日志记技能图标白色占比和是否判冷却 | `src/lw/switch_diag.py` `StintDiag`; `tests/TestSwitchDiag.py` |
| CA-51 | 黑羽回场打 A5 不做环合入场静默等待 | 实机 2026-10-18: 残虹环合满时切回 A4 待 A5 的黑羽被当成环合入场, 黑羽按"合轴入场静默等待"1.3 秒不出手(用户: 发呆), 强化E 三次全没解锁; A5 回场跳过这段等待, 直接按 0.1 秒连点 | `src/lw/blackbird_sub_dps.py` `wait_intro`; `tests/TestCoaxisParticipants.py` |
| CA-52 | 黯星待开不再提前截断魔女形态 | 实机 2026-10-18: 开战时安魂曲在场, 开场没先开黯星, 黑羽 Q1 后切回打 A5 时"黯星待黑羽E开"直接触发 Q2(0 轮强化E). 魔女 Q2 只按轮数/提前量; 黯星由 Q2 后普通E 加满黑羽环合、切安魂曲触发 | `src/lw/blackbird_sub_dps.py` `witch_q2_wanted`; `tests/TestCoaxisParticipants.py` |
| CA-53 | 开场先开第一次黯星再黑羽 Q1 | 用户 2026-10-18: 环合值每人一份, 黑羽环合满切安魂曲即黯星, 普通E 无条件加满环合; 安魂曲在场开战时开场没开黯星, 魔女形态被打乱。本场还没开过黯星且 Q1 就绪时, 黑羽环合满直接、不满先 E 再环合切安魂曲, 路线 return_to_source 让安魂曲不出手(大招留到强化E重击后)立即切回黑羽 E->Q1; 每场只试一次 | `src/lw/blackbird_sub_dps.py` `first_dark_star_before_q1`; `tests/TestCoaxisParticipants.py` |
| CA-54 | 黑羽 Q1 段至少点 1 下普攻 | 实机 2026-10-18: "Q1到预输入A4" 设 3.0 秒而 Q1 演出约 3.27 秒才结束, 一下没点, 没触发 A3, 游戏一直不让切人(用户: 发呆); 时间早于演出结束时仍补 1 下普攻 | `src/lw/blackbird_coaxis.py` `q1_inputs`; `tests/TestCoaxisParticipants.py` |
| CA-55 | 黑羽 Q1 段离场时普攻随切人键持续到切人开始 | 用户 2026-10-18: 点 1 下不一定触发 A3, 游戏不放行切人; Q1 段后切出时切人键与 0.1 秒普攻一起按, 血条一变(切人进行中, 标记尚未过去)即停普攻, 免得打在残虹身上 | `src/lw/combat_ext.py` `lw_switch_attack_interval`; `tests/TestCoaxisParticipants.py`, `tests/TestSwitchConfirm.py` |
| CA-56 | "切人进行中"要求在场标记开始移动 | 实机 02:09: 血条早 1.4 秒误变, 黑羽 Q1 段离场的普攻提前停。诊断日志 41 帧里: 真切人前一帧目标格分数 >= 0.06 或原格 < 0.2, 4 次误变都是目标 0.002/原格 0.24-0.29; 只有血条变化且满足其一才算切人进行中 | `src/lw/combat_ext.py` `_switch_marker_moving`; `tests/TestSwitchConfirm.py` |
| CA-57 | 黑羽强化E: 切人后 0.5 秒内忽略闪亮, 之后一亮即按, 按一次即接重击 | 日志: 11 次切入闪亮在确认后 0.09-0.21 秒开始、0.36 秒前灭, 真亮最早 0.64 秒; 81 次强化E 全部第一下放出, 等冷却确认平均 0.35 秒。去掉"连续亮 0.3 秒"与按后确认/补按, 省约 0.3+0.35 秒 | `src/lw/blackbird_coaxis.py` `_IconWatch`, `_cast_enhanced_skill`; `tests/TestCoaxisParticipants.py` |
| CA-58 | 黑羽重击后预输入 A3, 及时回来接着 A4/A5 | 用户 2026-10-18: 重击后 0.1 秒点一下普攻是 A3, 在后台打完; 替补在场不超过残虹合轴配置(长按+普攻)+0.35 秒调度余量(实测 144 段残虹合轴中位 1.24 秒, 95% 在 1.39 秒内)且本次回场不是环合入场时, 回来接 A4->A5->强化E; 否则从 A1 起。不锁任何人, 只在自由调度刚好及时回来时生效; Q2 已到期则不补 A3 普攻; 残虹切回仍在窗口内的黑羽时切人期间补 0.1 秒普攻。A1 段里强化E提前亮仍当场转强化E->重击 | `src/lw/blackbird_coaxis.py` `STAGE_A3_QUEUED`, `resolve_a3_queued`; `src/lw/blackbird_sub_dps.py`; `src/lw/combat_ext.py`; `tests/TestCoaxisParticipants.py` |
| CA-59 | Q2 到期时也补 A3 普攻 | 用户 2026-10-18: 只多 0.1 秒, 换 A3 伤害; 重击后无论 Q2 是否到期都补这下普攻 | `src/lw/blackbird_coaxis.py` `_run_inputs`; `tests/TestCoaxisParticipants.py` |
| CA-60 | 诊断截图看清重击后的 A3 | 用户 2026-10-18: 现有截图看不清 A3。站场段重击松开时补一帧(heavy_end), 站场段上限 4->6 秒; 带 A3 离开黑羽的切人, 确认后的尾段截图 0.6->1.5 秒 | `src/lw/switch_diag.py`; `src/lw/combat_ext.py`; `src/lw/blackbird_coaxis.py`; `tests/TestSwitchDiag.py` |
| CA-61 | 闪避后的残虹强化E不受"残虹强化E打断合轴"限制 | 用户 2026-10-18: 那个开关只管合轴中途打断; 闪避恢复后的强化E照常放(黯星保留规则不变) | `src/lw/requiem_zankou_axis.py` `_try_zankou_gold_skill_after_dodge`; `tests/TestRequiemZankouAxis.py` |
| CA-62 | 黑羽大招按 5 下无效即放弃, Q1 稍后再试 | 实机 03:12: Q2 后立刻按 Q1 图标亮却无效, RU 连按 2.3 秒(发呆)。RU `_check_available_action_result` 加 `lw_action_gives_up` 钩子(默认不放弃); 黑羽按大招 0.6 秒(RU 每 0.15 秒一下, 约 5 下)仍无演出即放弃, Q1 暂缓 1.5 秒, 期间普通E 等照常 | `src/char/BaseChar.py`; `src/lw/char_ext.py`; `src/lw/blackbird_sub_dps.py`; `tests/TestCoaxisParticipants.py` |
| CA-63 | 诊断截图覆盖黑羽 Q2 之后 | 用户 2026-10-18: Q2 后两段发呆没有截图。开关开启时凡涉及黑羽的切人都拍(不再只限魔女形态); 黑羽按大招期间每 0.1 秒拍一张(q1/q2 press) | `src/lw/combat_ext.py` `_diag_switch_side`; `src/lw/blackbird_sub_dps.py` `lw_action_gives_up`; `tests/TestSwitchDiag.py` |
| CA-64 | 黑羽在等时残虹闪避后不重打, 直接切回黑羽 | 用户 2026-10-18: 残虹合轴被声音闪避打断后原来从重击重打一遍, 黑羽等着的 A5(或仍在窗口内的 A3)因此断掉; 黑羽在等且本段只闪避一次时, 闪避恢复(及闪避后强化E)后直接交还黑羽; 连续闪避则照原样打完 | `src/lw/requiem_zankou_axis.py` `_hand_back_to_waiting_blackbird`; `tests/TestRequiemZankouAxis.py` |
| CA-65 | 安魂曲真技能后锁 3.2 秒, 期间残虹带头合轴 | 用户 2026-10-18: 游戏机制, 真技能后一段时间切不回安魂曲(日志: 2.3 秒内往回切 13 次用时 0.3-3.3 秒, 多在真技能后 3.1-3.3 秒切上; 3.9 秒后 13 次均 0.2-0.4 秒)。锁定期间: 安魂曲不可切入(不论"真技能后固定切人位置"); 开黯星路线暂缓(黑羽普通E 照常放, 用户: 环合满着, 冷却早转好)(严格路线指向不可切目标会被当死亡目标作废); 黯星轮的切人限制放开; 普通状态黑羽可上场打残虹合轴时长的普攻, 与残虹轮流合轴, 辅助照常出场; 解锁后黑羽环合满着上场即切安魂曲开黯星 | `src/char/Requiem.py`; `src/lw/blackbird_sub_dps.py`; `src/lw/blackbird_coaxis.py` `plain_overlap_stint`; `tests/TestCoaxisParticipants.py`, `tests/TestRequiemSkill.py` |
| CA-66 | 严格声明切人也只对相邻颜色算环合入场 | 用户 2026-10-18: 只有相邻颜色才环合(残虹红/黑羽蓝不会)。RU 的其他切人决定都经 finalize 用 `lw_switch_target_has_intro` 纠正, 唯独严格声明(黑羽 A4 待 A5 等)直接沿用"环合满", 日志 19 次残虹->黑羽被标成环合入场, 黑羽因此静默等 1.3 秒(CA-51 的根因)。严格声明决定同样纠正 has_intro, 但不因不是环合目标而让位 | `src/combat/planner/core.py`; `tests/TestCoaxisParticipants.py` |
| CA-67 | 强化E没亮的一段之后从 A1 起 | 实机 04:16: CA-58 后重击段的下一阶段固定为 A3_QUEUED, 强化E没亮(没有重击, 也没补 A3)时仍留在 A3_QUEUED, 下次回场又被判"A3 接着打"再白等 2 秒, 轮数不涨, Q2 拖到站场时间才放。强化E没放出时下一段改为 A1 起(与 CA-58 前一致) | `src/lw/blackbird_coaxis.py` `_run_inputs`; `tests/TestCoaxisParticipants.py` |
| CA-68 | 残虹切回待打黑羽, 确认切人当刻补一下普攻 | 10-18 日志 91 次残虹 -> 黑羽(A4 待 A5 / A3 接着打): 确认切人那一帧退出切人循环不点普攻, 战斗主循环重新截图刷新角色约 0.14 秒、黑羽动作开始约 0.06 秒, 她上场后 0.23-0.41 秒(中位)没有普攻。确认切人时立即补一下 | `src/combat/BaseCombatTask.py` 切人确认处一行 `[lw]`; `src/lw/combat_ext.py` `lw_switch_landed`; `tests/TestCoaxisParticipants.py` |
| CA-69 | 重击后与残虹切回待打黑羽时各补两下普攻 | 用户 10-19: 重击松开当刻和 0.1 秒后各补一下普攻预输入 A3(原来只在 0.1 秒后补一下, 去掉了中间的诊断截图); CA-68 的确认切人补普攻也改为两下, 相隔 0.1 秒 | `src/lw/blackbird_coaxis.py` `heavy_tail`/`_run_inputs`; `src/lw/combat_ext.py` `lw_switch_landed`; `tests/TestCoaxisParticipants.py` |
| CA-70 | 黑羽连点按"从上一下开始算 0.1 秒" | 用户 10-19。原来每下普攻按完(含读强化E图标、等新帧)再睡 0.1 秒, 10-16/17 未开诊断时实测 0.15-0.19 秒一下; 改为以上一下开始为基准, 读图和按键都算在 0.1 秒里; 等强化E那段每 0.05 秒读图, 也不再把下一下推过节拍 | `src/lw/blackbird_coaxis.py` `_run_inputs`/`_cast_enhanced_skill`; `tests/TestCoaxisParticipants.py` |
| CA-71 | 所有角色的连点普攻都按"从上一下开始算"的节拍 | 用户 10-19: CA-70 只改了黑羽。新增 `sleep_to_beat`, 残虹普攻段/闪避恢复/等搭档、安魂曲合轴普攻、主C 空档普攻都改用它(残虹 0.3 秒普攻段稳定 3 下, 原来按键稍慢就只有 2 下); RU 的 `continues_normal_attack` 与安魂曲真技能前起手平A 同样扣除本下耗时 | `src/lw/coaxis.py` `sleep_to_beat`; `src/lw/requiem_zankou_axis.py`; `src/lw/combat_templates.py`; `src/lw/blackbird_coaxis.py`; `src/char/BaseChar.py` `continues_normal_attack` 两行 `[lw]`; `src/char/Requiem.py` `engage_before_skill` 两行 `[lw]`; `tests/TestRequiemZankouAxis.py` |
| CA-72 | 重击后与回场确认时的两下普攻也按节拍 | 实机 10-19 01:58: CA-69 的两下是"按完再睡 0.1 秒", 重击结束到第二下实测 0.20 秒(两下间隔约 0.15 秒); 改为从第一下开始算 0.1 秒 | `src/lw/blackbird_coaxis.py` `_run_inputs`; `src/lw/combat_ext.py` `lw_switch_landed`; `tests/TestCoaxisParticipants.py` |
| CA-73 | 黑羽等 A5 时普攻不做战斗检查 | 实机 10-19 02:02(敌人还在): 黑羽回场等强化E 时队伍栏与敌人短暂识别不到, 普攻前的战斗检查进入"重新锁定敌人"(最长 3 秒), 一下普攻卡 2.69 秒, 连招断。等强化E 这段(含重击后两下 A3)改用不做检查的普攻, 这段最长受"回场连点等强化E最长"限制, 结束后战斗循环照常检查 | `src/lw/blackbird_sub_dps.py` `lw_string_normal_attack`; `src/lw/blackbird_coaxis.py` `_NormalLog`/`_cast_enhanced_skill`; `tests/TestCoaxisParticipants.py` |
| CA-74 | 一段合轴打完前不做战斗检测 | 用户 10-19: 合轴一断节奏就乱, 其他动作被打断无所谓。CA-73 只管黑羽等 A5 的普攻, 改为按"段"划范围: 安魂曲、残虹的整段合轴, 黑羽的每段魔女站场与合轴 Q1(按键、演出、Q1 段)期间 `check_combat` 直接返回(声音闪避照常), 段结束后战斗循环照常检查; 合轴 Q1 也不再等战斗检测稳定。02:02 的根因是 RU Boss 战规则: Boss 等级文字一帧没识别到就立刻重新锁敌(最长 3 秒), 没有普通敌人那样的连续未命中容错; 与深渊 af52a6bd 的锁敌提前退出无关 | `src/combat/BaseCombatTask.py` `check_combat` 两行 `[lw]`; `src/lw/coaxis.py` `overlap_stint`/`overlap_stint_scope`; `src/lw/requiem_zankou_axis.py`、`src/lw/blackbird_coaxis.py` 各合轴入口; `src/lw/blackbird_sub_dps.py` `click_ultimate`; `src/lw/combat_ext.py`; 测试 |
| CA-75 | Boss 战丢失 Boss 等级也有 0.5 秒容错 | 用户 10-19: RU Boss 战一帧没识别到 Boss 等级就立刻重新锁敌(最长 3 秒), 普通敌人则先进"不确定"期(默认 0.5 秒, 照常战斗)再锁敌。Boss 分支改走同一套状态机 | `src/combat/CombatCheck.py` `_check_active_combat` Boss 分支 `[lw]`; `tests/TestCombatDetectState.py` |
| CA-76 | 重新挑战弹窗在切人等待和重新锁敌时也能识别, 并写到界面日志 | 用户 10-19: "0.5 秒结束战斗"经常不生效、界面上看不到。检测原来只挂在 `check_combat`, 但弹窗挡住队伍栏后, 程序多半在切人循环的"不在队伍画面"分支(不做战斗检查, 等满 5 秒)或重新锁敌(3 秒)里(实机 02:21:45-50、02:23:13-18 都是 5 秒超时结束); 结束日志只写文件。两处都补上检测, 触发时 `log_info` 写到界面; 合轴段内暂停战斗检测时仍看弹窗 。界面只在任务运行时显示信息, 下一场开打后的日志会顶掉"Log"行, 所以另写一行"重新挑战弹窗: 时间 结束了上一场战斗" | `src/combat/BaseCombatTask.py` 切人循环一行 `[lw]`; `src/lw/combat_ext.py` `lw_restart_dialog_seen`/`lw_retarget_interrupt`; `tests/TestRestartDialog.py` |
| CA-77 | 战斗中换队检测只在深渊专属任务里开 | 用户 10-19: 这是早期为手动打深渊(半场换队不脱战)加在通用战斗里的 LW 功能, RU 没有; 现在有了深渊专属任务, 普通自动战斗不再每 0.3 秒额外读队伍栏(也免得大招光效误判换队)。`LW_TEAM_RELOAD_DURING_COMBAT` 默认关, `AbyssTaskMixin` 打开 | `src/lw/combat_ext.py` `lw_combat_run`; `src/lw/abyss_ext.py`; `tests/TestUseUltimateConfig.py` |

## 完成门禁

- 已附四树溯源审计, 且所有本地合并决策均已分类。
- 每条行为验收行都有当前 API 上的回归测试, 或明确记录真实窗口验证限制。
- 每个受影响的 LW 调用点都有契约迁移记录。
- 不残留旧 API、复制的 RU 实现、兼容别名或 A/B 路径。
- 聚焦测试、全量测试、语法检查及 `git diff --check` 均通过。
- 真实窗口验收行已记录为通过, 或附证据明确记录为阻塞。
- 所有必要验收行完成验证前, 同步状态保持 `open`。
| CA-78 | 角色自定义配置默认值改为用户本机调好的合轴设置 | 用户 10-19: "把现在的设置改成默认值"。界面折叠状态不算设置, 不改。安魂曲参与合轴 开→关, 黑羽参与合轴 关→开; 黑羽: 回场等强化E最长 2.8→2.0, 魔女Q2提前量 4→2, 几轮强化E重击放Q2 2→3, Q1到预输入A4 4.65→3.5, A1-A3并预输入A4 1.18→0.93, 强化E到重击 0.25→0.3, 重击长按 0.8→0.9, 打法 残虹黄E起手(Q1Q2E)→残虹黄E起手(E+魔女强化E), 早雾攒大招最长 8→3; 安魂曲普攻时长 2.0→1.1; 残虹: 强化E打断合轴 开→关, 黄E入场小怪也触发 关→开, 长按普攻 1.0→0.85, 普攻 0.6→0.25; 检测重新挑战弹窗结束战斗 关→开。依赖旧默认值的测试改为显式写配置 | `src/tasks/trigger/RequiemCombatConfigTask.py` `DEFAULT_CONFIG`; `src/lw/blackbird_coaxis.py` `DEFAULTS`; `src/lw/blackbird_sub_dps.py` `DEFAULTS`; `tests/TestCoaxisParticipants.py`, `tests/TestBlackbirdSubDps.py`, `tests/TestRequiemCombatConfigTask.py`, `tests/test_sound_dodge_confirmation.py` |
| CA-79 | 黑羽 Q1 段打完到交棒之间, 早雾大招不能抢走切人 | 实机 10-19 21:16:37: 同一回合 Q2 → E → Q1(Q1 走 planner 的大招动作), Q1 段预输入 A4 后阶段仍是"刚开魔女"(-1), 要到交棒时才前移到等 A5; 这期间 `a5_stint_pending` 为假, 切入限制不生效, 早雾"大招待铺"的抢占请求(999600)直接切走, 早雾大招 + 慢切人约 7 秒后回黑羽, 强化E 2.05 秒没亮, 合轴断。改为阶段 -1 且 Q1 段没有当场放强化E 时也算等 A5: 只许残虹接手 | `src/lw/blackbird_coaxis.py` `a5_stint_pending`; `tests/TestCoaxisParticipants.py` `test_only_zankou_may_take_over_right_after_the_q1_stint`, `test_a_ready_sakiri_ultimate_waits_for_the_a4_after_the_q1_stint`(真实 planner, 修复前切早雾) |
| CA-80 | 队里没有黑羽时残虹也与安魂曲合轴 | 实机 11-04 20:30-21:44 伊洛伊/早雾/安魂曲/残虹 13 场没有一次合轴: CA-35 只在"队里有开着合轴的黑羽且不在魔女形态"时让安魂曲顶上, 而 CA-78 起安魂曲参与合轴默认关, 没带黑羽时残虹无人交接。改为队里没有活着的黑羽时同样顶上; 黑羽在队但自身合轴开关关着时仍按开关 | `src/lw/coaxis.py` `coordinated_axis_team`; `src/tasks/trigger/RequiemCombatConfigTask.py` 安魂曲参与合轴说明; `tests/TestCoaxisParticipants.py` `test_requiem_fills_in_for_zankou_without_blackbird_in_the_team` |
| CA-81 | 首个黯星后回黑羽时 E 在冷却也立即放 Q1 | 实机 10-28 起 17 次及 11-04 各场: 首黯星路线(E -> 切安魂曲环合开黯星 -> return_to_source 回黑羽)回场时 E 在冷却, 入场流程第一个动作 E 被 planner 拒绝; 回源请求 3 秒内仍挡住入场流程(`request_blocks_entry_flow`), 失败后不再试 Q1, 以主C站场兜底切给残虹, Q1 晚 3-5 秒(11-04 20:09 一场又遇 Q1 按下无效, 排到最后)。魔女回合里 E 不被允许时不再 yield, 直接走 Q1; 不改 RU planner | `src/lw/blackbird_sub_dps.py` `witch_turn`; `tests/TestCoaxisParticipants.py` `test_back_from_the_first_dark_star_with_e_cooling_q1_goes_at_once`(真实 planner, 修复前只放 E) |
| CA-82 | 黑羽入场读 Q2 图标校正魔女形态记忆 | 实机 11-04 12:29 深渊换层: 换队确认前, 程序当作上层角色按的 Q 放出了黑羽 Q1; 新黑羽对象把 Q2 当 Q1 按掉了魔女形态, 之后一直以为在魔女形态里等强化E, 不再放大招。b5d9e577 去掉了 RU 入场 0.5 秒识别(`Labels.blackbird_ult_2`), 改靠记忆; 现在每次入场读一帧: 与记忆一致不额外等待; 记得在魔女形态而图标不在时, 按 RU 方式边平A边复查最长 0.5 秒, 仍不在才清掉; 图标在而记忆没有时接管(合轴从 A1 段开始, Q2 计时从此刻算) | `src/lw/blackbird_sub_dps.py` `witch_form_on_screen`/`sync_witch_form_with_screen`; `tests/TestBlackbirdSubDps.py` `TestWitchFormFromTheQIcon` | 实机待验证: Q2 图标模板在魔女形态各阶段都能命中, 不误清 |
| CA-83 | 黯星时段里已就绪的主C大招, 时段过了直接放; 一帧误读不再重启轮次 | 实机 11-04 23:45: 首个黯星走"先开黯星再回黑羽 Q1"后, 安魂曲、残虹大招排到黯星开启后约 10.5 秒(已扣大招时停), 残虹上场时时段刚过 0.5 秒, 被当成要等下一次黯星切走, 黑羽又在魔女形态开不了黯星, 42 秒后才放; 同期两帧把就绪的残虹大招读成未就绪(0.70/0.69), 轮次两次重启, 12 秒上限一直不到。改为: 本轮在黯星时段内开始且时段时间已到, 直接 LATE 放行; 主C大招连续 1 秒读成未就绪才结束本轮, 期间保留计时但不做调度 | `src/lw/blackbird_sub_dps.py` `dark_star_step`/`_round_missed_its_window`/`_main_ult_gone`; `tests/TestBlackbirdSubDps.py` `TestDarkStarRoundSteps` 四个用例(修复前三个失败) |
| CA-84 | 队伍栏头像变灰/变小羊即判战死, 变回正常即解除 | 用户 11-05: 原来只在切过去时判战死(能用食物的场景弹复活确认; 否则连按 10 秒切人键超时), 一个死人耗 10 秒, 实机 11-04 22:39 两人战死耗 20 秒。每次切人决策前读非在场角色的头像框(`box_char_N`): 高饱和像素占比 < 0.05 为灰(实测灰 0.01, 活着最低 0.12), 或匹配伊洛伊的小羊模板 >= 0.7(实测 1.00, 其他 <= 0.41); 连续 3 帧一致才标记; 本场见过死亡头像的角色头像恢复正常时解除标记, 切人超时打的标记头像从未显示死亡则不解除。原有复活弹窗和 10 秒超时保留作兜底 | `src/combat/BaseCombatTask.py` `switch_next_char` 一行 `[lw]`; `src/lw/dead_portrait.py`; `src/lw/combat_ext.py` `lw_refresh_dead_from_portraits`; `assets/lw_dead_portrait/lamb.png`; `tests/TestDeadPortrait.py` |
