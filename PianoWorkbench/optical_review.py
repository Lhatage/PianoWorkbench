"""Check suspect optical hand shapes against a second rendering of the same PDF."""
from bisect import bisect_right
from collections import Counter,defaultdict
from dataclasses import dataclass
from pathlib import Path
import re

import pymupdf as fitz
from keyboard import grip,hand_events
from scores import PPQ,optical_score


class Reading:
    def __init__(self,score,limits):
        self.score=score
        self.limits=limits
        self.meters=[]
        self.lengths=[]
        self.irregular=set()
        meter_ticks=[row[0] for row in score.meters]
        for i,(a,b) in enumerate(zip(score.bars,score.bars[1:])):
            j=bisect_right(meter_ticks,a)-1
            _,n,d=score.meters[j]
            self.meters.append((n,d))
            self.lengths.append(b-a)
            # An intentional pickup, final partial bar or in-bar meter change
            # provides no evidence about the relative quality of two reads.
            if i not in (0,len(score.bars)-2) and (j+1==len(meter_ticks) or meter_ticks[j+1]>=b) and (b-a)*d!=4*PPQ*n:
                self.irregular.add(i)
        self.content=defaultdict(Counter)
        self.lines=defaultdict(list)
        self.carry=set()
        self.times=defaultdict(list)
        self.states=defaultdict(list)
        self.bad={}
        groups=defaultdict(list)
        for note in score.notes:
            groups[note.q].append(note)
            i=bisect_right(score.bars,note.q)-1
            self.content[i][note.h,note.p]+=1
            for following in range(i+1,bisect_right(score.bars,note.e-1)):
                self.carry.add((following,note.h))
        for hand in ('L','R'):
            for q,struck,releases in hand_events(groups,hand):
                i=bisect_right(score.bars,q)-1
                offset=q-score.bars[i]
                written=tuple(sorted((n.p,n.e-q) for n in struck))
                self.lines[i,hand].append((offset,written))
                held=tuple(sorted(releases))
                attacks=tuple(sorted({n.p for n in struck}))
                self.times[hand].append(q)
                self.states[hand].append((attacks,releases))
                if limits[hand] and grip(held,hand,limits[hand]) is None:
                    self.bad[i,hand,offset]=(attacks,held)

    def at(self,i,hand,offset):
        if offset>=self.lengths[i]:return None
        q=self.score.bars[i]+offset
        index=bisect_right(self.times[hand],q)-1
        if index<0:return (),()
        struck,releases=self.states[hand][index]
        return (struck if self.times[hand][index]==q else (),
                tuple(sorted(p for p,e in releases.items() if e>q)))

    def serial(self,i,hand):
        """A complete attack sequence fitting in the bar with no held overlap."""
        line=self.lines[i,hand]
        if not line or line[0][0]!=0 or (i,hand) in self.carry:return False
        ends=[q+max(d for _,d in chord) for q,chord in line]
        return ends[-1]==self.lengths[i] and all(e<=q for e,(q,_) in zip(ends,line[1:]))


def content_match(a,b,i):
    left,right=a.content[i],b.content[i]
    total=left.total()+right.total()
    return 2*(left & right).total()/total if total else 1.


@dataclass
class Review:
    primary: Reading
    other: Reading
    aligned: bool
    agreed: set
    sequential: set
    disputed: set

    def summary(self):
        if not self.aligned:
            return '两次识谱的小节或音符次序无法可靠对齐。以下分别列出候选，需对照谱面。'
        return (f'两次读法均支持的超限候选 {len(self.agreed)} 处；'
                f'按完整小节顺序读谱后解除的重叠 {len(self.sequential)} 处；'
                f'仍需看谱核对 {len(self.disputed)} 个位置。')

    def details(self):
        rows=['','逐处核对识谱读法']
        def show(value):
            if value is None:return '该拍点已超出该读法的小节长度'
            attacks,held=value
            if not held:return '休止'
            return ('起音 '+ '/'.join(map(str,attacks)) if attacks else '无新起音')+'，持键 '+ '/'.join(map(str,held))
        def position(source,i,hand,tick):
            pickup=int(source.lengths[0]*source.meters[0][1]<4*PPQ*source.meters[0][0])
            denominator=source.meters[i][1]
            return f'第 {i+1-pickup} 小节第 {1+tick*denominator/(4*PPQ):g} 拍，'+('左手' if hand=='L' else '右手')
        for label,keys in [('两次均支持',self.agreed),('顺序读谱后解除',self.sequential),('待核对',self.disputed)]:
            for i,hand,tick in sorted(keys):
                value=self.primary.bad.get((i,hand,tick))
                alternate=self.other.bad.get((i,hand,tick))
                if not self.aligned:
                    if value:rows.append(f'主读法单独定位　{position(self.primary,i,hand,tick)}。{show(value)}。')
                    if alternate:rows.append(f'对照读法单独定位　{position(self.other,i,hand,tick)}。{show(alternate)}。')
                    continue
                pos=position(self.primary,i,hand,tick)
                if label=='两次均支持' and value==alternate:
                    rows.append(f'{label}　{pos}。{show(value)}。')
                else:
                    reason=''
                    if label=='顺序读谱后解除':
                        reason=' 两读法的整小节音高顺序及各音时值一致，主读法拍数完整，各组松键后再起音。'
                    elif i in self.primary.irregular or i in self.other.irregular:
                        reason=' 至少一次识谱的小节时值与拍号不合。'
                    elif label=='两次均支持':
                        reason=' 两次都读出的同手持键已超过所填限制。'
                    value=self.primary.at(i,hand,tick)
                    alternate=self.other.at(i,hand,tick)
                    rows.append(f'{label}　{pos}。主读法：{show(value)}。对照读法：{show(alternate)}。{reason}')
        return rows if len(rows)>1 else []


