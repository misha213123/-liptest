import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_vivid import validate,grade_rgb,skin_weight,cube,vivid_filters,cinematic_values,cinematic_job

class VividTests(unittest.TestCase):
    def test_disabled(self):
        self.assertEqual(vivid_filters({}),[])
    def test_neutral(self):
        g=validate({"brightness":0,"contrast":100,"saturation":100,"gamma":100,
                    "skin":0,"shadows":0,"highlights":0,"temperature":0,"tint":0})
        for rgb in [(0,0,0),(1,1,1),(.4,.6,.7),(.7,.4,.2)]:
            for a,b in zip(rgb,grade_rgb(rgb,g)):
                self.assertAlmostEqual(a,b,places=6)
    def test_skin(self):
        self.assertGreater(skin_weight((.65,.42,.3)),skin_weight((.3,.42,.65)))
        g=validate({"skin":0})
        warm=(.65,.42,.3)
        self.assertGreater(sum(grade_rgb(warm,{**g,"skin":30})),sum(grade_rgb(warm,g)))
    def test_cinematic_split_toning(self):
        g=validate({"brightness":0,"contrast":100,"saturation":100,"gamma":100,
                    "skin":0,"shadows":0,"highlights":0,"temperature":0,"tint":0})
        c={**g,"cinema_warmth":65,"cinema_cool":70}
        shadow=grade_rgb((.25,.25,.25),c)
        self.assertGreater(shadow[2],shadow[0])
        self.assertEqual(grade_rgb((0,0,0),c),(0,0,0))
        self.assertEqual(grade_rgb((1,1,1),c),(1,1,1))
        self.assertEqual(cinematic_values({"cinematic_values":{"hdr":200}})["hdr"],100)
        self.assertEqual(cinematic_job({},None,0,1),{})

    def test_cube(self):
        self.assertEqual(len(cube(validate({}),2).splitlines()),12)
        with self.assertRaises(ValueError):
            validate({"skin":float("nan")})
