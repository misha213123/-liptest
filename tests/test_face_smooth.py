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

    def test_profile_features_and_silhouette(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("OpenCV not installed")
        frame=np.full((160,160,3),(90,135,180),np.uint8)
        # Profile-like nose and off-centre mouth, dark background to the right.
        frame[:,125:]=(15,18,22)
        frame[70:87,98:124]=(40,65,90)
        frame[104:111,94:123]=(35,45,105)
        before=frame.copy()
        beauty_face(frame,(15,15,125,125),cv2,np,1.0,1.0)
        self.assertTrue(np.array_equal(before[:,125:],frame[:,125:]))
        self.assertTrue(np.array_equal(before[108:111,94:123],frame[108:111,94:123]))
        self.assertLessEqual(int(np.max(np.abs(frame[74:83,100:121].astype(int)-before[74:83,100:121].astype(int)))),4)
        self.assertLessEqual(int(np.max(np.abs(frame.astype(int)-before.astype(int)))),28)

    def test_strong_skin_retouch_reports_real_pixel_changes(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("OpenCV not installed")
        frame=np.full((120,120,3),(90,135,180),np.uint8)
        frame[::2,::2]+=10
        original=frame.copy()
        stats={"regions":0,"pixels":0}
        beauty_face(frame,(10,10,100,100),cv2,np,1.0,0.0,stats=stats)
        self.assertEqual(stats["regions"],1)
        self.assertGreater(stats["pixels"],100)
        self.assertLess(float(frame[60:75,40:80].std(axis=(0,1)).mean()),
                        .4*float(original[60:75,40:80].std(axis=(0,1)).mean()))
        self.assertTrue(np.array_equal(original[36:54,28:92],frame[36:54,28:92]))
