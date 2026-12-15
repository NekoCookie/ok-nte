"""[lw] 轨外之境开打前套用预设编队 (同步 4550755 S-01).

编队界面操作与头像核验直接借用 RU ``TracklessRealmTask`` 的方法, 不复制实现:
RU 任务本身不注册, 这里只把它的编队相关方法挂到 LW 轨外之境任务上。默认关闭。
"""

from src.tasks.onetime.TracklessRealmTask import TracklessRealmTask as _RuTrackless

# RU methods that open the character UI, apply a preset team per half and check the
# portraits; they only use the task's screen API and the RU constants of their module.
_BORROWED_METHODS = (
    "is_prep_open",
    "is_character_ui_open",
    "open_character_ui",
    "open_preset_tab",
    "close_character_ui",
    "_avatar_crop",
    "read_preset_avatar_hists",
    "read_formation_avatar_hists",
    "verify_formation",
    "scan_preset_team_rows",
    "_preset_scroll_delta",
    "ensure_preset_row_visible",
    "apply_preset_line",
    "_preset_reference",
    "_remember_preset_reference",
    "_preset_baseline",
    "_remember_preset_baseline",
    "verify_formation_with_reference",
    "verify_cached_line",
    "verify_persisted_line",
    "ensure_preset_formation",
)


class AbyssPresetMixin:
    CONF_PRESET_ENABLE = "开打前套用预设编队"
    CONF_UPPER_TEAM = _RuTrackless.CONF_UPPER_TEAM
    CONF_LOWER_TEAM = _RuTrackless.CONF_LOWER_TEAM
    CONF_REAPPLY_PRESET = _RuTrackless.CONF_REAPPLY_PRESET
    PRESET_VERIFY_RETRIES = _RuTrackless.PRESET_VERIFY_RETRIES
    CACHED_FORMATION_CHECKS = _RuTrackless.CACHED_FORMATION_CHECKS
    CACHED_FORMATION_SETTLE = _RuTrackless.CACHED_FORMATION_SETTLE

    def configure_abyss_preset(self):
        self.default_config.update({
            self.CONF_PRESET_ENABLE: False,
            self.CONF_UPPER_TEAM: 2,
            self.CONF_LOWER_TEAM: 4,
            self.CONF_REAPPLY_PRESET: False,
        })
        self.config_type.update({
            self.CONF_UPPER_TEAM: {"type": "int", "min": 1, "max": 4},
            self.CONF_LOWER_TEAM: {"type": "int", "min": 1, "max": 4},
        })
        self.config_description.update({
            self.CONF_PRESET_ENABLE: (
                "站点准备页点[开始挑战]前, 上行线、下行线分别套用下面的预设队伍并核对头像; "
                "上游只在限时环线这样做"
            ),
            self.CONF_UPPER_TEAM: "上行线套用的预设队伍编号 (1-4)",
            self.CONF_LOWER_TEAM: "下行线套用的预设队伍编号 (1-4)",
            self.CONF_REAPPLY_PRESET: (
                "关闭时编队与上次一致就不再打开编队界面 (点头像会摘掉该位角色); "
                "打开后每站都重新套用"
            ),
        })

    def abyss_apply_preset_team(self) -> bool:
        """Apply the configured preset teams on the station prep page when enabled."""
        if not self.config.get(self.CONF_PRESET_ENABLE, False):
            return True
        return self.ensure_preset_formation()


for _name in _BORROWED_METHODS:
    setattr(AbyssPresetMixin, _name, _RuTrackless.__dict__[_name])
del _name
