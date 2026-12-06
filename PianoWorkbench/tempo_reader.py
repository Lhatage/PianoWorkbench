"""Read a metronome mark above the opening staff, including vector-drawn note heads."""
import ctypes as ct
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import re
import unicodedata

import numpy as np
import pymupdf as fitz
from scipy import ndimage

ENGINES = Path(__file__).resolve().parent / 'engines'
LANG = ENGINES/'omr/ocr/AudiverisLtd/audiveris/config/tessdata'

@dataclass(frozen=True)
class Mark:
    quarter: float
    label: str
    page: int

@lru_cache(maxsize=1)
def native_ocr():
    folder = ENGINES/'tempo'
    with os.add_dll_directory(str(folder)):
        dll = ct.CDLL(str(folder/'libtesseract55.dll'))
    ptr, char, integer = ct.c_void_p, ct.c_char_p, ct.c_int
    for name, result, args in [
        ('Create',ptr,[]),('Delete',None,[ptr]),('Init3',integer,[ptr,char,char]),
        ('SetPageSegMode',None,[ptr,integer]),('SetVariable',integer,[ptr,char,char]),
        ('SetImage',None,[ptr,ptr,integer,integer,integer,integer]),
        ('GetUTF8Text',ptr,[ptr]),('MeanTextConf',integer,[ptr])]:
        fun = getattr(dll,'TessBaseAPI'+name)
        fun.restype,fun.argtypes = result,args
    dll.TessDeleteText.argtypes = [ptr]
    dll.TessDeleteText.restype = None
    return dll

class Reader:
    def __enter__(self):
        self.dll = native_ocr()
        self.api = self.dll.TessBaseAPICreate()
        if not self.api or self.dll.TessBaseAPIInit3(self.api,str(LANG).encode('utf8'),b'eng'):
            if self.api:
                self.dll.TessBaseAPIDelete(self.api)
            raise OSError('节拍文字识别组件无法启动。')
        return self

    def read(self, data, digits=False):
        # A single isolated word/line needs an explicit segmentation mode.
        img = np.ascontiguousarray(np.pad(data, 15, constant_values=255),dtype='uint8')
        self.dll.TessBaseAPISetPageSegMode(self.api,8 if digits else 7)
        self.dll.TessBaseAPISetVariable(self.api,b'tessedit_char_whitelist',b'0123456789.,' if digits else b'')
        self.dll.TessBaseAPISetImage(self.api,img.ctypes.data,img.shape[1],img.shape[0],1,img.shape[1])
        text = self.dll.TessBaseAPIGetUTF8Text(self.api)
        try:
            return (ct.string_at(text).decode('utf8').strip() if text else '',self.dll.TessBaseAPIMeanTextConf(self.api))
        finally:
            if text:
                self.dll.TessDeleteText(text)

    def __exit__(self,*exc):
        self.dll.TessBaseAPIDelete(self.api)

def pixels(page,scale,clip=None):
    pm = page.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=clip,colorspace=fitz.csGRAY,alpha=False)
    return np.frombuffer(pm.samples,dtype='uint8').reshape(pm.height,pm.width)

def staff(page):
    scale = min(1.5,3600/max(page.rect.width,page.rect.height))
    a = pixels(page,scale)
    ink = a < 200
    for coverage in (.43,.24):
        rows = np.where(ink.mean(axis=1)>coverage)[0]
        lines = [int(np.median(g)) for g in np.split(rows,np.where(np.diff(rows)>1)[0]+1) if len(g)]
        for i in range(len(lines)-4):
            gaps = np.diff(lines[i:i+5])
            gap = np.median(gaps)
            if 2.5 <= gap <= 25 and max(abs(gaps-gap)) <= max(1.2,gap*.24):
                cols = np.where(ink[lines[i:i+5]].sum(axis=0)>=3)[0]
                if len(cols)>a.shape[1]*.22:
                    return cols[0]/scale,lines[i]/scale,gap/scale

def normalized(s):
    return unicodedata.normalize('NFKC',s).replace('−','-')

VALUE = r'(\d{1,3}(?:[.,]\d{1,2})?)(?![\d.,]|\s*[-–—]\s*\d)'

def value(s):
    result = float(s.replace(',','.'))
    return result if 10 <= result <= 450 else None

