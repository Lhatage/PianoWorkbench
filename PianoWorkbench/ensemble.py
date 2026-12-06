"""Reduce a separated instrumental recording to a melody and playable piano bass."""
from bisect import bisect_left
from functools import lru_cache
from itertools import combinations
from math import ceil
import numpy as np
from scipy import ndimage,signal
from scores import PPQ,Note,Score
from keyboard import grip,limit,melody_hands,motion
from separation import separate,session,RATE
from transcribe import Played,key_signature,pulse
from preview import Voice,Strike,piano_keys,RATE as PIANO_RATE

FRAME=.02
PITCH=np.arange(21,109)
WEIGHT=signal.butter(1,95,fs=PIANO_RATE,btype='highpass',output='sos')

@lru_cache(4096)
def attack_db(pitches,velocities):
    frames=round(.08*PIANO_RATE);mix=np.zeros((frames,2))
    for p,v in zip(pitches,velocities):
        Voice(Strike(0,frames+1,p,v),piano_keys()).mix(mix,0)
    return 10*np.log10(np.mean(signal.sosfilt(WEIGHT,mix,axis=0)**2)+1e-12)

def touch(keys,db):
    def velocities(v):return tuple(v if i==0 else v-6 for i in range(len(keys)))
    lo,hi=32,78
    while hi-lo>1:
        mid=(hi+lo)//2
        if attack_db(keys,velocities(mid))<db:lo=mid
        else:hi=mid
    return min((velocities(lo),velocities(hi)),key=lambda v:abs(attack_db(keys,v)-db))

def pitch_track(raw,model,count):
    # Tile Basic Pitch with context on both sides, mapping each output frame
    # to its actual sample offset instead of accumulating model-window drift.
    hop=256;size=43844;step=size-30*hop
    length=(len(raw)+1)//2
    times=np.arange(count)*FRAME
    notes=[];attacks=[];centers=[]
    for start in range(0,length,step):
        lo=(start-15*hop)*2
        # Extra input samples give the resampling filter context at the seams.
        a=max(0,lo-64);b=min(len(raw),lo+size*2+64)
        segment=signal.resample_poly(raw[a:b],1,2)
        wave=np.zeros(size,'f')
        offset=(a-lo)//2
        i=max(0,-offset);j=min(len(segment),size-offset)
        if j>i:wave[offset+i:offset+j]=segment[i:j]
        n,o=model.run(['StatefulPartitionedCall:1','StatefulPartitionedCall:2'],{'serving_default_input_2:0':wave[None,:,None]})
        notes.extend(n[0,15:-15]);attacks.extend(o[0,15:-15]);centers.extend((start+np.arange(len(n[0,15:-15]))*hop)/22050)
    centers=np.array(centers)
    idx=np.clip(np.searchsorted(centers,times),1,len(centers)-1)
    f=np.clip((times-centers[idx-1])/(centers[idx]-centers[idx-1]),0,1)[:,None]
    def interpolate(values):
        values=np.asarray(values)
        return ((1-f)*values[idx-1]+f*values[idx]).astype('e')
    return interpolate(notes),interpolate(attacks)

def evidence(path,job,update):
    duration=separate(path,job,update)
    model=session('nmp.onnx');count=ceil(duration/FRAME)
    data={}
    for name,label in [('drums','鼓点'),('bass','贝斯'),('guitar','电吉他'),('other','弦乐及其余乐器'),('piano','钢琴')]:
        update('正在分析'+label+'…')
        raw=np.memmap(job/(name+'.raw'),'f',mode='r')
        try:
            hop=round(RATE*FRAME)
            energy=np.sqrt(np.add.reduceat(np.square(raw),np.arange(0,len(raw),hop))/np.minimum(hop,len(raw)-np.arange(0,len(raw),hop)))
            energy=np.pad(energy,(0,max(0,count-len(energy))),mode='edge')[:count]
            if name=='drums':
                # Bass drum and snare supply timing only, never note pitches.
                smooth=ndimage.median_filter(energy,5)
                data['drums']=np.maximum(0,energy-np.r_[0,smooth[:-1]])
            else:
                note,on=pitch_track(raw,model,count)
                data[name]=note,on,energy
        finally:raw._mmap.close()
    return data,duration

