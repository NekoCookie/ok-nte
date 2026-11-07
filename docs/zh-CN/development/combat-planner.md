# Combat Planner 开发指南

> **提示**：角色的具体代码实现可在 [`src/char`](../../../src/char) 目录中找到，也可查看
> [GitHub](https://github.com/BnanZ0/ok-nte/tree/main/src/char) 或
> [CNB](https://cnb.cool/BnanZ0/ok-nte-update/-/tree/main/src/char) 上的代码目录。

Planner 是队伍大脑。角色只声明一个 `CombatPlan`：

- `actions`：planner 可见的动作目录，用于切人评分、route/request/reservation 匹配。
- `claims`：`FieldClaim` 入场诉求，用于表达“我现在应该被切进来”。
- `entry`：普通入场后的 Python generator 动作流。未提供时默认按 `actions` 顺序执行。

公开导入入口固定使用：

```python
from src.combat.planner import ActionSlot, CombatContext, ExpectedEntry, FieldClaim, Planner, RoleProfile
```

`src.combat.planner` 只导出正式开发 API。角色代码不要直接导入
`planner/core.py`、`planner/requests.py`、`planner/state.py` 等内部模块。

## 快速入口

普通角色通常只需要覆盖 `describe_role()` 和 `combat_plan(context)`：

```python
def describe_role(self):
    return RoleProfile(
        role=Planner.Role.SUB_DPS,
        field_preference=Planner.FieldPreference.SUB_DPS,
        max_field_time=1.5,
    )

def combat_plan(self, context: CombatContext):
    return self.plan(
        self.click_ultimate_action(),
        self.click_skill_action(),
    )
```

复杂动作顺序用同一个 plan 里的 action 变量写 entry flow。一个 action 在一次 entry 中只能
执行一次；有限次的额外执行使用 `repeat_for_entry()`：

```python
def combat_plan(self, context: CombatContext):
    skill = self.click_skill_action(reason="skill available")
    ultimate = self.click_ultimate_action(reason="ultimate available")

    def entry():
        skill_result = yield skill
        if skill_result and self.ultimate_available():
            self.sleep(0.6)

        ultimate_result = yield ultimate
        if ultimate_result:
            yield skill.repeat_for_entry()

    return self.plan(skill, ultimate, entry=entry)
```

`yield action` 会把 action 交给 planner 执行。planner 完成 reservation/can_execute
检查、执行、记录 result、推进 request 后，把 `ActionResult` 送回 generator。
`bool(ActionResult)` 等于 `result.success`，所以可以直接写：

```python
a = yield action_a
b = yield action_b

if a and b:
    yield action_c

if a and not b:
    yield fallback_action
```

## CombatPlan

角色通过 `self.plan(*actions, claims=None, entry=None)` 创建 `CombatPlan`：

```python
def combat_plan(self, context):
    setup = self.planner_action(...)
    claims = []
    if self.should_claim_field():
        claims.append(FieldClaim.high(reason="burst window"))

    return self.plan(setup, claims=claims)
```

规则：

- 创建 plan 时只声明动作和入场诉求，不要发送输入。
- 不要在创建 plan 时调用 `context.request_route()`、`reserve_actions()` 或
  `request_tags()`；这些一次性请求应在 action execute 中发布，或在 entry flow
  收到成功 result 后发布。
- entry flow 发布的请求会在下一次 `yield` 或流程结束时收集；收到 result 后发布请求并直接
  `return` 也会生效。
- `actions` 是评分和协作匹配目录；`entry` 是普通入场执行流程。
- `claims` 可以传多个独立入场理由；它们不会叠加分数，planner 只取当前匹配角色的最高优先级 claim。
- strict route、expected entry、active request 的硬调度优先于普通 entry flow。
- 普通 entry flow 最多执行 `MAX_ACTIONS_PER_ENTRY` 个动作。
- 同一个 action 在同一次入场中只会真实执行一次。

## ActionIntent

`ActionIntent` 表达“角色进场后可以尝试做什么”。不要把一次普攻、等待、连点等
内部细节拆成很多 action；这些应写在一个 action 的 `execute` 内。

字段：

- `tags: set[ActionTag]`：动作意义和评分依据。
- `execute: Callable[[CombatContext], ActionResult | bool | None]`：真正执行动作。
- `name: str = ""`：高级精确匹配和日志名。
- `slot: ActionSlot | None = None`：动作槽位。协作路线和 reservation 优先用 slot 匹配。
- `reason: str = ""`：planner 日志和切人理由。
- `can_execute: Callable[[CombatContext], bool] | None`：planner 层硬限制。
- `priority_ready: Callable[[CombatContext], bool] | None`：只用于切人评分。

`action.repeat_for_entry()` 返回一个可在同一次 entry 中再次 `yield` 的动作副本。
它保留原 action 的执行、slot、标签和 `can_execute` 限制，并为每次调用自动生成独立
的 entry 去重结果。因此它适合 `Q -> E -> 再尝试一次 E` 这类有限 entry flow；副本通常
只在 entry flow 中 yield，不应加入 `CombatPlan.actions`。

每次 `yield` 都会计入单次 entry 的动作上限。不要在需要持续运行的长时间循环中 yield
它；此类循环应在调用已有动作 helper 前，先通过
`context.is_action_allowed(self, action)` 检查完整 action 权限。这样循环保持由角色代码
控制，同时仍遵守 planner 的 `can_execute` 和 reservation 规则。

如果 action 设置了 `slot`，planner 会自动通过 `context.is_slot_available(...)`
检查 reservation。开发者传入的 `can_execute` 只需要表达额外机制限制。需要在 entry
flow 外预查询完整 action 时，使用 `context.is_action_allowed(self, action)`；它同时检查
`can_execute` 和 slot reservation。普通或有限 entry 动作仍直接 `yield action`。

`execute` 返回规则：

- 返回 `True`：成功。
- 返回 `False` / `None` / 没写 `return`：失败。
- 返回 `ActionResult`：使用 `ActionResult.success`。
- 返回 `1`、`"ok"` 这类 truthy 值不会被当成成功。

普通角色不需要手写 `ActionResult`。只有需要自定义 result name/tags/slot/reason
时才手写。

## ActionTag

`ActionTag` 表达动作意义和评分，不能表达某个角色专属机制。

常用标签：

- `ULTIMATE_ACTION`：Q。
- `SKILL_ACTION`：E。
- `ARC_ACTION`：弧盘动作，评分为 0。
- `SUPPORT`：辅助/治疗/增益类动作。
- `TEAM_BUFF`：为全队提供增益的关键动作。仅在该增益应优先于主 DPS 终结技施放时使用。
- `HIGH_PRIORITY`：显著提高动作的切人评分。用于少数特别值得优先尝试的动作；它不会改变角色上场后的动作执行顺序。
- `FIELD_TIME`：planner 内建站场动作，角色不应自己声明。
- `LEGACY_COMBO`：旧出招表动作。
- `DEFAULT_ACTION`：低价值兜底入口。

切人评分不会累加同一角色所有 action；planner 只挑该角色当前最高分的 ready
action 代表该角色参赛。tag 不控制普通入场流程；普通入场由 `CombatPlan.entry`
控制。

## ActionSlot

`ActionSlot` 是协作匹配用的动作槽位，比 action name 更推荐。

常用槽位：

- `SKILL`：E。
- `ULTIMATE`：Q。
- `ARC`：弧盘。
- `ENTRY_REACTION`：入场/环合反应，不是按键 action。
- `FIELD_TIME`：planner 内建站场。
- `LEGACY_COMBO`：旧出招表。
- `CUSTOM`：特殊动作。

协作和保留尽量写：

```python
FollowupStep.for_action(zero, ActionSlot.SKILL)
ActionReservation.for_action(nanally, ActionSlot.SKILL)
context.is_slot_available(self, ActionSlot.SKILL)
```

## BaseChar Helper

### 开战会话与首次登场

`BaseCombatTask.begin_combat_session()` 是战斗正式开始时的统一入口。它会创建公开的
`task.combat_session`, 调用首切决策并记录实际首发角色; `CombatPlanner` 只负责决定首切
目标, 不执行输入或管理会话。`CombatSession.combat_start` 是本场战斗进入时刻;
`use_ultimate` 与 `switch_enabled` 是本场固定的战斗策略。

`BaseChar.perform()` 开始时会记录本场第一个实际执行战斗逻辑的角色。角色逻辑可用：

```python
if self.is_first_engage():
    # 本场首次实际登场的角色
    ...

if self.consume_first_engage():
    # 全场仅成功一次
    ...
```

`is_first_engage()` 在本场战斗内稳定; `consume_first_engage()` 全场仅返回一次 `True`。
两者都不依赖首切耗时或时间窗口。`task.combat_session` 在首次读取时会创建默认会话;
任务若需要禁止首切和后续切人, 应在调用 `begin_combat_session()` 前设置
`task.combat_session.switch_enabled = False`, 不要在运行期替换切人方法。

### click_ultimate_action

```python
self.click_ultimate_action(
    name=None,
    tags=None,
    add_tags=None,
    reason="ultimate action available",
    can_execute=None,
)
```

- 自动设置 `slot=ActionSlot.ULTIMATE`。
- 默认 `tags={ActionTag.ULTIMATE_ACTION}`。
- `tags` 会完全指定基础标签；`add_tags` 可传单个 tag 或 tag 集合，并会追加到它，或在未传 `tags` 时追加到默认标签。
- 默认 `name=f"{角色名}_ultimate"`。
- `can_execute` 默认包含 `self.ultimate_available()`；传入的额外条件会与之合并。
- `priority_ready` 自动使用 `self.ultimate_available()`。
- `execute` 调用 `self.click_ultimate()`。

### click_skill_action

```python
self.click_skill_action(
    name=None,
    tags=None,
    add_tags=None,
    reason="skill action available",
    down_time=0.01,
    can_execute=None,
)
```

- 自动设置 `slot=ActionSlot.SKILL`。
- 默认 `tags={ActionTag.SKILL_ACTION}`。
- `tags` 会完全指定基础标签；`add_tags` 可传单个 tag 或 tag 集合，并会追加到它，或在未传 `tags` 时追加到默认标签。
- 默认 `name=f"{角色名}_skill"`。
- `can_execute` 默认包含 `self.skill_available()`；传入的额外条件会与之合并。
- `priority_ready` 自动使用 `self.skill_available()`。
- `execute` 调用 `self.click_skill(down_time=down_time)`。

### planner_action

```python
self.planner_action(
    tags={ActionTag.SKILL_ACTION},
    execute=self.some_action,
    name=None,
    slot=None,
    reason="",
    can_execute=None,
    priority_ready=None,
)
```

用于创建自定义 action。长动作应在 `execute` 内完成。

## FieldClaim

`FieldClaim` 表达“我应该被切进来”，不是动作。`low`、`normal`、`high` 和
`critical` 抬高普通入场评分；`strict` 在下一次切人决策时直接选定该角色。
角色切入后仍由 planner 从 `actions`、strict route/request 或 `entry` 中选择动作。

```python
def combat_plan(self, context):
    claims = []
    if self.has_burst_window():
        claims.append(
            FieldClaim.high(
                reason="burst window active",
                expected_entry=ExpectedEntry(slot=ActionSlot.ULTIMATE),
            )
        )
    return self.plan(self.click_ultimate_action(), claims=claims)
```

需要在限时窗口内回场时，可在 `combat_plan()` 中声明 strict claim：

```python
def combat_plan(self, context):
    ultimate = self.click_ultimate_action()
    claims = []
    if self.should_return_now():
        claims.append(
            FieldClaim.strict(
                reason="ultimate window ending",
            )
        )
    return self.plan(ultimate, claims=claims)
```

planner 每次切人决策都会重新读取候选角色的 claim。已锁定的 strict route 优先；
之后 strict claim 优先于环合反应、active request 和普通评分。多个角色同时声明
strict claim 时，planner 用它们的普通评分及最近行动时间决定目标。strict claim
只在当前角色的动作结束后生效，不会中断动作；切人时跳过 `SwitchInGuard` 和
`wait_switch_cd()` 等待。strict claim 只要求切入, 不设置 `expected_entry`。
切入后角色按自己的普通 `entry` 流程执行动作。

使用建议：

- 只是 Q/E 可用，不需要 FieldClaim；action 本身会参与评分。
- 需要“之后抢回场”时用普通 FieldClaim；必须在下一次切人决策中回场时用 `FieldClaim.strict()`。
- `FieldClaim.critical()` 仍是普通评分档位，不会强制切人。
- 普通 claim 抢回场后需要优先做某动作时, 加 `expected_entry`。
- 多个 FieldClaim 适合表达多个独立机制入口；planner 不累加 claim 分，只选择最高等级的匹配 claim。

## combat_policies

`combat_policies(context)` 用于随队伍生命周期长期生效的策略。planner reset 当前队伍
时会调用。适合发布常驻 reservation，不适合发布“本次 Q/E 成功后才出现”的临时窗口。

```python
def combat_policies(self, context: CombatContext):
    context.reserve_actions(
        [ActionReservation.for_action(zero, ActionSlot.SKILL)],
        reason="reserve Zero skill",
        until=Planner.NEVER_EXPIRES,
    )
```

## 协作请求

协作请求必须在 action 执行成功后发布，或者在 `combat_policies()` 里发布长期策略。

```python
def combat_plan(self, context):
    setup = self.click_skill_action()

    def entry():
        setup_result = yield setup
        if setup_result:
            context.request_route(
                [FollowupStep.for_action(zero, ActionSlot.SKILL, reason="Zero E")],
                reason="setup route",
            )

    return self.plan(setup, entry=entry)
```

常用 API：

- `context.request_route(...)`：固定顺序协作路线。

`FollowupStep.for_switch(target, wait_for_turn=True)` 默认切入后等待目标正常执行完本轮:

```python
context.request_route([
    FollowupStep.for_switch(a),
    FollowupStep.for_action(b, ActionSlot.ULTIMATE),
])
```

这里 A 按自己的正常 entry flow 执行完本轮后, 才推进到 B 的终结技。
A 已在场时也会执行本轮, 不直接跳过。它不指定首动, 不要求入场反应,
也不绕过动作许可或 reservation。本轮结束沿用正常流程的结束条件和动作数上限;
无动作或全部失败时仍可尝试正常站场回退, 不要求某个技能成功才完成步骤。
异常中断不会算作完成; route 过期或被替换后不会再推进旧步骤。

若只要求切入, 使用 `FollowupStep.for_switch(a, wait_for_turn=False)`。
该模式切入成功或目标已在场时立即完成步骤。单步 route 结束后恢复正常流程;
多步 route 会立即推进, **不等待 A 正常流程结束, 也不保证 A 执行任何动作**。

两种模式均继承 strict route 的调度优先级和生命周期。新 route 会替换已有 route,
因此它不是单纯的高优先级 `request_switch()`; 普通独立切人诉求仍使用后者。

- `context.request_switch(...)`：请求下一次普通调度切给某角色。
- `context.request_role(...)`：请求下一次普通调度切给某个队伍定位的角色；多个
  匹配角色时按普通切人评分选择。它不指定动作，也不打断当前 entry flow。
- `context.reserve_actions(...)`：保留队友动作。
- `context.request_tags(...)`：请求一定数量的 tag 动作。

`request_role(Planner.Role.SUPPORT)` 请求的是角色的静态队伍定位；
`request_tags({Planner.ActionTag.SUPPORT})` 请求的是任意支援类动作。前者适合
“让任一辅助角色进场”，后者适合“让任一队友完成一次治疗/增益动作”。

```python
context.request_role(Planner.Role.SUPPORT, reason="need a support role")
```

## LW 普攻/重击合轴

这里的合轴是: 角色输入普攻/重击到可切走的节点, 切人后由游戏继续完成后续攻击,
与下一位角色的输出重叠。环合仍根据元素、资源和原有协作规则判断,
合轴动作完成只交还调度, 不发布固定轮转路线。

连点普攻一律按"从上一下开始算"的节拍(`src/lw/coaxis.py` `sleep_to_beat`): 按键、读图、
等新帧都算在间隔里, 不在它们之后再睡满间隔(那样实测 0.15-0.19 秒一下)。

一段合轴开打就打完: 安魂曲、残虹的整段合轴, 黑羽的每段魔女站场(A1-A4 段、回场 A5 -> 强化E ->
重击 -> 两下 A3)以及合轴 Q1(按键、演出、Q1 段)期间, `check_combat` 直接返回, 只有声音闪避照常
响应; 段结束回到战斗循环再检查。RU 的 Boss 战规则是 Boss 等级文字一帧没识别到就立刻重新锁敌
(最长 3 秒), 合轴中途触发会卡住输入、断掉连招(实机 10-19 02:02)。

角色自定义配置提供三个独立开关, 对应角色中心的 `安魂曲`、`残虹主C`、`黑羽副C` 模板:

| 开关 | 位置 | 默认值 |
| --- | --- | --- |
| 安魂曲参与合轴 | 安魂曲配置 → 安魂曲合轴 | 关 |
| 残虹参与合轴 | 残虹配置 | 开 |
| 黑羽参与合轴 | 黑羽配置 | 开 |

同队至少两个存活角色开启后才启用合轴。开两个时这两个角色参与,
全开时三个角色都成为候选; 下一位按原 planner 的资源、环合、入场许可和评分选择,
无资源且同分时优先较久未行动的角色, 不保证固定的三人顺序。
关闭某个角色的合轴不禁止其正常技能、资源或环合出场。
当另两人组成有效合轴组时, 关闭的角色不再因无资源站场评分加入接棒,
也不补主C站场普攻; 若不足两名可参与角色或禁止切人, 恢复普通站场。
免费技本身的后续独立于合轴开关: 安魂曲放出免费技后完成配置时长的普攻,
再让出站场, 不执行旧的主动闪避打断 A5。声音闪避仍按原规则处理;
无人可切或切人失败时清除这次资源交接标志, 恢复正常调度。
未选择上述模板的角色和外部工坊实现不自动加入此机制。

交接时只对其他已启用参与者豁免软件切入冷却惩罚,
保留游戏实际切人检测和角色入场限制。合轴入场不额外补切人普攻
(例外: 黑羽 Q1 段后切出时, 切人键与 0.1 秒普攻一起按到切人进行中为止(血条变化, 且目标格标记分数 >= 0.06 或原格 < 0.2), 普攻触发 A3 游戏才放行切人; 残虹切回 A4 待 A5 的黑羽时, 按键确认期间每 0.1 秒补普攻, 停攻会断段, 确认切人当刻再补两下, 相隔 0.1 秒(否则她上场后要等主循环刷新约 0.2-0.4 秒才出第一下); 残虹红与黑羽蓝不相邻, 残虹环合满切回黑羽也不算环合入场, 不做入场静默; 真正的环合入场(如紫切黑羽)即使是回来接 A5 也照常静默),
已排好后续攻击的离场阶段也不补冷却等待普攻。
原有显式配置“安魂曲真技能后固定切人位置”和黯星爆发协作仍按各自规则执行。
切人确认: 血条变化时若在场标记明确还在别的格子则不算(背景亮物会让满血血条匹配误变); 切人开始时环合未满, 按键 0.04 秒后每帧读在场标记, 环合满时保留 0.45 秒后每 0.35 秒读一次。 切出/切入黑羽魔女形态时切人键每 0.1 秒重按一次(其他切人沿用 0.15 秒)。
通用配置“切人诊断截图(黑羽魔女)”开启时, 切出/切入黑羽魔女形态的切人会在等待确认期间每 0.1 秒存一帧截图(最多 3 秒), 确认后再存 0.6 秒, 由后台线程写到 screenshots/switch_diag; 日志同时记录每帧的在场标记 4 格分数与血条变化, 供人工判断游戏实际是否切人。 魔女形态的每段站场(Q1 段、A1-A4 段、回场等强化E)也每 0.1 秒存一帧(最多 4 秒), 日志记录技能图标白色占比与是否判为冷却。

黑羽合轴只在魔女形态(开大 Q1 后)里进行: 魔女形态离场暂停, 合轴把它拆成多段短站场,
每段排好后续攻击就交还调度, 不再站场平A到强化E才离场。未开大时黑羽只按资源/环合出场,
不参与无资源接棒。打法按 b站视频(原先的社区版方案已删除), 各段进度跨切人保留:

Q1 跳过 A1/A2, 之后第一下普攻即 A3。 配置的连点截止时间早于 Q1 演出结束(约 3.3 秒)时仍至少点 1 下, 否则不触发 A3、游戏不放行切人。合轴时 Q1 动画结束后不再执行 RU 的 2.6 秒连点,
改由 Q1 段接管(冻结记账仍按 RU 的 2.6 秒):

| 站场 | 动作 |
| --- | --- |
| Q1 那次 | 连点打出 A3, 在 A3 将结束时预输入 A4 离场(按 Q1 起 `3.5s`) |
| 下一次 | 连点(A5)到强化E亮起 → 强化E → 重击离场 |
| 之后 | A1-A3 并预输入 A4 ↔ 连点到强化E → 重击, 交替 |

默认值为用户实机调好的设置(2026-10-19): Q1 到预输入 A4 `3.5s`, A1-A3 并预输入 A4 `0.93s`,
强化E→重击 `0.3s`, 重击 `0.9s`(最初由工坊社区原稿 `安残黑早合轴方案_Type-C_1.0.0/blackbird_type-c.py` 推导)。每项限制在 `0–10s`, 重击为零时跳过。时序键原名带“b站版”, 加载配置时把旧键的值迁到新键。

强化E要打满 A5 才解锁, 锁定时技能图标为灰色, 解锁后点亮(技能框白色占比,
两张实机截图: 锁定 0%, 解锁 17.8%)。RU 的 `available("skill")` 只要有一个白点就算亮, 切人特效和按键反馈会让它
在 0 附近跳, 实测出现过切上场第一帧误判亮、按下后闪暗误判已放; 黑羽改用占比 `>= 0.08` 判亮(取两张截图之间, 非标定值),
用户实机看到: 切回黑羽时强化E图标会闪亮一下, 此时其实放不出。日志(2026-10-17/18): 11 次闪亮都在切人确认后 0.09-0.21 秒开始、0.36 秒前熄灭, 最早的真亮在 0.64 秒; 所以切人确认后 `0.5s` 内的亮读数一律忽略(日志 “in the switch-in flash window; ignored”), 之后第一次读到亮就按, 不再要求连续亮 `0.3s`。“强化E”步骤按识别走:
回场即按 0.1 秒节拍(从上一下开始算, 读图和按键都算在内)连点普攻并盯图标, 不再静等; 亮起立即按一次, 不等放出确认: 81 次实机强化E 全部第一下放出, 等确认(看冷却)平均多花 0.35 秒(0.21-0.54); 按下后隔“强化E到重击间隔”即长按重击。
连点“黑羽回场连点等强化E最长”(程序保护上限, 非游戏数值)仍未亮则跳过这次强化E。E 前叠加的普攻不影响重击, 因为重击只接在强化E之后。
重击只接在强化E之后: 强化E未亮时, 这一段在强化E处结束, 不接重击, 直接交还调度。技能测试模式连点同样时长但不按E, 同样不接重击。

重击松开当刻和 0.1 秒后各补一下普攻预输入 A3(用户: 重击后第一下就是 A3, 离场后在后台打完; 10-19 起改为补两下), 然后照常交还调度, 不锁任何人。黑羽回场时看替补在场多久(从她离场切人确认到开始切回她): 不超过残虹合轴配置(长按 + 普攻)加 0.35 秒调度余量, 且这次回场不是环合入场, 就接着打 A4 -> A5 -> 强化E -> 重击; 否则从 A1 起。大招、环合都远超这个时间, 自然从 A1 起。从 A1 起的那段里强化E 若提前亮, 说明连招其实没断, 当场转强化E -> 重击。Q2 已到期时也先补这两下 A3 普攻再放 Q2(用户: 多 0.1 秒换 A3 伤害)。

安魂曲真技能后约 3.2 秒内游戏切不回安魂曲(用户确认的机制, 日志实测): 这段时间里安魂曲不作切人候选, 开黯星路线暂缓(黑羽普通E 照常放: 环合满着, 冷却早转好), 黯星轮的切人限制放开, 由残虹带头合轴, 普通状态的黑羽上场打残虹合轴时长(长按 + 普攻)的普攻后交还, 两人轮流; 辅助有资源照常出场。解锁后黑羽环合满着上场即切安魂曲开黯星。

只连点普攻的分段(Q1 段与 A1-A3 并预输入 A4 段)都按“普攻从 A1 起”定时长。
实测纯合轴(队友不放大招)时段数会接着上一段(用户推测重击后与 Q1 一样跳过 A1A2), 这些分段会提前打满 A5;
队友放大招后才从 A1 重打。程序不判断是哪种情况, 连点途中每下普攻前都看图标,
提前亮了就当场转强化E → 重击, 下一段按重击之后的阶段走, 不带着亮的E离场。
Q1 段里提前亮了同样处理, 之后从“A1-A3 并预输入 A4”继续。技能测试模式不触发这条。

每次带着预输入的 A4 离场(下一段是 A5 → 强化E → 重击)时, 黑羽通过 planner 的 `reserve_actions` 保留其他队友的 `ULTIMATE` 槽位,
接手的人只合轴不放大招, 免得大招演出把段数打回 A1; 黑羽离开该阶段(打完强化E → 重击、闪避重来、Q2 收尾)时保留自动释放, 队友再放大招。
这对应视频里的“Q1 → A3 预输入 A4 → 残虹合轴 → 回黑羽 A5 E 重击 → 后续角色放大招 → 回黑羽从 A1 起”。

用户实测: 环合入场会打断黑羽的预输入。所以黑羽带着预输入的 A4 离场后(下一段是 A5 → 强化E → 重击), 只允许残虹以普通合轴接手(`round_allows_switch_in` 里除残虹外的队友一律拒绝切入; 残虹不在合轴队里时不限制), 安魂曲的环合(紫 + 蓝 = 黯星)要等黑羽打完 E → 重击; Q1 段打完、还没交棒前就已算作等 A5(阶段要到交棒时才前移; 实机 10-19 同一回合 Q2 → E → Q1 后, 早雾大招的抢占请求趁这个空当切走, A4 断了); 同时黑羽不在场就声明严格回场请求(`FieldClaim.strict`), 残虹合轴(约 1 秒)打完的下一次切人必定回黑羽。回场请求不锁搭档自己的出手; 先前用严格路线实现, 实机两次锁死安魂曲, 已改掉。等 A5 期间黑羽的切入不受黯星轮步骤限制。打完强化E → 重击后没有待续的段数, 由调度自由安排。开局 Q1 同时黯星开轮时, Q1 段预输入 A4 后先交残虹合轴, “切安魂曲触发环合”路线推迟到黑羽打完 A5 → 强化E → 重击那一段之后再发; 期间保留队友大招。真实 planner 验证: 等 A5 时黑羽交棒给残虹且非环合入场, E → 重击后交给安魂曲环合。

黑羽也是主C(用户: 输出 残虹 > 黑羽 > 安魂曲), 开黑羽合轴时她的 Q1 不受“黯星期间不回黑羽”保护期和黯星轮步骤限制: 不在魔女形态且 Q1 就绪时允许切入并声明高优先级回场请求, 入场按正常顺序 普通E(就绪时) → Q1, 普通E 引发的安魂曲环合仍推迟到 A5 → 强化E → 重击之后; “等早雾上增益”这一步: 早雾 Q 已就绪时仍先早雾; 早雾 Q 没好时黑羽不等它(用户: 黑羽大招含 Q1、强化E、Q2 多段, Q1 不吃增益损失小, 合轴优先)。 黑羽魔女合轴期间, 她自己和接手 A4 的残虹都不执行黯星轮中转。黑羽不在魔女形态时(Q2 后没有大招), 残虹改与安魂曲合轴, 不受安魂曲合轴开关影响。 合轴下环合满也照样放普通E(合轴魔女保持很久, Q2 结束时E 早已转好), 非合轴仍按原规则环合满不放E。

合轴时魔女形态只按黑羽在场时间累计(离场暂停, 不含 Q1 演出, 含演出后 RU 记为时停的约 `2.6s`), 累计到 `15 - 黑羽魔女Q2提前量` 秒(默认提前 `2s`, RU 为 `4s`; 15 秒是 RU 值、未实测)时下次回场先放 Q2; 日志 “witch Q2 after X s on field” 记录实际累计。
另有“黑羽魔女打完几轮强化E重击放Q2”(默认 3): 强化E 放出且重击段走完计一轮, 魔女形态开始和结束时清零; 轮数到或站场累计到上述时间, 谁先到就在下次上场放 Q2, 设 0 只按提前量。
若到期发生在以重击收尾的一段里(下一段从 A1 起, 没有预输入), 不切人, 原地放 Q2; 重击后已锁定黯星环合路线时除外。

测试开关“黑羽测试:队友不放大招”(默认关)开启且队内有黑羽副C时, 其他角色大招一律视为未就绪,
用于排查队友大招演出是否打断黑羽普攻段数。

黯星由黑羽环合满时切安魂曲触发(普通 E 无条件加满黑羽环合); 黯星准备轮不提前截断魔女形态, 等 Q2 按轮数/提前量到期后再 E 加满环合切安魂曲。本场还没开过黯星而黑羽 Q1 已就绪时(如安魂曲在场开战), 黑羽先开黯星: 环合满直接、不满先 E, 环合切安魂曲后安魂曲不出手立即切回黑羽 E -> Q1, 每场只试一次。环合入场静默等待默认 `1.3s`,
与残虹一致, 普通切人不触发。
配置按“黑羽合轴设置 / 黑羽合轴时序 / 黑羽副C与黯星协作”分组。
旧的“黑羽合轴普攻时长/长按时长/重击后普攻等待”已退役, 由框架加载时移除。

声音闪避会释放黑羽长按并中止本段合轴, 不继续输入旧尾段, 下一段从 A1-A3 重新开始;
手动停止或异常也会释放长按。黯星保护窗口内允许魔女形态的黑羽回场合轴,
首轮黑羽自身资源流程完成后, 这次入场不重放普通 Q/E、不重开或延长窗口。
开局由环合提前开启黯星不代表黑羽已经执行 Q/E:
黑羽可先中转到早雾, 早雾 Q 后再由黑羽执行配置的 Q/E 流程,
随后交给主C。主C大招尚未就绪也不跳过首轮早雾增益准备, 原准备超时上限保留。
早雾的攒能预算只从她实际执行攒能动作开始, 前置环合、中转和 G 等待不消耗该预算;
已经就绪的 Q 先执行, 不需要先进入攒能动作。该计时随战斗内队伍重载保留。
黑羽 Q/E 的执行许可也检查蓄焰和早雾准备阶段, 入场优先动作不能绕过这些条件;
攒能超时或总准备超时后仍按原有有界回退放行。
安魂曲环合中转从切人确认时刻计算 G 输入目标, 提前识别并在接近目标前刷新一次,
只等待剩余时间后尝试按 G, 不把识别或 planner 规划串行叠加到配置的入场时长之后。
这一段仍处理手动停止、暂停和声音闪避, 短暂跳过重复目标扫描;
角色变化/死亡/动画/队伍画面失效时不输入, 识别结果过旧时先刷新。
G 关闭或图标未就绪时保留入场等待, 按后图标确认和最多三次补按不变。
日志记录目标时刻的超时量; 1.3 秒是默认配置目标, 不保证游戏接受输入的精确时刻。
队内没有存活安魂曲时不启动依赖她的黯星准备, 黑羽和残虹可独立合轴。
早雾增益步判断早雾 Q 是否已就绪时, 本场读到过就绪且之后早雾没放过 Q 就仍算就绪:
实机里她的下场大招图标常在 0.62-0.68 间浮动(阈值 0.7), 单次漏判会让黑羽抢先开大。

旧配置或导入预设中的“实战启用合轴”会迁移到安魂曲、残虹两个开关,
已有独立选择优先保留, 黑羽仍需手动开启。
原“合轴按键测试”仍是安魂曲/残虹的独立按键测试, 不驱动三人实战调度。

## 行为摘要

- 切人评分与普通 entry 执行分离。
- 评分使用 `actions` 中最高分 ready action，再叠加 `FieldClaim`、request 和站场偏好分。
- 当前角色普通入场执行由 `entry` 控制；未写 entry 时按 `actions` 顺序执行。
- `priority_ready=False` 只降低切人吸引力，不是硬阻止。
- `can_execute=False` 是硬阻止；被阻止的 entry action 会得到失败 result，不会真实执行。
- strict route、expected entry、active request 优先于普通 entry flow。
- `ActionResult.tags` 不控制 entry flow。
