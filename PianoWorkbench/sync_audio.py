"""Local chroma/onset alignment. audio_seconds = offset + slope * MIDI_seconds."""
import subprocess
import numpy as np
from scipy import signal,ndimage
from scores import PPQ

DT=.04
def features(m):
    # Remove persistent key colour and broadband changes before correlation.
    m=np.maximum(m,0)**.66
    m/=np.maximum(np.linalg.norm(m,axis=1,keepdims=True),1e-6)
    m-=np.mean(m,axis=0,keepdims=True)
    m-=np.mean(m,axis=1,keepdims=True)
    norm=np.linalg.norm(m,axis=1,keepdims=True)
    return m/np.maximum(norm,.25)

def decode(file):
    import imageio_ffmpeg
    run=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(file),'-vn','-ac','1','-ar','11025','-f','f32le','pipe:1'],capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if run.returncode:raise ValueError('无法读取原曲 MP3。')
    y=np.frombuffer(run.stdout,'<f4')
    if len(y)<11025*3 or np.max(np.abs(y))<.0001:raise ValueError('原曲太短或为静音，无法检查速度。')
    frames=np.lib.stride_tricks.sliding_window_view(np.pad(y,(2048,2048)),4096)[::441]
    chrom=[];env=[];previous=None
    freqs=np.fft.rfftfreq(4096,1/11025);ix=np.flatnonzero((freqs>=58)&(freqs<=2700))
    midi=69+12*np.log2(freqs[ix]/440);pc=np.rint(midi).astype(int)%12
    weight=np.exp(-.5*((midi-np.rint(midi))/.34)**2)
    for a in range(0,len(frames),256):
        z=np.abs(np.fft.rfft(frames[a:a+256]*np.hanning(4096),axis=1))[:,ix]
        peaks=(z>=ndimage.maximum_filter1d(z,5,axis=1))
        val=np.log1p(1.8*z)*peaks*weight
        chrom.extend(np.column_stack([np.sum(val[:,pc==p],axis=1) for p in range(12)]))
        log=np.log1p(z);prev=log[0] if previous is None else previous
        env.extend(np.maximum(np.diff(log,axis=0,prepend=prev[None]),0).mean(1));previous=log[-1]
    return features(np.asarray(chrom)),np.array(env)

