import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_video2x import is_shutdown_crash

class Video2XRecoveryTests(unittest.TestCase):
    def test_known_shutdown_exception(self):
        for code in (3221225477,-1073741819):
            self.assertTrue(is_shutdown_crash(code,["[info] Video processed successfully"]))
            self.assertFalse(is_shutdown_crash(code,["[error] Failed"]))
        self.assertFalse(is_shutdown_crash(1,["Video processed successfully"]))
