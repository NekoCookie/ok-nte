"""[lw] 游戏在后台时把音量压到听不见, 切回前台恢复; 声音始终留在原来的输出设备。

接线: src/config.py 的 global_configs 一项。

取代"后台静音"和"后台音频路由"(2026-12-27 用户: 来回切经常出各种问题):
- 静音后 ok 自己也录不到声音, 闪避和音效识别全部失效;
- 路由每次切换都要换输出设备。两者同开时, "解除静音"只看默认设备上正在用的会话, 声音还在
  别的设备上就解不到, 而 Windows 按程序和设备记住静音, 切回来游戏一直没声。
压低音量只让波形等比例变小, 识别前会归一化, 实测千分之一音量照样录得到。
"""

import threading

from ok import ConfigOption, og
from ok.util.logger import Logger

from src.events import communicate
from src.game_window import game_window, get_exit_event

logger = Logger.get_logger(__name__)

CONFIG_NAME = "后台压低游戏音量"
CONF_ENABLE = "启用"
QUIET_VOLUME = 0.001
QUIET_AT_MOST = QUIET_VOLUME * 1.5  # float32 rounding; a volume this low was set here
RU_MUTE_OPTION = "Mute Game while in Background"

_com = threading.local()


def game_sessions(pids: set[int]) -> list[tuple[str, object]]:
    """(device id, volume control) of the game on every active output device."""

    import comtypes
    from pycaw.api.audioclient import ISimpleAudioVolume
    from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
    from pycaw.utils import AudioUtilities

    if not getattr(_com, "ready", False):
        comtypes.CoInitialize()
        _com.ready = True
    sessions = []
    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(0, 1)  # render, active
    for index in range(devices.GetCount()):
        device = devices.Item(index)
        manager = device.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None)
        listed = manager.QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
        for number in range(listed.GetCount()):
            control = listed.GetSession(number)
            if control.QueryInterface(IAudioSessionControl2).GetProcessId() in pids:
                sessions.append((device.GetId(), control.QueryInterface(ISimpleAudioVolume)))
    return sessions


class BackgroundVolume:
    def __init__(self, sessions=game_sessions):
        self._sessions = sessions
        self._lock = threading.Lock()
        self._volumes: dict[str, float] = {}  # by device, from before it was turned down
        self._unmuted: set[str] = set()  # devices looked at since the game came to the front
        self._window = None

    def bind_exit(self, *_args) -> None:
        if exit_event := get_exit_event():
            exit_event.bind_stop(self)

    def on_window(self, window, enabled: bool | None = None) -> None:
        exit_event = get_exit_event()
        if window is None or window.foreground is None:
            return
        if exit_event is not None and exit_event.is_set():
            return
        enabled = _enabled() if enabled is None else enabled
        if not enabled:
            self.stop()
            return
        self._window = window
        self._apply(window, quiet=not window.foreground)

    def stop(self) -> None:
        """Bring the volume back; without having been enabled it touches nothing."""

        window, self._window = self._window, None
        if window is not None:
            self._apply(window, quiet=False)

    def _apply(self, window, *, quiet: bool) -> None:
        with self._lock:
            if quiet:
                self._unmuted.clear()
            try:
                for device, volume in self._sessions(window.process_ids()):
                    if quiet:
                        self._turn_down(device, volume)
                    else:
                        self._turn_up(device, volume, unmute=bool(window.foreground))
            except Exception as exc:
                logger.warning(f"game volume not changed (quiet {quiet}): {exc}")

    def _turn_down(self, device: str, volume) -> None:
        before = volume.GetMasterVolume()
        if before <= QUIET_AT_MOST:
            return
        self._volumes[device] = before
        volume.SetMasterVolume(QUIET_VOLUME, None)
        logger.info(f"game in the background: volume {before:.2f} -> {QUIET_VOLUME}")

    def _turn_up(self, device: str, volume, *, unmute: bool) -> None:
        now = volume.GetMasterVolume()
        if now <= QUIET_AT_MOST:
            # Also what an ok that was killed left behind: Windows keeps the volume.
            before = self._volumes.pop(device, 1.0)
            volume.SetMasterVolume(before, None)
            logger.info(f"game volume back to {before:.2f}")
        if unmute and device not in self._unmuted:
            # Once per return to the game, so a mute set by hand while playing stays.
            self._unmuted.add(device)
            if volume.GetMute():
                volume.SetMute(0, None)
                logger.info("game was still muted on its output device; unmuted")


_background_volume = BackgroundVolume()


def _enabled() -> bool:
    config = getattr(og, "global_config", None)
    try:
        return bool(config.get_config(CONFIG_NAME).get(CONF_ENABLE, False))
    except Exception:
        return False


def _validate(key, value):
    if key == CONF_ENABLE and (window := game_window.current) is not None:
        _background_volume.on_window(window, enabled=bool(value))
    return True, None


def create_background_volume_config_option() -> ConfigOption:
    game_window.updated.connect(_background_volume.on_window)
    communicate.start_success.connect(_background_volume.bind_exit)
    return ConfigOption(
        CONFIG_NAME,
        {CONF_ENABLE: True},
        description=(
            "游戏切到后台时听不见, ok 仍能听到(闪避、音效识别照常), 切回游戏自动恢复。"
            "不用再开“后台静音”和“后台音频路由”。"
        ),
        validator=_validate,
    )
