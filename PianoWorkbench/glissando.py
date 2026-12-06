"""Piano glissando notation, performance and evidence from unquantized attacks."""
from bisect import bisect_left,bisect_right
from dataclasses import dataclass,field,replace
from fractions import Fraction
from statistics import median
import math

WHITE={0,2,4,5,7,9,11}
BLACK=set(range(12))-WHITE
COLORS={'white':WHITE,'black':BLACK,'chromatic':set(range(12))}

@dataclass
class Glissando:
    q:int
    p:int
    end:int
    last:int
    hand:str
    kind:str
    timing:list=field(default_factory=list)

    def steps(self):
        direction=1 if self.last>self.p else -1
        return [p for p in range(self.p,self.last+direction,direction)
                if p in (self.p,self.last) or p%12 in COLORS[self.kind]]

def keyset(a,b,text=''):
    if 'white' in text.lower() or '白键' in text:return 'white'
    if 'black' in text.lower() or '黑键' in text:return 'black'
    if 'chrom' in text.lower():return 'chromatic'
    return next((k for k,c in COLORS.items() if a%12 in c and b%12 in c),'chromatic')

def xml_slides(root,measure_order,ppq):
    """Pair numbered endpoints in playback order, using each part's divisions and voices."""
    if root.find('.//glissando') is None and root.find('.//slide') is None:return []
    result=[]
    for part in root.findall('part'):
        divisions=1
        measures=[]
        for m in part.findall('measure'):
            cursor=last=Fraction(0);marks=[]
            for el in m:
                if el.tag=='attributes':divisions=int(el.findtext('divisions',divisions))
                dur=Fraction(int(el.findtext('duration','0'))*ppq,divisions)
                if el.tag=='backup':cursor-=dur
                if el.tag=='forward':cursor+=dur
                if el.tag!='note':continue
                if el.find('chord') is None:last=cursor;cursor+=dur
                pitch=el.find('pitch')
                if pitch is None:continue
                p=12*(1+int(pitch.findtext('octave')))+dict(C=0,D=2,E=4,F=5,G=7,A=9,B=11)[pitch.findtext('step')]+int(float(pitch.findtext('alter','0')))
                for mark in [*el.findall('notations/glissando'),*el.findall('notations/slide')]:
                    marks.append((round(last),p,el.findtext('voice','1'),mark))
            measures.append(marks)
        active={}
        previous=-1
        for index,base in measure_order:
            if index!=previous+1:active.clear()
            previous=index
            if not 0<=index<len(measures):continue
            for offset,p,voice,mark in measures[index]:
                num=mark.get('number','1');key=(mark.tag,num,voice);q=base+offset
                if mark.get('type')=='start':active[key]=(q,p,mark.text or '')
                elif mark.get('type')=='stop':
                    matches=[k for k in active if k[:2]==key[:2]]
                    old=active.pop(key,None) if key in active else active.pop(matches[0]) if len(matches)==1 else None
                    if old and old[0]<q and old[1]!=p:
                        result.append(Glissando(old[0],old[1],q,p,'',keyset(old[1],p,old[2])))
    return result

def valid_slides(notes,slides):
    if not slides:return []
    keys={(n.q,n.p):n.h for n in notes}
    valid=[]
    for g in slides:
        if (g.q,g.p) in keys and (g.end,g.last) in keys and g.q<g.end and g.p!=g.last and g.kind in COLORS:
            valid.append(replace(g,hand=keys[g.q,g.p] or g.hand or ('L' if g.p<60 else 'R')))
    return valid

def transfer_slides(score,printed):
    if len(score.bars)!=len(printed.bars):return
    existing={(g.q,g.p,g.end,g.last) for g in score.glissandi}
    additions=[]
    for g in printed.glissandi:
        bounds=[]
        for t in (g.q,g.end):
            i=bisect_right(printed.bars,t)-1
            offset=t-printed.bars[i]
            if i>=len(score.bars)-1 or offset>=score.bars[i+1]-score.bars[i]:break
            bounds.append(score.bars[i]+offset)
        if len(bounds)==2 and (bounds[0],g.p,bounds[1],g.last) not in existing:
            additions.append(replace(g,q=bounds[0],end=bounds[1]))
    score.glissandi+=valid_slides(score.notes,additions)

