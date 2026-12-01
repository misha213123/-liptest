import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_video2x import only_settings
from film_beauty import settings, active, beauty_face


class FaceSmoothTests(unittest.TestCase):
    def test_independent_toggle(self):
        job=only_settings({"video2x_only":True,"video2x_upscale":"off","face_beauty":True,"beauty_skin":100,"beauty_tone":60})
        self.assertTrue(active(settings(job)))
        self.assertFalse(active(settings(only_settings({"video2x_only":True}))))
    def test_smoothing_mask(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("OpenCV not installed")
        frame=np.full((120,120,3),(90,135,180),np.uint8)
        frame[::2,::2]+=10
        original=frame.copy()
        beauty_face(frame,(10,10,100,100),cv2,np,1.0,0.0)
        self.assertTrue(np.array_equal(original[:10],frame[:10]))
        self.assertTrue(np.array_equal(original[36:54,28:92],frame[36:54,28:92]))
        self.assertLess(float(frame[60:75,40:80].std(axis=(0,1)).mean()),float(original[60:75,40:80].std(axis=(0,1)).mean()))
