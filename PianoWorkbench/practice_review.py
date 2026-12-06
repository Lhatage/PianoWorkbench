"""Compare independent optical readings in printed order before placing fingerings."""
from bisect import bisect_right
from collections import defaultdict

from fingering import first_measure,select_bars
from scores import PPQ


class ScanReviewNeeded(ValueError):
    """Selected measures need a reading of the original page."""


class PrintedReading:
    def __init__(self,score,heads,dpi):
        self.score=score
        self.heads=heads
        self.dpi=dpi
        self.label=f'{dpi} dpi' if isinstance(dpi,int) else str(dpi)
        self.bars=[]
        self.positions=defaultdict(list)
        boundaries=score.bars
        meter_ticks=[m[0] for m in score.meters]
        for a,b in zip(boundaries,boundaries[1:]):
            j=bisect_right(meter_ticks,a)-1
            meter=[(0,*score.meters[j][1:])]
            meter.extend((q-a,n,d) for q,n,d in score.meters[j+1:bisect_right(meter_ticks,b-1)])
            self.bars.append((b-a,meter,defaultdict(list),defaultdict(list)))
        for n in score.notes:
            start=bisect_right(boundaries,n.q)-1
            for i in range(start,bisect_right(boundaries,n.e-1)):
                a=boundaries[i]
                # Include incoming ties even in measures without a fresh attack.
                tick=max(0,n.q-a)
                self.bars[i][2][tick,n.h].append((n.p,n.q<a,n.e-max(a,n.q)))
        for q,p,page,x,y,hand,*gap in heads:
            i=bisect_right(boundaries,q)-1
            pos=(page,x,y,gap[0] if gap else 4.)
            self.bars[i][3][q-boundaries[i],hand,p].append(pos)
            self.positions[i,q,p,hand].append(pos)


def near(a,b):
    pg,x,y,gap=a
    other,u,v,spacing=b
    unit=min(gap,spacing)
    return pg==other and abs(x-u)<=.65*unit and abs(y-v)<=.30*unit


