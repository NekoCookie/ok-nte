# RU 飞镖定向引入账本

基于 `docs/zh-CN/development/upstream-sync-template.md` 在修改代码前建立。
用户授权范围仅为飞镖及必要依赖, 不执行整条上游分支合并, 不改变 Git 合并祖先。

## Scope and provenance

| Field | Value |
| --- | --- |
| Merge base `B` | `775e2bcfd7d54ea7d65576fd5a19abec2106db01` |
| Local parent `L` | `6bd95d19c4b1d1f72550f7a7b852bb6ed99b13c4` |
| Upstream source `U` | `0e248c90055df3319ad4f026fd7094e7df78243c` |
| Integration result `M` | 本账本所在功能提交; 完成后可通过 `git log -1 --format=%H -- docs/development/upstream-sync-dart-0e248c9.md` 定位 |
| Audit command | `.venv/Scripts/python.exe tools/audit_merge_provenance.py <M> --local-parent 6bd95d19c4b1d1f72550f7a7b852bb6ed99b13c4 --upstream-parent 0e248c90055df3319ad4f026fd7094e7df78243c` |
| Audit result | 本地独有路径 125 个原样保留, 1 个仅更新回归; 本地独有路径移除 0, 上游未变时丢失本地修改 0; 详见下文 |
| Sync status | `open` |

源提交: `bd69143`, `691f509`, `3ae894a`, `7120a20`, `62d0c10`, `7de0157`;
OCR 公共接口来自 `ccd396e`。以 U 的最终飞镖、轮次实现为基线。

## Pre-merge behavior manifest

| ID | Behavior | Trigger and input | Required result or timing | Required state and side effects | Automated regression | Real-window scenario | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B-01 | 飞镖入口与启动 | 用户在 NPC 可交互位置手动启动 | 检查截图就绪, NPC 等待上限 10 秒, 确认后开始 | 仅普通 UI 输入, 不依赖语言文本或新模型 | `TestDartTask`, `TestNTEOneTimeTask` | 1080p/1440p/2160p, 在 NPC 附近 10 秒内进入确认流程 | 自动通过, 人工 open |
| B-02 | 循环计数与退出 | 配置有限次数或 0 | 仅结算后计成功; 未达上限再试, 达上限撤离 | 不额外开启下一轮, 保留次数动态调整 | `TestDartTask`, `TestRoundsConfig` | 设置 2 轮, 恰好完成 2 轮并撤离 | 自动通过, 人工 open |
| B-03 | 星票停止与重启 | 相邻两轮正数星票相同, OCR 无结果, 再次启动 | 正数不增长停止; 无效读数不误停; 启动重置基线 | 停止原因可见, 不重试, 不遗留上次停止状态 | `TestDartTask`, `TestRoundsConfig` | 重复有效星票结算后 4 秒内请求撤离 | 自动通过, 人工 open |
| B-04 | 公共确认与 LW 选择行为 | 现有任务调用确认接口 | 保留 OCR 排除取消, 返回值继续表示按钮已消失; 重试间隔 2 秒 | 所有现有调用者继续消费 bool, 不丢 LW 接线 | `test_find_confirm`, 相关任务回归 | 粉色/白色按钮各一次确认, 不误点取消 | 自动通过, 人工 open |
| B-05 | OCR 公共解析 | 飞镖星票、粉爪奖励与家具记录识别 | 逗号/点分隔数字可解析, 无数字返回 0 | 奖励返回两个整数; 家具有领取记录时不重复战斗; 不重复保留私有解析实现 | `TestDartTask` | N/A, 纯逻辑 | verified |

## RU-to-LW contract migration matrix

