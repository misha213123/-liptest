"""Isolated tests for montage timing, subtitle reuse and scene tracking."""
import importlib.util
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

MODULE = pathlib.Path(__file__).resolve().parents[1] / "webjs" / "film_rank_batch.py"
film = types.SimpleNamespace(FFMPEG="ffmpeg", sec=lambda value: sum(float(v)*60**i for i,v in enumerate(reversed(value.split(":")))))
spec = importlib.util.spec_from_file_location("rank_batch_test_module", MODULE)
batch = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"film_render": film}):
    spec.loader.exec_module(batch)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.scenes = [{"start": 10, "end": 12, "rank_reveal": 2},
                       {"start": 31, "end": 34, "rank_reveal": 1}]
        self.rate, self.timeline = batch.batch_timeline(self.scenes, 25)

    def test_timeline(self):
        self.assertEqual(self.timeline, [(0,2,2,50),(2,5,1,75)])
        command = batch.build_assembly_command("input.mp4","output.mkv",self.scenes,self.rate,self.timeline,True)
        self.assertIn("ffv1",command)
        self.assertIn("pcm_s24le",command)
        graph = command[command.index("-filter_complex")+1]
        self.assertIn("concat=n=2:v=1:a=1",graph)
        self.assertIn("trim=end_frame=75",graph)

    def test_subtitles_keep_original_source_and_shift_events(self):
        calls=[]
        def original(source,start,end,out,*args,**kwargs):
            calls.append((source,start,end))
            p=out/"subtitles.ass"
            p.write_text("[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                         "Dialogue: 0,0:00:00.25,0:00:01.00,Default,,0,0,0,,hello, world\n",encoding="utf-8")
            return p,1
        with tempfile.TemporaryDirectory() as tmp:
            out=pathlib.Path(tmp)
            p,count=batch.merge_subtitles("original",self.scenes,self.timeline,original)("joined",0,5,out,1080,1920)
            self.assertEqual(calls,[("original",10,12),("original",31,34)])
            self.assertEqual(count,2)
            self.assertIn("0:00:02.25,0:00:03.00",p.read_text(encoding="utf-8"))

    def test_tracking_resets_at_cut(self):
        calls=[]
        def tracker(source,start,duration,*args):
            calls.append((source,start,duration))
            return [(0,10,20),(duration,30,40)] if start==10 else []
        points=batch.scene_tracking("original",self.scenes,self.timeline,tracker)("joined",0,5,100,80)
        self.assertEqual(calls,[("original",10,2),("original",31,3)])
        self.assertEqual(points,[(0,10,20),(2,30,40),(2,50,40),(5,50,40)])

if __name__=="__main__":
    unittest.main()
