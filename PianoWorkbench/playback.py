"""Read-only score layout, shared performance timeline and Windows audio transport."""
from bisect import bisect_left,bisect_right
from collections import defaultdict
from dataclasses import dataclass,replace
from functools import lru_cache
from itertools import accumulate
from pathlib import Path
import ctypes
import json
import mmap
import shutil
import subprocess
import wave

import imageio_ffmpeg
import pymupdf as fitz

from engrave import grids,write_pdf
from fingering import first_measure,select_bars
from headmap import strip_marks
from keyboard import pedal_phrasing
from optical_review import review_score
from practice import CACHE,reprint_older,scan_layout,write_practice
from preview import RATE,performance,render_audio
from glissando import sounding_notes,line_segments,transfer_slides
from scores import ROOT,checked_page_digest,from_json,library_key,load_score


@dataclass(frozen=True)
class TimedNote:
    start: float
    end: float
    damp: float
    pitch: int
    hand: str
    heads: tuple
    next_attack: float|None = None


class Timeline:
    def __init__(self,score,heads):
        seconds=lru_cache(maxsize=None)(score.seconds)
        strikes,frames=performance(score)
        sounding={}
        next_attack={}
        for n in reversed(strikes):
            sounding[n.start,n.pitch]=n.off/RATE,next_attack.get(n.pitch)
            next_attack[n.pitch]=n.start/RATE
        self.duration=frames/RATE
        self.bars=[seconds(q) for q in score.bars]
        self.first=first_measure(score)
        positions=defaultdict(lambda:defaultdict(list))
        self.printed=[]
        for q,p,page,x,y,*extra in heads:
            hand=extra[0] if extra else ''
            positions[p,hand][q].append((page,x,y))
            self.printed.append((seconds(q),page))
        offsets={key:sorted(by_tick) for key,by_tick in positions.items()}
        notes=[]
        for n in sounding_notes(score):
            start=seconds(n.q)
            head_events=[]
            for key in (() if n.role=='glissando' else dict.fromkeys(((n.p,n.h),(n.p,'')))):
                ticks=offsets.get(key,())
                for q in ticks[bisect_left(ticks,n.q):bisect_left(ticks,n.e)]:
                    head_events.append((seconds(q),positions[key][q]))
            if n.role=='glissando':
                g=next((g for g in score.glissandi if g.hand==n.h and g.q<n.q<g.end and min(g.p,g.last)<n.p<max(g.p,g.last)),None)
                if g:
                    def point(t,p):
                        return next((pt for h in (g.hand,'','R','L') for pt in positions[p,h].get(t,())),None)
                    a=point(g.q,g.p);b=point(g.end,g.last)
                    if a and b:
                        seg=line_segments(a,b,g.last>g.p)
                        fraction=(n.q-g.q)/(g.end-g.q)*len(seg)
                        i=min(int(fraction),len(seg)-1);u=fraction-i
                        pg,x,y,x2,y2=seg[i]
                        head_events=[(start,[(pg,x+(x2-x)*u,y+(y2-y)*u)])]
                        self.printed.append((start,pg))
            hand=n.h if n.h in ('L','R') else ('L' if n.p<60 else 'R')
            damp,following=sounding[round(start*RATE),n.p]
            notes.append(TimedNote(start,min(seconds(n.e),damp),damp,n.p,hand,tuple(sorted(head_events)),following))
        self.printed.sort()
        self.print_times=[s for s,_ in self.printed]
        self.notes=sorted(notes,key=lambda n:n.start)
        self.starts=[n.start for n in self.notes]
        self.ends=list(accumulate((max(n.end,n.damp) for n in self.notes),max))
        self.pedals=[(seconds(a),seconds(b)) for a,b in sorted(score.pedals)]
        self.down=[a for a,_ in self.pedals]
        self.lifts=list(accumulate((b for _,b in self.pedals),max))

    def window(self,t,horizon=0):
        return self.notes[bisect_right(self.ends,t):bisect_right(self.starts,t+horizon)]

    def page_at(self,t):
        i=bisect_right(self.print_times,t)-1
        return self.printed[max(0,i)][1] if self.printed else 0

    def pedal_down(self,t):
        i=bisect_right(self.down,t)-1
        return i>=0 and t<self.lifts[i]


class Playlist:
    """Translate a seek position in the selection to a position in the full recording."""
    def __init__(self,timeline,selected=None):
        self.spans=[]
        if selected is None:self.spans=[(0,timeline.duration)]
        else:
            for i in sorted(selected):
                a,b=timeline.bars[i:i+2]
                if i==len(timeline.bars)-2:b=timeline.duration
                if self.spans and self.spans[-1][1]==a:self.spans[-1]=(self.spans[-1][0],b)
                else:self.spans.append((a,b))
        self.offsets=[0,*accumulate(b-a for a,b in self.spans)]
        self.duration=self.offsets[-1]

    def locate(self,position):
        t=min(self.duration,max(0,position))
        i=min(len(self.spans)-1,bisect_right(self.offsets,t)-1)
        return i,self.spans[i][0]+t-self.offsets[i]


