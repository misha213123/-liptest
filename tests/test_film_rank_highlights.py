"""Regression tests for the comedy-only selection and its duration budget."""
import importlib.util
import pathlib
import re
import sys
import types
import unittest
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

story=load("rank_story_test",ROOT/"webjs/film_story.py")
captions=types.SimpleNamespace(_OBSCENE=re.compile(r"бля(?:ть)?|сука",re.I),_WORD=re.compile(r"[а-яё]+",re.I))
titles=load("rank_titles_test",ROOT/"webjs/film_rank_titles.py")
with patch.dict(sys.modules,{"film_highlights":types.SimpleNamespace(),"film_captions":captions,"film_story":story,"film_rank_titles":titles}):
    comedy=load("rank_comedy_test",ROOT/"webjs/film_rank_highlights.py")

class ComedyTests(unittest.TestCase):
    def setUp(self):
        self.units=[
            {"id":1,"start":0,"end":3,"speech_end":2.5,"gap":1.1,"start_safe":True,"end_safe":True,"text":"Ты серьёзно?"},
            {"id":2,"start":3,"end":7,"speech_end":6.5,"gap":.6,"start_safe":True,"end_safe":True,"text":"Блять, конечно!"},
            {"id":3,"start":7,"end":11,"speech_end":10.4,"gap":1.3,"start_safe":True,"end_safe":True,"text":"Вот это ответ."}]
        self.raw={"first":1,"punch":2,"last":3,"humor":90,"complete":True,"title":"Шутка","reason":"Есть ответ."}
    def test_single_word_title(self):
        self.assertEqual(titles.one_word("Золотой парашют"),"Парашют")
        self.assertEqual(titles.one_word("Дупло большое",manual=True),"Дупло")
        self.assertEqual(comedy.verify_candidate({**self.raw,"title":"Золотой парашют"},self.units,8,20,True)["title"],"Парашют")
    def test_completed_joke(self):
        c=comedy.verify_candidate(self.raw,self.units,8,20,True)
        self.assertEqual(c["end"],11)
        self.assertEqual(c["mat_count"],1)
    def test_no_cut_mid_exchange(self):
        self.assertIsNone(comedy.verify_candidate({**self.raw,"last":2},self.units,5,20,True))
        self.assertIsNone(comedy.verify_candidate({**self.raw,"complete":False},self.units,8,20,True))
        self.units[-1]["end_safe"]=False
        self.assertIsNone(comedy.verify_candidate(self.raw,self.units,8,20,True))
    def test_no_random_or_clean_scene(self):
        self.units[1]["text"]="Конечно."
        self.assertIsNone(comedy.verify_candidate(self.raw,self.units,8,20,True))
        self.assertIsNone(comedy.verify_candidate({**self.raw,"humor":30},self.units,8,20,False))
    def test_local_fill_exact_count(self):
        words=[]
        for i in range(6):
            start=i*15
            for j,word in enumerate(["Вот","это","сука","номер!"]):
                words.append({"start":start+j,"end":start+j+.6,"word":word})
            for j,word in enumerate(["Да","уж","точно."]):
                words.append({"start":start+4+j*.7,"end":start+4+j*.7+.4,"word":word})
        pool=comedy.local_comedy_candidates(words,100,4,12,True,10)
        chosen=comedy.choose_count(pool,6,60,12)
        self.assertEqual(len(chosen),6)
        self.assertTrue(all(c["mat_count"] and c["selection_source"]=="local" for c in chosen))
        self.assertEqual(comedy.local_comedy_candidates([{"start":0,"end":1,"word":"Привет"}],20,4,12,True,10),[])
    def test_total_and_nonoverlap(self):
        clips=[{"start":i*30,"end":i*30+20,"score":80+i} for i in range(10)]
        chosen=comedy.choose_budget(clips,10,90)
        self.assertEqual(len(chosen),4)
        self.assertLessEqual(sum(c["end"]-c["start"] for c in chosen),90)
        self.assertEqual(chosen[-1]["rank"],1)
        self.assertEqual(comedy.choose_budget([],8,90),[])
        full=comedy.choose_count(clips,8,60,20)
        self.assertEqual(len(full),8)
        self.assertEqual(sum(c["end"]-c["start"] for c in full),160)
        self.assertEqual(len(comedy.choose_count(clips[:3],8,60,20)),3)

if __name__=="__main__":
    unittest.main()
