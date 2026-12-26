import unittest
from dataclasses import replace
from unittest.mock import patch

from src import GAME_EXE
from src.game_window import GameWindow
from src.lw.background_volume import QUIET_VOLUME, BackgroundVolume

BACK = GameWindow(GAME_EXE, 1, False, 7)
FRONT = replace(BACK, foreground=True)


class _Volume:
    def __init__(self, level=1.0, mute=0):
        self.level, self.mute = level, mute

    def GetMasterVolume(self):
        return self.level

    def SetMasterVolume(self, level, _context):
        self.level = level

    def GetMute(self):
        return self.mute

    def SetMute(self, mute, _context):
        self.mute = mute


class BackgroundVolumeTest(unittest.TestCase):
    def setUp(self):
        self.speaker = _Volume(0.8)
        self.sessions = [("speaker", self.speaker)]
        self.control = BackgroundVolume(lambda _pids: self.sessions)
        patcher = patch.object(GameWindow, "process_ids", return_value={7})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_quiet_in_the_background_and_back_as_it_was(self):
        for _ in range(3):  # the monitor repeats its report
            self.control.on_window(BACK, enabled=True)
        self.assertEqual((self.speaker.level, self.speaker.mute), (QUIET_VOLUME, 0))
        self.control.on_window(FRONT, enabled=True)
        self.assertEqual(self.speaker.level, 0.8)

    def test_a_session_that_appears_later_is_handled_too(self):
        self.control.on_window(BACK, enabled=True)
        headset = _Volume()
        self.sessions.append(("headset", headset))
        self.control.on_window(BACK, enabled=True)
        self.assertEqual(headset.level, QUIET_VOLUME)

    def test_leftovers_of_a_killed_ok_are_undone(self):
        self.speaker.level, self.speaker.mute = QUIET_VOLUME, 1
        self.control.on_window(FRONT, enabled=True)
        self.assertEqual((self.speaker.level, self.speaker.mute), (1.0, 0))

    def test_a_mute_set_while_playing_stays(self):
        self.control.on_window(FRONT, enabled=True)
        self.speaker.mute = 1
        self.control.on_window(FRONT, enabled=True)
        self.assertEqual(self.speaker.mute, 1)

    def test_disabling_or_closing_ok_brings_the_volume_back(self):
        for end in (lambda: self.control.on_window(BACK, enabled=False), self.control.stop):
            self.control.on_window(BACK, enabled=True)
            end()
            self.assertEqual(self.speaker.level, 0.8)

    def test_it_touches_nothing_while_disabled(self):
        self.speaker.level, self.speaker.mute = QUIET_VOLUME, 1
        self.control.on_window(FRONT, enabled=False)
        self.control.stop()
        self.assertEqual((self.speaker.level, self.speaker.mute), (QUIET_VOLUME, 1))

    def test_an_audio_error_is_only_logged(self):
        def broken(_pids):
            raise OSError("no device")

        BackgroundVolume(broken).on_window(BACK, enabled=True)


if __name__ == "__main__":
    unittest.main()
