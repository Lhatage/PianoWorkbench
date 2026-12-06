"""Offline piano-performance transcription and two-staff notation."""
from collections import defaultdict
from bisect import bisect_left,bisect_right
from dataclasses import dataclass
from pathlib import Path
import os
import subprocess

import imageio_ffmpeg
import numpy as np
from scipy import fft,ndimage,signal,sparse

from scores import Note,Score,ROOT,PPQ
from glissando import Glissando,detect,relative_timing

RATE=16000
HOP=160
CORE=600
CONTEXT=120
METERS=('4/4','3/4','2/4','6/8')


@dataclass
class Played:
    start: float
    end: float
    pitch: int
    velocity: int
    held_until: float|None = None


def features(audio,lo,hi,mel,window,gain):
    """One log-mel frame every 10 ms, centered on the original recording."""
    start=lo*HOP-1024
    end=(hi-1)*HOP+1024
    samples=np.asarray(audio[max(0,start):min(len(audio),end)])
    samples=np.pad(samples,(max(0,-start),max(0,end-len(audio))),mode='reflect' if len(samples)>1 else 'constant')
    frames=np.lib.stride_tricks.sliding_window_view(samples,2048)[::HOP]
    magnitude=np.abs(fft.rfft(frames*(window*gain),axis=-1))
    power=mel.dot((magnitude*magnitude).T).T
    return np.ascontiguousarray((10*np.log10(np.maximum(power,1.e-10)))[None,None],dtype='float32')


def peaks(matrix,threshold):
    top=ndimage.maximum_filter1d(matrix,size=5,axis=0,mode='constant')
    left=np.pad(matrix[:-1],((1,0),(0,0)))
    return (matrix>=top)&(matrix>left)&(matrix>=threshold)


