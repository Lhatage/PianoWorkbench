"""CPU inference for the six-source HTDemucs model, with bounded audio buffers."""
from pathlib import Path
import os
import subprocess

import imageio_ffmpeg
import numpy as np
import onnxruntime as ort
from scipy import fft,signal
from scores import ROOT

RATE=44100
SEGMENT=343980
HOP=1024
FFT=4096
FRAMES=(SEGMENT+HOP-1)//HOP
WINDOW=signal.windows.hann(FFT,sym=False).astype('f')
NAMES=('drums','bass','other','vocals','guitar','piano')

def session(name):
    options=ort.SessionOptions()
    options.intra_op_num_threads=min(4,os.cpu_count() or 1)
    return ort.InferenceSession(str(ROOT/'transcription_model'/name),sess_options=options,providers=['CPUExecutionProvider'])

def spectrum(mix):
    pad=3*HOP//2
    x=np.pad(mix,((0,0),(pad,pad+FRAMES*HOP-SEGMENT)),mode='reflect')
    frames=np.lib.stride_tricks.sliding_window_view(x,FFT,axis=-1)[...,::HOP,:]
    z=fft.rfft(frames[...,:FRAMES,:]*WINDOW,axis=-1,norm='ortho')[...,:-1].transpose(0,2,1)
    return np.ascontiguousarray(np.stack((z.real,z.imag),axis=1).reshape(1,4,FFT//2,FRAMES))

def inverse(packed):
    # The cropped first and last STFT frames are zero, but their synthesis
    # windows still contribute to the overlap normalizer, as in torch.istft.
    z=packed[0::2]+1j*packed[1::2]
    frames=fft.irfft(np.pad(z,((0,0),(0,1),(0,0))).transpose(0,2,1),n=FFT,norm='ortho')*WINDOW
    length=(FRAMES+3)*HOP+FFT
    wave=np.zeros((2,length),dtype='f');norm=np.zeros(length,dtype='f')
    for j in range(FRAMES+4):
        a=j*HOP
        norm[a:a+FFT]+=WINDOW**2
        if 2<=j<FRAMES+2:wave[:,a:a+FFT]+=frames[:,j-2]
    cut=slice(FFT//2+3*HOP//2,FFT//2+3*HOP//2+SEGMENT)
    return wave[:,cut]/norm[cut]

def separate(path,job,update):
    raw=Path(job)/'stereo.raw'
    run=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-v','error','-y','-i',str(path),
                        '-map','0:a:0','-ac','2','-ar',str(RATE),'-f','f32le',str(raw)],capture_output=True,
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if run.returncode or raw.stat().st_size<8:raise ValueError('MP3 解码失败或没有声音。')
    x=np.memmap(raw,'<f4',mode='r').reshape(-1,2)
    count=len(x);total=squares=0.
    for a in range(0,count,RATE*10):
        mono=np.mean(x[a:a+RATE*10],axis=1,dtype='d')
        total+=mono.sum();squares+=mono@mono
    mean=total/count;std=np.sqrt(max(0,squares/count-mean**2))
    if std<1e-7:raise ValueError('录音中只有静音。')
    model=session('demucs6.onnx')
    stride=int(SEGMENT*.75)
    weights=(1+np.minimum(np.arange(SEGMENT),np.arange(SEGMENT)[::-1])).astype('f')
    weights/=weights.max()
    accum=np.zeros((6,SEGMENT),'f');den=np.zeros(SEGMENT,'f')
    from contextlib import ExitStack
    with ExitStack() as stack:
        streams=[stack.enter_context((Path(job)/(n+'.raw')).open('wb')) for n in NAMES]
        for a in range(0,count,stride):
            update(f'正在分离鼓、贝斯、吉他、钢琴和其余声部　{int(100*a/count)}%')
            n=min(count-a,SEGMENT)
            mix=np.zeros((2,SEGMENT),'f')
            left=(SEGMENT-n)//2
            mix[:,left:left+n]=(x[a:a+n].T-mean)/std
            spec,wave=model.run(None,{'mix':mix[None],'spectrum':spectrum(mix)})
            for i in range(6):
                y=(inverse(spec[0,i])+wave[0,i]).mean(axis=0)[left:left+n]
                accum[i,:n]+=(y*std+mean)*weights[:n]
            den[:n]+=weights[:n]
            emit=n if a+n==count else stride
            for stream,row in zip(streams,accum):stream.write((row[:emit]/den[:emit]).tobytes())
            if emit==n:break
            remain=SEGMENT-stride
            accum[:,:remain]=accum[:,stride:];accum[:,remain:]=0
            den[:remain]=den[stride:];den[remain:]=0
    return count/RATE
