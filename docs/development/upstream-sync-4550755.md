# 上游同步账本: 4550755

## 状态

**待完成 (`open`)。** 本账本覆盖从 `U=4550755` 同步的范围。合并前建立, 合并后补记 `M`、审计结论和验证证据。

## 范围与溯源

| 字段 | 值 |
| --- | --- |
| 合并基点 `B` | `775e2bcfd7d54ea7d65576fd5a19abec2106db01` |
| 本地父提交 `L` | `4c071d854d6c270a38e901d126ec83049e6a569e` |
| 上游父提交 `U` | `45507550a7eff2dfeaab3bf584367cf5bfdf23a4` |
| 合并结果 `M` | `e443d62d` |
| 审计命令 | `.\\.venv\\Scripts\\python.exe tools\\audit_merge_provenance.py <M>` |
| 审计结果 | 本地独有路径: 123 条原样保留, 76 条被合并改写 (均为适配 RU 新接口, 见下文), 5 条被移除 (见实现决策 D-01..D-04); "上游未改而本地改动丢失" 为 0 |
| 同步状态 | `open` |

上游范围 (288 个提交, v1.4.x -> v1.5.9): ok-script 2.0.4 -> 3.0.27b2, OCR 换 onnxocr-ppocrv6;
任务移入 `src/tasks/onetime/` 与 `src/tasks/debug/`; `ok_templates` 子模块改为直接纳入文件,
COCO JSON 模板改为文件夹模板; 用户数据集中到 `user_data`; 新增渔获大作战、轨外之境
(`TracklessRealmTask`)、自动倒带投币、自动商店兑换、周本、世界 BOSS 识别、排球自动追球;
日常单独执行与失败原因; 异象追猎改为动态素材匹配; 浏览器云游戏启动与音频路由。

## 择优取舍决策 (用户 2026-12-15 确认按此合并)

| 编号 | 功能 | 取舍 |
| --- | --- | --- |
| S-01 | 轨外之境 | 以 LW `AbyssTask`/`abyss_ext` 为主体 (不满星重打、半场重启、挑战失败继续、覆盖成绩按星数取舍、LW 战斗); 移植 RU 的预设编队与头像核验、找不到乘务员时走路线图、路线/起始站/连打站数配置; 不注册 RU `TracklessRealmTask`; 任务改名"轨外之境" |
| S-02 | 渔获大作战 | 保留 LW `FishCatchingTask`, 改名"渔获大作战", 归入"活动"分组; 不注册 RU `FishFrenzyTask` |
| S-03 | 九百九十九夜 | 逻辑保留 LW 扩展; 说明排版、分组、图标、基类接口跟 RU |
| S-04 | 噗卡乐园飞镖 | 用 RU 版本 |
| S-05 | 捉迷藏、炭团守蛋糕 | 保留, 归入"活动"分组 |
| S-06 | 排球 | 时机、让队友接、周赛保留 LW; RU 自动追球作为可选项并入, 需实机验证 |
| S-07 | 日常 | 存盘续跑、今天无需执行、重试失败项保留 LW; RU 单独执行、失败原因展示并入 |
| S-08 | 家具/喷泉/影院/追猎 | 以 RU 新实现为底稿逐项重新表达 LW 行为 |

## 合并前行为验收清单

