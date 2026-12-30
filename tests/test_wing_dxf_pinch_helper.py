import sys
import unittest

from wing_dxf import pinch_helper


class FakeCanvas:
    def __init__(self, left, top, width, height, pointer=(0, 0)):
        self._left, self._top = left, top
        self._width, self._height = width, height
        self._pointer = pointer
        self.zooms = []

    def winfo_rootx(self):
        return self._left

    def winfo_rooty(self):
        return self._top

    def winfo_width(self):
        return self._width

    def winfo_height(self):
        return self._height

    def winfo_pointerxy(self):
        return self._pointer

    def _zoom_at(self, x, y, factor):
        self.zooms.append((x, y, factor))


class PollTest(unittest.TestCase):
    def setUp(self):
        del pinch_helper._PENDING[:]

    def tearDown(self):
        del pinch_helper._PENDING[:]

    def test_accumulated_deltas_zoom_the_canvas_under_the_pointer(self):
        canvas = FakeCanvas(100, 50, 400, 300, pointer=(200, 150))
        helper = pinch_helper.PinchHelper([canvas])
        pinch_helper._PENDING.extend([0.10, 0.05])
        self.assertEqual(helper.poll(), 1)
        self.assertEqual(len(canvas.zooms), 1)
        x, y, factor = canvas.zooms[0]
        self.assertEqual((x, y), (100, 100))
        self.assertAlmostEqual(factor, 1.15)
        self.assertEqual(pinch_helper._PENDING, [])

    def test_pointer_outside_every_canvas_discards_the_gesture(self):
        canvas = FakeCanvas(0, 0, 400, 300, pointer=(900, 100))
        helper = pinch_helper.PinchHelper([canvas])
        pinch_helper._PENDING.append(0.2)
        self.assertEqual(helper.poll(), 0)
        self.assertEqual(canvas.zooms, [])
        self.assertEqual(pinch_helper._PENDING, [])

    def test_zero_net_delta_is_ignored(self):
        canvas = FakeCanvas(0, 0, 400, 300, pointer=(10, 10))
        helper = pinch_helper.PinchHelper([canvas])
        pinch_helper._PENDING.extend([0.1, -0.1])
        self.assertEqual(helper.poll(), 0)
        self.assertEqual(canvas.zooms, [])

    def test_empty_queue_is_a_no_op(self):
        helper = pinch_helper.PinchHelper(
            [FakeCanvas(0, 0, 10, 10)])
        self.assertEqual(helper.poll(), 0)

    def test_factor_is_clamped(self):
        canvas = FakeCanvas(0, 0, 400, 300, pointer=(10, 10))
        helper = pinch_helper.PinchHelper([canvas])
        pinch_helper._PENDING.append(5.0)
        self.assertEqual(helper.poll(), 1)
        self.assertEqual(canvas.zooms[0][2], 2.0)


class BridgeTest(unittest.TestCase):
    @unittest.skipIf(sys.platform == 'darwin', 'non-macOS only')
    def test_bridge_is_unavailable_off_macos(self):
        helper = pinch_helper.PinchHelper([])
        self.assertFalse(helper.available())
        self.assertFalse(helper.start())
        self.assertFalse(pinch_helper._install_bridge())


if __name__ == '__main__':
    unittest.main()
