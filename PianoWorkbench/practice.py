"""Place printable finger numbers on the selected bars of the original PDF."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import ctypes
import hashlib
import json
import os
import re
import tempfile
import numpy as np
import pymupdf as fitz

from fingering import first_measure,plan_hand,select_bars
from headmap import MARK,strip_marks
from keyboard import limit
from practice_layout import optical_layout,xml_files
from practice_review import PrintedReading,ScanReviewNeeded,choose_layout,require_selected
from read_cache import file_digest
from scores import ROOT,checked_page_digest,from_json,library_key,load_score,optical_score,page_digest

CACHE='piano-workbench-practice.json'

@contextmanager
def write_lock(path):
    from ctypes import wintypes as wt
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateMutexW
    create.argtypes=[wt.LPVOID,wt.BOOL,wt.LPCWSTR];create.restype=wt.HANDLE
    kernel.WaitForSingleObject.argtypes=[wt.HANDLE,wt.DWORD]
    kernel.CloseHandle.argtypes=[wt.HANDLE];kernel.ReleaseMutex.argtypes=[wt.HANDLE]
    key=hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()
    handle=create(None,False,'Local\\PianoWorkbench-Practice-'+key)
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(handle,0) not in (0,128):
            raise ValueError('另一项练习标注正在写这份 PDF，请等它完成。')
        try:yield
        finally:kernel.ReleaseMutex(handle)
    finally:kernel.CloseHandle(handle)


def reprint_older(score,pdf,job,hashes):
    from engrave import grids,write_pdf
    # LilyPond can put the Latin unit before the Chinese subtitle in the
    # content stream. Read the visible line in page order instead.
    first=''.join(pdf[0].get_text(sort=True).split())
    found=re.search(r'双手(八度|\d+(?:\.\d+)?cm|\d+半音)|左手(八度|\d+(?:\.\d+)?cm|\d+半音)[/／]右手(八度|\d+(?:\.\d+)?cm|\d+半音)',first)
    def hand(label):
        return limit('8','度',True) if label=='八度' else limit(label[:-2],'cm' if label.endswith('cm') else '半音',True)
    limits=None if not found else {h:hand(found[1] or found[i]) for h,i in [('L',2),('R',3)]}
    folder=job/'reprint';folder.mkdir()
    target=folder/'check.pdf'
    try:
        parts,_=grids(score)
        write_pdf(score,parts,folder,target,limits)
        with fitz.open(target) as rebuilt:
            if [page_digest(p) for p in rebuilt]==hashes:
                return json.loads(rebuilt.embfile_get('piano-workbench-heads.json'))
    except (OSError,ValueError,RuntimeError,KeyError):pass


def resolution(score):
    density=re.search(r'(\d+) dpi',score.origin)
    if not density:raise ValueError('无法确认识谱时使用的分辨率。')
    return int(density[1])


def scan_layout(pdf,folder,score,reads=None):
    files=next((f for d in sorted(folder.glob('omr-*'),reverse=True) if (f:=xml_files(d))),[])
    if not files:raise ValueError('识谱组件未返回原页上的音符坐标。')
    dpi=resolution(score)
    if reads is not None:
        key=dpi,tuple(file_digest(path) for path in files)
        if key in reads.layouts:return deepcopy(reads.layouts[key])
    printed,heads=optical_layout(files,pdf)
    reading=PrintedReading(printed,heads,dpi)
    if reads is not None:reads.layouts[key]=deepcopy(reading)
    return reading


def locate(pdf,base,job,hashes,selection,previous,update,reads=None):
    names=pdf.embfile_names()
    prior=None
    if CACHE in names:
        try:
            data=json.loads(pdf.embfile_get(CACHE))
            if data['pages']==hashes:
                old=from_json(json.dumps(data['score']))
                if data['version']==2 and 'glissandi' in data['score']:
                    verified=data['verified']
                    if verified=='engraved' or select_bars(selection,old)<=set(verified):
                        return old,data['heads'],None
                if previous and old.origin.startswith('Audiveris'):
                    prior=PrintedReading(old,data['heads'],'上次')
        except (ValueError,KeyError,TypeError):pass
    match=library_key(pdf,base,reads)
    if match:
        key,_=match
        anchors=ROOT/'library'/(key+'.heads')
        if anchors.exists():
            return from_json((ROOT/'library'/(key+'.json')).read_bytes()),json.loads(anchors.read_bytes()),False
    s=load_score(base,job,update,reads=reads)
    if s.origin=='PDF 内嵌音符':
        if 'piano-workbench-heads.json' in names and 'piano-workbench-pages.json' in names:
            return s,json.loads(pdf.embfile_get('piano-workbench-heads.json')),False
        heads=reprint_older(s,pdf,job,hashes)
        if heads:return s,heads,'engraved'
    first_score=s
    folder=job
    exact=not s.origin.startswith('Audiveris')
    if exact:
        update('正在读取印刷小节与符头坐标…')
        folder=job/'positions';folder.mkdir()
        first_score=optical_score(base,folder,len(pdf),update,reads=reads)
    reference=PrintedReading(s,[],'底稿') if exact else None
    readings=[]
    failures=[]
    choice=None
    first_dpi=resolution(first_score)
    second_dpi=round(first_dpi*.73)
    for attempt in (1,2,3):
        try:
            current=first_score
            if attempt>1:
                update('正在用第二种分辨率核对印刷小节、左右手、延音和符头位置…' if attempt==2
                       else '所选小节还需核对，正在对照第三种分辨率下的读法…')
                folder=job/f'practice-review-{attempt}';folder.mkdir()
                target=round((first_dpi+second_dpi)/2) if attempt==3 else None
                current=optical_score(base,folder,len(pdf),update,review=first_dpi,review_dpi=target,reads=reads)
                if attempt==2:second_dpi=resolution(current)
            reading=scan_layout(pdf,folder,current,reads)
            if any(r.dpi==reading.dpi for r in readings):
                raise ValueError('复核时未取得不同分辨率的读法。')
        except (ValueError,RuntimeError,OSError) as exc:
            failures.append(f'第 {attempt} 次识谱：{exc}')
            continue
        readings.append(reading)
        if len(readings)>=2:
            try:choice=choose_layout(readings,selection,prior,previous,reference)
            except ValueError as exc:
                if attempt==3:raise
                failures.append(str(exc))
                continue
            if not choice[1].intersection(choice[2]):break
    if choice is None:
        raise ValueError('原 PDF 已保留。未取得两份可核对的读谱结果。\n'+'\n'.join(failures))
    try:require_selected(choice)
    except ScanReviewNeeded as exc:
        if failures:raise ScanReviewNeeded('\n'.join([str(exc),*failures])) from exc
        raise
    chosen,_,issues=choice
    printed,heads=chosen.score,chosen.heads
    verified=sorted(set(range(len(printed.bars)-1))-issues.keys())
    if exact:
        for a in heads:
            i=bisect_right(printed.bars,a[0])-1
            a[0]+=s.bars[i]-printed.bars[i]
        return s,heads,verified
    printed.tempos=s.tempos if printed.bars==s.bars else [[0,s.tempos[0][1]]]
    printed.tempo_known=s.tempo_known;printed.title=s.title
    return printed,heads,verified


def assign_positions(fingers,heads,score):
    by_key=defaultdict(list)
    for q,p,page,x,y,*hand in heads:by_key[q,p].append((page,x,y,hand))
    groups=defaultdict(list)
    for (q,p,h),finger in fingers.items():
        matches=list(dict.fromkeys((page,x,y) for page,x,y,hand in by_key[q,p] if not hand or h==hand[0]))
        if len(matches)!=1:
            i=bisect_right(score.bars,q)-1+first_measure(score)
            raise ValueError(f'第 {i} 小节的音高 {p} 无法唯一对应到原谱符头。请核对原谱或使用工房导出的 PDF。')
        pg,x,y=matches[0]
        groups[pg,q,h].append((p,finger,x,y))
    return groups


def mark_page(page,groups,score):
    # Annotations use unrotated page coordinates. Image analysis uses the
    # displayed page, so convert each final rectangle back before writing it.
    scale=min(3.,2700/max(page.rect.width,page.rect.height))
    pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False)
    occupied=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width)<185
    placed=np.zeros_like(occupied)
    fontsize=6.2
    step=fontsize*1.17
    for (q,h),notes in sorted(groups.items()):
        notes=sorted(notes,reverse=True)
        x=float(np.median([n[2] for n in notes]))
        ys=[n[3] for n in notes]
        height=step*len(notes)+1
        width=fontsize+1.4
        direction=-1 if h=='R' else 1
        best=None
        for sign in (direction,-direction):
            for offset in range(0,56,2):
                top=(min(ys)-height-2-offset if sign<0 else max(ys)+2+offset)
                for dx in (0,-2.5,2.5):
                    rect=fitz.Rect(x-width/2+dx,top,x+width/2+dx,top+height)
                    if not page.rect.contains(rect):continue
                    xa,ya,xb,yb=[int(k*scale) for k in rect]
                    sub=np.s_[ya:yb+1,xa:xb+1]
                    if placed[sub].any():continue
                    cost=occupied[sub].mean()*210+offset*.19+abs(dx)*.42+8*(sign!=direction)
                    if best is None or cost<best[0]:best=(cost,rect,sub)
                if best and best[0]<.1:break
        if best is None:
            raise ValueError(f'第 {bisect_right(score.bars,q)-1+first_measure(score)} 小节的指号没有可用的标注空间。')
        _,rect,region=best
        placed[region]=True
        for j,(p,f,_,_) in enumerate(notes):
            r=fitz.Rect(rect.x0,rect.y0+j*step,rect.x1,rect.y0+(j+1)*step+1)*page.derotation_matrix
            ann=page.add_freetext_annot(r,str(f),fontsize=fontsize,fontname='Helv',text_color=(.04,.20,.48),
                                       align=1,rotate=page.rotation)
            bar=bisect_right(score.bars,q)-1
            ann.set_info(title='PianoWorkbench',subject=f'{MARK}{bar}/{q}/{p}/{h}/{f}')
            ann.set_flags(fitz.PDF_ANNOT_IS_PRINT)
            ann.update()


def write_practice(source,selection,limits,job,update,*,reads=None,on_annotated=None):
    source=Path(source).resolve()
    if source.suffix.lower()!='.pdf':raise ValueError('练习模式需要 PDF 钢琴谱。')
    if not selection or not str(selection).strip():raise ValueError('请先填写练习小节。')
    with write_lock(source):
        original=source.read_bytes()
        with fitz.open(stream=original,filetype='pdf') as clean:
            if clean.needs_pass:raise ValueError('请先解锁 PDF。')
            if clean.get_sigflags()>0:raise ValueError('此 PDF 带有签名字段，请另存为可编辑副本后标注。')
            previous=strip_marks(clean)
            hashes=[checked_page_digest(clean,i,reads) for i in range(len(clean))]
            base=job/'practice-input.pdf'
            if previous:clean.save(base)
            else:base.write_bytes(original)
            update('正在定位原谱中的小节和符头…')
            score,heads,cache=locate(clean,base,job,hashes,selection,previous,update,reads)
        selected=select_bars(selection,score)
        pins={(q,p,h):f for (bar,q,p,h,f),_,_ in previous if bar not in selected}
        fingers={}
        update('正在为左右手计算连续指法…')
        for h in 'LR':fingers.update(plan_hand(score,h,limits[h] or limit('8','度',True),selected,pins))
        expected={(n.q,n.p,n.h) for n in score.notes if bisect_right(score.bars,n.q)-1 in selected}
        if expected!=fingers.keys():raise ValueError('部分音符的手别无法确定，无法可靠标注。')
        if not fingers:raise ValueError('所选小节只有休止或延续音，没有需要标注的新起音。')
        groups=assign_positions(fingers,heads,score)
        update('正在原谱选中小节写入指号，并核验全谱…')
        fd,name=tempfile.mkstemp(dir=source.parent,prefix='.pianowb-practice-',suffix='.pdf')
        os.close(fd);stage=Path(name)
        try:
            with fitz.open(stream=original,filetype='pdf') as out:
                for (bar,*_),pg,xref in previous:
                    if bar in selected:
                        page=out[pg];page.delete_annot(page.load_annot(xref))
                for pg in sorted({key[0] for key in groups}):
                    mark_page(out[pg],{(q,h):v for (page,q,h),v in groups.items() if page==pg},score)
                if cache:
                    data=json.dumps(dict(version=2,pages=hashes,verified=cache,score=json.loads(score.dump()),heads=heads),separators=(',',':')).encode()
                    if CACHE in out.embfile_names():out.embfile_del(CACHE)
                    out.embfile_add(CACHE,data)
                out.save(stage,deflate=True)
            with fitz.open(stage) as check:
                marks=strip_marks(check)
                actual={(q,p,h):f for (_,q,p,h,f),_,_ in marks}
                if actual!=(pins|fingers) or len(marks)!=len(actual) or [page_digest(p) for p in check]!=hashes:
                    raise ValueError('写入后核对指号或原页内容未通过。')
            before=hashlib.sha256(original).digest()
            after=file_digest(stage) if on_annotated else None
            if file_digest(source)!=before:raise ValueError('处理期间原 PDF 已被其他程序修改，请重新载入。')
            os.replace(stage,source)
            if on_annotated:on_annotated(source,before,after)
        except PermissionError as exc:
            raise ValueError('原 PDF 正被占用或不可写。请关闭占用它的阅读器后重试。') from exc
        finally:stage.unlink(missing_ok=True)
    return source,f'已覆盖原 PDF，保留全谱 {len(hashes)} 页。所选 {len(selected)} 个小节共标注 {len(fingers)} 个起音指号。1 为拇指，5 为小指；和弦指号从上到下对应高音到低音。'