def check_octaves(notes,audio,options,update):
    """Check coincident octave candidates against a second, independently trained pitch model."""
    import onnxruntime as ort
    ambiguous=[]
    for group in attack_groups(notes):
        pitches={n.pitch for n in group}
        if any(p-i in pitches for p in pitches for i in (12,24,36)):
            ambiguous.append(group)
    if not ambiguous:return notes
    update('正在复核和弦中的八度与泛音…')
    model=ort.InferenceSession(str(ROOT/'transcription_model/nmp.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
    window_size=43844
    hop=256
    step=window_size-30*hop
    last_window=None
    rejected=set()
    for group in ambiguous:
        # Pick a window whose central region contains this chord. Overlap provides attack context.
        position=round(group[0].start*22050)
        index=position//step
        origin=index*step-15*hop
        if index!=last_window:
            start=round(origin*RATE/22050)
            length=int(np.ceil(window_size*RATE/22050))+1
            segment=np.zeros(length,dtype='float32')
            lo=max(start,0);hi=min(start+length,len(audio))
            segment[lo-start:hi-start]=audio[lo:hi]
            samples=signal.resample_poly(segment,441,320)[:window_size]
            frames=model.run(['StatefulPartitionedCall:1'],{'serving_default_input_2:0':samples[None,:,None]})[0][0]
            last_window=index
        support={}
        for n in sorted(group,key=lambda note:note.pitch):
            center=round((n.start*22050-origin)/hop)
            strength=float(frames[max(0,center-2):center+9,n.pitch-21].max())
            lower=max((support.get(n.pitch-gap,0.) for gap in (12,24,36)),default=0.)
            if strength<.44 and strength<.63*lower:
                rejected.add((n.start,n.pitch))
            else:support[n.pitch]=strength
    return [n for n in notes if (n.start,n.pitch) not in rejected]


def extract(audio,update):
    import onnxruntime as ort
    assets=ROOT/'transcription_model'
    options=ort.SessionOptions()
    options.intra_op_num_threads=min(4,os.cpu_count() or 1)
    model=ort.InferenceSession(str(assets/'piano.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
    mel=sparse.csr_matrix(np.load(assets/'mel.npy').T)
    window=signal.windows.hann(2048,sym=False).astype('float32')
    peak=max(float(np.max(np.abs(audio[i:i+RATE*20]))) for i in range(0,len(audio),RATE*20))
    if peak<1e-6:raise ValueError('录音中只有静音，未识别到钢琴起音。')
    gain=min(16.,max(1.,.18/peak))
    count=(len(audio)-1)//HOP+1
    duration=len(audio)/RATE
    notes=[];pedals=[];active={}
    pedal_start=None
    def finish(pitch,end):
        start,velocity=active.pop(pitch)
        end=min(end,duration)
        if end-start>=.035:notes.append(Played(start,end,pitch,velocity))
    for core in range(0,count,CORE):
        stop=min(count,core+CORE)
        lo=max(0,core-CONTEXT);hi=min(count,stop+CONTEXT)
        update(f'正在识别钢琴起音与踏板　{core*100//count}%')
        x=features(audio,lo,hi,mel,window,gain)
        # Right context beyond the final sample lets the recurrent model settle on short clips.
        if hi==count:x=np.pad(x,((0,0),(0,0),(0,24),(0,0)),constant_values=-100)
        on,off,frame,velocity,ped,ped_off=[a[0] for a in model.run(None,{'logmel':x})]
        region=slice(core-lo,stop-lo)
        audible=ndimage.maximum_filter1d(frame,size=7,axis=0,origin=-3,mode='nearest')>.14
        attacks=(peaks(on,.30)&audible)[region]
        releases=peaks(off,.30)
        low=frame<.10
        # A stable frame disappearance also releases a key with a weak offset peak.
        quiet=ndimage.minimum_filter1d(low.astype(np.uint8),size=4,axis=0,origin=-2,mode='nearest')>0
        releases|=quiet & ~np.pad(quiet[:-1],((1,0),(0,0)),constant_values=True)
        changes=peaks(ped_off,.30)[region,0]
        events=defaultdict(list)
        for j,k in zip(*np.nonzero(releases[region])):events[j].append((False,int(k)))
        for j,k in zip(*np.nonzero(attacks)):events[j].append((True,int(k)))
        for j,prob in enumerate(ped[region,0]):
            t=(core+j)/100
            if pedal_start is not None and (prob<.35 or changes[j]):
                if t-pedal_start>=.05:pedals.append((pedal_start,t))
                pedal_start=None
            if pedal_start is None and prob>.56:pedal_start=t
            for attack,k in events.get(j,()):
                p=k+21
                if attack:
                    if p in active:finish(p,t)
                    active[p]=t,int(np.clip(round(128*float(velocity[j+core-lo,k])),1,127))
                elif p in active and t-active[p][0]>=.035:finish(p,t)
            for p in list(active):
                if quiet[j+core-lo,p-21] and t-active[p][0]>=.05:finish(p,t)
    for pitch in list(active):finish(pitch,duration)
    if pedal_start is not None and duration>pedal_start:pedals.append((pedal_start,duration))
    if not notes:raise ValueError('未识别到明确的钢琴起音，请检查是否为有声的纯钢琴录音。')
    notes.sort(key=lambda n:(n.start,n.pitch))
    notes=check_octaves(notes,audio,options,update)
    if not notes:raise ValueError('未识别到可记谱的钢琴音符。')
    from held_notes import measure_holds
    update('正在按实际衰减复核独立长音…')
    notes=measure_holds(audio,notes,pedals,RATE)
    return notes,pedals


def attack_groups(notes):
    groups=[]
    for n in notes:
        if (not groups or n.start-groups[-1][0].start>.028
                or any(m.pitch==n.pitch for m in groups[-1])):
            groups.append([])
        groups[-1].append(n)
    return groups


def pulse(groups):
    """Choose a quarter-note pulse using recurrence and alignment of subdivisions."""
    times=np.array([g[0].start for g in groups]);times-=times[0]
    if len(times)<3:return 120.,False
    # Use several excerpts so that a slow introduction does not decide the entire piece.
    duration=times[-1]
    starts=np.linspace(0,max(0,duration-22),min(10,max(1,int(duration//22))))
    bpms=np.arange(48.,208.1,.25);periods=60/bpms
    scores=np.zeros(len(bpms));used=0
    for start in starts:
        sel=times[(times>=start)&(times<=start+22)]
        if len(sel)<3:continue
        local=sel-sel[0]
        env=np.zeros(round(local[-1]*100)+2)
        np.add.at(env,np.rint(local*100).astype(int),1)
        env=ndimage.gaussian_filter1d(env,1.6)
        corr=signal.correlate(env,env,mode='full',method='fft')[len(env)-1:]
        lags=np.arange(len(env))/100
        recurrence=sum(weight*np.interp(periods*n,lags,corr,right=0) for n,weight in ((1,1.),(2,.6),(3,.28)))
        recurrence/=max(recurrence.max(),1.e-9)
        phase=local[None,:]/periods[:,None]
        # Distinguish candidates that consistently put attacks on a half- or quarter-beat grid.
        aligned=np.abs(np.mean(np.exp(4j*np.pi*phase),axis=1))
        fine=np.abs(np.mean(np.exp(8j*np.pi*phase),axis=1))
        scores+=.63*recurrence+.23*aligned+.14*fine
        used+=1
    if not used:return 120.,False
    scores/=used
    scores-=.12*np.log2(bpms/108)**2
    best=int(np.argmax(scores))
    if bpms[best]>=150:
        lower=np.flatnonzero(np.abs(bpms-bpms[best]/2)<=1)
        half=int(lower[np.argmax(scores[lower])])
        # Similar fits at both pulse levels commonly reflect eighth notes in a moderate tempo.
        if scores[half]>=scores[best]-.05:return float(bpms[half]),False
    return float(bpms[best]),bool(scores[best]>.53 and len(groups)>=6)


def split_hands(groups):
    """Find a continuous low/high split without removing or moving any recognized pitches."""
    # Keep the best predecessor for each division of the current chord.
    states=[(0.,48.,65.)]
    history=[]
    last=groups[0][0].start
    for group in groups:
        chord=sorted(n.pitch for n in group)
        gap=group[0].start-last
        next_states=[];links=[]
        for cut in range(len(chord)+1):
            left,right=chord[:cut],chord[cut:]
            local=sum(max(0,p-61)**1.6*.12 for p in left)+sum(max(0,59-p)**1.6*.12 for p in right)
            for keys in (left,right):
                if keys:local+=max(0,keys[-1]-keys[0]-12)**2*.6+max(0,len(keys)-5)*18
            if left and right:local+=.85
            # A bass under a middle-register melody is commonly shared between hands.
            if not right and chord[0]<=56 and chord[-1]>=60:
                local+=min(4.,max(0,chord[-1]-chord[0]-6)*.65)
            l=float(np.mean(left)) if left else None
            r=float(np.mean(right)) if right else None
            def cost(state):
                c,old_l,old_r=state
                movement=(abs(l-old_l) if l is not None else 0)+(abs(r-old_r) if r is not None else 0)
                return c+local+.40*movement/(1+min(2.,gap)*3)
            idx=min(range(len(states)),key=lambda j:cost(states[j]))
            val,old_l,old_r=states[idx]
            next_states.append((cost(states[idx]),old_l if l is None else l,old_r if r is None else r))
            links.append(idx)
        history.append(links);states=next_states;last=group[0].start
    cut=min(range(len(states)),key=lambda j:states[j][0])
    hands={}
    for group,links in zip(reversed(groups),reversed(history)):
        for i,n in enumerate(sorted(group,key=lambda n:n.pitch)):hands[n.start,n.pitch]='L' if i<cut else 'R'
        cut=links[cut]
    return hands


def key_signature(notes):
    major=np.array([6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88])
    minor=np.array([6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17])
    histogram=np.zeros(12)
    for n in notes:histogram[n.pitch%12]+=min(1.5,n.end-n.start)*(.5+n.velocity/128)
    if np.count_nonzero(histogram)<4:return 'C'
    names=('C Db D Eb E F F# G Ab A Bb B'.split(),'Cm C#m Dm Ebm Em Fm F#m Gm G#m Am Bbm Bm'.split())
    centered=histogram-histogram.mean()
    candidates=[]
    for profile,keys in zip((major,minor),names):
        profile=(profile-profile.mean())/np.linalg.norm(profile-profile.mean())
        candidates.extend((float(centered@np.roll(profile,i)),key) for i,key in enumerate(keys))
    return max(candidates)[1]


def pedal_evidence(notes,pedals):
    """Recover a late pedal-down only when staggered strings damp together at its lift."""
    ordered=sorted(notes,key=lambda n:n.end)
    ends=[n.end for n in ordered]
    corrected=[]
    shared=set()
    previous_up=0.
    for down,up in pedals:
        # A short detected depression after a quiet pedal track can represent
        # only the last part of a longer sustain. Never cross the preceding lift.
        if up-down<=.65 and down-previous_up>=.45:
            earliest=max(previous_up,down-1.8)
            at_lift=ordered[bisect_left(ends,up-.085):bisect_right(ends,up+.085)]
            early=sorted((n for n in at_lift if earliest<=n.start<down-.12),key=lambda n:n.start)
            if (len({n.pitch for n in early})>=3 and len(attack_groups(early))>=3
                    and early[-1].start-early[0].start>=.28):
                inferred=early[0].start
                # Additional staggered notes sometimes disappear together in
                # the mix before the lift. Their shared offset is ambiguous.
                for n in ordered[bisect_left(ends,inferred):bisect_right(ends,down)]:
                    neighbors=ordered[bisect_left(ends,n.end-.035):bisect_right(ends,n.end+.035)]
                    if n.start>=inferred-.035 and any(m.pitch!=n.pitch and
                            abs(m.start-n.start)>=.09 and m.start>=inferred-.035 and
                            n.end-max(m.start,n.start)>=.09 for m in neighbors):
                        shared.add((n.start,n.pitch))
                down=inferred
        corrected.append((down,up))
        previous_up=up
    return corrected,shared


def line_releases(sequence,pedals,downs,ticks):
    """Join a stepwise single-note line; leave isolated overlapping parts alone."""
    limits={}
    for triple in zip(sequence,sequence[1:],sequence[2:]):
        if any(len(chord)!=1 for chord in triple):continue
        a,b,c=(chord[0] for chord in triple)
        gaps=(b.start-a.start,c.start-b.start)
        steps=(abs(b.pitch-a.pitch),abs(c.pitch-b.pitch))
        if (min(gaps)<.070 or max(gaps)>.65 or max(gaps)>2.2*min(gaps)
                or min(steps)==0 or max(steps)>5):
            continue
        overlap=(a.end-b.start,b.end-c.start)
        i=bisect_right(downs,b.start)-1
        under_pedal=(i>=0 and a.start>=pedals[i][0]-.08 and c.start<=pedals[i][1]
                     and max(a.end,b.end)<=pedals[i][1]+.125)
        for old,new,tail,spacing in zip((a,b),(b,c),overlap,gaps):
            if tail<=0:continue
            # Brief overlap is normal fingering legato. Long tails require
            # independent evidence from the next link AND the same pedal.
            if tail<=min(.09,.36*spacing) or (min(overlap)>.035 and under_pedal):
                limits[old.start,old.pitch]=ticks[new.start,new.pitch]
    return limits


def pedalled_releases(groups,hands,ticks,pedals,shared=()):
    """Estimate physical key-up from acoustic ends and voice continuations."""
    downs=[a for a,_ in pedals]
    restrikes={}
    masked={}
    gestures={'L':[],'R':[]}
    for group in reversed(groups):
        for n in group:
            # The model often follows a ringing string until the next strike
            # of that key, or until several strings are damped at pedal-up.
            key=(n.start,n.pitch)
            i=bisect_right(downs,n.end-.065)-1
            if i>=0:
                down,up=pedals[i]
                repeated=abs(restrikes.get(n.pitch,float('inf'))-n.end)<=.055
                if n.start>=down-.12 and (abs(n.end-up)<=.125 or
                        (n.end<=up+.055 and (repeated or key in shared))):
                    masked[key]=down,up
            restrikes[n.pitch]=n.start
    for group in groups:
        for hand,sequence in gestures.items():
            chord=[n for n in group if hands[n.start,n.pitch]==hand]
            if not chord:continue
            # A slightly rolled chord can straddle two onset groups. Preserve
            # its internal overlap without moving either attack in the score.
            if (sequence and chord[0].start-sequence[-1][0].start<.065
                    and {n.pitch for n in chord}.isdisjoint(n.pitch for n in sequence[-1])):
                sequence[-1].extend(chord)
            else:sequence.append(chord)
    limits={}
    for sequence in gestures.values():
        limits.update(line_releases(sequence,pedals,downs,ticks))
        ringing=[]
        for i,chord in enumerate(sequence):
            t=chord[0].start
            ringing=[n for n in ringing if n.end>t+.035 and (n.start,n.pitch) not in limits]
            if i:
                # Match chord voices one-to-one. A held bass or soprano can
                # continue while a nearer inner voice takes the next attack.
                previous=sequence[i-1]
                pairs=sorted((abs(a.pitch-b.pitch),j,k) for j,a in enumerate(previous) for k,b in enumerate(chord))
                used_old=set();used_new=set()
                for gap,j,k in pairs:
                    if gap>7:break
                    if j in used_old or k in used_new:continue
                    used_old.add(j);used_new.add(k)
                    a,b=previous[j],chord[k]
                    key=(a.start,a.pitch)
                    if key not in masked or a.end<=b.start+.035:continue
                    down,up=masked[key]
                    if down<=b.start<up and b.start-a.start>=.065:
                        limits[key]=ticks[b.start,b.pitch]
            # A wide jump may not have a nearby successor to match. Use it
            # only when even the nearest new key is over a twelfth away.
            for a in ringing:
                key=(a.start,a.pitch)
                down,up=masked[key]
                if down<=t<up and min(abs(a.pitch-b.pitch) for b in chord)>19:
                    limits.setdefault(key,ticks[chord[0].start,chord[0].pitch])
            ringing.extend(n for n in chord if (n.start,n.pitch) in masked)
    return limits


def separate_pedal_tails(notes,pedals):
    """Keep the existing finger-count safeguard for residual dense resonance."""
    attacks=defaultdict(list)
    for n in notes:attacks[n.q].append(n)
    starts=[a for a,_ in pedals]
    held={'L':[],'R':[]}
    for tick,chord in sorted(attacks.items()):
        for hand in held:held[hand]=[n for n in held[hand] if n.e>tick]
        index=bisect_right(starts,tick)-1
        resonant=index>=0 and pedals[index][1]>tick
        crowded=len(chord)+sum(map(len,held.values()))>10
        for hand,old in held.items():
            new=[n for n in chord if n.h==hand]
            if not new:continue
            if (resonant or crowded) and len(old)+len(new)>5:
                old.sort(key=lambda n:(-n.q,min(abs(n.p-m.p) for m in new)))
                slots=max(0,5-len(new))
                for n in old[slots:]:n.e=tick
                del old[slots:]
            old.extend(new)


def align_releases(notes,divisions):
    """Notate releases on the beat subdivision used by the attacks in that passage."""
    ticks={n.q for n in notes}
    for beat in range(max(n.e for n in notes)//PPQ+2):
        div=divisions.get(beat,1)
        div=max(3 if div%3==0 else 4,div)
        ticks.update(beat*PPQ+round(i*PPQ/div) for i in range(div))
    grid=sorted(ticks)
    next_key={}
    for n in sorted(notes,key=lambda n:n.q,reverse=True):
        after_attack=bisect_right(grid,n.q)
        at_end=bisect_right(grid,n.e)
        i=max(after_attack,at_end-1)
        near=min(grid[i:i+2],key=lambda q:abs(q-n.e))
        n.e=min(near,next_key.get(n.p,near))
        next_key[n.p]=n.q


def notate(notes,pedals,bpm,meter,title,*,keep_holds=True):
    groups=attack_groups(notes)
    estimated,confident=pulse(groups) if bpm is None else (bpm,True)
    sweeps=detect(notes)
    if sweeps:
        middle={(n.start,n.pitch) for _,run in sweeps for n in run[1:-1]}
        groups=attack_groups([n for n in notes if (n.start,n.pitch) not in middle])
    beat=60/estimated;zero=notes[0].start
    hands=split_hands(groups)
    # Choose the simplest subdivision that explains the attacks in each beat.
    starts=[(float(np.median([n.start for n in g]))-zero)/beat for g in groups]
    beats=defaultdict(list)
    for q in starts:beats[int(q)].append(q%1)
    divisions={}
    for i,offsets in beats.items():
        phase=np.array(offsets)
        def error(div):
            residual=np.abs(phase-np.round(phase*div)/div)
            return float(np.mean(np.minimum(residual,.22)**2))+.00023*div+.0004*(div%3==0)
        divisions[i]=min((1,2,3,4,6,8,12,16),key=error)
    quantized=[]
    for i,q in enumerate(starts):
        div=divisions[int(q)]
        tick=round((int(q)+round((q%1)*div)/div)*PPQ)
        # Separate intentional successive attacks that would fall on the same grid point.
        if quantized and tick<=quantized[-1]:tick=max(quantized[-1]+PPQ//16,round(q*16)*PPQ//16)
        quantized.append(tick)
    symbolic=[]
    ticks={(n.start,n.pitch):q for group,q in zip(groups,quantized) for n in group}
    slides=[]
    for kind,run in sweeps:
        first,last=run[0],run[-1]
        a=(first.start,first.pitch);b=(last.start,last.pitch)
        hands[b]=hands[a]
        g=Glissando(ticks[a],first.pitch,ticks[b],last.pitch,hands[a],kind)
        g.timing=relative_timing(g,run)
        slides.append(g)
    pedals,shared_offsets=pedal_evidence(notes,pedals)
    release_limits=pedalled_releases(groups,hands,ticks,pedals,shared_offsets)
    from held_notes import sounding_ends
    ends=sounding_ends(groups,hands) if keep_holds else {}
    next_pitch={};next_hand={}
    for group,start in zip(reversed(groups),reversed(quantized)):
        struck=set()
        for n in group:
            h=hands[n.start,n.pitch]
            # Quantize the measured release on the recording's timeline once.
            # Rounding a duration first could create a tie past the next attack.
            measured=ends.get((n.start,n.pitch),n.end)
            end=max(start+1,round((measured-zero)/beat*PPQ))
            successor=next_hand.get(h)
            if successor and abs(measured-successor[0])<=min(.055,(successor[0]-n.start)*.16):
                end=successor[1]
            repeat=next_pitch.get(n.pitch)
            if repeat:
                if abs(n.end-repeat[0])<=.035:end=repeat[1]
                end=min(end,repeat[1])
            end=min(end,release_limits.get((n.start,n.pitch),end))
            symbolic.append(Note(start,max(start+1,end),n.pitch,n.velocity,h))
            next_pitch[n.pitch]=n.start,start
            struck.add(h)
        for h in struck:next_hand[h]=min(n.start for n in group if hands[n.start,n.pitch]==h),start
    num,den=map(int,meter.split('/'))
    def pedal_tick(t):return max(0,round((t-zero)/beat*4)*PPQ//4)
    marked=[[pedal_tick(a),pedal_tick(b)] for a,b in pedals if pedal_tick(b)>pedal_tick(a)]
    align_releases(symbolic,divisions)
    separate_pedal_tails(symbolic,marked)
    beginnings={(g.q,g.p):g.end for g in slides}
    for n in symbolic:
        if (n.q,n.p) in beginnings:n.e=min(n.e,beginnings[n.q,n.p],n.q+PPQ//4)
    score=Score(symbolic,tempos=[[0,estimated]],meters=[[0,num,den]],keys=[[0,key_signature(notes)]],
                title=title,origin='钢琴录音扒谱',pedals=marked,glissandi=slides).finish()
    score.pedals=[[a,min(b,score.bars[-1])] for a,b in marked if a<score.bars[-1]]
    return score,confident


def read_performance(path,job,update):
    update('正在解码完整钢琴 MP3…')
    raw=job/'piano.f32'
    run=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-y','-i',str(path),'-map','0:a:0',
                        '-ac','1','-ar',str(RATE),'-f','f32le',str(raw)],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode or not raw.exists() or raw.stat().st_size<4:raise ValueError('无法解码 MP3，请检查文件是否含有完整音频。')
    audio=np.memmap(raw,dtype='<f4',mode='r')
    try:
        duration=len(audio)/RATE
        notes,pedals=extract(audio,update)
    finally:audio._mmap.close()
    return notes,pedals,duration


def transcribe(path,job,bpm,meter,update,*,reads=None,recording='piano',keep_holds=True,limits=None):
    if meter not in METERS:raise ValueError('请选择支持的拍号。')
    if bpm is not None and not 10<=bpm<=400:raise ValueError('参考速度请填写 10 至 400 之间的 BPM。')
    if recording=='band':
        from ensemble import transcribe_band
        return transcribe_band(path,job,bpm,meter,update,reads,limits)
    if recording!='piano':raise ValueError('请选择纯钢琴或器乐合奏。')
    if reads is not None and reads.performance is not None:
        update('正在复用当前录音已识别的钢琴起音、松键和踏板…')
        notes,pedals,duration=reads.performance
    else:
        notes,pedals,duration=read_performance(path,job,update)
        if reads is not None:reads.performance=notes,pedals,duration
    update('正在分配左右手、整理节奏与调号…')
    score,confident=notate(notes,pedals,bpm,meter,path.stem,keep_holds=keep_holds)
    how='手动指定' if bpm is not None else '自动估计' if confident else '估计不确定，可填写参考 BPM 后重算'
    message=(f'已分析完整录音 {duration:.1f} 秒，识别 {len(notes)} 个钢琴起音。首音 {notes[0].start:.2f} 秒，'
             f'谱面末音结束约 {notes[0].start+score.seconds(max(n.e for n in score.notes)):.2f} 秒。\n四分音符 = {score.tempos[0][1]:g} BPM（{how}），'
             f'拍号 {meter}。标记 {len(score.glissandi)} 处滑奏。按首音起谱，分手、音值和小节线为估计。')
    return score,message
