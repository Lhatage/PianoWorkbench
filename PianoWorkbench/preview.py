"""Render the arranged score with the bundled acoustic-piano samples and FFmpeg."""
from bisect import bisect_right
from dataclasses import dataclass,replace
from functools import lru_cache
from pathlib import Path
import struct
import subprocess

import imageio_ffmpeg
import numpy as np
from scipy.signal import butter, sosfilt

from scores import ROOT,pedal_intervals
from glissando import sounding_notes

RATE = 44100
BLOCK = 32768


def soundfont_chunks(data):
    def walk(start, end):
        while start + 8 <= end:
            name, size = struct.unpack_from('<4sI', data, start)
            body = start + 8
            if name in (b'RIFF', b'LIST'):
                yield from walk(body + 4, body + size)
            else:
                yield name, data[body:body + size]
            start = body + size + (size % 2)
    return dict(walk(0, len(data)))


@dataclass(frozen=True)
class Sample:
    pcm: np.ndarray
    loop_start: int
    loop_end: int
    step: float


@lru_cache(maxsize=1)
def piano_keys():
    chunks = soundfont_chunks(memoryview((ROOT/'audio/TimGM6mb.sf2').read_bytes()))
    def records(name, fmt):
        return list(struct.iter_unpack(fmt, chunks[name]))
    presets = records(b'phdr', '<20sHHHIII')
    bags = records(b'pbag', '<HH')
    generators = records(b'pgen', '<HH')
    instruments = records(b'inst', '<20sH')
    zones = records(b'ibag', '<HH')
    settings = records(b'igen', '<Hh')
    headers = records(b'shdr', '<20sIIIIIBbHH')
    wave = np.frombuffer(chunks[b'smpl'], '<i2')
    piano = next(i for i,p in enumerate(presets) if p[1:3] == (0,0))
    keys = {}
    for b in range(presets[piano][3], presets[piano+1][3]):
        instrument = dict(generators[bags[b][0]:bags[b+1][0]]).get(41)
        if instrument is None:continue
        for i in range(instruments[instrument][1], instruments[instrument+1][1]):
            zone = dict(settings[zones[i][0]:zones[i+1][0]])
            if 53 not in zone:continue
            _,start,end,loop_start,loop_end,rate,root,correction,_,_ = headers[zone[53]]
            pcm = wave[start:end].astype(np.float32) / 32768
            base = zone.get(58, root)
            cents = zone.get(52,0) + 100*zone.get(51,0) + correction
            key_range = zone.get(43, 0x7f00)
            for pitch in range(key_range & 255, (key_range >> 8) + 1):
                step = rate / RATE * 2**((pitch-base+cents/100)/12)
                keys[pitch] = Sample(pcm,loop_start-start,loop_end-start,step)
    if not all(k in keys for k in range(21,109)):
        raise ValueError('钢琴采样缺少音区，请修复安装。')
    for pitch in range(128):
        if pitch not in keys:
            nearest=min(keys,key=lambda k:abs(k-pitch))
            original=keys[nearest]
            keys[pitch]=replace(original,step=original.step*2**((pitch-nearest)/12))
    return keys


@dataclass(frozen=True)
class Strike:
    start: int
    off: int
    pitch: int
    velocity: int
    resonant: bool = False

    @property
    def end(self):
        release = (.52 if self.pitch<60 else .37) if self.resonant else (.26 if self.pitch<60 else .20)
        return self.off + round(RATE * release)