def note_name(p):
    return ('C','C♯','D','E♭','E','F','F♯','G','A♭','A','B♭','B')[p%12]+str(p//12-1)


def describe(events):
    return '、'.join(f'{note_name(p)}{"（续）" if held else ""} {d/PPQ:g} 个四分音符' for p,held,d in sorted(events)) or '无音'


def meter_issue(reading,i):
    length,meter,_,_=reading.bars[i]
    if len(meter)!=1:return ''
    _,n,d=meter[0]
    if length*d==4*PPQ*n:return ''
    if length*d<4*PPQ*n and i in (0,len(reading.bars)-1):return ''
    return f'拍号为 {n}/{d}，这一小节却读出 {length*d/(4*PPQ):g} 拍，请核对符值、休止和连线'


def clef_issue(a,b,i):
    """A majority can share a wrong clef. Look for the same printed heads under different pitches."""
    if i>=len(b.bars):return ''
    by_hand=defaultdict(list)
    for (_,h,p),positions in b.bars[i][3].items():
        if len(positions)==1:by_hand[h].append((p,positions[0]))
    shifts=defaultdict(set)
    for (_,h,p),positions in a.bars[i][3].items():
        if len(positions)!=1:continue
        for other,pos in by_hand[h]:
            shift=other-p
            if abs(shift) in (12,19,20,21,22,24) and near(positions[0],pos):
                family=abs(shift) if abs(shift) in (12,24) else 20
                shifts[h,family,shift>0].add((p,other))
    for (h,_,_),pairs in shifts.items():
        if len({p for p,_ in pairs})>=2:
            p,r=min(pairs)
            return f'{"左手" if h=="L" else "右手"}多个相同位置的符头读出了不同音区（如 {note_name(p)} 与 {note_name(r)}），请核对谱号或八度线'
    return ''


def bar_issue(a,b,i,geometry=True):
    if i>=len(b.bars):return '对照读法未定位到这一小节'
    if first_measure(a.score)!=first_measure(b.score):return '两次读法对开头是否为弱起判断不同，小节编号相差一小节'
    length,meter,notes,heads=a.bars[i]
    other_length,other_meter,other_notes,other_heads=b.bars[i]
    if meter!=other_meter:return '对拍号或拍号改变的位置读法不同'
    def where(tick,hand):
        offset,_,den=next(m for m in reversed(meter) if m[0]<=tick)
        return f'{"左手" if hand=="L" else "右手"}第 {1+(tick-offset)*den/(4*PPQ):g} 拍'
    for key in sorted(notes.keys()|other_notes.keys()):
        first,other=notes.get(key,()),other_notes.get(key,())
        if sorted(first)!=sorted(other):
            return f'{where(*key)}，{a.label} 读为 {describe(first)}，{b.label} 读为 {describe(other)}'
    if length!=other_length:return f'两次读出的小节长度分别为 {length/PPQ:g} 和 {other_length/PPQ:g} 个四分音符'
    if geometry:
        attacks={(t,h,p) for (t,h),v in notes.items() for p,held,_ in v if not held}
        for key in sorted(attacks|heads.keys()|other_heads.keys()):
            left,right=heads.get(key,()),other_heads.get(key,())
            if len(left)!=1 or len(right)!=1 or not near(left[0],right[0]):
                t,h,p=key
                return f'{where(t,h)}，{note_name(p)} 的符头在原页上未能定位到同一处'
        if len(a.bars)!=len(b.bars) and not heads:return '两次识谱的小节数不同，休止或延续段缺少符头可供定位'
    return ''


def preserves_marks(current,prior,previous,selected):
    for (bar,q,p,h,_),_,_ in previous:
        if bar in selected:continue
        if first_measure(current.score)!=first_measure(prior.score):return False
        key=bar,q,p,h
        old=prior.positions.get(key,())
        new=current.positions.get(key,())
        if len(old)!=1 or len(new)!=1 or not near(old[0],new[0]):return False
    return True


def choose_layout(readings,selection,prior=None,previous=(),reference=None):
    """Use one consistent timeline. A selected bar needs one other complete matching read."""
    choices=[]
    selection_errors=[]
    for current in readings:
        try:selected=select_bars(selection,reference.score if reference else current.score)
        except ValueError as exc:
            selection_errors.append(exc)
            continue
        if reference and (len(reference.bars)!=len(current.bars) or first_measure(reference.score)!=first_measure(current.score)):
            continue
        issues={}
        others=[r for r in readings if r is not current]
        for i in range(len(current.bars)):
            reasons=[bar_issue(current,other,i) for other in others]
            if all(reasons):
                # Prefer the local musical difference over an unrelated numbering conflict.
                issues[i]=next((r for r in reasons if '弱起' not in r),reasons[0])
            else:
                reason=meter_issue(current,i)
                if not reason:
                    reason=next((msg for r,diff in zip(others,reasons) if diff and (msg:=clef_issue(current,r,i))), '')
                if reason:issues[i]=reason
            if reference:
                reason=bar_issue(current,reference,i,geometry=False)
                if reason:issues[i]=reason
        if prior and not reference and not preserves_marks(current,prior,previous,selected):continue
        choices.append((current,selected,issues))
    if not choices:
        if len(selection_errors)==len(readings):raise selection_errors[0]
        raise ValueError('新读法与底稿或已有指号的小节位置无法对齐，请使用同一版本的清晰全谱。')
    return min(choices,key=lambda v:(len(v[1]&v[2].keys()),len(v[2])))


def require_selected(choice):
    reading,selected,issues=choice
    unresolved=sorted(selected&issues.keys())
    if unresolved:
        lines=['所选小节还需核对，原 PDF 已保留。']
        for i in unresolved:
            pages=sorted({p[0]+1 for positions in reading.bars[i][3].values() for p in positions})
            page='第 '+ '/'.join(map(str,pages))+' 页，' if pages else ''
            lines.append(f'{page}第 {i+first_measure(reading.score)} 小节：{issues[i]}。')
        available=[i+first_measure(reading.score) for i in range(len(reading.bars)) if i not in issues]
        if available:
            runs=[]
            start=last=available[0]
            for number in available[1:]:
                if number!=last+1:
                    runs.append(str(start) if start==last else f'{start}–{last}')
                    start=number
                last=number
            runs.append(str(start) if start==last else f'{start}–{last}')
            lines.append('已通过识谱核对，可单独选取的小节：'+'、'.join(runs)+'。')
        lines.append('可打开原谱查看上述位置，或换用更清晰的谱页后重试。')
        raise ScanReviewNeeded('\n'.join(lines))
