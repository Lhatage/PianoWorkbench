"""Locate the printed notes of upright scanned piano scores via Audiveris MusicXML."""
from collections import defaultdict
from bisect import bisect_left
from fractions import Fraction
import re
import numpy as np
from scipy import ndimage
import pymupdf as fitz

from scores import Note,Score,PPQ,xml_root,glissando_hands
from glissando import xml_slides
from tempo_reader import pixels


def staves(page,expected=None,coverage=.40):
    scale=min(3,3000/max(page.rect.width,page.rect.height))
    ink=pixels(page,scale)<197
    width=ink.shape[1]
    lines=ndimage.binary_opening(ndimage.binary_closing(ink,structure=np.ones((1,5))),structure=np.ones((1,max(25,width//15))))
    rows=np.flatnonzero(lines.sum(axis=1)>width*coverage)
    bands=[int(np.median(g)) for g in np.split(rows,np.flatnonzero(np.diff(rows)>1)+1) if len(g)]
    candidates=[]
    for i,top in enumerate(bands):
        for second in bands[i+1:]:
            gap=second-top
            if gap>14*scale:break
            if gap<2*scale:continue
            ys=[top,second]
            for k in range(2,5):
                target=top+k*gap
                j=bisect_left(bands,target)
                val=min(bands[max(0,j-1):j+1],key=lambda a:abs(a-target))
                if abs(val-target)>max(2,.18*gap):break
                ys.append(val)
                gap=(val-top)/k
            if len(ys)<5:continue
            xs=np.flatnonzero(lines[ys].sum(axis=0)>=4)
            if len(xs)>.14*width:
                weight=len(xs)/(1+np.std(np.diff(ys))*.09)
                candidates.append((weight,(xs[0]/scale,xs[-1]/scale,top/scale,gap/scale)))
    spans=[]
    for _,entry in sorted(candidates,reverse=True):
        _,_,top,gap=entry
        if any(not (top+4*gap<y-1 or y+4*d<top-1) for _,_,y,d in spans):continue
        spans.append(entry)
        if len(spans)==expected:break
    if expected and len(spans)<expected and coverage>.15:
        return staves(page,expected,.14)
    return sorted(spans,key=lambda s:s[2])


def optical_layout(files,pdf):
    """Use physical printed measure order, including a repeat only where it is printed."""
    score=Score([],title='练习谱',origin='Audiveris 谱面坐标',tempo_known=False)
    heads=[]
    page_index=-1
    bar_start=0
    ties={}
    pedal_changes=[]
    steps='CDEFGAB'
    chromatic=(0,2,4,5,7,9,11)
    groups_by_page=defaultdict(list)
    for filename in files:
        root=xml_root(filename)
        parts=root.findall('part')
        if not 1<=len(parts)<=2:raise ValueError('练习模式需要单谱表或双谱表钢琴谱。')
        measures=[p.findall('measure') for p in parts]
        if len({len(ms) for ms in measures})!=1:raise ValueError('不同谱表的小节未对齐。')
        nstaff=max(int(s.text) for s in root.findall('.//staves')) if root.findall('.//staves') else len(parts)
        if nstaff>2 or (len(parts)>1 and root.find(".//staves[.='2']") is not None):
            raise ValueError('这次识谱将谱表分成了多个乐器，无法可靠定位钢琴双手。')
        # Preserve the printed staff for placement when a glissando ends on the other staff.
        for el in root.findall('.//note'):
            el.set('printed-staff',el.findtext('staff','1'))
        glissando_hands(root)
        divisions=[1]*len(parts)
        clefs={1:('G',2,0),2:('F',4,0)}
        nominal=4*PPQ
        ties.clear()
        order=[]
        for i,measure in enumerate(measures[0]):
            order.append((i,bar_start))
            layout=measure.find('print')
            newpage=i==0 or (layout is not None and layout.get('new-page')=='yes')
            if newpage:page_index+=1
            if newpage or (layout is not None and layout.get('new-system')=='yes'):
                system=[]
                groups_by_page[page_index].append((system,nstaff))
            width=float(measure.get('width',0))
            if width<=0:raise ValueError('识谱结果缺少小节宽度，无法在原页上定位。')
            events=[]
            system.append((width,events))
            score.bars.append(bar_start)
            extent=0
            for part_index,ms in enumerate(measures):
                cursor=Fraction(0)
                last=cursor
                for el in ms[i]:
                    if el.tag=='attributes':
                        divisions[part_index]=int(el.findtext('divisions',divisions[part_index]))
                        time=el.find('time')
                        if time is not None and time.findtext('beats') and time.findtext('beat-type'):
                            num=sum(map(int,time.findtext('beats').split('+')))
                            den=int(time.findtext('beat-type'))
                            nominal=round(4*PPQ*num/den)
                            score.meters.append([bar_start+round(cursor),num,den])
                        for c in el.findall('clef'):
                            clefs[part_index+int(c.get('number',1))]=(c.findtext('sign','G'),int(c.findtext('line','2')),int(c.findtext('clef-octave-change',0)))
                        continue
                    d=Fraction(int(el.findtext('duration','0'))*PPQ,divisions[part_index])
                    if el.tag=='backup':cursor-=d
                    if el.tag=='forward':cursor+=d
                    if el.tag=='direction':
                        offset=Fraction(el.findtext('offset','0'))*PPQ/divisions[part_index]
                        tick=max(0,bar_start+round(cursor+offset))
                        for pedal in el.findall('direction-type/pedal'):
                            pedal_changes.append((tick,pedal.get('type','')))
                    if el.tag!='note':
                        extent=max(extent,cursor)
                        continue
                    if el.find('chord') is None:
                        last=cursor;cursor+=d
                    extent=max(extent,cursor,last+d)
                    pitch=el.find('pitch')
                    if pitch is None or d<=0:continue
                    staff=part_index+int(el.get('printed-staff'))
                    playing=part_index+int(el.findtext('staff','1'))
                    name,line,octaves=clefs[staff]
                    hand=('L' if name=='F' else 'R') if nstaff==1 else ('R' if playing==1 else 'L')
                    step=steps.index(pitch.findtext('step'))
                    octv=int(pitch.findtext('octave'))
                    p=12*(octv+1)+chromatic[step]+int(pitch.findtext('alter',0))
                    q=bar_start+round(last);end=bar_start+round(last+d)
                    tie={t.get('type') for t in el.findall('tie')}
                    key=(hand,p,el.findtext('voice','1'))
                    old=ties.pop(key,None)
                    if 'stop' in tie and old is not None and old.e==q:
                        old.e=end;n=old
                    else:
                        n=Note(q,end,p,76,hand)
                        score.notes.append(n)
                        reference={'G':32,'F':24,'C':28}.get(name)
                        if reference is None or el.get('default-x') is None:
                            raise ValueError('音符缺少可用的谱号或横坐标。')
                        bottom=reference+7*octaves-2*(line-1)
                        events.append((n,staff,float(el.get('default-x')),7*octv+step-bottom))
                    if 'start' in tie:ties[key]=n
            bar_start+=round(extent) or nominal
        score.glissandi.extend(xml_slides(root,order,PPQ))
    score.bars.append(bar_start)
    down=None
    for tick,action in sorted(set(pedal_changes),key=lambda e:(e[0],e[1]!='stop')):
        if action in ('stop','change','discontinue') and down is not None:
            if tick>down:score.pedals.append([down,tick])
            down=None
        if action in ('start','change','resume') and down is None:down=tick
    if down is not None and bar_start>down:score.pedals.append([down,bar_start])
    if len(groups_by_page)!=len(pdf):raise ValueError('识谱页数与原谱不一致。')
    for idx,systems in groups_by_page.items():
        staffs=staves(pdf[idx],sum(n for _,n in systems))
        if len(staffs)!=sum(n for _,n in systems):
            score.warnings.append(f'第 {idx+1} 页的五线谱与识谱坐标未对齐。')
            continue
        at=0
        for system,count in systems:
            staffgroup=staffs[at:at+count];at+=count
            start=0
            length=sum(w for w,_ in system)
            for width,events in system:
                for note,k,x,diatonic in events:
                    left,right,top,gap=staffgroup[k-1]
                    px=left+(start+x)*(right-left)/length+.62*gap
                    py=top+(4-.5*diatonic)*gap
                    heads.append([note.q,note.p,idx,round(px,2),round(py,2),note.h,round(gap,2)])
                start+=width
    if not heads:raise ValueError('印刷谱表与识谱结果未能对齐，无法确定指号位置。')
    from printed_slides import recover
    return recover(pdf,score.finish(),heads),heads


def xml_files(directory):
    files=list(directory.glob('*.mxl')) or list(directory.rglob('*.mxl')) or list(directory.rglob('*.musicxml'))
    return sorted(files,key=lambda p:[int(n) if n.isdigit() else n for n in re.split(r'(\d+)',p.stem)])
