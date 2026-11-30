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
        self.assertEqual(len(task.clicks), len(ICON_YS) * f1_sidebar.CLICK_ROUNDS)

    def test_already_open_page_is_not_clicked(self):
        task = _FakeTask(opens_at_y=439)
        task.shown = True
        task.operate_click = Mock()

        self.assertTrue(click_sidebar_page(task, ACTIVITY))
        task.operate_click.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class _Text:
    def __init__(self, name):
        self.name = name


class _PageTask:
    def __init__(self, stamina, titles):
        self.stamina = stamina
        self.titles = [_Text(t) for t in titles]

    def box_of_screen(self, *args, name=None):
        return name

    def find_one(self, feature, box=None):
        return "stamina" if self.stamina else None

    def ocr(self, box=None):
        return self.titles


class TestDomainPageCheck(unittest.TestCase):
    def test_enemy_sweep_page_has_stamina_but_is_not_the_domain_page(self):
        # 2026-11-30: "敌影清剿" shows the stamina icon too; it was learned as the domain icon.
        self.assertFalse(f1_sidebar.page_shown(_PageTask(True, ["敌影清剿"]), DOMAIN))

    def test_domain_page_needs_the_stamina_icon(self):
        self.assertTrue(f1_sidebar.page_shown(_PageTask(True, ["异象追猎"]), DOMAIN))
        self.assertFalse(f1_sidebar.page_shown(_PageTask(False, []), DOMAIN))

    def test_slow_page_is_caught_by_a_second_round_not_a_longer_first_wait(self):
        # 2026-11-30: right after a game start the domain page took longer than 2.5s.
        f1_sidebar._learned_y.clear()
        task = _FakeTask(opens_at_y=808)
        clicks_before_loaded = len(ICON_YS)  # the page only appears after a full round

        def operate_click(x, y):
            task.clicks.append(round(y * HEIGHT))
            task.shown = len(task.clicks) > clicks_before_loaded and abs(y * HEIGHT - 808) < 5

        task.operate_click = operate_click
        task.wait_until = Mock(side_effect=lambda condition, time_out: condition())
        original = f1_sidebar.page_shown
        f1_sidebar.page_shown = lambda t, page: t.shown
        try:
            self.assertTrue(click_sidebar_page(task, DOMAIN))
        finally:
            f1_sidebar.page_shown = original

        self.assertEqual(len(task.clicks), len(ICON_YS) + 1)
        self.assertAlmostEqual(task.clicks[-1], 808, delta=2)
        self.assertTrue(all(c.kwargs["time_out"] == f1_sidebar.VERIFY_TIMEOUT for c in task.wait_until.call_args_list))
