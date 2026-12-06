"""Choose a compatible sequence of fingers for each hand of a piano passage."""
import re
from bisect import bisect_right
from collections import defaultdict
from keyboard import BLACK,center,fingerings,hand_events
from scores import PPQ


def first_measure(score):
    _,n,d=score.meters[0]
    return int(score.bars[1]*d>=4*PPQ*n)


def select_bars(text,score):
    first=first_measure(score)
    last=first+len(score.bars)-2
    result=set()
    for word in re.split(r'[,，、;；]',str(text).strip()):
        m=re.fullmatch(r'\s*(\d+)\s*(?:[-–—~～至]\s*(\d+)\s*)?',word)
        if not m:raise ValueError('请填写练习小节，例如 2、5–8、12。')
        start=int(m[1]);end=int(m[2] or m[1])
        if not first<=start<=end<=last:
            raise ValueError(f'可选小节为 {first}–{last}，请检查范围「{word.strip()}」。')
        result.update(range(start-first,end-first+1))
    return result


def transition(prev,cur,hand,seconds):
    # Penalize repositioning more at short intervals; a thumb pass can
    # continue a scalar line without the expense of a whole-hand jump.
    scale=min(2.,.25/max(.045,seconds))
    side=1 if hand=='R' else -1
    def position(notes):
        # Estimated horizontal position of the middle of the hand.
        return sum(center(p)-side*(f-3)*2.3 for p,f in notes)/len(notes)
    cost=.12*abs(position(prev)-position(cur))*scale
    if len(prev)==len(cur)==1:
        (p,f),=prev
        (r,g),=cur
        interval=(r-p)*side
        if not interval:
            if seconds<.17:
                if f==g:return 1.25
                return .25*cost+(.10 if (f,g) in ((3,2),(2,1),(1,3)) else .35)
            return cost+(.18 if f!=g and seconds>.28 else 0)
        if f==g:cost+=2.8*scale
        elif interval*(g-f)<0:
            if 1 in (f,g):
                crossing=g if f==1 else f
                cost+=.70*scale+(.7 if crossing==2 else 1.8 if crossing==5 else 0)
            else:cost+=3.8*scale
        if abs(interval)<=2 and abs(f-g)>1 and interval*(g-f)>0:cost+=.8*abs(f-g)
    else:
        prior=dict(prev)
        for pitch,finger in cur:
            if pitch in prior and prior[pitch]!=finger:cost+=.6*scale
    return cost


def plan_hand(score,hand,limit,selected,pins):
    groups=defaultdict(list)
    for note in score.notes:
        if note.h==hand:groups[note.q].append(note)
    adjacent=selected | {j for i in selected for j in (i-1,i+1) if 0<=j<len(score.bars)-1}
    # A state holds one candidate fingering for the complete sounding hand
    # shape. A held key retains the same finger through subsequent attacks.
    states={}
    previous_bar=-10
    prev_end={}
    starts={}
    output={}
    def finish():
        if not states:return
        _,node=min(states.values(),key=lambda item:item[0])
        while node:
            q,stroke,node=node
            output.update({(q,p,hand):f for p,f in stroke})
    for q,struck,active in hand_events(groups,hand):
        for n in struck:starts[n.p]=q
        bar=bisect_right(score.bars,q)-1
        if bar not in adjacent:continue
        if (previous_bar+1<bar and states and
                (not any(e>q for e in prev_end.values()) or any(i not in adjacent for i in range(previous_bar+1,bar)))):
            finish();states={}
        keys=tuple(sorted(active))
        attacks={n.p for n in struck}
        held={p for p in keys if prev_end.get(p,0)>q and p not in attacks}
        fixed={p:pins[starts[p],p,hand] for p in keys if (starts[p],p,hand) in pins}
        def choices(chain):
            nxt={}
            for digits,shape_cost in fingerings(keys,hand,limit):
                fingers=dict(zip(keys,digits))
                if any(fingers[p]!=f for p,f in fixed.items()):continue
                stroke=tuple((p,fingers[p]) for p in sorted(attacks))
                pose=tuple(zip(keys,digits))
                local=shape_cost+sum(.55 for p,f in stroke if p%12 in BLACK and f in (1,5))
                best=None
                for previous,(cost,node) in chain.items():
                    if previous:
                        prior=dict(previous)
                        if any(fingers[p]!=prior.get(p) for p in held):continue
                        cost+=transition(node[1],stroke,hand,score.seconds(q)-score.seconds(node[0]))
                    total=cost+local
                    if best is None or total<best[0]:best=(total,(q,stroke,node))
                if best is not None:nxt[pose]=best
            return nxt
        following=choices(states or {():(0,None)})
        if not following and states and previous_bar not in selected and not fixed:
            finish();states={}
            following=choices({():(0,None)})
        if not following and bar in selected:
            name='左手' if hand=='L' else '右手'
            raise ValueError(f'第 {bar+first_measure(score)} 小节{name}在音高 {"/".join(map(str,keys))} 处找不到符合手距和持键要求的连续指法。请核对分手、手距或将相邻已标小节一起重选。')
        if not following:
            if fixed and previous_bar in selected:
                raise ValueError('所选段落无法接上下一小节已有的指法，请将相邻小节一起重选。')
            finish()
        states=following
        prev_end=active
        previous_bar=bar
    finish()
    return {k:v for k,v in output.items() if bisect_right(score.bars,k[0])-1 in selected}
