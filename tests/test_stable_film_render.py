import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_render import serial_render_command, encode_resilient, is_access_violation


class StableRenderTests(unittest.TestCase):
    def test_graph_unchanged(self):
        graph="crop=400:720:0:0,hqdn3d=1:2:1:2,scale=1080:1920,ass=filename='a.ass'"
        original=["ffmpeg","-y","-filter_threads","4","-i","source.mp4","-vf",graph,
                  "-c:v","libx264","-threads:v","6","final.mp4"]
        stable=serial_render_command(original)
        self.assertEqual(stable[stable.index("-vf")+1],graph)
        self.assertEqual(stable[stable.index("-filter_threads")+1],"1")
        self.assertEqual(stable[-1],"final.mp4")
        self.assertEqual(stable[stable.index("-i")-2:stable.index("-i")],["-threads:v","1"])
        self.assertIn("6",original)
    def test_crash_retries_without_disabling_filters(self):
        cmd=["ffmpeg","-i","source.mp4","-vf","scale=1080:1920","-c:v","libx264","final.mp4"]
        with patch("film_render.encode_with_progress",side_effect=[RuntimeError("0xC0000005"),None]) as run:
            encode_resilient(cmd,5)
            self.assertEqual(run.call_count,2)
            self.assertEqual(run.call_args.args[0],serial_render_command(cmd))
    def test_other_errors_not_retried(self):
        with patch("film_render.encode_with_progress",side_effect=RuntimeError("No space left")) as run:
            with self.assertRaises(RuntimeError):encode_resilient(["ffmpeg"],5)
            self.assertEqual(run.call_count,1)
        self.assertTrue(is_access_violation(RuntimeError("0xc0000005")))