def sounding_notes(score):
    if not score.glissandi:return score.notes
    notes={(n.q,n.p):n for n in score.notes}
    changes={};extra=[]
    for g in score.glissandi:
        source=notes[g.q,g.p];dest=notes[g.end,g.last]
        pitches=g.steps()
        phases=g.timing if len(g.timing)==len(pitches) else [i/(len(pitches)-1) for i in range(len(pitches))]
        ticks=[g.q+(g.end-g.q)*f for f in phases]
        changes[g.q,g.p]=min(source.e,ticks[1])
        for i,p in enumerate(pitches[1:-1],1):
            v=round(source.v+(dest.v-source.v)*phases[i])
            extra.append(replace(source,q=ticks[i],e=ticks[i+1],p=p,v=v,h=g.hand,role='glissando'))
    return [replace(n,e=changes[n.q,n.p]) if (n.q,n.p) in changes else n for n in score.notes]+extra

def detect(notes):
    """Find extended, very fast sweeps through consecutive keys of the same kind."""
    candidates=[]
    for kind,pcs in COLORS.items():
        keyboard=[p for p in range(21,109) if p%12 in pcs]
        for direction in (1,-1):
            keys=keyboard[::direction];rank={p:i for i,p in enumerate(keys)}
            series=sorted((n for n in notes if n.pitch in rank),key=lambda n:(n.start,direction*n.pitch))
            latest={};paths=[]
            for i,n in enumerate(series):
                k=rank[n.pitch];best=[]
                for gap in (1,2):
                    j=latest.get(k-gap)
                    if j is None or n.start-series[j].start>(.082 if gap==1 else .093):continue
                    prev=paths[j]
                    # A missing inner key is credible inside an established sweep.
                    if gap==2 and len(prev)<4:continue
                    if len(prev)>len(best):best=prev
                path=best+[i];paths.append(path);latest[k]=i
                if len(path)<(7 if kind=='black' else 10):continue
                run=[series[j] for j in path]
                span=abs(n.pitch-run[0].pitch)
                if span<16 or rank[n.pitch]-rank[run[-2].pitch]!=1:continue
                coverage=len(run)/(1+k-rank[run[0].pitch])
                dt=[b.start-a.start for a,b in zip(run,run[1:])]
                if coverage<.85 or median(dt)>.042 or (n.start-run[0].start)/(len(run)-1)>.045:continue
                if sum(t>0 for t in dt)<.63*len(dt):continue
                candidates.append((len(run)*coverage,kind,run))
    chosen=[];used=set()
    for _,kind,run in sorted(candidates,key=lambda c:-c[0]):
        ids={(n.start,n.pitch) for n in run}
        if ids.isdisjoint(used):
            chosen.append((kind,run));used.update(ids)
    return sorted(chosen,key=lambda c:c[1][0].start)

def relative_timing(g,run):
    """Interpolate missed intermediate keys and spread attacks sharing one analysis frame."""
    keys=g.steps();idx={p:i for i,p in enumerate(keys)}
    points=[(idx[n.pitch],n.start) for n in run]
    span=run[-1].start-run[0].start
    phases=[]
    for i in range(len(keys)):
        j=bisect_left(points,(i,-math.inf))
        if points[j][0]==i:t=points[j][1]
        else:
            a,u=points[j-1];b,v=points[j];t=u+(v-u)*(i-a)/(b-a)
        # A small linear component separates simultaneous frame estimates without moving endpoints.
        phases.append(.96*(t-run[0].start)/span+.04*i/(len(keys)-1))
    return phases

def line_segments(start,end,up):
    page,x,y=start[:3];other,u,v=end[:3]
    if page==other and u>x+5 and abs(v-y)<115:
        return [(page,x,y,u,v)]
    delta=-9 if up else 9
    return [(page,x,y,x+16,y+delta),(other,u-16,v-delta,u,v)]

def print_lines(pdf,heads,slides):
    """Use actual engraved endpoint centers, including endpoints on different staves."""
    positions={(q,p):(page,x,y) for q,p,page,x,y,*_ in heads}
    for g in slides:
        a=positions.get((g.q,g.p));b=positions.get((g.end,g.last))
        if not a or not b:continue
        for pg,x,y,u,v in line_segments(a,b,g.last>g.p):
            length=math.hypot(u-x,v-y)
            if length<6:continue
            dx,dy=(u-x)/length,(v-y)/length
            ink=pdf[pg].new_shape()
            steps=max(2,round((length-6)/2))
            points=[]
            for i in range(steps+1):
                dist=3+(length-6)*i/steps
                wave=.8*(1 if i%2 else -1) if 0<i<steps else 0.
                points.append((x+dx*dist-dy*wave,y+dy*dist+dx*wave))
            ink.draw_polyline(points);ink.finish(color=(0,0,0),width=.65);ink.commit()