def sheet_for_preview(source,job,mode,limits,update,reads=None):
    if reads is not None and reads.exact_preview is not None:
        raw,heads=reads.exact_preview
        update('正在复用当前文件的音符和符头位置…')
        return from_json(raw),json.loads(heads),source,'原谱'
    def original(score,heads):
        if reads is not None:
            reads.exact_preview=score.dump(),json.dumps(heads)
        return score,heads,source,'原谱'
    with fitz.open(source) as pdf:
        if pdf.needs_pass:raise ValueError('请先解锁 PDF。')
        previous=strip_marks(pdf)
        names=pdf.embfile_names()
        hashes=[checked_page_digest(pdf,i,reads) for i in range(len(pdf))]
        if {'piano-workbench.json','piano-workbench-heads.json','piano-workbench-pages.json'}<=set(names):
            if json.loads(pdf.embfile_get('piano-workbench-pages.json'))==hashes:
                raw=pdf.embfile_get('piano-workbench.json')
                score=from_json(raw);heads=json.loads(pdf.embfile_get('piano-workbench-heads.json'))
                if 'glissandi' not in json.loads(raw):
                    from printed_slides import recover
                    recover(pdf,score,heads)
                return original(score,heads)
        known=library_key(pdf,source,reads)
        if known:
            key,_=known
            anchors=ROOT/'library'/(key+'.heads')
            if anchors.exists():return original(from_json((ROOT/'library'/(key+'.json')).read_bytes()),json.loads(anchors.read_bytes()))
        if CACHE in names:
            try:
                cache=json.loads(pdf.embfile_get(CACHE))
                if cache['version']==2 and cache['pages']==hashes:
                    label='原谱' if cache['verified']=='engraved' else '扫描原谱 · 光学识谱'
                    score=from_json(json.dumps(cache['score']))
                    if 'glissandi' not in cache['score']:
                        from printed_slides import recover
                        recover(pdf,score,cache['heads'])
                    return score,cache['heads'],source,label
            except (ValueError,KeyError,TypeError):pass
        read_source=source
        if previous:
            read_source=job/'unmarked.pdf'
            pdf.save(read_source,deflate=True)
        score=load_score(read_source,job,update,reads=reads)
        if score.origin=='PDF 内嵌音符':
            heads=reprint_older(score,pdf,job,hashes)
            if heads:return original(score,heads)
        if score.origin.startswith('Audiveris'):
            folder=job
            if mode=='评估':
                initial=score
                score,_=review_score(read_source,score,job,limits,update,reads=reads)
                if initial is not score:folder=job/'review'
            try:
                reading=scan_layout(pdf,folder,score,reads)
                printed=reading.score
                transfer_slides(score,printed)
                # Convert interpreted tempo changes into offsets in the printed measures.
                tempos=[]
                for q,bpm in score.tempos:
                    i=bisect_right(score.bars,q)-1
                    if i<len(printed.bars)-1:
                        offset=min(q-score.bars[i],printed.bars[i+1]-printed.bars[i]-1)
                        tempos.append([printed.bars[i]+offset,bpm])
                printed.tempos=tempos or score.tempos[:1]
                printed.tempo_known=score.tempo_known
                printed.title=source.stem
                if len({(h[0],h[1]) for h in reading.heads})>=len({(n.q,n.p) for n in printed.notes}):
                    return printed,reading.heads,source,'扫描原谱 · 光学识谱'
            except (ValueError,KeyError):pass
    update('原页符头无法完整定位，正在生成可跟谱的临时排版…')
    score=replace(score,notes=[replace(n,h=n.h or ('L' if n.p<60 else 'R')) for n in score.notes])
    target=job/'reengraved.pdf'
    write_pdf(score,grids(score)[0],job,target)
    with fitz.open(target) as pdf:heads=json.loads(pdf.embfile_get('piano-workbench-heads.json'))
    return score,heads,target,'识读后重排'


@dataclass
class Playback:
    pdf: Path
    audio: Path
    timeline: Timeline
    selected: set | None
    label: str
    title: str
    fingering_notice: str=''


