# Combat Planner 开发指南

角色负责描述自己的动作与出招流程, Planner 负责选择切入目标和执行协作路线。
内置角色示例见 [src/char](https://github.com/BnanZ0/ok-nte/tree/main/src/char)。
角色只从 `src.combat.planner` 导入公开 API, 不操作 Planner 内部状态。

## 最简单的角色

```python
from src.char.BaseChar import BaseChar
from src.combat.planner import Planner, RoleProfile


class ExampleChar(BaseChar):
    def describe_role(self):
        return RoleProfile(role=Planner.Role.SUB_DPS, max_field_time=1.5)

    def combat_plan(self):
        plan = self.plan()
        self.register_ultimate(plan)
        self.register_skill(plan)
        return plan
```

效果: 普通入场按注册顺序尝试 Q、E。没有成功的已注册动作且协作允许时, Planner 可用普攻站场兜底。
`max_field_time=0` 关闭该兜底; 它不限制角色自己编写的爆发循环时长。
切人评分取角色当前最高分的可用动作, 不累加全部动作, 也不决定入场后的动作顺序。

`RoleProfile` 的常用设置:

| 字段 | 效果 |
| --- | --- |
| `role` | 队伍定位: `Planner.Role.MAIN_DPS`、`SUB_DPS` 或 `SUPPORT`, 默认 `SUB_DPS`。 |
| `field_preference` | 普通切人时的站场倾向。默认根据 role 推导; 可显式指定 `Planner.FieldPreference.SETUP_ONLY` 等偏好。 |
| `max_field_time` | 内建普攻兜底的站场预算, 默认 1.5 秒。 |
| `combat_start_priority` | 大于 0 时参与开战首切, 数值高者优先; 不影响普通切人评分。 |

## 自己控制出招顺序和参数

设置 `plan.entry` 后, 普通入场执行这个无参方法。直接调用原角色方法, 保留原生参数提示和返回值:

```python
def combat_plan(self):
    plan = self.plan()
    self.register_skill(plan)
    self.register_ultimate(plan)
    plan.entry = self.perform_entry
    return plan


def perform_entry(self):
    if self.click_skill(down_time=0.3, post_sleep=0.2):
        self.click_ultimate(send_click=False)
    if self.skill_available():
        self.click_skill()
```

每次调用都是新的尝试, 会重新检查注册的执行条件和 Reserve; Q/E helper 还提供冷却检查。
没有入场去重或动作次数上限,
也不会回放路线此前执行过的结果。普通 E 使用原方法的默认按键时长 0.05 秒;
角色可覆盖自己的默认参数。

普通函数按 Python 语义运行: 请求不会强制让 entry 返回, 后续注册动作仍受 Planner 限制。
即使后续动作被阻止并返回 False, 普通赋值、等待和辅助方法也不会因此自动停止。
希望提前结束时自行写 `return`。

## 注册动作

`register_skill(plan)`、`register_ultimate(plan)` 和 `register_arc(plan)` 分别登记
`click_skill`、`click_ultimate`、`click_arc`, 返回值都是 `None`。
Q/E helper 提供槽位、默认标签和冷却检查; Support 的 Q/E 还会带 `SUPPORT` 标签。
`register_arc()` 默认不因弧盘主动切人。是否由 Planner 接管弧盘仍由角色显式设置
`self.planner_handles_arc = True`, 注册不会修改这个开关; 未接管时默认入口仍可能额外释放一次弧盘。

自定义或复合动作使用普通方法:

```python
def combat_plan(self):
    plan = self.plan()
    plan.register(
        self.perform_burst,
        slot=Planner.ActionSlot.CUSTOM,
        tags={Planner.ActionTag.DAMAGE},
        reason="burst available",
    )
    plan.entry = self.perform_entry
    return plan


def perform_entry(self):
    self.perform_burst(duration=0.8)


def perform_burst(self, duration: float = 0.5) -> bool:
    self.continues_normal_attack(duration)
    return True
```

注册选项同样可传给 Q/E/弧盘 helper, 但 helper 的 slot 已由其动作种类确定:

| 选项 | 用途 |
| --- | --- |
| `name` / `reason` | 动作名称、日志和切人理由; 通常无需指定 name。 |
| `tags` / `add_tags` | tags 替换默认标签, add_tags 追加标签。标签用于评分和协作筛选。 |
| `can_execute` | 无参硬条件, 返回 False 就不执行。通过 `self.combat_context` 查询协作状态。 |
| `priority_ready` | 无参评分条件, 返回 False 只取消该动作的切人评分资格, 不禁止执行。 |
| `slot` | `plan.register()` 的协作槽位, 可传 `Planner.ActionSlot` 枚举或非空自定义槽位字符串(需要与普通槽位区分开做保留或路线筛选时使用)。 |

`plan.register()` 不根据方法名推断 slot、tags 或冷却条件。常用标签有 `SKILL_ACTION`、
`ULTIMATE_ACTION`、`SUPPORT`、`TEAM_BUFF`、`HIGH_PRIORITY` 和 `DAMAGE`。
`SKILL_ACTION`、`ULTIMATE_ACTION` 已有技能输出评分, 不必额外叠加 DAMAGE。

同一计划内每个方法只注册一次, 同一 slot 可以注册多个不同方法。
例如完整 E 连招和单次 E 都可属于 SKILL; slot 路线按注册顺序选首个可执行动作。
若二者都注册, 连招内部的单次 E 也会检查许可并记账; 若只注册连招, 整个连招作为一个动作。
直接调用未注册的辅助方法仍走普通 Python 路径, 不会自动参与评分或记账。
首次注册前保存的旧方法引用也不会自动变成受管调用; 使用角色当前方法调用即可参与 Planner。

动作应返回 `True`、`False`、`None` 或 `ActionResult`。False 表示失败, True 和 None 表示成功,
ActionResult 按自身 success 判断; 未写 return 也算正常完成。注册方法直接调用时保留其原返回值,
被阻止时返回 False。需要用返回值写布尔分支时, 请显式返回 True/False。
内部动作失败不会自动传给组合函数; 需要时判断内部结果并 return False。
参数只写在方法调用处; 默认目录和方法路线都不额外传参, 因此所需参数应有默认值。
需要不同默认参数或许可的两种技能形态时, 可分别写成两个有意义的方法注册, 参考 Akane。

## 发布队友路线

以下代码放在 entry 或动作方法中, a、b 是已找到的队友:

```python
self.combat_context.request_route(
    [
        Planner.Route.optional(a.click_ultimate),
        Planner.Route.action(a, slot=Planner.ActionSlot.SKILL),
        Planner.Route.reaction(a, b, optional=True),
        b,
    ],
    reason="team setup",
    timeout=8,
)
```

这条路线依次尝试 A 的可选 Q、指定 E、A → B 的可选反应, 再让 B 执行一轮普通 entry。
传角色对象表示完整一轮出招, 不表示仅切入。

| 步骤 | 效果 |
| --- | --- |
| `a.click_skill` | 切到 A 后按默认参数调用方法; 不要求注册, 已注册时沿用登记信息。 |
| `Planner.Route.optional(a.click_skill)` | 指定方法不可用或返回 False 时跳过。 |
| `Planner.Route.action(a, slot=..., tags=..., optional=False)` | 从 A 的动作中按 slot/tag 选择。至少提供一种筛选; 同时提供时两者都要满足, tags 内命中任意一个即可。 |
| `Planner.Route.reaction(a, b, optional=False)` | 从 A 触发对 B 的反应, 等待实际确认。A 不在场时先切入 A。 |
| `a` | 执行 A 的完整普通 entry。 |

`action`、`reaction` 默认都是必需步骤。必需动作不可用时短暂普攻等待, 等待普攻不完成该步骤;
返回 False 时停在该步, 下次调度重试。可选步骤不可用或失败时跳过整步;
不会因为首个候选执行失败, 就在本次尝试其他候选。route 不读取 priority_ready。
参数不匹配、条件函数或方法抛异常等程序错误不会被 optional 吞掉。

方法步骤可以直接使用未注册的组合函数, 函数内照常写条件和循环, 并返回执行结果。
它仅作为路线步骤记账, 不加入普通动作目录或评分, 不自动安装方法包装。
未注册方法没有 slot、tags 和额外执行条件; 需要这些能力时再注册。
其内部调用已注册动作时, 仍检查那些动作自身的执行条件和 Reserve。
方法与已注册动作使用同一结果规则: 正常结束且未返回 False 时完成步骤,
返回 ActionResult 时按其 success 判断。

可选反应在来源 A 实际在场后检查资源和元素配对。不足时跳过;
确认切入 B 却未确认反应时, 可选则跳过, 必需则重试。
死亡目标可由可选步骤跳过, 必需步骤则结束为失败。
路线完成后继续最后在场角色的普通 entry, 并遵守其他未完成协作请求和 Reserve。

新路线在当前 entry 返回后启用, 不打断发布者的后续代码, 也不会被当前 entry 的动作提前完成:

```python
self.combat_context.request_route(teammate.click_skill)
self.skill_done = True
self.click_ultimate()  # 满足自身条件和 Reserve 时正常尝试。
# 希望马上结束当前 entry 时, 在这里 return。
```

已生效的旧路线要等当前 entry 结束后才被新路线替换。多次发布时后发布的路线替换前面的路线;
等待启用不会延长其期限。`timeout` 与 `until=无参条件` 二选一, 不指定则没有该期限限制。
`return_to_source=True` 让路线完成后优先切回发布者, 不打断其他角色出招。
发布者登场即结束返场诉求, 不要求释放技能。

## 保留动作和窗口

只想让队友保留 E 时, 发布 Reserve。它不负责切人, 也不推进路线:

```python
context = self.combat_context
context.reserve_actions(
    [Planner.Reserve.action(teammate, slot=Planner.ActionSlot.SKILL)],
    until=self.is_record_expire,
    reason="hold teammate E",
)
```

保留用于队友, 不限制发布者自己。它按角色对象和 slot 匹配, 限制该队友该槽位的所有动作;
当前路线明确要求的动作可以消费保留。
`until` 必填, 使用无参条件或 `Planner.NEVER_EXPIRES`。永久保留持续到 reset, 不接受 on_finish。
多个槽位写多个 `Planner.Reserve.action(...)`。

需要“路线完成后仍保留技能, 到窗口结束才释放”时使用窗口:

```python
timer = self.clock.timer(timeout=6)
window = self.combat_context.open_window(until=timer.expired, reason="team record window")
window.reserve_actions(
    [Planner.Reserve.action(teammate, slot=Planner.ActionSlot.ULTIMATE)]
)
route = window.request_route(
    [Planner.Route.action(teammate, slot=Planner.ActionSlot.SKILL, optional=True)]
)
self.record_window = window
```

子路线完成或失败不关闭窗口; 窗口到期结束尚未完成的子路线和保留。
窗口可保存在角色上, 在后续 entry 中继续使用, 不必重新传入 context。
到期后追加非空请求会报错。需要多阶段协作时, 在子路线的完成回调中通过仍有效的窗口发布下一条路线。

## 入场诉求和其他协作

在 combat_plan 中用 `plan.add(FieldClaim.high(reason="burst window"))` 提高角色回场意愿。
low、normal、high、critical 是普通评分档位; `FieldClaim.strict(reason="return now")`
要求下一次调度优先切入该角色,
但已生效的严格路线优先。claim 不打断正在运行的 entry, 多个 claim 也不叠加评分。
普通 claim 可加 `expected_entry=ExpectedEntry(slot=Planner.ActionSlot.ULTIMATE)` 优先尝试 Q;
strict claim 切入后仍走普通 entry。

| 请求 | 用途 |
| --- | --- |
| `context.request_switch(teammate)` | 下一次普通调度优先切给指定角色, 不指定动作。 |
| `context.request_role(Planner.Role.SUPPORT)` | 选择辅助定位的角色; 多人匹配时按普通评分选择。 |
| `context.request_tags({Planner.ActionTag.SUPPORT}, count=2)` | 请求两个不同队友各完成一次支援类动作; 每个角色最多计一次, 默认排除发布者。 |

`request_role` 匹配角色定位, `request_tags` 匹配动作标签。tag 请求可用
`avoid_source=False` 包含发布者, 可用 return_to_source 请求完成后返场。
这些请求与 route 都支持 until 和 on_finish; 它们不采用新 route 的延迟启用规则。

随队伍长期生效的策略写在无参 `combat_policies()` 中, Planner reset 时会调用它。
临时请求放在 entry、动作或生命周期回调中。combat_plan、评分条件、describe_role、
switch_in_guard 和到期条件只做查询, 不发布请求或发送输入。

目标角色可用无 context 参数的 guard 延迟普通切入:

```python
def switch_in_guard(self, from_char, has_intro):
    return SwitchInGuard.delay_until_ready(
        condition=self.skill_available,
        timeout=1.5,
        reason="wait for entry state",
    )
```

从 `src.combat.planner` 导入 `FieldClaim`、`ExpectedEntry`、`SwitchInGuard` 等所需类型。
guard 条件满足或超时都会继续切人; strict route 和 strict claim 跳过该等待。

## 查询状态与处理完成

`self.combat_context` 在当前队伍运行周期内稳定可读。reset 后应重新使用角色上的 context,
旧 context 和窗口不能再发布请求。

- `has_active_request()`: 查询协作请求, 包括已提交但等待启用的 route; 不包含窗口本身、纯保留或纯切人请求。
- `has_strict_route()`: 只报告已经启用的严格路线。
- `strict_route_wants_action(char, slot=..., tags=...)`: 当前路线是否正在要求该动作。
- `is_slot_available(char, slot=...)`: 查询 slot 保留限制, 不包含冷却和 can_execute 检查。

这些查询读取已提交状态, 不触发执行或清理, 也不是 entry 必须立即返回的指令。
请求通常返回 handle; 空路线或空保留返回 None。可订阅无参回调:

```python
if route is not None:
    route.on_fulfilled(self.on_route_complete)
    route.on_failed(self.on_route_failed)
    route.on_expired(self.on_route_expired)
```

上述回调是角色自己定义的方法。`on_finish` 响应首次完成、失败或到期, 不重复调用。
可用 `is_pending`、`is_fulfilled`、`is_failed`、`is_expired`、`is_closed` 查询状态;
`when.fulfilled`、`failed`、`expired`、`closed`、`any` 可直接作为其他请求的 until 条件。
closed 表示请求不再影响调度, 与成功、失败、到期分开; 请求回场时可能已经 fulfilled 但尚未 closed。
需要持续窗口语义时使用 open_window, 不依靠已完成路线的到期回调维持保留。
回调可以继续发布请求; 单个回调异常不会丢弃同批其余通知, 处理后异常会向任务上抛。

## 计时与外置代码兼容

长动作使用 `self.clock.timer(timeout=...)` 和 `expired()` 控制时长, 需要时调用 check_combat。
`self.clock.now()` 返回统一单调时间, 不使用 time.time/monotonic/perf_counter。
首次登场逻辑可用 `self.is_first_engage()` 或全场只消费一次的 `self.consume_first_engage()`。
详见[运行期时钟约定](../../runtime_clock.md)。

旧 `ActionIntent`、`FollowupStep`、`ActionReservation`、`click_*_action`、`planner_action` 及带 context 的旧 hook
仍由兼容层支持, 已标记 deprecated, 仅供尚未迁移的外置代码使用。
旧动作声明仍保留 None 算失败的原语义。新角色按本文的方法注册与直接调用编写。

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
黑羽带着预输入离场、接手的残虹下一步就是合轴重击时(`src/lw/early_heavy.py`), 按下切人键 `0.35s` 后就按住左键, 不等认出残虹上场:
战报实测(2026-12-25/26, 133 次切人)约 `0.4s` 之前按住时, 残虹第一下普攻后直接出重击, 晚了会多打第二下普攻, 重击晚约 `0.5s`; 而认出切人成功要 `0.40-0.47s`。
重击时长从按下时算起, 不变短。`0.65s` 仍没认出、声音闪避、残虹改放大招、换目标、换队或战斗结束时松开, 上场后按原流程重新按。

残虹黄E打断合轴时, “合轴强化E每条血只放一次”(默认开, `src/lw/boss_break.py`)按 Boss 血条决定放不放(用户 2026-12-26: 每条血第一个黄E直接打进倾陷, 之后的不行, 还会丢掉重击后的预输入普攻):
黄E确认放出后看白条: 只要白条在往上涨(平时挨打只降不涨), 或瞬间清空, 即算打进倾陷, 这条血的合轴不再放; 白条几秒后仍过半或 25 秒内没涨过, 算没打进, 下次亮了再放; 红条掉下去后又回满(换阶段或新 Boss)重新允许。
只用流程里已有的画面, 不额外截图。看不到 Boss 血条时照放; 开局黄E和闪避后的黄E不受限制; 早雾第二次大招后的黄E同样每条血只放一次(实战 06:40:53: 它抢在达芙蒂尔挂洞察前把白条打空)。
残虹技能冷却时图标也会变黄并盖住数字(用户 2026-12-26 发现, 日志里这种时候按 73 次一次没放出来), 所以按变黄前读到的冷却数字往下减, 没好就当没亮; 没读到过数字时仍只看图标。开局、闪避后同样适用。

通用配置“切人诊断截图(黑羽魔女)”开启时, 切出/切入黑羽魔女形态的切人会在等待确认期间每 0.1 秒存一帧截图(最多 3 秒), 确认后再存 0.6 秒, 由后台线程写到 screenshots/switch_diag, 供人工判断游戏实际是否切人。 魔女形态的每段站场(Q1 段、A1-A4 段、回场等强化E)也每 0.1 秒存一帧(最多 6 秒)。战斗线程只复制画面, 不为诊断做任何识别(原先每帧识别头像约 0.04 秒, 拖慢切人、打断合轴), 需要读数时事后从图片算。

黑羽合轴只在魔女形态(开大 Q1 后)里进行: 魔女形态离场暂停, 合轴把它拆成多段短站场,
每段排好后续攻击就交还调度, 不再站场平A到强化E才离场。未开大时黑羽只按资源/环合出场,
不参与无资源接棒。打法按 b站视频(原先的社区版方案已删除), 各段进度跨切人保留:

Q1 跳过 A1/A2, 之后第一下普攻即 A3。 配置的连点截止时间早于 Q1 演出结束(约 3.3 秒)时仍至少点 1 下, 否则不触发 A3、游戏不放行切人。合轴时 Q1 动画结束后不再执行 RU 的 2.6 秒连点,
改由 Q1 段接管(冻结记账仍按 RU 的 2.6 秒)。这一段不看强化E图标, 到点就离场: 这段最多打到 A3, 强化E不可能亮(实机 2026-12-26 两次在大招时停里误判亮, 其中一次干等 4 秒, 整轮合轴、强化E和重击都丢了):

| 站场 | 动作 |
| --- | --- |
| Q1 那次 | 连点打出 A3, 在 A3 打中时预输入 A4 离场(按 Q1 起 `6.0s`) |
| 下一次 | 连点(A5)到强化E亮起 → 强化E → 重击离场 |
| 之后 | A1-A3 并预输入 A4 ↔ 连点到强化E → 重击, 交替 |

默认值为用户实机调好的设置(Q1 到预输入 A4、A1-A3 并预输入 A4 于 2026-12-26 按战报重调, 其余 2026-10-19): Q1 到预输入 A4 `6.0s`, A1-A3 并预输入 A4 `1.6s`,
强化E→重击 `0.3s`, 重击 `0.9s`(最初由工坊社区原稿 `安残黑早合轴方案_Type-C_1.0.0/blackbird_type-c.py` 推导)。每项限制在 `0–10s`, 重击为零时跳过。时序键原名带“b站版”, 加载配置时把旧键的值迁到新键。

强化E要打满 A5 才解锁, 锁定时技能图标为灰色, 解锁后点亮(技能框白色占比,
两张实机截图: 锁定 0%, 解锁 17.8%)。RU 的 `available("skill")` 只要有一个白点就算亮, 切人特效和按键反馈会让它
在 0 附近跳, 实测出现过切上场第一帧误判亮、按下后闪暗误判已放; 黑羽改用占比 `>= 0.08` 判亮(取两张截图之间, 非标定值),
用户实机看到: 切回黑羽时强化E图标会闪亮一下, 此时其实放不出。日志(2026-10-17/18): 11 次闪亮都在切人确认后 0.09-0.21 秒开始、0.36 秒前熄灭, 最早的真亮在 0.64 秒; 所以切人确认后 `0.5s` 内的亮读数一律忽略(日志 “in the switch-in flash window; ignored”), 之后第一次读到亮就按, 不再要求连续亮 `0.3s`。“强化E”步骤按识别走:
回场即按 0.1 秒节拍(从上一下开始算, 读图和按键都算在内)连点普攻并盯图标, 不再静等; 亮起立即按一次, 不等放出确认: 81 次实机强化E 全部第一下放出, 等确认(看冷却)平均多花 0.35 秒(0.21-0.54); 按下后隔“强化E到重击间隔”即长按重击。
连点“黑羽回场连点等强化E最长”(程序保护上限, 非游戏数值)仍未亮则跳过这次强化E。E 前叠加的普攻不影响重击, 因为重击只接在强化E之后。
重击只接在强化E之后: 强化E未亮时, 这一段在强化E处结束, 不接重击, 直接交还调度。技能测试模式连点同样时长但不按E, 同样不接重击。

重击松开当刻和 0.1 秒后各补一下普攻预输入 A3(用户: 重击后第一下就是 A3, 离场后在后台打完; 10-19 起改为补两下), 然后照常交还调度, 不锁任何人。黑羽回场时看替补在场多久(从她离场切人确认到开始切回她): 不超过残虹合轴配置(长按 + 普攻)加 0.35 秒调度余量, 且这次回场不是环合入场, 就接着打 A4 -> A5 -> 强化E -> 重击; 否则从 A1 起。大招、环合都远超这个时间, 自然从 A1 起。从 A1 起的那段里强化E 若提前亮, 说明连招其实没断, 当场转强化E -> 重击。Q2 已到期时也先补这两下 A3 普攻再放 Q2(用户: 多 0.1 秒换 A3 伤害)。

安魂曲真技能后约 3.2 秒内游戏切不回安魂曲(用户确认的机制, 日志实测): 这段时间里安魂曲不作切人候选, 开黯星路线暂缓(黑羽普通E 照常放: 环合满着, 冷却早转好), 大招准备的切人限制放开, 由残虹带头合轴, 普通状态的黑羽上场打残虹合轴时长(长按 + 普攻)的普攻后交还, 两人轮流; 辅助有资源照常出场。解锁后黑羽环合满着上场即切安魂曲开黯星。

只连点普攻的分段(Q1 段与 A1-A3 并预输入 A4 段)都按“普攻从 A1 起”定时长。
实测纯合轴(队友不放大招)时段数会接着上一段(用户推测重击后与 Q1 一样跳过 A1A2), 这些分段会提前打满 A5;
队友放大招后才从 A1 重打。程序不判断是哪种情况, 连点途中每下普攻前都看图标,
提前亮了就当场转强化E → 重击, 下一段按重击之后的阶段走, 不带着亮的E离场。
Q1 段里提前亮了同样处理, 之后从“A1-A3 并预输入 A4”继续。技能测试模式不触发这条。

每次带着预输入的 A4 离场(下一段是 A5 → 强化E → 重击)时, 黑羽通过 planner 的 `reserve_actions` 保留其他队友的 `ULTIMATE` 槽位,
接手的人只合轴不放大招, 免得大招演出把段数打回 A1; 黑羽离开该阶段(打完强化E → 重击、闪避重来、Q2 收尾)时保留自动释放, 队友再放大招。
这对应视频里的“Q1 → A3 预输入 A4 → 残虹合轴 → 回黑羽 A5 E 重击 → 后续角色放大招 → 回黑羽从 A1 起”。

用户实测: 环合入场会打断黑羽的预输入。所以黑羽带着预输入的 A4 离场后(下一段是 A5 → 强化E → 重击), 只允许残虹以普通合轴接手(`setup_allows_switch_in` 里除残虹外的队友一律拒绝切入; 残虹不在合轴队里时不限制), 安魂曲的环合(紫 + 蓝 = 黯星)要等黑羽打完 E → 重击; Q1 段打完、还没交棒前就已算作等 A5(阶段要到交棒时才前移; 实机 10-19 同一回合 Q2 → E → Q1 后, 早雾大招的抢占请求趁这个空当切走, A4 断了); 同时黑羽不在场就声明严格回场请求(`FieldClaim.strict`), 残虹合轴(约 1 秒)打完的下一次切人必定回黑羽。回场请求不锁搭档自己的出手; 先前用严格路线实现, 实机两次锁死安魂曲, 已改掉。等 A5 期间黑羽的切入不受大招准备步骤限制。打完强化E → 重击后没有待续的段数, 由调度自由安排。开局 Q1 同时大招准备开始时, Q1 段预输入 A4 后先交残虹合轴, “切安魂曲触发环合”路线推迟到黑羽打完 A5 → 强化E → 重击那一段之后再发; 期间保留队友大招。真实 planner 验证: 等 A5 时黑羽交棒给残虹且非环合入场, E → 重击后交给安魂曲环合。

黑羽也是主C(用户: 输出 残虹 > 黑羽 > 安魂曲), 开黑羽合轴时她的 Q1 不受“黯星期间不回黑羽”保护期和大招准备步骤限制: 不在魔女形态且 Q1 就绪时允许切入并声明高优先级回场请求, 入场按正常顺序 普通E(就绪时) → Q1, 普通E 引发的安魂曲环合仍推迟到 A5 → 强化E → 重击之后; “等早雾上增益”这一步: 早雾 Q 已就绪时仍先早雾; 早雾 Q 没好时黑羽不等它(用户: 黑羽大招含 Q1、强化E、Q2 多段, Q1 不吃增益损失小, 合轴优先)。 黑羽魔女合轴期间, 她自己和接手 A4 的残虹都不执行大招准备中转。黑羽不在魔女形态时(Q2 后没有大招), 残虹改与安魂曲合轴, 不受安魂曲合轴开关影响。 合轴下环合满也照样放普通E(合轴魔女保持很久, Q2 结束时E 早已转好), 非合轴仍按原规则环合满不放E。

合轴时魔女形态只按黑羽在场时间累计(离场暂停, 不含 Q1 演出, 含演出后 RU 记为时停的约 `2.6s`), 累计到 `15 - 黑羽魔女Q2提前量` 秒(默认提前 `3s`, RU 为 `4s`; 15 秒是 RU 值、未实测)时下次回场先放 Q2; 日志 “witch Q2 after X s on field” 记录实际累计。
另有“黑羽魔女打完几轮强化E重击放Q2”(默认 3): 强化E 放出且重击段走完计一轮, 魔女形态开始和结束时清零; 轮数到或站场累计到上述时间, 谁先到就在下次上场放 Q2, 设 0 只按提前量。
若到期发生在以重击收尾的一段里(下一段从 A1 起, 没有预输入), 不切人, 原地放 Q2; 重击后已锁定黯星环合路线时除外。
早雾大招就绪时也除外(用户 2026-12-26: 早雾大招好了就先开, 只有黑羽合轴打到一半才等): 重击后, Q2 后, E 后各看一次早雾大招, 好了就结束黑羽这一回合, 早雾开完大再回来接着放 Q2 / E / Q1; 没好不等。残虹大招同时就绪时, 早雾增益已过就先早雾, 增益还在则残虹先。

开局之后, 残虹大招一就绪全队就为它服务(用户 2026-12-26): 他去拿蓄焰已经是开大的一部分, 按大招的严格请求上场(`flame_is_for_ultimate`), 不再按“单纯拿蓄焰”排在队友后面。环合切达芙蒂尔拿到蓄焰时, 黑羽已预输入的 A4 连段即断, 当场清掉“回场接 A5”(不论环合是上场时就满还是合轴途中才满), 拿到就直接切回残虹开大。能排在他前面的只有: 黑羽已预输入的 A4; 早雾增益已过且她大招就绪; 黑羽不在魔女形态且 Q1 就绪(时停不耗游戏时间, E 就绪时照常先 E 再 Q1); boss 快倾陷时的达芙蒂尔大招。其余时候达芙蒂尔不为自己的大招抢在他前面, 黑羽的 Q2 等他开完; 但已经上场的角色就绪的技能照放, 不留到下次再切一趟; 黑羽魔女形态本身就给他加成, Q2 会提前结束它。残虹场下大招图标读到过一次就绪就一直算就绪, 到他放出大招或上场后自己图标没亮为止。

达芙蒂尔大招给 boss 挂 45 秒“洞察”, 期间进入倾陷会额外吃一次她的倾陷伤害(战报原文), 所以必须在倾陷前开: 白条在往下掉且剩 30% 以内时严格请求上场, 先于早雾和残虹的大招(切到她约 0.7 秒后挂上, 大招自己再打掉约 7% 白条, 只剩几个百分点也值得切); 白条在往下掉但还高时按普通高优先级上场, 残虹大招就绪则让他先; 刚倾陷, 白条回涨时留着不放(45 秒撑不到下次倾陷)。读不到白条时不限制。白条剩 30% 以内时她排在所有人前面, 包括黑羽已预输入的 A4(A4 照样在场下打出, 她放完后黑羽从 A1 重新起手, 强化E 提前亮了照放)。她在场而大招只差一点(大招图标外圈能量 95% 以上, `src/lw/ultimate_energy.py`)且白条在往下掉时, 留场平A最多 1.3 秒攒满再开; 残虹大招已就绪时, 只有白条剩 30% 以内才留。

测试开关“黑羽测试:队友不放大招”(默认关)开启且队内有黑羽副C时, 其他角色大招一律视为未就绪,
用于排查队友大招演出是否打断黑羽普攻段数。

黯星由黑羽环合满时切安魂曲触发(普通 E 无条件加满黑羽环合); 黯星准备轮不提前截断魔女形态, 等 Q2 按轮数/提前量到期后再 E 加满环合切安魂曲。本场还没开过黯星而黑羽 Q1 已就绪时(如安魂曲在场开战), 黑羽先开黯星: 环合满直接、不满先 E, 环合切安魂曲后安魂曲不出手立即切回黑羽 E -> Q1, 每场只试一次。环合入场静默等待默认 `1.3s`,
与残虹一致, 普通切人不触发。
配置按“黑羽合轴设置 / 黑羽合轴时序 / 黑羽副C与黯星协作”分组。
旧的“黑羽合轴普攻时长/长按时长/重击后普攻等待”已退役, 由框架加载时移除。

声音闪避会释放黑羽长按并中止本段合轴, 不继续输入旧尾段, 下一段从 A1-A3 重新开始;
手动停止或异常也会释放长按。黯星保护窗口内允许魔女形态的黑羽回场合轴,
首轮黑羽自身资源流程完成后, 这次入场不重放普通 Q/E、不重开或延长窗口。
“开局黑羽先开大再残虹大招”(默认关, `opening_q1_goes_first`; 用户 2026-12-26 对比战报后选定: 两种顺序去掉暴击运气后基本打平, 残虹先开大每秒期望略高)决定开局这一次谁先开大: 开=早雾大招 → 黑羽 Q1 → 残虹大招; 关=早雾大招 → 残虹大招, 黑羽 Q1 按原来的调度排在后面。后续轮次不受影响。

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
