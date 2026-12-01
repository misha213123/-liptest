import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_vivid import (validate,grade_rgb,skin_weight,cube,vivid_filters,cinematic_values,cinematic_job,
                        adaptive_job,adaptive_gamma,exposure_curve,exposure_at,exposure_expression,select_exposure_frame)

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

    def test_adaptive_dark_and_light(self):
        samples=[[1,45,95,False],[3,48,100,False],[5,150,235,True],[7,155,240,False]]
        curve=exposure_curve(samples,75)
        self.assertGreater(curve[0][1],1.3)
        self.assertLess(curve[2][1],curve[0][1])
        self.assertAlmostEqual(exposure_at(curve,3.999),exposure_at(curve,4.001),delta=.001)
        self.assertAlmostEqual(curve[-1][1],1.,delta=.025)
        self.assertEqual(adaptive_gamma(0,0,100),1.)
        self.assertEqual(adaptive_gamma(40,100,0),1.)
        self.assertLess(select_exposure_frame(samples,"dark"),select_exposure_frame(samples,"light"))
        self.assertIn("if(lt(t,",exposure_expression(curve))

    def test_adaptive_suppresses_single_flash(self):
        samples=[[1,45,95,False],[2.5,160,240,True],[4,45,95,True]]
        curve=exposure_curve(samples,75)
        self.assertEqual(curve[0][1],curve[1][1])
        self.assertEqual(curve[1][1],curve[2][1])

    def test_adaptive_rate_bound_and_continuity(self):
        samples=[[1,20,60,False],[2.5,160,240,True],[4,160,240,False],
                 [5.5,20,60,True],[7,20,60,False]]
        curve=exposure_curve(samples,100)
        for i in range(1,481):
            a=exposure_at(curve,(i-1)/60)
            b=exposure_at(curve,i/60)
            self.assertLessEqual(abs(b-a),.221/60)
        self.assertNotEqual(curve[0][1],curve[-2][1])

    def test_adaptive_opt_in_and_manual_controls(self):
        manual=validate({"brightness":2,"contrast":125,"sharpness":90})
        job={"vivid_enabled":True,"cinematic_enabled":True,"vivid_values":manual}
        self.assertIs(adaptive_job(job,None,0,10),job)
        enabled={**job,"adaptive_ultra_hdr":True,"adaptive_hdr_strength":75}
        self.assertIs(cinematic_job(enabled,None,0,10),enabled)
        samples=[[1,40,90,False],[5,150,235,True]]
        preview=adaptive_job(enabled,None,0,10,frame_time=1,samples=samples)
        self.assertGreater(float(preview["_adaptive_gamma"]),1.3)
        self.assertEqual(preview["vivid_values"],manual)
        self.assertNotIn("_adaptive_gamma",enabled)

    def test_cube(self):
        self.assertEqual(len(cube(validate({}),2).splitlines()),12)
        with self.assertRaises(ValueError):
            validate({"skin":float("nan")})
