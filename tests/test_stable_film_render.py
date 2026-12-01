import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_render import (serial_render_command, encode_resilient, is_access_violation,
                         export_bitrate, apply_delivery_bitrate, encode_accelerated)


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

    def test_delivery_profiles(self):
        self.assertEqual(export_bitrate("compact",1080),8000)
        self.assertEqual(export_bitrate("high",1080),12000)
        self.assertEqual(export_bitrate("ultra",1080),20000)
        self.assertEqual(export_bitrate("high",2160),48000)
        with self.assertRaises(ValueError):
            export_bitrate("invalid",1080)

    def test_delivery_bitrate_preserves_filters(self):
        cmd=["ffmpeg","-i","source.mp4","-vf","scale=1080:1920",
             "-c:v","libx264","-crf","15","final.mp4"]
        bounded=apply_delivery_bitrate(cmd,12000)
        self.assertNotIn("-crf",bounded)
        self.assertEqual(bounded[bounded.index("-b:v")+1],"12000k")
        self.assertEqual(bounded[bounded.index("-maxrate")+1],"15000k")
        self.assertEqual(bounded[bounded.index("-vf")+1],"scale=1080:1920")
        self.assertEqual(bounded[-1],"final.mp4")
        self.assertIn("-crf",cmd)

    def test_nvenc_delivery_and_cpu_fallback(self):
        cmd=["ffmpeg","-i","source.mp4","-vf","scale=1080:1920",
             "-c:v","libx264","-preset","medium","-crf","15","final.mp4"]
        with patch("film_render.nvenc_ready",return_value=True), \
             patch("film_render._NVENC_BINARY","ffmpeg"), \
             patch("film_render.encode_resilient",side_effect=[RuntimeError("GPU error"),None]) as run:
            encode_accelerated(cmd,5,delivery_kbps=12000)
        self.assertEqual(run.call_count,2)
        gpu,cpu=[call.args[0] for call in run.call_args_list]
        self.assertIn("h264_nvenc",gpu)
        self.assertIn("libx264",cpu)
        self.assertNotIn("-cq",gpu)
        self.assertNotIn("-crf",cpu)
        for args in (gpu,cpu):
            self.assertEqual(args[args.index("-b:v")+1],"12000k")
            self.assertEqual(args[args.index("-maxrate")+1],"15000k")

    def test_unrestricted_ai_intermediate(self):
        cmd=["ffmpeg","-i","source.mp4","-c:v","libx264","-crf","15","prepared.mp4"]
        with patch("film_render.encode_resilient") as run:
            encode_accelerated(cmd,5,turbo=False)
        self.assertEqual(run.call_args.args[0],cmd)
