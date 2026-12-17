import unittest

from openmuse.api.control import ACTIONS, _browser_args, _computer_args
from work_agent_sdk.browser.actions import BROWSER_USER_INPUT


class ControlDragTest(unittest.TestCase):
    def test_drag_keeps_both_ends_in_each_coordinate_system(self):
        action = "left_click_drag"
        self.assertIn(action, ACTIONS)
        self.assertIn(action, BROWSER_USER_INPUT)
        drag = {"startX": 177, "startY": 36, "x": 0, "y": 12}
        self.assertEqual(_browser_args(action, drag), {
            "from": {"type": "coordinate", "x": 177, "y": 36},
            "target": {"type": "coordinate", "x": 0, "y": 12},
        })
        self.assertEqual(_computer_args(action, drag), {
            "start_coordinate": [177, 36], "coordinate": [0, 12],
        })