def match(score,file):
    ac,on=decode(file)
    ns=[(score.seconds(n.q),score.seconds(n.e),n) for n in score.notes]
    size=int(np.ceil(max(e for _,e,_ in ns)/DT))+1
    if size<100:raise ValueError('MIDI 太短，无法可靠比对。')
    mat=np.zeros((size,12));att=np.zeros(size)
    for s,e,n in ns:
        a=min(size-1,round(s/DT));b=min(size,max(a+2,round(e/DT)));weight=(n.v/80)**.8
        mat[a:b,n.p%12]+=weight*(.46+.54*np.exp(-np.arange(b-a)*DT/.36))
        att[a]+=weight
    mc=features(mat);att=ndimage.gaussian_filter1d(att,.8);on=ndimage.gaussian_filter1d(on,.65)
    def accent(x):return np.clip((x-np.mean(x))/max(.00001,np.std(x)),-2,3)
    audio=np.column_stack([ac,.28*accent(on)]);mid=np.column_stack([mc,.28*accent(att)])
    def resample(m,k,step):
        x=np.arange(0,len(m)-1,step/k)
        return np.column_stack([np.interp(x,np.arange(len(m)),v) for v in m.T])
    def best(k,step):
        a=audio[::step];m=resample(mid,k,step)
        c=signal.correlate(a,m,mode='full',method='fft')[:,m.shape[1]-1]
        lag=np.arange(len(c))-len(m)+1
        length=np.minimum(len(a),lag+len(m))-np.maximum(0,lag)
        ok=(length>=.76*max(len(a),len(m)))
        if not ok.any():return (-1,k,0)
        scores=np.where(ok,c/np.maximum(length,1)*np.sqrt(np.maximum(length,0)/max(len(a),len(m))),-10)
        i=np.argmax(scores);return float(scores[i]),float(k),float(lag[i]*DT*step)
    candidates=[best(k,3) for k in np.geomspace(.4,2.5,111)]
    coarse=sorted(candidates,reverse=True)
    if coarse[0][0]<0:return {'reliable':False,'message':'两份文件长度或覆盖范围差异太大，无法确认同一录音版本。'}
    seeds=[]
    for _,k,_ in coarse:
        if all(abs(np.log(k/x))>.035 for x in seeds):seeds.append(k)
        if len(seeds)==3:break
    fine=[best(k,1) for s in seeds for k in s*np.exp(np.linspace(-.014,.014,19))]
    quality,k,offset=max(fine)
    alternative=max((v for v,r,_ in candidates if abs(np.log(r/k))>.035),default=0.)
    anchors=[];duration=size*DT;win=min(6.,duration/8)
    for t in np.linspace(win,duration-win,min(15,max(4,int(duration/5)))):
        inds=np.arange(max(0,round((t-win*.5)/DT)),min(size,round((t+win*.5)/DT)),2)
        look=max(1.5,min(8.,duration*.04));base=np.rint((inds*DT*k+offset)/DT).astype(int)
        hits=[]
        for delta in range(-round(look/DT),round(look/DT)+1):
            idx=base+delta
            if idx[0]<0 or idx[-1]>=len(audio):continue
            hits.append((np.sum(mid[inds]*audio[idx])/len(inds)-.009*abs(delta)*DT,delta))
        if hits:
            sc,dx=max(hits)
            if sc>.16:anchors.append([float(t),float(offset+k*t+dx*DT)])
    reliable=False;err=None
    if len(anchors)>=4:
        from scipy.stats import theilslopes
        x,y=np.asarray(anchors).T
        slope,intercept,*_=theilslopes(y,x);intercept=float(np.median(y-slope*x))
        residual=abs(y-intercept-slope*x);err=float(np.quantile(residual,.8))
        distinct=quality-alternative>.045
        strong=quality>.29 or (quality>.165 and distinct and err<.24 and len(anchors)>=6)
        reliable=bool(strong and distinct and err<max(.28,min(.70,.009*duration)) and np.ptp(x)>=.55*duration and len(anchors)>=min(8,max(4,int(duration/10))) and slope>0)
        if reliable:k=float(slope);offset=intercept
    # A beat-period estimate is separate from audio-to-MIDI playback speed.
    bpm_hint=None
    if on.std()>1e-5:
        fine_on=np.interp(np.arange(0,len(on)-1,.125),np.arange(len(on)),on)
        flux=fine_on-np.mean(fine_on);c=signal.correlate(flux,flux,mode='full',method='fft')[len(flux)-1:]
        dt=DT/8;lags=np.arange(round(60/200/dt),min(len(c)//2,round(60/65/dt)+1))
        if len(lags) and c[0]>0:
            z=(c[lags]+.36*c[2*lags])/c[0];i=int(np.argmax(z))
            if z[i]>.16:bpm_hint=float(60/(lags[i]*dt))
    result=dict(reliable=reliable,slope=k,speed=1/k,offset=offset,quality=quality,error=err,anchors=len(anchors),beat=bpm_hint)
    text=f'匹配到 {len(anchors)} 个局部片段。'
    if reliable:
        text+=('实际播放速度基本一致。' if abs(1/k-1)<.012 else f'MIDI 当前播放偏{"慢" if k<1 else "快"}，速度应乘 {1/k:.4f}，首段 {score.tempos[0][1]:.1f} BPM 对应约 {score.tempos[0][1]/k:.1f} BPM。')
        text+=f' 原曲相对 MIDI 的起点偏移 {offset:+.2f} 秒，局部残差 P80 为 {err:.2f} 秒。'
        sample=[anchors[0],anchors[len(anchors)//2],anchors[-1]]
        text+='\n对齐示例（MIDI 秒 → 原曲秒）　'+'；'.join(f'{a:.1f} → {b:.1f}' for a,b in sample)+'。'
    else:text+=' 无法确认统一变速比例；可能是不同剪辑、局部速度变化或音高材料差异较大。保留原速度。'
    if bpm_hint:text+=f' 音频节拍候选约 {bpm_hint:.0f} BPM，可能存在半拍或倍拍解释。'
    result['message']=text;return result
