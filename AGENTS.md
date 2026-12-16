# AGENTS.md

适用于整个仓库; 更深层的 `AGENTS.md` 补充或覆盖局部规则。

`ok-nte` 是基于 ok-script 的 Windows《异环》桌面自动化工具, 使用截图、OCR、OpenVINO、系统音频和普通键鼠输入。

## 项目约束

- 保持 README 和 `src/config.py` 中仅通过 UI/系统输出交互的边界; 不引入进程注入、Hook 或游戏内存读取。改变边界须有用户明确要求并同步风险说明。
- 不提交或在日志中暴露账号、密钥、个人路径、用户配置、截图、音频样本等本地隐私数据。
- 未经用户明确要求, 不改动 LICENSE、免责声明、赞助链接或发布配置。
- UI 线程不执行模型加载、OCR 大扫描、音频/路径循环或文件 I/O; 后台任务和输入循环必须可停止, 触发任务不能长时间阻塞 executor。
- 自定义角色、出招表、特征和用户配置保持向后兼容; 新字段提供默认值或迁移。新增实验能力默认关闭并说明风险。

## 实现约定

- Python 版本和格式以 `pyproject.toml` 为准。修改 Python 注释和字符串时使用 ASCII `,`、`;`, 避免全角逗号和分号。
- 任务使用 `BaseNTETask` / `NTEOneTimeTask`; 领域逻辑留在对应子系统。新增任务或全局配置同步 `src/config.py` 的注册、默认值和说明。
- UI 优先直接复用 `ok.ui.qt.kit`, 常规控件其次使用原生 PySide6; 仅为项目特有行为和必要复用实现自有组件, 不建立旧 Fluent API 兼容包装。不得为局部功能引入大型框架、服务端或异步运行时。
- 运行期计时统一使用 `src.utils.clock`; 已有 `self.clock` / `self.task.clock` 时直接复用, 无法稳定取得时直接 import。局部超时使用 `clock.timer(timeout=...)` 和 `expired()`, 高精度显式指定 `precise=True`。
- 不直接读取 `time.time()`、`time.monotonic()`、`time.perf_counter()` 及其纳秒版本。真实日期使用带时区的 `datetime`; 不持久化运行期单调时间点。涉及计时 API 和兼容性时查阅 [runtime_clock.md](docs/runtime_clock.md)。

## 验证

- 存在 `.venv` 时直接使用 `.\.venv\Scripts\python.exe`，不使用全局 Python 或 `$py` / `&` 包装。
- 根据改动范围选择验证，优先关注共享逻辑、planner、战斗状态、解析/迁移及声音捕获的行为回归；不要求每次运行全量测试。
- 全量测试使用以下命令，必须保留 `--top-level-directory .`，以确保 `tests/__init__.py` 的运行时和用户数据隔离；不要缩写为 `-t`（与 ok-script 参数冲突）。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "*.py" --top-level-directory .
```

- 按需运行针对性测试、语法检查 和 `git diff --check`。
- 测试应关注可观察行为、状态和必要的外部交互，避免依赖普通日志文案或无关的内部调用顺序。
- 完成后简述变更、实际验证及未验证范围。需要真实游戏窗口、音频或截图的部分说明人工验证需求；涉及战斗状态、声音捕获或用户数据时说明相关风险。

## 按任务查阅

只读取与当前任务有关的资料:

| 改动范围 | 关键约束与入口 |
| --- | --- |
| 战斗与角色 | `AutoCombatTask` 只协调循环。角色通过 planner 公开 API 声明意图, 不操纵内部状态; `combat_plan()` 构建/评分阶段不发送输入或发布副作用请求。API 用法见 [Combat Planner](docs/zh-CN/development/combat-planner.md)。公开 API 变更同步中英文指南及 `tests/TestCombatPlanner.py`。 |
| 战斗检测 | `CombatCheck` 影响所有自动战斗入口。入战/脱战和目标状态变化需回归验证; 角色死亡、切人或终结技失败要能恢复或明确中止。 |
| 视觉与 OCR | 支持 16:9、1080p 及以上; 优先相对坐标和 `box_of_screen`。预处理复用 `src/utils/game_filters.py` / `image_utils.py`; 推理复用 `BaseNTETask.openvino_detect()` 和全局模型状态。模板变化检查 `Labels`、`assets/coco_annotations.json`、`ok_templates/`。 |
| 声音捕获 | WASAPI 代码在 `src/sound_trigger/capture/`; 修改 Windows 结构体或 HRESULT 时查阅 `tests/test_sound_trigger_capture.py`。线程失败后须可重启或清晰停止。 |
| UI、翻译和配置 | 新文案检查 `i18n/` 的 gettext 翻译; 不手工修改生成的 `.mo`。配置项保留默认值和 `config_description`。 |
| 外置角色、文档和开发环境 | 见 [贡献与验证](docs/zh-CN/development/contributing.md) 和 [从源码运行](docs/zh-CN/development/running-from-source.md); 新文档页面同步 `mkdocs.yml` 导航。 |

## 维护本文件

只保留长期有效、项目特有且能避免重复错误的规则; 更新规则时合并或替换旧条目。

## LW 定制层 (本 fork 专有)

本节以上与 RU 的 `AGENTS.md` 保持一致; LW 规则只写在本节, 合并时冲突最小。

- 术语: "999" 是任务"九百九十九夜" (`DSDFarmTask`) 的固定简称。
- LW 逻辑优先放 `src/lw/`, 通过 mixin、适配器或接线复用 RU。必须改 RU 文件时改动保持最小, 并标 `# [lw]`; 删除退役的 LW 代码时不用补标记。
- Mixin 是基类, 覆盖不了 RU 类里已定义的方法: 需要改 RU 方法行为时, 在方法内加最小的 `[lw]` 钩子, 由 `src/lw/` 实现。LW 实例状态在 mixin 的 `__init__` 中初始化, 不写进 RU 构造函数。
- 上面两条由 `tests/TestLwBoundary.py` 检查: RU 文件里不带 `[lw]` 标记的改动 (只改 import 的除外), 以及被 RU 类同名方法挡住的 LW mixin 方法, 都会让测试失败。
- 只保留一条生产运行路径: 不新增 `LW_*` A/B 开关、"RU 原版 + LW 版"双实现、旧接口别名。临时诊断对照须用户明确要求, 验证后删除。
- 合并 `upstream/main` 前读 [LW 合并上游手册](docs/lw/upstream-sync.md)。
- 每个独立的功能或修复, 测试通过后单独提交, 只暂存相关文件; 提交后立即 `git push origin <当前分支>`, 不推 `upstream`。不提交日志、截图、配置和个人信息。
- 不因单个功能同步 gettext `.po`/`.mo`; 仅在用户要求发布、本地化或集中翻译时统一处理。
