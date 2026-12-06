"""Check a recording's pulse and phase before committing to notation grids.

No duration is shortened merely because it is dotted. Timing evidence selects
the grid; manual tempos are audited but are never replaced.
"""
from dataclasses import dataclass
import numpy as np
from scipy import signal, ndimage


@dataclass
class Timing:
    bpm: float
    confident: bool
    phase: float
    strength: float
    windows: tuple = ()


def coherence(times, weights, bpms, division=2):
    """Bound memory even for long recordings; retain fractional BPM precision."""
    values=[]
    norm=max(float(np.sum(weights)),1e-12)
    for a in range(0,len(bpms),32):
        phases=times[None,:]*(2j*np.pi*division/60)*bpms[a:a+32,None]
        values.extend(np.abs(np.exp(phases)@weights)/norm)
    return np.asarray(values)


def band_pulse(data, frame, fallback):
    drums=np.asarray(data['drums'],dtype=float)
    melodic=np.maximum.reduce([np.asarray(data[k][1],dtype=float).max(axis=1)*
        np.minimum(1,data[k][2]/.025) for k in ('guitar','other','piano','bass')])
    # Subtract the local sustained floor so a bowed note is not counted as
    # hundreds of attacks. Drum transients provide independent timing evidence.
    melodic=np.maximum(0,melodic-ndimage.median_filter(melodic, size=11))
    has_drums=np.quantile(drums,.96)>.003
    env=drums if has_drums else melodic
    hits=signal.find_peaks(env,distance=3,prominence=max(.0001,.12*np.quantile(env,.95)))[0]
    if len(hits)<8:
        return Timing(float(fallback[0]),False,0.,0.)
    times=hits*frame;weights=env[hits]
    # A .25 BPM global scan can miss the entire narrow peak in a long song
    # and choose its half-time alias. Resolve peaks using recording length.
    delta=min(.05,3/max(1,times[-1]-times[0]))
    candidates=np.arange(48.,208.+delta/2,delta)
    strengths=coherence(times,weights,candidates)
    peaks=signal.find_peaks(strengths)[0]
    top=sorted(peaks,key=lambda i:strengths[i],reverse=True)[:12]
    if not top:return Timing(float(fallback[0]),False,0.,0.)
    refined=np.unique(np.concatenate([np.arange(candidates[i]-delta,candidates[i]+delta+.001,.005) for i in top]))
    fits=coherence(times,weights,refined)
    best=int(np.argmax(fits));candidate=float(refined[best]);strength=float(fits[best])
    old=float(fallback[0])
    related=abs(np.log2(candidate/old)-round(np.log2(candidate/old)))<.07
    # Do not silently change metrical level on weak/nonperiodic evidence.
    use=times[-1]-times[0]>=24 and strength>.20 and (related or strength>.38)
    bpm=round(candidate,2) if use else old
    period=60/bpm/2
    c=np.exp(2j*np.pi*times/period)@weights
    phase=float((np.angle(c)/(2*np.pi)%1)*period)
    local=[]
    for start in np.arange(times[0],max(times[0]+1,times[-1]-8),24.):
        mask=(times>=start)&(times<start+24)
        if np.count_nonzero(mask)<12:continue
        trial=np.arange(bpm-3,bpm+3.001,.05)
        values=coherence(times[mask],weights[mask],trial)
        i=int(np.argmax(values))
        if values[i]>.22:local.append((round(float(start),2),round(float(trial[i]),2),round(float(values[i]),3)))
    consistent=sum(abs(value-bpm)<.8 for _,value,_ in local)
    confident=bool((use and len(local)>=2 and consistent>=max(2,.6*len(local))) or
                   (times[-1]-times[0]<24 and fallback[1]))
    return Timing(bpm,confident,phase,strength,tuple(local))


def band_origin(data,bpm,first,frame):
    """Place the lattice using attacks, allowing initial silence/pickup notes."""
    drums=np.asarray(data['drums'],dtype=float)
    if np.quantile(drums,.96)<=.003:return float(first)
    hits=signal.find_peaks(drums,distance=3,prominence=max(.0001,.12*np.quantile(drums,.95)))[0]
    if len(hits)<12:return float(first)
    period=60/bpm/2
    c=np.exp(2j*np.pi*hits*frame/period)@drums[hits]
    if abs(c)/max(float(drums[hits].sum()),1e-12)<.20:return float(first)
    # Energy is measured over a frame; its peak trails the physical attack.
    phase=float((np.angle(c)/(2*np.pi)%1)*period)-frame/2
    zero=phase+np.floor((first-phase)/period)*period
    return max(0.,float(zero))


def audit_text(timing,requested=None):
    text=f'节拍复核：候选 {timing.bpm:g} BPM'
    if timing.windows:
        values=[b for _,b,_ in timing.windows]
        text+=f'，{len(values)} 个片段的候选范围 {min(values):g}–{max(values):g}'
    if requested is not None:
        relative=abs(requested-timing.bpm)/timing.bpm
        if relative>.015 and timing.strength>.20:
            text+='；与手填速度不一致，已保留手填值，请核对倍速／半速及节拍'
        else:text+='；保留手填速度'
    if not timing.confident:text+='；节拍层级或局部速度仍需试听确认'
    return text+'。'