def tempo_check(data):
    drums=data['drums']
    novelty=np.maximum.reduce([np.asarray(data[k][1],dtype='f').max(axis=1)*np.minimum(1,data[k][2]/.025)
                               for k in ('guitar','other','piano','bass')])
    has_drums=np.quantile(drums,.96)>.003
    if has_drums:novelty=.42*novelty+.58*np.clip(drums/max(.006,np.quantile(drums,.98)),0,1.5)
    hits=signal.find_peaks(novelty,distance=3,prominence=max(.055,.15*np.quantile(novelty,.95)))[0]
    bpm,conf=pulse([[Played(i*FRAME,i*FRAME+.04,60,70)] for i in hits])
    # A steady backbeat can resolve the half-time bias of a piano-only
    # estimator. Compare drum energy at alternating beats across the track.
    if has_drums and len(hits)>=12:
        t=np.arange(len(drums))*FRAME
        # Select a quarter/eighth onset lattice, then choose between the two
        # metrical readings using the snare-like backbeat of the drum stem.
        trial=np.arange(55,206,.25)
        pulse_strength=np.array([abs(np.exp(2j*np.pi*2*v/60*t)@drums) for v in trial])
        best=trial[int(pulse_strength.argmax())]
        if pulse_strength.max()>.21*drums.sum() and abs(np.log2(best/bpm)-round(np.log2(best/bpm)))<.04:
            if abs(best-bpm)<4 or (best>=135 and abs(best/bpm-2)<.06 and np.quantile(np.diff(hits)*FRAME,.35)<.32):
                bpm=float(best)
    from rhythm import band_pulse
    timing=band_pulse(data,FRAME,(bpm,conf))
    return timing

def estimate_tempo(data):
    timing=tempo_check(data)
    return timing.bpm,timing.confident

def line(salience,onset,pitches,threshold):
    # One continuous foreground line. The silence state wins when no
    # instrument sustains the candidate; articulation may repeat a pitch.
    delta=abs(pitches[:,None]-pitches[None,:]);k=len(pitches)
    penalty=np.zeros((k+1,k+1))
    penalty[:k,:k]=.10+.015*np.minimum(delta,12)+.012*np.maximum(delta-12,0)
    np.fill_diagonal(penalty,0);penalty[-1,:k]=.12;penalty[:k,-1]=.08
    obs=np.column_stack((salience,np.full(len(salience),threshold)))
    score=obs[0];back=np.zeros(obs.shape,'i2')
    for i in range(1,len(obs)):
        v=score[:,None]-penalty
        v[:,:k]+=.17*np.maximum(0,onset[i]-.25)
        v[np.arange(k),np.arange(k)]-=.17*np.maximum(0,onset[i]-.25)
        back[i]=np.argmax(v,axis=0);score=obs[i]+v[back[i],np.arange(k+1)]
    seq=np.empty(len(obs),int);seq[-1]=score.argmax()
    for i in range(len(seq)-1,0,-1):seq[i-1]=back[i,seq[i]]
    return np.r_[pitches,-1][seq]