def prepare(mode,source,job,limits,update,*,measures='',bpm=None,exported=None,reads=None):
    source=Path(source)
    # Keep the exact annotated pages open for this session, even if the next practice edit replaces the file.
    snapshot=job/'score.pdf'
    shutil.copyfile(source,snapshot)
    fingering_notice=''
    fingered=False
    if mode=='练习' and measures.strip():
        scratch=job/'fingering';scratch.mkdir()
        update('正在预览所选小节的新指法…')
        try:
            write_practice(snapshot,measures,limits,scratch,update,reads=reads)
            fingered=True
        except ValueError as exc:
            fingering_notice='本次显示输入谱已有的标注。'+str(exc).replace('原 PDF 已保留。','').strip()
    score,heads,sheet,label=sheet_for_preview(snapshot,job,mode,limits,update,reads)
    if fingered and sheet==snapshot:label+=' · 练习指法'
    if bpm is not None:
        if not 10<=bpm<=400:raise ValueError('参考速度请填写 10 至 400 之间的 BPM。')
        ratio=bpm/score.tempos[0][1]
        score=replace(score,tempos=[[q,v*ratio] for q,v in score.tempos])
    if not score.pedals and score.origin not in ('钢琴录音扒谱','器乐合奏扒谱'):
        score=replace(score,pedals=pedal_phrasing(score,score.notes))
    selected=select_bars(measures,score) if mode=='练习' and measures.strip() else None
    timeline=Timeline(score,heads)
    if any(not n.heads or n.heads[0][0]!=n.start for n in timeline.notes):
        label+=' · 部分符头未定位'
    wav=job/'listen.wav'
    update('正在准备带延音的钢琴音频…')
    if exported:
        cmd=[imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-y','-i',str(exported),'-ar',str(RATE),'-ac','2','-c:a','pcm_s16le',str(wav)]
        subprocess.run(cmd,check=True,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
    else:render_audio(score,wav)
    return Playback(sheet,wav,timeline,selected,label,source.stem,fingering_notice)


class WaveFormat(ctypes.Structure):
    _pack_=1
    _fields_=[('format',ctypes.c_ushort),('channels',ctypes.c_ushort),('rate',ctypes.c_uint32),
              ('bytes_per_sec',ctypes.c_uint32),('align',ctypes.c_ushort),('bits',ctypes.c_ushort),
              ('extra',ctypes.c_ushort)]


class WaveHeader(ctypes.Structure):
    _fields_=[('data',ctypes.c_void_p),('length',ctypes.c_uint32),('recorded',ctypes.c_uint32),
              ('user',ctypes.c_size_t),('flags',ctypes.c_uint32),('loops',ctypes.c_uint32),
              ('next',ctypes.c_void_p),('reserved',ctypes.c_size_t)]


class WavePlayer:
    """Submit PCM to the system output device and read the driver's playback clock."""
    def __init__(self,path):
        self.dll=ctypes.WinDLL('winmm')
        with open(path,'rb') as stream, wave.open(stream,'rb') as wav:
            if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate())!=(2,2,RATE):
                raise ValueError('试听文件的 PCM 格式不正确。')
            self.frames=wav.getnframes()
            wav.readframes(1)
            self.data_start=stream.tell()-4
            self.data=mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_COPY)
        self.device=ctypes.c_void_p()
        self.header=None
        self.start=self.end=0.

    def check(self,code):
        if code:
            buf=ctypes.create_unicode_buffer(256)
            self.dll.waveOutGetErrorTextW(code,buf,len(buf))
            raise OSError(f'Windows 音频设备：{buf.value or code}')

    def play(self,start,end):
        self.stop()
        a=min(self.frames,max(0,round(start*RATE)))
        b=min(self.frames,max(a,round(end*RATE)))
        self.start=a/RATE;self.end=b/RATE
        if a==b:return
        fmt=WaveFormat(1,2,RATE,RATE*4,4,16,0)
        self.check(self.dll.waveOutOpen(ctypes.byref(self.device),-1,ctypes.byref(fmt),0,0,0))
        ptr=ctypes.addressof(ctypes.c_char.from_buffer(self.data,self.data_start+4*a))
        head=WaveHeader(data=ptr,length=(b-a)*4)
        try:
            self.check(self.dll.waveOutPrepareHeader(self.device,ctypes.byref(head),ctypes.sizeof(head)))
            self.header=head
            self.check(self.dll.waveOutWrite(self.device,ctypes.byref(head),ctypes.sizeof(head)))
        except Exception:
            self.stop()
            raise

    def playing(self):
        return self.header is not None and not self.header.flags&1  # WHDR_DONE

    def position(self):
        if not self.playing():return self.end
        # MMTIME is a DWORD discriminator followed by an eight-byte union.
        value=(ctypes.c_uint32*3)(2,0,0)  # TIME_SAMPLES
        self.check(self.dll.waveOutGetPosition(self.device,ctypes.byref(value),ctypes.sizeof(value)))
        divisor={1:1000,2:RATE,4:RATE*4}.get(value[0])
        if divisor is None:raise OSError('音频设备未返回可同步的播放位置。')
        return min(self.end,self.start+value[1]/divisor)

    def stop(self):
        if self.device:
            self.check(self.dll.waveOutReset(self.device))
            if self.header is not None:
                self.check(self.dll.waveOutUnprepareHeader(self.device,ctypes.byref(self.header),ctypes.sizeof(self.header)))
                self.header=None
            self.check(self.dll.waveOutClose(self.device))
            self.device=ctypes.c_void_p()

    def close(self):
        self.stop()
        self.data.close()