def text_mark(text, page):
    # SMuFL metronome glyphs used in digital scores (Bravura, Leland).
    s = normalized(text).translate(str.maketrans('\ueca2\ueca3\ueca4\ueca5\ueca6\ueca7\ueca8\ueca9\uecaa\uecb7','𝅝𝅗𝅥𝅗𝅥♩♩♪♪𝅘𝅥𝅯𝅘𝅥𝅯·'))
    units = {'♩':1,'𝅘𝅥':1,'♪':.5,'𝅘𝅥𝅮':.5,'♫':None,'𝅗𝅥':2,'𝅝':4,'𝅘𝅥𝅯':.25}
    match = re.search(r'([♩𝅘𝅥♪𝅘𝅥𝅮𝅗𝅥𝅝𝅘𝅥𝅯])\s*([.·𝅭]?)\s*=\s*'+VALUE,s)
    if match and (v:=value(match[3])):
        return Mark(v*units[match[1]]*(1.5 if match[2] else 1),match[0],page)
    match = re.search(r'\bB\.?\s*P\.?\s*M\.?\s*[:=]?\s*'+VALUE,s,re.I)
    if not match:
        match = re.search(r'(?<![\d.,])'+VALUE+r'\s*B\.?P\.?M\b',s,re.I)
    if match and (v:=value(match[1])):
        return Mark(v,match[0],page)

def components(ink):
    labels,_ = ndimage.label(ink,np.ones((3,3)))
    return [(x.start,y.start,x.stop,y.stop) for y,x in ndimage.find_objects(labels)]

def beat_symbol(boxes,ink,eq):
    x,y,r,b = eq
    w = r-x
    baseline = (y+b)/2
    left = [v for v in boxes if v[2] <= x and x-v[2]<3.8*w
            and abs(v[3]-baseline)<1.15*w and v[2]-v[0] > .08*w]
    notes = [v for v in left if 1.6*w <= v[3]-v[1] <= 5.1*w and .45*w <= v[2]-v[0] < 2.5*w]
    if not notes:
        return None
    a,top,c,d = max(notes,key=lambda v:v[2])
    glyph = ink[top:d,a:c]
    ht,wd = glyph.shape
    # Isolate this connected component in case an adjacent glyph overlaps its box.
    labels,n = ndimage.label(glyph,np.ones((3,3)))
    glyph = labels == np.argmax(np.bincount(labels.ravel())[1:])+1
    head = glyph[round(.64*ht):]
    holes = (ndimage.binary_fill_holes(glyph) & ~glyph)[round(.6*ht):].sum()
    stemline = np.where(glyph[round(ht*.4)])[0]
    if not len(stemline) or head.sum()<w*w*.18:
        return None
    stem = np.argmax(glyph[int(.12*ht):int(.62*ht)].sum(axis=0))
    flag = glyph[:round(.65*ht),stem+max(3,round(w*.16)):].sum()>w*w*.13
    flagged_runs = np.where(glyph[:round(.68*ht),min(wd-1,stem+max(4,round(w*.24)))])[0] if flag else []
    flags = 1+sum(np.diff(flagged_runs)>1) if len(flagged_runs) else 0
    if flags>2:
        return None
    unit = 2 if holes>.055*w*w else .5**flags
    dot = any(c-1<=l and rr<=x and .12*w<=rr-l<=.56*w and .12*w<=bb-t<=.57*w and abs(bb-d)<.7*w for l,t,rr,bb in left)
    label = {2:'二分音符',1:'四分音符',.5:'八分音符',.25:'十六分音符'}[unit]
    return unit*(1.5 if dot else 1), ('附点' if dot else '')+label

