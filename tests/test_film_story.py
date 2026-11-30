import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'webjs'))
import unittest
from film_story import Boundaries, adjust_candidate, full_episode, select_story

class StoryDirectorTests(unittest.TestCase):
    def test_full_episode_no_gaps(self):
        for duration in (8,91,181,1389.12,7200):
            b=Boundaries([],duration,range(40,int(duration),42))
            parts=full_episode(duration,45,90,b)
            self.assertEqual(parts[0]["start"],0)
            self.assertEqual(parts[-1]["end"],round(duration,2))
            self.assertTrue(all(a["end"]==z["start"] for a,z in zip(parts,parts[1:])))
            self.assertTrue(all(0<x["duration"]<=90.01 for x in parts))

    def test_extend_after_payoff(self):
        words=[{"start":t,"end":t+.8,"word":"слово"} for t in range(60)]
        b=Boundaries(words,60,[36,39,45])
        clip=adjust_candidate({"start":1,"end":35,"payoff":34},b,20,45,"complete")
        self.assertIsNotNone(clip)
        self.assertGreaterEqual(clip["end"],36)
        self.assertTrue(b.safe(clip["end"]))

    def test_never_cut_inside_a_word_when_boundary_available(self):
        b=Boundaries([{"start":39,"end":43,"word":"длинное"}],90,[40,45],[])
        self.assertFalse(b.safe(40))
        self.assertEqual(b.nearest(40,38,47),43)

    def test_story_and_series_order(self):
        items=[{"start":40,"end":60,"score":99,"thread":"a"},{"start":0,"end":20,"score":80,"thread":"a"},
               {"start":25,"end":35,"score":90,"thread":"b"}]
        self.assertEqual([x["start"] for x in select_story(items,3,"series")],[0,25,40])
        self.assertEqual([x["start"] for x in select_story(items,3,"story")],[0,40])

if __name__=="__main__":
    unittest.main()