def performance(score):
    # Touching pedal intervals represent a lift and fresh depression at that tick.
    intervals = pedal_intervals(score.pedals)
    starts = [a for a,b in intervals]
    lifts = {b for a,b in intervals}
    attacks = {}
    for n in sounding_notes(score):
        key = (n.q,n.p)
        off,velocity = attacks.get(key,(n.e,n.v))
        attacks[key] = max(off,n.e),max(velocity,n.v)
    @lru_cache(maxsize=None)
    def frame(q):
        return round(score.seconds(q)*RATE)
    next_attack = {}
    strikes = []
    for (q,p),(off,v) in sorted(attacks.items(),reverse=True):
        i = bisect_right(starts,off)-1
        resonant = (i>=0 and off<intervals[i][1]) or off in lifts
        if i>=0 and off not in lifts and off<intervals[i][1]:
            off = intervals[i][1]
        off = min(off,next_attack.get(p,off))
        strikes.append(Strike(frame(q),max(frame(q)+1,frame(off)),p,v,resonant))
        next_attack[p] = q
    strikes.reverse()
    total = max(frame(score.bars[-1]),max(n.end for n in strikes))
    return strikes,total


@lru_cache(maxsize=128)
def tone_filter(velocity):
    return butter(2,min(.45*RATE,2600+60*velocity),fs=RATE,output='sos')


class Voice:
    def __init__(self,n,keys):
        self.note = n
        self.sample = keys[n.pitch]
        self.filter_state = np.zeros((1,2))
        pan = np.clip((n.pitch-64)/100,-.24,.24)
        self.gains = np.sqrt([(1-pan)/2,(1+pan)/2])*(n.velocity/127)**1.6

    def mix(self,block,offset):
        n,s = self.note,self.sample
        a = max(offset,n.start)
        b = min(offset+len(block),n.end)
        if b<=a:return
        ages = np.arange(a-n.start,b-n.start)
        pos = ages * s.step
        wrapped = pos>=s.loop_end
        pos[wrapped] = s.loop_start + (pos[wrapped]-s.loop_start)%(s.loop_end-s.loop_start)
        i = pos.astype(np.intp)
        j = np.where(i+1<s.loop_end,i+1,s.loop_start)
        signal = s.pcm[i] + (s.pcm[j]-s.pcm[i])*(pos-i)
        t = ages/RATE
        loop_time = s.loop_start/(s.step*RATE)
        decay = 1.4+max(0,72-n.pitch)*.045
        envelope = np.exp(-np.maximum(0,t-loop_time)/decay)*np.minimum(1,t/.002)
        release = np.maximum(0,ages-(n.off-n.start))/(n.end-n.off)
        envelope *= np.exp(-6*release)*(1-release**4)
        signal,self.filter_state = sosfilt(tone_filter(n.velocity),signal*envelope,zi=self.filter_state)
        block[a-offset:b-offset] += signal[:,None]*self.gains


def audio_blocks(strikes,total,keys):
    active = []
    index = 0
    for offset in range(0,total,BLOCK):
        block = np.zeros((min(BLOCK,total-offset),2),dtype='<f4')
        active = [v for v in active if v.note.end>offset]
        while index<len(strikes) and strikes[index].start<offset+len(block):
            active.append(Voice(strikes[index],keys))
            index += 1
        for voice in active:voice.mix(block,offset)
        yield block


def render_audio(score,target):
    target = Path(target)
    raw = target.with_suffix('.f32')
    try:
        strikes,total = performance(score)
        keys = piano_keys()
        peak = 0.
        with raw.open('wb') as stream:
            for block in audio_blocks(strikes,total,keys):
                peak = max(peak,float(np.max(np.abs(block))))
                stream.write(block.tobytes())
        gain = min(3.,.90/max(peak,1e-8))
        codec = ['-c:a','pcm_s16le'] if target.suffix.lower()=='.wav' else ['-c:a','libmp3lame','-q:a','2']
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-y','-f','f32le',
               '-ar',str(RATE),'-ac','2','-i',str(raw),'-af',f'volume={gain:.8f}',
               *codec,'-metadata',f'title={score.title}',str(target)]
        run = subprocess.run(cmd,capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if run.returncode:
            (target.parent/'mp3.log').write_bytes(run.stderr)
            raise ValueError('钢琴试听音频编码失败。')
    finally:
        raw.unlink(missing_ok=True)


def write_mp3(score,target):
    render_audio(score,target)
