import sys
import unittest
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_video2x import is_shutdown_crash, validate_completed_video

class Video2XRecoveryTests(unittest.TestCase):
    def test_known_shutdown_exception(self):
        for code in (3221225477,-1073741819):
            self.assertTrue(is_shutdown_crash(code,["[info] Video processed successfully"]))
            self.assertFalse(is_shutdown_crash(code,["[error] Failed"]))
        self.assertFalse(is_shutdown_crash(1,["Video processed successfully"]))

    def test_expected_rife_boundary_frames_not_truncation(self):
        def probe(frames, fps):
            return SimpleNamespace(returncode=0,stderr="",stdout=json.dumps({
                "streams":[{"width":674,"height":540,"avg_frame_rate":f"{fps}/1",
                            "nb_read_frames":str(frames)}]}))
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"source.mkv"
            target=Path(tmp)/"rife.mp4"
            target.write_bytes(b"x"*2000)
            for multiplier in (2,3,4):
                expected=100*multiplier
                with patch("film_video2x.subprocess.run",
                           side_effect=[probe(100,25),probe(expected-(multiplier-1),25*multiplier)]):
                    result=validate_completed_video("ffprobe",source,target,"off",multiplier)
                self.assertEqual(result["missing"],multiplier-1)
            with patch("film_video2x.subprocess.run",
                       side_effect=[probe(100,25),probe(285,75)]):
                with self.assertRaises(RuntimeError):
                    validate_completed_video("ffprobe",source,target,"off",3)
