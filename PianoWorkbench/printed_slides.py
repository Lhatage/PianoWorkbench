"""Recover printed glissando lines when optical MusicXML omits the spanner."""
from collections import defaultdict
import math
import numpy as np
from scipy import ndimage
import pymupdf as fitz
from glissando import Glissando,keyset,valid_slides

def vector_lines(page):
    for block in page.get_text('rawdict',flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        for line in block.get('lines',[]):
            dx,dy=line['dir']
            if abs(dy)<.08 or abs(dx)<.12:continue
            for span in line['spans']:
                chars=[c for c in span['chars'] if c['c'].strip()]
                if len(chars)<3 or len({c['c'] for c in chars})!=1:continue
                if not any(word in span['font'].lower() for word in ('emmentaler','bravura','leland','petaluma','music','maestro','gonville')):continue
                origins=sorted(c['origin'] for c in chars)
                a,b=origins[0],origins[-1]
                if b[0]-a[0]>8:yield a,(b[0]+(b[0]-a[0])/(len(chars)-1),b[1]+(b[1]-a[1])/(len(chars)-1))
    for drawing in page.get_drawings():
        items=drawing['items']
        if drawing['type']!='s' or not 0<(drawing['width'] or 0)<1.65 or not items or any(i[0]!='l' for i in items):continue
        if any(abs(a[2]-b[1])>.4 for a,b in zip(items,items[1:])):continue
        a,b=sorted((items[0][1],items[-1][2]),key=lambda p:p.x)
        if b.x-a.x>12 and abs(b.y-a.y)>6 and .1<abs((b.y-a.y)/(b.x-a.x))<3.5:yield a,b

def raster_line(image,a,b):
    """A wavy centerline survives staff crossings; beams, ties and hairpins do not alternate."""
    scale=2.5
    x,y=np.array(a)*scale;u,v=np.array(b)*scale
    length=math.hypot(u-x,v-y)
    if length<45:return False
    dx,dy=(u-x)/length,(v-y)/length
    t=np.arange(12,length-12,1.4)
    if len(t)<16:return False
    width=np.arange(-7,8)[:,None]
    xx=np.rint(x+t*dx-width*dy).astype(int).clip(0,image.shape[1]-1)
    yy=np.rint(y+t*dy+width*dx).astype(int).clip(0,image.shape[0]-1)
    ink=image[yy,xx].astype(float)
    mass=ink.sum(axis=0);ok=(mass>=1)&(mass<=8)
    if ok.mean()<.85:return False
    center=(width*ink).sum(axis=0)/np.maximum(1,mass)
    center=np.interp(t,t[ok],center[ok])
    center-=np.polyval(np.polyfit(t,center,1),t)
    center=ndimage.median_filter(center,size=3)
    # Require a repeating zigzag, including a stable period on both halves of the line.
    if not .9<np.std(center)<3.9:return False
    for half in np.array_split(center,2):
        if np.ptp(half)<2.4:return False
    peaks=np.flatnonzero((center[1:-1]>center[:-2])&(center[1:-1]>=center[2:])&(center[1:-1]>.85))+1
    gaps=np.diff(peaks);gaps=gaps[gaps>=3]
    return len(gaps)>=3 and 3<=np.median(gaps)<=15 and np.mean(abs(gaps-np.median(gaps))<=3)>=.7

def recover(pdf,score,heads):
    bypage=defaultdict(list);keys={(n.q,n.p):n.h for n in score.notes}
    for q,p,page,x,y,*_ in heads:
        if (q,p) in keys:bypage[page].append((q,p,x,y))
    slides=list(score.glissandi)
    seen={(g.q,g.p,g.end,g.last) for g in slides}
    origins={(g.q,g.p,g.last>g.p) for g in slides}
    def add(a,b):
        k=(a[0],a[1],b[0],b[1])
        start=(a[0],a[1],b[1]>a[1])
        if k not in seen and start not in origins:
            slides.append(Glissando(*k,keys[a[:2]],keyset(a[1],b[1])));seen.add(k);origins.add(start)
    for page in pdf:
        events=bypage.get(page.number,[])
        if not events:continue
        def plausible(a,b):
            return 0<b[0]-a[0]<=1920 and a[1]!=b[1] and a[2]<b[2] and (b[3]-a[3])*(b[1]-a[1])<0
        for start,end in vector_lines(page):
            def neighbors(pt):return sorted(((math.dist(e[2:],pt),e) for e in events if abs(e[2]-pt[0])<=14 and abs(e[3]-pt[1])<=11))[:3]
            pairs=[(da+db,a,b) for da,a in neighbors(start) for db,b in neighbors(end)
                   if da<=13 and db<=13 and plausible(a,b) and
                   abs((end[1]-start[1])*(b[2]-a[2])-(end[0]-start[0])*(b[3]-a[3]))/math.dist(start,end)<5]
            if pairs:
                _,a,b=min(pairs);add(a,b)
        # Raster pages have no recoverable music-font glyphs or vector paths.
        if not page.get_image_info() or len(page.get_drawings())>50:continue
        pix=page.get_pixmap(matrix=fitz.Matrix(2.5,2.5),colorspace=fitz.csGRAY,alpha=False)
        image=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width)<120
        # Remove long rules before sampling the diagonal. A staff crossing every
        # sampling column can otherwise look like a periodic wavy stroke.
        horizontal=ndimage.maximum_filter1d(ndimage.minimum_filter1d(image,19,axis=1),19,axis=1)
        vertical=ndimage.maximum_filter1d(ndimage.minimum_filter1d(image,19,axis=0),19,axis=0)
        image=image & ~(horizontal|vertical)
        ordered=sorted(events)
        for i,a in enumerate(ordered):
            for b in ordered[i+1:]:
                if b[0]-a[0]>1920:break
                if not plausible(a,b) or abs(a[1]-b[1])<7 or not 14<b[2]-a[2]<170 or not 7<abs(b[3]-a[3])<105:continue
                if raster_line(image,a[2:],b[2:]):add(a,b)
    score.glissandi=valid_slides(score.notes,slides)
    return score
