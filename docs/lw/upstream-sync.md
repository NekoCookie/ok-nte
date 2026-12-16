# LW 合并上游 RU 手册

合并 `upstream/main` 前读本文件。本文件只有 LW 有，RU 不会改它。

## 原则

- RU 是底层基线，LW 是叠在上面的定制层。保留的是用户要的 **LW 行为**，不是 LW 当前的代码写法。
- RU 改了接口、状态模型、生命周期时，升级到新 RU，再把 LW 行为在新接口上重新实现。不为了迁就 LW 保留旧 RU 代码，也不留新旧两条运行路径。
- 判断标准是结果：LW 行为还在、RU 的新修复也在。

## 1. 准备

- 在独立克隆 `G:\0soft\worktrees\ok-nte-merge` 里合并（D 盘有坏道，不用 worktree）。
- 记下 `B=git merge-base HEAD upstream/main`、`L=HEAD`、`U=upstream/main`。
- 按功能区域（战斗/planner、日常、活动、UI、依赖）浏览 `git log B..U`，列出 RU 的接口变化。
- **两边都实现了同一功能时，先列出取舍建议，让用户确认后再合并**（参考 [4550755 账本](upstream-sync/4550755.md)的 S 表）。这是唯一需要用户拍板的环节。

## 2. 解决冲突

- 冲突多、错位严重的 RU 文件：先 `git checkout U -- <file>` 拿 RU 版本作底稿，再按 `git show L:<file> | grep -n "\[lw\]"` 的清单逐条移植。比在冲突标记里就地改安全。不要整文件拿 LW 版本（ours）。
- RU 删掉了 LW 依赖的旧行为：在 RU 文件里加一行 `# [lw]` 钩子，只对 LW 标记的角色或路线生效；RU 自己的测试保持 RU 的新语义。
- 不改 RU 的测试文件去适配 LW；LW 的断言放在 `tests/TestLw*.py`。
- `AGENTS.md` 冲突时：前面的通用部分取 RU 版本，末尾的 LW 小节原样保留。
- 不在 RU 代码里加不带标记的兼容回退，用来让测试替身通过（775e2bc D-05 踩过：回退坐标点到了别的按钮）。要改就把测试替身补齐。

## 3. 合并后检查

测试全绿不代表合并没问题。下面这些是历次合并真正查出问题的步骤：

1. **溯源**：`tools/audit_merge_provenance.py M`。只有在 `B` 里存在、在 `U` 里被删的路径才算"上游删除"；只在 `L` 里有的是 LW 自己的代码，`M` 改了或删了它，就是本次合并的决定，要写进账本。
2. **符号与签名**：`tools/scan_upstream_breaks.py --base B`。报告有噪音（第三方库属性、LW 私有字段），重点看非 LW 名字和签名变化。
3. **签名没变、函数体变了**：对 LW 调用过的 RU 方法，逐个看 `git diff B U` 里的函数体。踩过的：`match_feature` 改按 id 匹配，`get_current_char` 从抛异常改成返回 None，固定槽字段 `char_name` 改成 `char_id`。
4. **调用路径变了**：API 还在，但 RU 主循环不再调用它，LW 逻辑被悄悄绕过。踩过的：`perform` 改走 `combat_planner.perform_current_char`，`switch_next_char` 直接调 `decide_switch`。检查 LW 入口（`do_perform`、`combat_plan`、闪避、combo、`lw_*` 钩子）从 RU 主循环出发是否仍能调到。
5. **钩子丢失**：比较 `git grep -c "self\.lw_\|# \[lw\]"` 在 `L` 和 `M` 中各文件的计数，少了的逐个确认是有意删除。
6. **上游修复被旧代码覆盖**：LW 没改过的 RU 文件，`git diff U M -- <file>` 应为空；LW 改过的文件，这个 diff 里应只有 `[lw]` 相关的改动。多出来的改动多半是合并时留下了 `B` 的旧代码（775e2bc D-04：娜娜莉入场的修复因此丢失）。
7. **同一件事有多条路径**：同一个意图（例如减员判定）有多条检测或执行路径时，逐条核对防抖、确认等防护是否一致。
8. 全量测试；`ruff --select F,E9`；`git diff --check`。RU 改了战斗框架后，LW 测试的夹具往往要跟着改：例如 planner 会提前对所有动作调用 `can_execute`，用 `__new__` 造出来、没跑 `__init__` 的角色就会因缺字段报错。要改的是夹具，不是生产代码。

## 4. 环境

- 更新 D 盘工作目录前先关掉 ok-nte（运行中会占用 `assets/openvino/*.bin`，fast-forward 会失败到一半）。
- `uv sync --frozen` 后，卸载旧包可能删掉新包共用目录里的文件：执行 `--reinstall-package ok-pyside-minimal shiboken6 onnxocr-ppocrv6`，再跑一次全量测试。
- 子模块改成普通目录时，fast-forward 前先把旧子模块目录挪走。

## 5. 账本

每个新的 `U` 一份：`docs/lw/upstream-sync/<U短哈希>.md`，复制 [template.md](upstream-sync/template.md)。账本只记合并本身，写短：

- `B/L/U/M`，溯源审计结论。
- 取舍决策（用户确认过的）。
- 契约迁移表：RU 的变化 → 受影响的 LW 位置 → 怎么迁移的 → 对应的回归测试。action、callback、钩子要写明返回值的含义和后续控制流，不能只写"字段已写入"。
- 实现决策：本次合并删除或改写了哪些 LW 代码，为什么。
- 验证：测试数量、扫描结论。
- 待实机清单：用户可见行为，每行写触发条件和预期结果，用勾选框，用户实测后打勾。

状态只有两种：`已合并（待实机：B-03、B-05）` 和 `已验证`。没有实机验证不影响推送，也不影响后续开发。

合并之后的新功能不写进账本，记在提交信息里。只有后来发现的、由本次合并引起的回归，才补到账本的"合并后缺陷"一节，并补上回归测试。

`upstream-sync/` 里 2026-12-17 之前的账本是旧格式，留作历史记录，不再修改。它们写着的 `open` 状态不代表还有未完成的门禁；需要实机验证的项目以各账本里的"真实窗口场景"列为准。
