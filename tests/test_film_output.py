import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_captions import caption_text
from film_exports import publish_final

class FilmOutputTests(unittest.TestCase):
    def test_partial_censor(self):
        self.assertEqual(caption_text("Блять, сука! рубля, хлеб, страхуй.",True,True),
                         "Б*#*ь с*#а рубля хлеб страхуй")
        self.assertEqual(caption_text("бля!",False,True),"б*я!")
        self.assertEqual(caption_text("бля",False,False),"бля")
    def test_flat_export(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"final.mp4";src.write_bytes(b"test")
            job={"export_title":"Грибы / сбой","export_part":2}
            a=publish_final(src,root/"exports",job,0,5)
            b=publish_final(src,root/"exports",job,0,5)
            self.assertTrue(a.startswith("002 — Грибы сбой"))
            self.assertNotEqual(a,b)
            self.assertEqual((root/"exports"/a).read_bytes(),b"test")
            self.assertTrue(src.exists())