def compare(first,second):
    aligned=first.meters==second.meters
    if aligned:
        similar=sum(content_match(first,second,i)>=.75 for i in range(len(first.meters)))
        aligned=similar>=.85*len(first.meters)
    primary,other=first,second
    # Prefer meter consistency, independent of the hand size or violation count.
    # A pass missing a substantial number of notes cannot win this comparison.
    comparable_size=.97<=len(second.score.notes)/len(first.score.notes)<=1.04
    if aligned and comparable_size and len(second.irregular)<len(first.irregular):
        primary,other=second,first
    agreed=set()
    sequential=set()
    all_keys=primary.bad.keys()|other.bad.keys()
    for key in all_keys:
        i,hand,tick=key
        if not aligned or content_match(primary,other,i)<.75:continue
        if (key in primary.bad and key in other.bad and primary.lengths[i]==other.lengths[i]
                and i not in primary.irregular):
            attack,held=primary.bad[key]
            other_attack,other_held=other.bad[key]
            common=tuple(sorted(set(held).intersection(other_held)))
            if set(attack).intersection(other_attack) and grip(common,hand,primary.limits[hand]) is None:
                agreed.add(key)
        elif (key not in primary.bad and i in other.irregular and i not in primary.irregular
                and primary.serial(i,hand)):
            a,b=primary.lines[i,hand],other.lines[i,hand]
            # Identical written durations and pitches, including inner notes and
            # ties. Only the placement of these groups in the measure may differ.
            if len(a)>=3 and [v for _,v in a]==[v for _,v in b]:
                hit=next((j for j,(q,_) in enumerate(b) if q==tick),None)
                if hit is not None and (i,hand,a[hit][0]) not in primary.bad:
                    if set(other.bad[key][0])!=set(other.bad[key][1]):sequential.add(key)
    return Review(primary,other,aligned,agreed,sequential,all_keys-agreed-sequential)


def review_score(path,score,job,limits,update,*,reads=None):
    if not score.origin.startswith('Audiveris') or not any(limits.values()):return score,None
    if any(n.h not in ('L','R') for n in score.notes):return score,None
    first=Reading(score,limits)
    if not first.bad and not first.irregular:return score,None
    update('正在对照另一分辨率下的小节拍数、同手起音和持续按键…')
    directory=Path(job)/'review'
    directory.mkdir(exist_ok=True)
    with fitz.open(path) as pdf:pages=len(pdf)
    density=re.search(r'（(\d+) dpi）',score.origin)
    try:
        alternate=optical_score(path,directory,pages,update,review=int(density[1]) if density else True,reads=reads)
    except (OSError,ValueError,RuntimeError) as exc:
        score.warnings.append('第二次识谱未完成，跨度候选仅有一次读谱依据。'+str(exc)[:160])
        return score,None
    if any(n.h not in ('L','R') for n in alternate.notes):
        score.warnings.append('第二次识谱缺少明确手别，已保留首次读法供核对。')
        return score,None
    second=Reading(alternate,limits)
    review=compare(first,second)
    selected=review.primary.score
    if selected is alternate:
        # The visible opening mark is read separately from Audiveris. Retain it
        # while keeping the selected reading's later, measure-aligned tempo map.
        if any(w.startswith('第 ') and '起始速度标记' in w for w in score.warnings):
            selected.tempos[0]=score.tempos[0].copy()
            selected.tempo_known=True
            selected.warnings=[w for w in selected.warnings if '默认按 120 BPM' not in w]
            selected.warnings.extend(w for w in score.warnings if '起始速度标记' in w)
        elif not selected.tempo_known:
            selected.tempos[0]=score.tempos[0].copy()
            selected.tempo_known=score.tempo_known
            selected.warnings.extend(w for w in score.warnings if '默认按 120 BPM' in w or '速度图像识别未完成' in w)
    selected.warnings.append(f'已对同一份 PDF 以两种分辨率识谱。主读法有 {len(review.primary.irregular)} 个内部小节的时值与拍号不合，对照读法有 {len(review.other.irregular)} 个。')
    return selected,review