def paired_parenthesis(ink,boxes,eq,box):
    x,y,r,b=eq
    l,t,rr,bb=box
    h,w=bb-t,rr-l
    if not .15 <= w/h <= .52:return False
    right=ink[t:bb,l:rr]
    def center_y_slice(a,b):
        columns=np.where(right[a:b])[1]
        return columns.mean() if len(columns) else 0
    mid=center_y_slice(h*2//5,h*3//5)
    if mid-max(center_y_slice(0,max(1,h//7)),center_y_slice(h-h//7,h))<w*.2:return False
    for ll,tt,lr,lb in boxes:
        if not 0<x-lr<4*(r-x) or abs(tt-t)>h*.12 or abs(lb-bb)>h*.12 or abs((lr-ll)-w)>w*.25:continue
        left=np.fliplr(ink[tt:lb,ll:lr])
        mirror=ndimage.zoom(left,(h/left.shape[0],w/left.shape[1]),order=0)
        if (mirror & right).sum()/max(1,(mirror | right).sum())>.55:return True
    return False

def page_mark(page, opening, number):
    sx,sy,space = opening
    # Read complete native text lines: the raster crop may cut the final
    # digit, especially if an Italian tempo word precedes the beat symbol.
    band=fitz.Rect(0,max(0,sy-15*space),page.rect.width,sy)
    for block in page.get_text('dict',clip=band)['blocks']:
        for line in block.get('lines',[]):
            if line['bbox'][0]>sx+48*space:continue
            parts=[]
            for span in line['spans']:
                word=span['text']
                if span['font'].startswith('OpusText') and word.strip()=='q':word='♩'
                parts.append(word)
            if mark:=text_mark(''.join(parts),number):return mark
    scale = min(9,max(2,21/space))
    clip = fitz.Rect(max(0,sx-4*space),max(0,sy-20*space),
                     min(page.rect.width,sx+29*space),min(page.rect.height,sy))
    if clip.is_empty:
        return
    words = page.get_text('words',clip=clip,sort=True)
    rows = {}
    for w in words:
        rows.setdefault((w[5],w[6]),[]).append(w[4])
    for row in rows.values():
        if mark:=text_mark(' '.join(row),number):
            return mark
    gray = pixels(page,scale,clip)
    ink = gray<170
    boxes = components(ink)
    bars = [v for v in boxes if 2.7 <= (v[2]-v[0])/(v[3]-v[1]) <= 16 and 5 <= v[2]-v[0] <= 3*space*scale]
    candidates = []
    for x,y,r,b in bars:
        w = r-x
        for a,t,c,d in bars:
            if .12*w<=t-y<=.72*w and abs(x-a)<.15*w and abs(r-c)<.15*w:
                eq = (x,y,r,d)
                unit = beat_symbol(boxes,ink,eq)
                if unit:
                    candidates.append((eq,unit))
    for (x,y,r,b),(unit,label) in sorted(candidates,key=lambda pair:pair[0][0]):
        w = r-x
        cx = (clip.x0*scale+r)/scale
        cy = clip.y0+(y+b)/(2*scale)
        near = sorted([t for t in words if -.1*w <= (t[0]-cx)*scale <= 1.55*w and t[1]-2 <= cy <= t[3]+2],key=lambda t:t[0])
        token = normalized(near[0][4]).rstrip(')') if near else ''
        if near and re.fullmatch(VALUE,token) and (v:=value(token)):
            if any(re.match(r'[-–—]',t[4]) for t in words if near[0][2]<=t[0]<near[0][2]+2*w/scale and t[1]-2<=cy<=t[3]+2):
                continue
            return Mark(unit*v,f'{label} = {v:g}',number)
        digits = sorted([v for v in boxes if v[0]>=r and v[0]<r+7*w and abs((v[1]+v[3])/2-(y+b)/2)<.7*w and .75*w<v[3]-v[1]<2.5*w],key=lambda v:v[0])
        run = []
        closing = None
        for v in digits:
            if v[0]-(run[-1][2] if run else r) > (w*.55 if run else w*1.5):
                break
            if len(run)>=2 and paired_parenthesis(ink,boxes,(x,y,r,b),v):
                closing=v
                break
            run.append(v)
        if not 2<=len(run)<=3:
            continue
        l,rr = run[0][0],run[-1][2]
        top,bot = min(v[1] for v in run),max(v[3] for v in run)
        # A range or decimal to the right must not be truncated into an exact BPM.
        if any(0<=a-rr<w*.75 and top<=t<bot and c-a>.1*w and (a,t,c,d)!=closing for a,t,c,d in boxes):
            continue
        with Reader() as reader:
            token,conf = reader.read(gray[max(0,top-2):bot+2,max(0,l-2):rr+2],True)
        if conf>=65 and token.isdigit() and len(token)==len(run) and (v:=value(token)):
            return Mark(unit*v,f'{label} = {v:g}',number)
    if not words:
        # Plain "BPM 116" is also common. Only explicit BPM text is accepted.
        spans = np.where(ink.sum(axis=1)>1)[0]
        with Reader() as reader:
            for g in np.split(spans,np.where(np.diff(spans)>3)[0]+1):
                if len(g)<9:
                    continue
                line = gray[g[0]:g[-1]+1]
                cols = np.where((line<170).any(axis=0))[0]
                if len(cols) and (line.shape[0]<space*scale*4):
                    text,confidence = reader.read(line[:,cols[0]:cols[-1]+1])
                    if confidence>=65 and (mark:=text_mark(text,number)):
                        return mark

def opening_tempo(document):
    for i in range(min(4,len(document))):
        pg = document[i]
        if opening:=staff(pg):
            return page_mark(pg,opening,i+1)
