import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_vivid import vivid_cleanup_filters

class VividCleanupTests(unittest.TestCase):
    def job(self, **values):
        return {"vivid_enabled":True,"vivid_values":values}
    def test_disabled(self):
        self.assertEqual(vivid_cleanup_filters({"vivid_enabled":False}),[])
        self.assertEqual(vivid_cleanup_filters(self.job(denoise=0,chroma_noise=0,deblock=0)),[])
    def test_default_order(self):
        f=vivid_cleanup_filters(self.job())
        self.assertTrue(f[0].startswith("deblock=filter=weak:"))
        self.assertTrue(f[1].startswith("hqdn3d="))
    def test_preview_temporal(self):
        f=vivid_cleanup_filters(self.job(deblock=0),preview=True)[0]
        self.assertTrue(f.endswith(":0.0010:0.0010"))
    def test_protection(self):
        def strength(p):
            return float(vivid_cleanup_filters(self.job(deblock=0,detail_protect=p))[0].split("=")[1].split(":")[0])
        self.assertLess(strength(100),strength(0))