def cells(m,edges,attack=False):
    a=np.minimum(len(m)-1,edges[:-1]);b=np.minimum(len(m),np.maximum(a+1,edges[1:]))
    if attack:
        return np.array([m[max(0,i-1):max(i+1,(i+j+1)//2)].max(axis=0) for i,j in zip(a,b)])
    return np.array([m[i:j].mean(axis=0,dtype='f') for i,j in zip(a,b)])

def lines(data,bpm):
    step=60/bpm/4
    active=np.zeros(len(data['drums']),bool)
    reference=max(.001,max(np.quantile(data[k][2],.95) for k in ('guitar','other','piano','bass')))
    for k in ('guitar','other','piano','bass'):
        n,_,r=data[k];active|=(n.max(axis=1)>.28)&(r>max(.0007,reference*.035))
    if not active.any():raise ValueError('录音中没有足够清楚的有音高声部。')
    from rhythm import band_origin
    zero=band_origin(data,bpm,np.flatnonzero(active)[0]*FRAME,FRAME)
    size=max(1,ceil((len(active)*FRAME-zero)/step));edges=np.rint((zero+np.arange(size+1)*step)/FRAME).astype(int)
    notes={};on={};energy={}
    for k in ('other','guitar','piano','bass'):
        n,o,r=data[k]
        energy[k]=cells(r,edges)
        weight=np.clip(energy[k]/max(.002,reference*(.18 if k=='other' else .22)),0,1)[:,None]
        notes[k]=cells(n,edges)*weight;on[k]=cells(o,edges,True)*weight
    sal=np.maximum.reduce([notes[k] for k in ('guitar','other','piano')])
    sal+=.13*(notes['guitar']+notes['other']+notes['piano']-sal)
    sal+=np.clip((PITCH-50)/24,0,1)[None,:]*.11*np.clip((sal-.18)/.22,0,1)
    sal-=.15*notes['bass']*np.clip((.55-sal)/.28,0,1)
    # A piano accompaniment can excite the harmonic of a sustained violin.
    # Re-articulation must come from the source carrying that pitch, rather
    # than the maximum attack in ANY separated source (which chops long bows).
    sources=('guitar','other','piano')
    support=np.stack([ndimage.uniform_filter1d(notes[k],3,axis=0,mode='nearest') for k in sources])
    owner=support.argmax(axis=0)
    ons=np.take_along_axis(np.stack([on[k] for k in sources]),owner[None,:,:],axis=0)[0]
    mask=(PITCH>=43)&(PITCH<=101)
    lead=line(sal[:,mask],ons[:,mask],PITCH[mask],.26)
    mask=PITCH<=62
    bass=line(notes['bass'][:,mask],on['bass'][:,mask],PITCH[mask],.28)
    harmonic=np.maximum.reduce([notes[k] for k in ('guitar','other','piano')])
    color=np.array([np.maximum(harmonic[:,(PITCH%12==pc)&(PITCH>=40)&(PITCH<=91)]-.25,0).sum(axis=1) for pc in range(12)]).T
    return lead,bass,ons,sal,color,cells(data['drums'],edges,True),cells(data['bass'][1].max(axis=1),edges,True),zero

def phrase_events(lead,ons,sal):
    events=[]
    for a,p in enumerate(lead):
        if p<0:continue
        repeated=False
        if events and events[-1][1]==a and events[-1][2]==p:
            v=ons[a,p-21]
            repeated=(a-events[-1][0]>=2 and v>.40 and v>ons[a-1,p-21]+.08 and v>=ons[min(a+1,len(lead)-1),p-21])
            if not repeated:
                events[-1][1]=a+1
                continue
        events.append([a,a+1,int(p)])
    return [Note(a*120,b*120,p,int(np.clip(69+27*sal[a:b,p-21].mean()+3*(a%4==0),68,99)),'R','lead')
            for a,b,p in events if b-a>1 or sal[a,p-21]>.46]

def chord_at(color,melody,pc):
    v=np.mean(color,axis=0);v=v/(.05+v.max())
    audible=melody[melody>=0]; tune=np.bincount(audible%12,minlength=12)/max(1,len(audible))
    best=(-np.inf,())
    for r in range(12):
        for shape in ((0,4,7),(0,3,7),(0,5,7),(0,2,7),(0,3,6)):
            pcs=tuple((r+d)%12 for d in shape)
            if pc not in pcs:continue
            score=.95*(r==pc)+.67*v[r]+1.2*v[pcs[1]]+.72*v[pcs[2]]+.85*sum(tune[p] for p in pcs)-.34*(shape[1] in (2,5))
            if score>best[0]:best=score,pcs
    return best[1],v

def bass_groups(bass,lead,color,drums,pluck):
    roots=np.where(bass<0,-1,bass%12)
    # When a string section carries the harmony without a bass guitar, use
    # two independent accompanying pitch classes as evidence for a chord.
    for a in range(0,len(roots),4):
        b=min(len(roots),a+4)
        if np.any(roots[a:b]>=0):continue
        v=color[a:b].mean(axis=0)
        foreground={int(p%12) for p in lead[a:b] if p>=0}
        partners=[p for p in range(12) if p not in foreground and v[p]>max(.22,.48*v.max())]
        if len(partners)>=2:roots[a:b]=max(partners,key=lambda p:v[p])
    for a in range(1,len(roots)-1):
        if roots[a-1]==roots[a+1]:roots[a]=roots[a-1]
    starts=np.r_[0,1+np.flatnonzero(roots[1:]!=roots[:-1]),len(roots)]
    for a,b in zip(starts,starts[1:]):
        pc=int(roots[a])
        if pc<0 or b-a<2:continue
        pcs,v=chord_at(color[a:b],lead[a:b],pc)
        q=int(a)
        while q<b:
            yield q,int(b),pc,pcs,v,q==a
            options=[k for k in range(q+3,min(q+7,b-2)+1) if k%2==0]
            if not options:break
            q=max(options,key=lambda k:.5*(k%4==0)+.4*pluck[k]+.22*drums[k]-.15*abs(k-q-4))

def arrange_band(data,duration,bpm,meter,title,limits):
    lead,bass,ons,sal,color,drums,pluck,zero=lines(data,bpm)
    melody=phrase_events(lead,ons,sal)
    num,den=map(int,meter.split('/'));step=60/bpm/4
    plain=[Played(n.q*step/120,n.e*step/120,n.p,n.v) for n in melody]
    score=Score(melody,tempos=[[0,bpm]],meters=[[0,num,den]],keys=[[0,key_signature(plain)]],title=title,origin='器乐合奏扒谱')
    if melody:
        score.finish()
        fr={n.q:[n] for n in melody}
        hands,pitches=melody_hands(fr,{n.q:n.p for n in melody},score,limits,use_partners=False)
        for n in melody:n.h=hands[n.q];n.p=pitches[n.q]
    lh=[n for n in melody if n.h=='L'];lt=[n.q//120 for n in lh]
    mt=[n.q//120 for n in melody]
    strokes=list(bass_groups(bass,lead,color,drums,pluck))
    acc=[];pedals=[];last=-100;prev=()
    for i,(q,b,pc,pcs,v,entry) in enumerate(strokes):
        j=bisect_left(lt,q)
        if (j<len(lt) and lt[j]==q) or (j and lh[j-1].e>q*120):continue
        if j and lt[j-1]>last:prev,last=(lh[j-1].p,),lt[j-1]
        stop=min(b,strokes[i+1][0] if i+1<len(strokes) else b,lt[j] if j<len(lt) else b)
        end=min(stop,q+(4 if entry and stop-q>=6 else 2))
        lo=max(0,bisect_left(mt,q)-1);near=[n for n in melody[lo:bisect_left(mt,end)] if n.e>q*120]
        ceiling=min((n.p-3 for n in near if n.h=='R'),default=69)
        busy=bisect_left(mt,q+4)-bisect_left(mt,q)>=3
        poly=3 if entry and b-q>=4 and not busy else 2 if entry or (q%8==0 and not busy) else 1
        best=None
        for base in range(30,min(52,ceiling)+1):
            if base%12!=pc:continue
            options=[p for p in range(base+3,min(base+16,ceiling,65)+1) if p%12 in pcs and p%12!=pc
                     and (p-base>=6 or base>=45) and all(n.p-p not in (1,2,13) for n in near)]
            for k in range(poly):
                for extra in combinations(options,k):
                    keys=(base,*extra)
                    if len(set(p%12 for p in keys))!=len(keys) or any(y-x<3 for x,y in zip(keys,keys[1:])):continue
                    g=grip(keys,'L',limits['L']);m=motion(prev,keys,(q-last)*step)
                    if g is None or m is None or (j<len(lt) and motion(keys,(lh[j].p,),(lt[j]-q)*step) is None):continue
                    cost=.21*abs(base-40)+.25*g+m+.11*(abs(base-prev[0]) if prev else 0)-1.45*k
                    cost-=sum(.4*v[p%12]+.4*(p%12==pcs[1]) for p in extra)
                    if best is None or cost<best[0]:best=cost,keys
        if best is None:continue
        keys=best[1];prev,last=keys,q
        level=-24.8+(1.45 if entry else .25 if q%8==0 else -.85)-.55*busy
        if near:level=min(level,min(attack_db((n.p,),(n.v,)) for n in near)-5.2)
        for k,(p,velocity) in enumerate(zip(keys,touch(keys,level))):
            acc.append(Note(q*120,end*120,p,velocity,'L','bass' if k==0 else 'harmony'))
        if entry and len(keys)>1 and stop-q>=4 and not busy:pedals.append([q*120,min(stop,q+5)*120])
    if not melody and not acc:raise ValueError('未找到可写成琴谱的有音高声部。')
    score.notes=sorted(melody+acc,key=lambda n:(n.q,n.p));score.pedals=pedals;score.bars=[]
    return score.finish(),len(melody),len({n.q for n in acc}),zero

def transcribe_band(path,job,bpm,meter,update,reads,limits=None):
    if reads is not None and reads.ensemble is not None:
        update('正在复用当前录音的分轨音高与鼓点…');data,duration=reads.ensemble
    else:
        update('正在解码器乐录音…');data,duration=evidence(path,job,update)
        if reads is not None:reads.ensemble=data,duration
    from rhythm import audit_text
    auto=bpm is None
    update('正在交叉核对鼓点、音头、分段速度与起拍位置…')
    timing=tempo_check(data)
    estimated,conf=timing.bpm,timing.confident
    check=audit_text(timing,bpm)
    if auto:bpm=estimated
    update('正在跟踪旋律、按贝斯与鼓点编配左手和弦…')
    score,mel,bass,zero=arrange_band(data,duration,bpm,meter,path.stem,limits or {h:limit('8','度',True) for h in 'LR'})
    speed=('自动估计' if conf else '自动估计，建议复核') if auto else '手动指定'
    return score,(f'器乐录音 {duration:.1f} 秒，四分音符 = {bpm:g} BPM（{speed}），拍号 {meter}。'
                  f'从 {zero:.2f} 秒起谱，主旋律 {mel} 次起音，低音伴奏 {bass} 次。\n{check}\n'
                  '附点与切分按节拍证据保留；小节强拍、弦乐和电吉他重叠处请对照试听复核。')