| 编号 | LW 行为 | 触发条件与输入 | 预期结果或时序 | 必须保留的状态与副作用 | 自动回归 | 真实窗口场景 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B-01 | LW 战斗 (安魂曲/残虹/黑羽/达芙蒂尔/娜娜莉) 与 planner | 入战、切人、技能、终结技、严格路线 | RU 新 planner/战斗检测契约下 LW 角色逻辑可达且行为不变 | 不重复输入、不丢切人、等待用平A、不访问 planner 私有状态 | 战斗/planner/角色测试 (通过) | 一场完整实战 | 待实机 |
| B-02 | 声音触发与音频 | 后台游戏输出提示音; RU 新增浏览器音频路由 | 闪避/反击照常触发, 捕获可重启 | 不注入、不粘键 | 声音捕获测试 | 有提示音时冒烟 | 待验证 |
| B-03 | 日常存盘续跑/今天无需执行/重试失败项 | 重启程序后开始或重试 | 规则同 `src/lw/daily_progress.py` 与 `daily_skip.py` | 进度文件位置随 RU `user_data` 迁移后仍可读 | 日常测试 | 一次日常 | 待验证 |
| B-04 | 日常子任务 LW 修复 (礼物补发、家具同屋一次传送、喷泉按文字、影院已约过、领取) | 执行对应子任务 | 行为同合并前 | 失败原因、跳过原因写入报告 | 各子任务测试 | 一次日常 | 待验证 |
| B-05 | 排球 LW (发球/扣球时机、让队友接、周赛) | 各模式 | 行为同合并前; 自动追球可选 | 不粘键 | 排球测试 | 一局 | 待验证 |
| B-06 | 活动任务 | 轨外之境、渔获大作战、999、飞镖、捉迷藏、炭团 | 见 S-01 至 S-05 | 用户已有配置可读 | 对应测试 | 每项冒烟 | 待验证 |
| B-07 | 异象追猎/界域 LW (宝箱指路三角、原地等刷新) | 追猎连打 | 行为同合并前, 叠加 RU 动态素材 | - | 追猎测试 | 一次追猎 | 待验证 |
| B-08 | 用户配置与数据 | 升级后首次启动 | `configs/`、自定义角色、LW 运行时文件迁移到 RU `user_data` 后仍生效 | 不丢配置 | 配置迁移检查 (已核对路径) | 启动一次 | 待实机 |
| B-09 | LW 独有任务与 UI (切换账号、OCR 识别点击、日常页底栏、配置组) | 打开界面/运行 | ok-script 3 下可用 | - | 全量测试 | 启动一次 | 待验证 |

## RU 到 LW 契约迁移矩阵

| RU 新契约 | LW 受影响处 | 迁移方式 |
| --- | --- | --- |
| `src.utils.clock` 单调时钟 (`clock.now()`/`clock.timer`) | LW 战斗、诊断、喷泉、追猎等约 20 个模块的 `time.time()` | 运行时计时改用 `clock.now()`; 文件名时间戳仍用墙钟 `time.time()` |
| `combat_plan(self)` + 每轮绑定的 `self.combat_context` | Requiem、黑羽副C、达芙蒂尔副C、残虹主C、资源辅助、早雾模板 | 改为新签名; LW 方案读 `self._combat_context` (规划时 RU 必定绑定; 离线测试为 None 时不发路线) |
| `plan.register` 绑定方法 / 旧 `ActionIntent` 兼容层 | LW 旧式 `planner_action` 方案 | 保留兼容层写法; `can_execute`/`priority_ready` 仍按 ActionIntent 收 context |
| RU 删除 `Daffodill.set_claims` | 达芙蒂尔副C | 新增 `lw_zankou_ultimate_claims` 复现 RU 的入场诉求 |
| `_AvailableActionResult` 数据类替代结果字典; 去掉 `has_animation` | 黑羽 Q1 无效放弃、残虹"Q 被吃掉按已放处理"、技能结算钩子 | 改用数据类字段; BaseChar 动作检查处补回 `lw_action_gives_up` 钩子 (`# [lw]`) |
| `expect_entry_action` 移除, 改由 `complete_switch` 登记期望 | BaseCombatTask 切人 | 切人回到 RU 写法 (`retry_intro=True`); 严格路线保持目标的逻辑移入 planner 核心 |
| `_switch_to_char(decision, ...)` | 开局轴 `_opening_switcher` | 每次固定切人构造 `SwitchDecision` |
| 严格路线等待改由 planner `_wait_for_strict_route_action` 平A 0.15s | 黑羽等环满的 0.1s 平A 循环 | 新增角色钩子 `lw_strict_route_wait` (`# [lw]`), 黑羽在等首个黯星时接管等待 |
| RU 去掉 "return_to_source 路线目标落地即返场" | 黑羽首个黯星 (安魂曲只蹭环合入场) | `lw_return_to_requester_before_action` 只对 LW 用 `lw_leave_before_action` 标记的路线生效, RU 其他路线保持新语义 |
| 日常 `task_status: dict[id, _RoutineStatus]`、`queue_batch_status`、`set_daily_failure_reason` | LW 存盘续跑、重试失败项、账号循环、失败详情 | `status_lists` 转换; 重试按 id 重新排队; 失败原因同时读 RU 的 `INFO_DAILY_FAILURE_REASON` |
| ok-script 3 界面库 (`ok.ui.qt.kit`), 不再有 qfluentwidgets | 日常页按钮、任务图标、配置分组折叠 | 按钮/图标改用 kit 与 `task_icon`; 配置分组折叠界面按 kit 重做 (D-01) |
| 追猎目标按奖励物品命名, 去掉 `get_target_idx` | 999 大世界入场、排球周赛入场 | 改用 `LEGACY_TARGET_MAP["黑之书"]` 与 `TARGET_CHARGING_KNIGHT_SPARK_PLUG` |
| `SleepCheckSkip` 默认全跳过, 进战后才开启 | LW 战斗测试夹具 | 测试按 RU 语义设定 |

