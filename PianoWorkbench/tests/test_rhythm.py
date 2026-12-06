"""Regression tests for pulse aliases, bowed re-attacks and readable rhythm."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import unittest
import numpy as np
from rhythm import band_pulse,band_origin,audit_text,Timing
from engrave import readable_duration
from ensemble import lines,phrase_events


def empty_data(seconds):
    size=round(seconds/.02)
    return {'drums':np.zeros(size),**{k:(np.zeros((size,88),'f'),np.zeros((size,88),'f'),np.full(size,.05))
            for k in ('other','guitar','piano','bass')}}


class RhythmTests(unittest.TestCase):
    def test_long_fractional_tempo_not_half_alias(self):
        data=empty_data(180)
        t=np.arange(.17,179,60/160.1/2)
        data['drums'][np.rint(t/.02).astype(int)]=.1
        fit=band_pulse(data,.02,(80.5,False))
        self.assertAlmostEqual(fit.bpm,160.1,delta=.03)
        self.assertTrue(fit.confident)
        origin=band_origin(data,fit.bpm,.23,.02)
        self.assertLessEqual(origin,.23)
        self.assertLess(.23-origin,60/fit.bpm/2)

    def test_silence_cannot_validate_tempo(self):
        fit=band_pulse(empty_data(3),.02,(98.25,True))
        self.assertEqual(fit.bpm,98.25)
        self.assertFalse(fit.confident)

    def test_short_clip_retains_original_tempo_precision(self):
        data=empty_data(10)
        data['drums'][np.rint(np.arange(.15,9.9,60/98.25/2)/.02).astype(int)]=.1
        fit=band_pulse(data,.02,(98.25,True))
        self.assertEqual(fit.bpm,98.25)

    def test_manual_mismatch_is_explicit(self):
        fit=Timing(160.09,True,0,.4)
        self.assertIn('已保留手填值',audit_text(fit,80))
        self.assertIn('160.09',audit_text(fit,80))

    def test_piano_harmonic_does_not_rebow_sustained_string(self):
        data=empty_data(4)
        data['other'][0][:,72-21]=.9
        data['other'][1][0:3,72-21]=.9
        data['other'][1][100:103,72-21]=.9  # A genuine same-pitch re-bow.
        data['piano'][0][:,72-21]=.35
        for i in range(0,200,25):data['piano'][1][i:i+3,72-21]=.85
        lead,_,on,sal,*_=lines(data,120)
        notes=phrase_events(lead,on,sal)
        self.assertEqual([n.p for n in notes],[72,72])
        self.assertEqual([n.q for n in notes],[0,1920])

    def test_real_strong_beat_dotted_eighth_survives(self):
        self.assertTrue(readable_duration(0,360,240,True,0,1920,(4,4)))

    def test_weak_sixteenth_does_not_hide_half_beat(self):
        self.assertFalse(readable_duration(120,360,240,True,0,1920,(4,4)))

    def test_weak_onset_exposes_next_beat(self):
        self.assertFalse(readable_duration(240,720,480,True,0,1920,(4,4)))

    def test_compound_meter_keeps_dotted_quarter(self):
        self.assertTrue(readable_duration(0,720,480,True,0,1440,(6,8)))
        self.assertTrue(readable_duration(720,720,480,True,0,1440,(6,8)))

    def test_whole_bar_rest_is_preserved(self):
        self.assertTrue(readable_duration(0,1920,1920,False,0,1920,(4,4),True))
        self.assertFalse(readable_duration(480,1440,960,True,0,1920,(4,4),True))


if __name__=='__main__':unittest.main()
