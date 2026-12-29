import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np

from src.lw import cultivation_bag as bag
from src.lw.cultivation_plan import GOLD, TRACKED_ITEMS

BAR_BGR = {
    quality: cv2.cvtColor(np.uint8([[[hue, 200, 230]]]), cv2.COLOR_HSV2BGR)[0, 0]
    for quality, hue in bag.HUES.items()
}
ITEMS = sorted(TRACKED_ITEMS - {GOLD}, key=lambda i: ("purple", "blue", "green").index(bag.quality_of(i)))


def bag_pages(items, step=685):
    """按游戏的格子尺寸画一个背包, 返回每翻一屏的画面。"""
    rows = -(-len(items) // 7)
    tall = np.full((bag.FIRST_BOTTOM + rows * bag.ROW_PITCH + 60, 2560, 3), 30, np.uint8)
    for index, item in enumerate(items):
        row, column = divmod(index, 7)
        bottom, x = bag.FIRST_BOTTOM + row * bag.ROW_PITCH, bag.COLUMNS[column]
        icon = cv2.imread(f"assets/lw_cultivation/{item}.png", cv2.IMREAD_UNCHANGED)
        icon = cv2.resize(icon, (bag.CELL, bag.CELL), interpolation=cv2.INTER_AREA)
        cell = tall[bottom - bag.CELL + 1 : bottom + 1, x - 96 : x + 96]
        alpha = icon[..., 3:] / 255
        cell[:] = cell * (1 - alpha) + icon[..., :3] * alpha
        cell[-8:] = BAR_BGR[bag.quality_of(item)]
        number = (x - 40, bottom + 46)
        cv2.putText(tall, str(index + 1), number, cv2.FONT_HERSHEY_SIMPLEX, 1, (255,) * 3, 2)
    end = max(0, (rows - 4) * bag.ROW_PITCH + 6)
    offsets = [*range(0, end, step), end]
    pages = []
    for offset in offsets:
        page = np.full((1440, 2560, 3), 30, np.uint8)
        part = tall[bag.GRID[0] + offset : bag.PILL_LIMIT + offset]
        page[bag.GRID[0] : bag.GRID[0] + len(part)] = part
        pages.append(page)
    return pages


class TestCultivationBag(unittest.TestCase):
    def reader(self, pages):
        amounts = {}

        def ocr_batch(boxes, frame):
            return [SimpleNamespace(name=amounts.setdefault(len(amounts), "1,234")) for _ in boxes]

        reader = bag.BagReader(Mock(ocr_batch=ocr_batch))
        rest = iter(pages[1:])

        def scroll(before):
            page = next(rest, None)
            return (before, 0) if page is None else (page, bag.scrolled_by(before, page))

        reader._scroll = scroll
        return reader

    def read(self, items, total=None):
        pages = bag_pages(items)
        return self.reader(pages)._read_pages(pages[0], total or len(items))

    def test_every_material_is_found_across_pages(self):
        self.assertEqual(set(self.read(ITEMS)), set(ITEMS))

    def test_missing_purple_tier_is_not_taken_from_its_green_twin(self):
        present = [item for item in ITEMS if item != "SkillUpMaterial_04_lv3"]
        self.assertEqual(set(self.read(present)), set(present))

    def test_full_last_row_ends_when_scrolling_stops(self):
        self.assertEqual(len(self.read(ITEMS[:42])), 42)

    def test_incomplete_bag_is_an_error_not_zero(self):
        with self.assertRaises(bag.BagReadError):
            self.read(ITEMS[:20], total=98)
        page = bag_pages(ITEMS)[0]
        page[bag.FIRST_BOTTOM - 8 : bag.FIRST_BOTTOM + 1, bag.COLUMNS[2] - 96 : bag.COLUMNS[2] + 96] = 30
        with self.assertRaises(bag.BagReadError):
            self.reader([page])._read_pages(page, 28)

    def test_amount_text(self):
        self.assertEqual(bag.parse_amount("6,825,624"), 6825624)
        self.assertEqual(bag.parse_amount(" 7 "), 7)
        for text in (None, "", "x2", "12a"):
            self.assertIsNone(bag.parse_amount(text))


if __name__ == "__main__":
    unittest.main()
