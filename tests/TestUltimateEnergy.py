import unittest

import cv2
import numpy as np

from src.lw.ultimate_energy import PURPLE_RING, RED_RING, RING_CENTER, ultimate_energy


def _frame(energy, color=PURPLE_RING, size=(2560, 1440), sides="both"):
    """The ring as the game draws it: lit up to the height of the energy share."""

    width, height = size
    frame = np.full((height, width, 3), (96, 60, 40), np.uint8)
    center = (round(RING_CENTER[0] * width), round(RING_CENTER[1] * height))
    ring = np.zeros((height, width), np.uint8)
    radius = 60 / 1440 * height
    cv2.circle(ring, center, round(radius), 255, max(2, round(5 / 1440 * height)))
    ring[: round(center[1] + radius - 2 * radius * energy)] = 0
    if sides == "left":
        ring[:, center[0] :] = 0
    frame[ring > 0] = color
    return frame


class TestUltimateEnergy(unittest.TestCase):
    def test_reads_the_height_of_the_ring(self):
        for size in ((2560, 1440), (1920, 1080), (1600, 900)):
            for energy in (0.15, 0.5, 0.9, 0.97):
                with self.subTest(size=size, energy=energy):
                    self.assertAlmostEqual(
                        ultimate_energy(_frame(energy, size=size), PURPLE_RING), energy, delta=0.025
                    )

    def test_another_element_reads_empty(self):
        self.assertEqual(ultimate_energy(_frame(0.5, RED_RING), PURPLE_RING), 0.0)
        self.assertGreater(ultimate_energy(_frame(0.5, RED_RING), RED_RING), 0.45)

    def test_uneven_sides_or_no_frame_are_unclear(self):
        self.assertIsNone(ultimate_energy(_frame(0.5, sides="left"), PURPLE_RING))
        self.assertIsNone(ultimate_energy(None, PURPLE_RING))


if __name__ == "__main__":
    unittest.main()
