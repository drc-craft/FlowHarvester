import threading
import unittest
from concurrent.futures import CancelledError

import numpy as np
from PIL import Image

from backend.jobs import SerialJobs
from backend.chroma import normalize_frames_to_square, track_screen


class EncodingTests(unittest.TestCase):
    def test_serial_cancel_progress_retry(self):
        queue = SerialJobs()
        self.addCleanup(queue.pool.shutdown)
        block, started = threading.Event(), threading.Event()
        calls = []

        def first(progress):
            progress(50)
            started.set()
            self.assertTrue(block.wait(5))
            calls.append("first")

        first_id, f = queue.submit("a","a","v","auto",first)
        self.assertTrue(started.wait(2))
        next_id, other = queue.submit("b","b","v","manual",lambda report:calls.append("next"))
        self.assertFalse(queue.cancel(first_id))
        self.assertEqual(queue.snapshot()[0]["progress"],50)
        self.assertTrue(queue.cancel(next_id))
        with self.assertRaises(CancelledError):
            other.result()
        self.assertIsNotNone(queue.retry(next_id))
        self.assertIsNone(queue.retry(next_id))
        self.assertEqual(calls,[])
        block.set()
        f.result(2)
        queue.pool.shutdown()
        self.assertEqual(calls,["first","next"])
        self.assertEqual(queue.snapshot()[-1]["status"],"done")

    def test_smooth_drift_and_occlusion(self):
        start = np.array([0,255,0],np.float32)
        rgb = np.full((90,160,3),[5,235,6],np.uint8)
        rgb[:,:24] = [255,0,0]
        rgb[:15,-15:] = [0,0,255]
        tracked = track_screen(rgb,start,start,"left_edge")
        self.assertEqual(tracked.tolist(),[1.25,250,1.5])
        rgb[:] = [255,0,0]
        np.testing.assert_equal(track_screen(rgb,tracked,start),tracked)

    def test_layout(self):
        frame = Image.new("RGBA",(20,40),"red")
        def place(anchor):
            _, _, info = normalize_frames_to_square([frame],square_size=201,override_ratio=.8,
                anchor=anchor,offset_x_px=9,foot_baseline_y=155)
            return info
        self.assertEqual(place("center")["paste_x"],69)
        self.assertEqual(place("center")["clipped_px"],[0,5,0,0])
        self.assertEqual(place("right_edge")["paste_x"],120)
        self.assertEqual(place("left_edge")["paste_x"],0)
        self.assertEqual(place("right_edge")["foot_y"],155)
        self.assertEqual(place("left_edge")["foot_y"],155)
        self.assertEqual(place("bottom_edge")["foot_y"],200)

    def test_preview_lane_and_latest_waiter(self):
        q = SerialJobs()
        self.addCleanup(q.pool.shutdown)
        self.addCleanup(q.previews.shutdown)
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        q.submit("s","p","a","manual",lambda _:gate.wait(5))
        q.submit("s","p","a","preview",lambda _:(entered.set(),gate.wait(5)))
        self.assertTrue(entered.wait(2))
        _, old = q.submit("s","p","a","preview",lambda _:0)
        _, new = q.submit("s","p","a","preview",lambda _:1)
        self.assertTrue(old.cancelled())
        gate.set()
        self.assertEqual(new.result(2),1)

    def test_l1_ratios_slots_and_duration(self):
        import json
        from pathlib import Path
        from backend.chroma import POSE_BOX_RATIO
        from backend.models import ChromaParams
        rows = json.loads((Path(__file__).parents[1]/"presets/l1_slots.json").read_text("utf8"))
        slots = {r["pose_id"]:r["slots"] for r in rows}
        self.assertEqual(len(slots),15)
        self.assertFalse(slots.keys()-POSE_BOX_RATIO.keys())
        for k, ratio in dict(walk_move=.88,window_sit=.76,snack_drink=.8,tantrum_sit_thump=.76,
                             idle_happy=.9,bottom_edge_peek=.78).items():
            self.assertEqual(POSE_BOX_RATIO[k],ratio)
        self.assertEqual(slots["work_focus"],["pose_work_laptop","work_typing"])
        self.assertEqual(slots["busy_overload"],["dizzy_overload","state_overload"])
        self.assertEqual(slots["bottom_edge_peek"],["peek_bottom"])
        ChromaParams(trim_start=120,trim_end=120)
        with self.assertRaises(ValueError):
            ChromaParams(trim_start=120.01)
