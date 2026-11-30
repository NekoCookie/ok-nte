import unittest
from unittest.mock import patch

import cv2
import numpy as np

from src.lw import f1_sidebar
from src.lw.f1_sidebar import ACTIVITY, DOMAIN, click_sidebar_page, find_page_icon

WIDTH, HEIGHT = 2560, 1440
# Icon centers of the 2026-11 build sidebar (pixels at 2560x1440): film, activity, book,
# domain, the round one, enemy sweep.
ICON_YS = (256, 429, 625, 808, 994, 1178)
DOMAIN_Y, ACTIVITY_Y = 808, 447


def _paste(frame, page, center_y, center_x=144):
    icon = cv2.imread(page.template_path, cv2.IMREAD_GRAYSCALE)
    h, w = icon.shape
    top, left = center_y - h // 2, center_x - w // 2
    frame[top : top + h, left : left + w] = icon[..., None]


def _sidebar_frame(domain_y=DOMAIN_Y, activity_y=ACTIVITY_Y):
    """Gray placeholder blocks for the other icons plus the real templates of the two pages."""
    frame = np.full((HEIGHT, WIDTH, 3), 15, dtype=np.uint8)
    for y in ICON_YS:
        frame[y - 25 : y + 25, 120:170] = 82
        frame[y - 10 : y + 10, 135:155] = 15
    for y in (domain_y, activity_y):
        frame[y - 40 : y + 40, 110:180] = 15
    _paste(frame, DOMAIN, domain_y)
    _paste(frame, ACTIVITY, activity_y)
    return frame


class TestFindPageIcon(unittest.TestCase):
    def test_finds_each_page_icon_where_it_sits(self):
        frame = _sidebar_frame()

        self.assertAlmostEqual(find_page_icon(frame, DOMAIN)[1] * HEIGHT, DOMAIN_Y, delta=2)
        self.assertAlmostEqual(find_page_icon(frame, ACTIVITY)[1] * HEIGHT, ACTIVITY_Y, delta=2)

    def test_follows_an_icon_moved_by_a_game_update(self):
        frame = _sidebar_frame(domain_y=994)

        self.assertAlmostEqual(find_page_icon(frame, DOMAIN)[1] * HEIGHT, 994, delta=2)

    def test_scales_to_a_1080p_window(self):
        frame = cv2.resize(_sidebar_frame(), (1920, 1080), interpolation=cv2.INTER_AREA)

        self.assertAlmostEqual(find_page_icon(frame, DOMAIN)[1] * 1080, DOMAIN_Y * 0.75, delta=2)

    def test_no_icon_in_a_dark_frame(self):
        self.assertIsNone(find_page_icon(np.zeros((HEIGHT, WIDTH, 3), np.uint8), DOMAIN))


class _ClickTask:
    """Shows the page once the icon at ``opens_at_y`` was clicked ``clicks_needed`` times."""

    def __init__(self, opens_at_y=DOMAIN_Y, clicks_needed=1, frame=None):
        self.frame = _sidebar_frame() if frame is None else frame
        self.opens_at_y = opens_at_y
        self.clicks_needed = clicks_needed
        self.clicks = []
        self.timeouts = []

    def operate_click(self, x, y):
        self.clicks.append(round(y * HEIGHT))

    @property
    def shown(self):
        hits = [y for y in self.clicks if abs(y - self.opens_at_y) < 5]
        return len(hits) >= self.clicks_needed

    def wait_until(self, condition, time_out):
        self.timeouts.append(time_out)
        return condition()


@patch.object(f1_sidebar, "page_shown", lambda task, page: task.shown)
class TestClickSidebarPage(unittest.TestCase):
    def test_clicks_the_recognized_icon_once(self):
        task = _ClickTask()

        self.assertTrue(click_sidebar_page(task, DOMAIN))
        self.assertEqual(task.clicks, [DOMAIN_Y])

    def test_slow_page_is_caught_by_clicking_the_same_icon_again(self):
        # 2026-11-30: right after a game start the domain page took longer than 2.5s.
        task = _ClickTask(clicks_needed=2)

        self.assertTrue(click_sidebar_page(task, DOMAIN))
        self.assertEqual(task.clicks, [DOMAIN_Y, DOMAIN_Y])  # never another icon
        self.assertTrue(all(t == f1_sidebar.VERIFY_TIMEOUT for t in task.timeouts))

    def test_unrecognized_icon_falls_back_to_the_ru_coordinate(self):
        task = _ClickTask(opens_at_y=810, frame=np.zeros((HEIGHT, WIDTH, 3), np.uint8))

        self.assertTrue(click_sidebar_page(task, DOMAIN))
        self.assertEqual(task.clicks, [810])

    def test_reports_failure_after_the_attempts(self):
        task = _ClickTask(opens_at_y=-100)

        self.assertFalse(click_sidebar_page(task, ACTIVITY))
        self.assertEqual(task.clicks, [ACTIVITY_Y] * f1_sidebar.CLICK_ATTEMPTS)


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
        # 2026-11-30: "敌影清剿" shows the stamina icon too and was taken for the domain page.
        self.assertFalse(f1_sidebar.page_shown(_PageTask(True, ["敌影清剿"]), DOMAIN))

    def test_domain_page_needs_the_stamina_icon(self):
        self.assertTrue(f1_sidebar.page_shown(_PageTask(True, ["异象追猎"]), DOMAIN))
        self.assertFalse(f1_sidebar.page_shown(_PageTask(False, []), DOMAIN))


if __name__ == "__main__":
    unittest.main()