## 实现决策

| 编号 | 决策 | 原因 |
| --- | --- | --- |
| D-01 | `src/lw/config_group_ui.py` (配置分组折叠头) 按 ok-script 3 kit 重做 | 旧版依赖 qfluentwidgets, ok-script 3 下不可用; 合并时先移除, 后续提交改为替换 `config_form.config_editor` 与 `ConfigForm._mark_sub_config`: 分组行整行可点、右侧 chevron、每次打开收起, 嵌套分组逐级缩进 |
| D-02 | 移除 `src/lw/daily_task_ext.py` 与 `tests/TestDailyStamina.py`、`TestDailyCoffee.py` | RU 删除旧 `DailyTask`, 体力与咖啡已是日常流程里的独立子任务 |
| D-03 | 移除 `src/lw/furniture_ext.py`, 家具用 RU 版本 | RU 新版已做到同一房子只传送一次 |
| D-04 | 移除 `src/tasks/DartTask.py`, 用 RU `onetime/DartTask` | S-04 |
| D-05 | 日常项目顺序与送礼"首屏没有已配置礼物"提示改回 RU | RU 支持拖拽排序且保留用户顺序; 提示文字无行为差异 |
| D-06 | 切人 `switch_next_char` 回到 RU 写法, 严格路线保持目标改在 planner 核心 | RU 测试与新切人决策结构 |
| D-07 | LW 的 planner/日常测试拆到 `TestLwCombatPlanner.py`、`TestLwDailyRoutine.py` | RU 的测试文件保持 RU 原样, 便于后续合并 |
| D-08 | 新增测试辅助 `tests/lw_planner_context.py` | LW 角色测试在 planner 周期外绑定上下文 |

## 验证证据

- 2026-12-16 全量测试: `python -m unittest discover -s tests -p "*.py" --top-level-directory .` 2104 个通过。
- `ruff --select F,E9`: 只剩合并前就有的 2 条 (`ocr_temp_abyss_team.py` F841、`TestVolleyballExp.py` F401)。
- `tools/scan_upstream_breaks.py`: 签名变化逐条核对, LW 调用处无旧参数残留。
- `src/config.py` 中 38 个任务全部可导入; `main` 可导入, 启动时先跑 RU `migrate_user_data` 再跑 LW `lw_before_start`。
- `user_data` 迁移只涉及自定义角色、送礼和曲库; `configs/` 仍是配置目录, LW 进度文件 `configs/lw_daily_progress.json` 路径不变。
- 真实窗口验收 (B-01..B-09) 尚未进行, 同步状态保持 `open`。
