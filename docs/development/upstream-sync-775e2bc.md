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

## 完成门禁

- 已附四树溯源审计, 且所有本地合并决策均已分类。
- 每条行为验收行都有当前 API 上的回归测试, 或明确记录真实窗口验证限制。
- 每个受影响的 LW 调用点都有契约迁移记录。
- 不残留旧 API、复制的 RU 实现、兼容别名或 A/B 路径。
- 聚焦测试、全量测试、语法检查及 `git diff --check` 均通过。
- 真实窗口验收行已记录为通过, 或附证据明确记录为阻塞。
- 所有必要验收行完成验证前, 同步状态保持 `open`。
