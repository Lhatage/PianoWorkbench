"""Independent acoustic evidence for a key whose first predicted offset is early."""
from bisect import bisect_right
import numpy as np
from scipy import fft,signal

def measure_holds(audio,notes,pedals,rate):
    hop=round(rate*.02);size=2048
    padded=np.pad(audio,size//2)
    frames=np.lib.stride_tricks.sliding_window_view(padded,size)[::hop]
    freq=440*2**((np.arange(21,109)-69)/12)
    # A harmonic must rise above the bins on either side; a broadband tail
    # or noise floor by itself is insufficient evidence for a sustained key.
    harmonics=[]
    for multiple in (1,2,3):
        bins=freq*multiple*size/rate
        center=np.rint(bins).astype(int).clip(1,size//2-1)
        gap=np.maximum(3,np.rint(.052*bins).astype(int))
        harmonics.append((center,(center-gap).clip(0,size//2),(center+gap).clip(0,size//2),bins<size//2-2))
    levels=np.empty((len(frames),88,3),'f')
    window=signal.windows.hann(size,sym=False).astype('f')
    for a in range(0,len(frames),384):
        spec=np.abs(fft.rfft(frames[a:a+384]*window))
        for h,(k,l,r,valid) in enumerate(harmonics):
            levels[a:a+len(spec),:,h]=np.maximum(0,spec[:,k]-.75*np.maximum(spec[:,l],spec[:,r]))*valid
    down=[a for a,b in pedals]
    later={}
    for n in reversed(notes):
        attack=round(n.start/.02);release=round(n.end/.02);k=n.pitch-21
        end=later.get(k,len(frames));later[k]=attack
        # Never infer a held finger from decay across a change of pedal.
        i=bisect_right(down,n.end)-1
        if i>=0 and pedals[i][1]>=n.end-.055:continue
        if i+1<len(down):end=min(end,round(down[i+1]/.02))
        if release-attack<3 or end-release<5:continue
        env=levels[:,k]
        pre=env[attack:min(release,attack+16)]
        if not len(pre):continue
        peak=np.max(pre,axis=0)
        if peak[0]<.025:continue
        # Require the fundamental and an available overtone to persist. The
        # local pre-offset level prevents extending through a damper decay.
        before=np.median(env[max(attack,release-5):release+1],axis=0)
        floor=np.maximum(.012,np.maximum(.012*peak,.14*before))
        useful=peak[1:]>.10*peak[0]
        e=release
        while e<end:
            chunk=env[e:min(e+128,end)]
            present=chunk[:,0]>floor[0]
            if useful.any():
                present&=(chunk[:,0]>2.2*floor[0])|np.any(chunk[:,1:][:,useful]>floor[1:][useful],axis=1)
            # A rapid drop across 100 ms is evidence of dampers even on an
            # otherwise strongly ringing bass string.
            earlier=env[np.maximum(attack,np.arange(e,e+len(chunk))-5),0]
            present&=chunk[:,0]>.37*earlier
            bad=np.flatnonzero(~present)
            if len(bad):
                e+=int(bad[0]);break
            e+=len(chunk)
        if e-release>=6:n.held_until=min((e-2)*.02,len(audio)/rate)
    # A decaying upper note can trigger a very weak lower-octave prediction
    # without any corresponding bass attack. Do not count it as a successor.
    upper_ends={};result=[]
    for n in notes:
        k=n.pitch-21;t=round(n.start/.02)
        reference=max((levels[t,p,0] for p in (k+12,k+24,k+36) if upper_ends.get(p,0)>n.start+.08),default=0.)
        if n.velocity<32 and reference>0 and t>=6:
            attack=np.max(levels[t:t+5,k],axis=0)
            before=np.median(levels[t-6:t-1,k],axis=0)
            if max(attack)<.032*reference and max(attack-1.8*before)<.012*reference:continue
        result.append(n)
        upper_ends[k]=max(n.end,n.held_until or n.end)
    return result

def sounding_ends(groups,hands):
    """Bound acoustic extensions by a successor in the same voice or a restrike."""
    ends={};same_pitch={};upcoming={'L':None,'R':None}
    for group in reversed(groups):
        for h in upcoming:
            chord=[n for n in group if hands[n.start,n.pitch]==h]
            if not chord:continue
            nex=upcoming[h] or []
            # An inner moving voice can continue below a held soprano.
            pairs=sorted((abs(a.pitch-b.pitch),i,j) for i,a in enumerate(chord) for j,b in enumerate(nex))
            matches={};used=set()
            for gap,i,j in pairs:
                if i not in matches and j not in used:
                    matches[i]=nex[j].start;used.add(j)
            for i,n in enumerate(chord):
                if n.held_until is not None:
                    end=min(n.held_until,same_pitch.get(n.pitch,float('inf')),matches.get(i,float('inf')))
                    ends[n.start,n.pitch]=max(n.end,end)
            upcoming[h]=chord
        for n in group:same_pitch[n.pitch]=n.start
    return ends