| ID | RU change | Local caller | Old contract | New contract | LW migration | Regression | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C-01 | 轮次增加停止请求 | 所有 RoundMixin 使用者; `src/lw` 无直接轮次调用 | begin/remaining 返回 bool, 0 无限, 完成计数不重置 | 不停止时同旧契约; stop_rounds 返回 None, 后续 begin/remaining 为 False; start 清除停止 | 无旧接口别名, 使用 U 完整轮次实现 | `TestRoundsConfig` | verified |
| C-02 | OCR 数字公共方法 | `DartTask.check_ticket`, `AutoHeistTask.get_heist_rewards`, `FurnitureTask.claim_mammon` | 私有解析返回 int; 正数家具记录跳过战斗并返回 True | BaseNTETask.parse_ocr_number 返回 int; 无结果/不可解析为 0; 调用者控制流不变 | 将粉爪和家具消费者迁移到公共接口, 删除重复私有方法 | `TestDartTask` | verified |
| C-03 | 确认重试节流 | `BaseNTETask.wait_click_confirm`, `NTETaskExtMixin.lw_find_confirm`; 所有确认调用者 | 成功返回 True, 未发现且不抛异常时 False, 默认异常传播; OCR 排除取消 | 返回/异常契约相同, 重试 interval 从 1 改为 2 | 保留本地识别委托, 仅采用 RU 节流更新 | `test_find_confirm` | 自动通过, 人工 open |

## Implementation decisions

| ID | Changed path | RU baseline retained | LW behavior | Single production path | Status |
| --- | --- | --- | --- | --- | --- |
| I-01 | `src/tasks/DartTask.py`, `src/config.py` | U 飞镖与任务注册, 仅按规范将日志逗号改为 ASCII | 沿用本地公共任务能力, 飞镖放在深渊之后以保留 LW 排序 | 仅新飞镖类 | verified |
| I-02 | `RoundMixin.py`, `BaseNTETask.py`, `AutoHeistTask.py`, `FurnitureTask.py` | U 提前停止与 OCR 方法、确认节流 | 现有 LW 确认识别保留 | 不新增兼容副本/开关 | verified |

## Verification evidence

| ID | Behavior rows | Command or scenario | Evidence | Result | Status |
| --- | --- | --- | --- | --- | --- |
| V-01 | B-01..B-05 | `.venv/Scripts/python.exe -m unittest tests.TestDartTask tests.TestRoundsConfig tests.test_find_confirm tests.TestNTEOneTimeTask tests.TestFishingSceneFlow tests.test_fish_catching tests.TestCinemaDateTask tests.test_dsd_farm_recovery tests.TestAbyssTask` | 127 项 | pass | verified |
| V-02 | B-01..B-05 | `.venv/Scripts/python.exe -m unittest discover -s tests -p "*.py" --top-level-directory .` | 1195 项, 21.009 秒 | pass | verified |
| V-03 | 全部新增/修改 Python 文件 | `.venv/Scripts/python.exe -m py_compile ...`, `git diff --cached --check` | 语法与差异检查通过 | pass | verified |
| V-04 | 四树来源 | 上表 Audit command, 提交前先对暂存树执行 | 125 个本地独有路径原样保留, 修改 1, 移除 0; 本地修改丢失 0 | pass | verified |
| V-05 | B-01..B-04 | 上表真实窗口场景 | 未操作游戏窗口, 无实机识别/点击证据 | pending | open |

四树审计中的本地独有修改仅为 `tests/test_find_confirm.py`: 更新 2 秒确认节流断言,
新增排除取消按钮回归。不是上游覆盖或删除。双方变化路径共 28 个, 本次只触及其中
`src/config.py`, `src/tasks/BaseNTETask.py`, `src/tasks/daily/FurnitureTask.py`,
逐项保留本地排序、LW 确认识别和家具执行流程; 其他双方变化路径仍为 L 原样。
U 从 B 移除了 `PanelPosition.py` 和 `ScreenPosition.py`, 本次未同步该架构变更,
两者仍为 L 原样保留; 不把它们记录为本次移除。没有本地独有路径删除。

第一次全量回归暴露飞镖插入位置违反深渊紧随排球的 LW 顺序契约,
已调整飞镖在深渊后注册并通过当前接口上的全量回归。
ruff 未安装, 未运行。真实窗口识别、投镖和撤离尚未验证;
不推送, 不将同步状态标记完成。
