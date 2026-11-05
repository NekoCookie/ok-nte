import unittest
from unittest.mock import Mock

import numpy as np

from src.lw import f1_sidebar
from src.lw.f1_sidebar import ACTIVITY, DOMAIN, click_sidebar_page, find_sidebar_icons

WIDTH, HEIGHT = 2560, 1440
# Icon centers of the 2026-11 build sidebar (pixels at 2560x1440).
ICON_YS = (256, 439, 625, 808, 994, 1178)


def _sidebar_frame(selected_y=None):
    frame = np.full((HEIGHT, WIDTH, 3), 15, dtype=np.uint8)
    for y in ICON_YS:
        frame[y - 30 : y + 30, 115:175] = 82
    if selected_y is not None:
        frame[selected_y - 40 : selected_y + 40, 105:185] = 230
    return frame


class _FakeTask:
    def __init__(self, opens_at_y):
        self.frame = _sidebar_frame()
        self.opens_at_y = opens_at_y
        self.shown = False
        self.clicks = []

    def operate_click(self, x, y):
        self.clicks.append(round(y * HEIGHT))
        self.shown = abs(y * HEIGHT - self.opens_at_y) < 5

    def wait_until(self, condition, time_out):
        return condition()


class TestF1Sidebar(unittest.TestCase):
    def setUp(self):
        f1_sidebar._learned_y.clear()
        self.page_shown = f1_sidebar.page_shown
        f1_sidebar.page_shown = lambda task, page: task.shown

    def tearDown(self):
        f1_sidebar.page_shown = self.page_shown
        f1_sidebar._learned_y.clear()

    def test_finds_every_sidebar_icon_including_the_selected_one(self):
        icons = find_sidebar_icons(_sidebar_frame(selected_y=439))

        self.assertEqual(len(icons), len(ICON_YS))
        for (_, y), expected in zip(icons, ICON_YS):
            self.assertAlmostEqual(y * HEIGHT, expected, delta=2)
        self.assertTrue(all(abs(x * WIDTH - 145) < 2 for x, _ in icons))

    def test_dark_frame_has_no_icons(self):
        self.assertEqual(find_sidebar_icons(np.zeros((HEIGHT, WIDTH, 3), np.uint8)), [])

    def test_clicks_the_hinted_icon_first(self):
        task = _FakeTask(opens_at_y=808)

        self.assertTrue(click_sidebar_page(task, DOMAIN))
        self.assertEqual(len(task.clicks), 1)
        self.assertAlmostEqual(task.clicks[0], 808, delta=2)

    def test_moved_icon_is_found_by_the_page_it_opens_and_remembered(self):
        task = _FakeTask(opens_at_y=994)  # a later build moved the activity entry down

        self.assertTrue(click_sidebar_page(task, ACTIVITY))
        self.assertAlmostEqual(task.clicks[-1], 994, delta=2)
        task.shown = False
        task.clicks.clear()
        self.assertTrue(click_sidebar_page(task, ACTIVITY))
        self.assertEqual(len(task.clicks), 1)
        self.assertAlmostEqual(task.clicks[0], 994, delta=2)

    def test_reports_failure_when_no_icon_opens_the_page(self):
        task = _FakeTask(opens_at_y=-100)

        self.assertFalse(click_sidebar_page(task, ACTIVITY))
        self.assertEqual(len(task.clicks), len(ICON_YS))

    def test_already_open_page_is_not_clicked(self):
        task = _FakeTask(opens_at_y=439)
        task.shown = True
        task.operate_click = Mock()

        self.assertTrue(click_sidebar_page(task, ACTIVITY))
        task.operate_click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
