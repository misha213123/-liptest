import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_complete import PhraseEnds,select_complete
from film_story import Boundaries

class CompleteTests(unittest.TestCase):
    def test_phrase_extension(self):
        words=[{"start":i,"end":i+.85,"word":"слово"} for i in range(25)]
        words += [{"start":i,"end":i+.6,"word":"конец."} for i in range(27,39)]
        p=PhraseEnds(Boundaries(words,45))
        clip=p.adjust({"start":0,"end":20,"payoff":18},pmin:=10,30,"natural")
        self.assertIsNotNone(clip)
        self.assertGreaterEqual(clip["end"],24.85)
        self.assertTrue(p.b.safe(clip["end"]))
        self.assertIsNone(p.adjust({"start":0,"end":20,"payoff":18},10,21,"natural"))
    def test_cardinality_before_greedy_score(self):
        rows=[{"start":0,"end":30,"score":100},
              {"start":0,"end":15,"score":80},{"start":15,"end":30,"score":80}]
        result=select_complete(rows,2,"complete")
        self.assertEqual(len(result),2)
        self.assertEqual([x["start"] for x in result],[0,15])
    def test_local_count(self):
        words=[{"start":i,"end":i+.35,"word":"слово."} for i in range(250)]
        p=PhraseEnds(Boundaries(words,260))
        result=select_complete(p.local_candidates(12,20),12,"series")
        self.assertEqual(len(result),12)
        self.assertTrue(all(x["end"] in p.ends for x in result))
        self.assertTrue(all(a["end"]<=b["start"] for a,b in zip(result,result[1:])))
