import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_vivid import (validate,grade_rgb,skin_weight,cube,vivid_filters,cinematic_values,cinematic_job,
                        adaptive_job,adaptive_gamma,stable_exposure,stable_tone_rgb,select_exposure_frame)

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

    def test_cinematic_keeps_manual_settings(self):
        manual=validate({"clarity":73,"sharpness":91,"denoise":12,"gamma":103,
                         "brightness":1,"contrast":125,"shadows":0})
        job={"vivid_enabled":True,"cinematic_enabled":True,
             "cinematic_values":{"exposure":0},"vivid_values":manual}
        with patch.dict(sys.modules,{"cv2":None}):
            resolved=cinematic_job(job,None,0,1)
        self.assertEqual(resolved["vivid_values"],manual)
        self.assertEqual(job["vivid_values"],manual)

    def test_cinematic_hdr_keeps_black(self):
        g=validate({"brightness":0,"contrast":100,"saturation":100,"gamma":100,
                    "skin":0,"shadows":0,"highlights":0,"temperature":0,"tint":0})
        c={**g,"cinema_hdr":100}
        self.assertEqual(grade_rgb((0,0,0),c),(0,0,0))
        self.assertLess(grade_rgb((.2,.2,.2),c)[0],.2)
        self.assertGreater(grade_rgb((.7,.7,.7),c)[0],.7)

    def test_stable_adaptive_tone(self):
        samples=[[1,45,95,False],[3,48,100,False],[5,150,235,True],[7,155,240,False]]
        gamma=stable_exposure(samples,75)
        self.assertGreater(gamma,1.3)
        dark=stable_tone_rgb((.2,.2,.2),gamma)[0]
        bright=stable_tone_rgb((.85,.85,.85),gamma)[0]
        self.assertGreater(dark,.2)
        self.assertLess(bright-.85,.02)
        self.assertEqual(stable_tone_rgb((0,0,0),gamma),(0,0,0))
        self.assertEqual(stable_tone_rgb((1,1,1),gamma),(1,1,1))
        self.assertEqual(stable_exposure(samples,0),1.)
        self.assertLess(select_exposure_frame(samples,"dark"),select_exposure_frame(samples,"light"))

    def test_preview_and_render_have_identical_adaptive_gamma(self):
        samples=[[1,40,90,False],[3,150,235,True]]
        job={"vivid_enabled":True,"adaptive_ultra_hdr":True}
        render=adaptive_job(job,None,0,5,samples=samples)
        for t in (0,1,2,3,4):
            preview=adaptive_job(job,None,0,5,frame_time=t,samples=samples)
            self.assertEqual(preview["_adaptive_gamma"],render["_adaptive_gamma"])
        with patch("film_vivid.atomic_write"):
            filters=vivid_filters(render)
        self.assertFalse(any(f.startswith("eq=") for f in filters))

    def test_adaptive_opt_in_and_manual_controls(self):
        manual=validate({"brightness":2,"contrast":125,"sharpness":90})
        job={"vivid_enabled":True,"cinematic_enabled":True,"vivid_values":manual}
        self.assertIs(adaptive_job(job,None,0,10),job)
        enabled={**job,"adaptive_ultra_hdr":True,"adaptive_hdr_strength":75}
        self.assertIs(cinematic_job(enabled,None,0,10),enabled)
        samples=[[1,40,90,False],[5,150,235,True]]
        preview=adaptive_job(enabled,None,0,10,frame_time=1,samples=samples)
        self.assertGreater(float(preview["_adaptive_gamma"]),1.2)
        self.assertEqual(preview["vivid_values"],manual)
        self.assertNotIn("_adaptive_gamma",enabled)

    def test_cube(self):
        self.assertEqual(len(cube(validate({}),2).splitlines()),12)
        with self.assertRaises(ValueError):
            validate({"skin":float("nan")})
