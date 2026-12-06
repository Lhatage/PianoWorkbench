from dataclasses import dataclass,replace
from collections import defaultdict,Counter
from itertools import combinations
from functools import lru_cache
from math import hypot,isfinite
from bisect import bisect_right
from scores import Note,Score,PPQ,pedal_intervals

X=(0,.5,1,1.5,2,3,3.5,4,4.5,5,5.5,6)
BLACK={1,3,6,8,10}
PAIRS={(1,2):(8,10),(1,3):(10,12),(1,4):(12,14),(1,5):(13,15),(2,3):(3,5),(2,4):(5,7),(2,5):(8,10),(3,4):(2,4),(3,5):(5,7),(4,5):(3,5)}
def center(p):return (7*(p//12)+X[p%12])*16.51/7

@dataclass(frozen=True)
class Limit:
    cm:float
    semitones:int|None

def limit(value,unit,default):
    if str(value).strip()=='':return limit('8','度',False) if default else None
    try:v=float(value)
    except ValueError:raise ValueError('跨度请填写数字。')
    if not isfinite(v) or v<=0:raise ValueError('跨度必须是正数。')
    if unit=='cm':return Limit(v,None)
    if not v.is_integer() or unit not in ('度','半音'):raise ValueError('度数和半音数请使用正整数。')
    v=int(v)
    if unit=='度':
        o,r=divmod(v-1,7);v=12*o+(0,2,4,5,7,9,11)[r]
    return Limit(max(.01,center(60+v)-center(60)),v)

@lru_cache(60000)
def distances(ps,c):
    if len(ps)<2:return ()
    mid=(center(ps[0])+center(ps[-1]))/2;half=max(.01,center(ps[-1])-mid)
    points=[(center(p)+c*(.25 if p%12 in BLACK else .55)*(mid-center(p))/half,1.5 if p%12 in BLACK else 0) for p in ps]
    return tuple(hypot(x-u,y-v) for (x,y),(u,v) in combinations(points,2))

@lru_cache(45000)
def fingerings(ps,h,lim):
    if len(ps)==1:return tuple(((i,),0.) for i in range(1,6))
    if len(ps)>5 or lim.semitones is not None and ps[-1]-ps[0]>lim.semitones:return ()
    if max(distances(ps,1))>lim.cm:return ()
    choices=[]
    for ff in combinations(range(1,6),len(ps)):
        f=ff if h=='R' else ff[::-1]
        bounds=[tuple(x*lim.cm/15 for x in PAIRS[tuple(sorted(pair))]) for pair in combinations(f,2)]
        best=None
        for c in (0.,.5,1.):
            ds=distances(ps,c)
            if any(d>mx+.00001 for d,(_,mx) in zip(ds,bounds)):continue
            cost=sum(.15*(d/mx)**3+1.7*(max(0,d-ok)/(mx-ok))**2 for d,(ok,mx) in zip(ds,bounds))+.4*c*c
            if best is None or cost<best:best=cost
        if best is not None:choices.append((f,best))
    return tuple(choices)

@lru_cache(100000)
def grip(ps,h,lim):
    if len(ps)<2:return 0.
    return min((cost for _,cost in fingerings(ps,h,lim)),default=None)

def motion(old,new,dt):
    if not old or not new:return 0.
    gap=max(0,min(old)-max(new),min(new)-max(old))
    if dt<.46 and gap>9+41*dt:return None
    return .065*max(0,abs((min(old)+max(old)-min(new)-max(new))/2)-3-21*dt)

def hand_events(groups,hand):
    """Physical keys held immediately after each attack by this hand."""
    active={}
    for q,notes in sorted(groups.items()):
        struck=[n for n in notes if n.h==hand]
        if not struck:continue
        active={p:e for p,e in active.items() if e>q}
        for n in struck:active[n.p]=max(n.e,active.get(n.p,0))
        yield q,struck,active

def frames(score):
    groups=defaultdict(dict)
    for n in score.notes:
        old=groups[n.q].get(n.p)
        if old is None:groups[n.q][n.p]=replace(n)
        else:
            old.e=max(old.e,n.e);old.v=max(old.v,n.v)
            if n.role=='lead':old.role='lead'
    return {q:sorted(g.values(),key=lambda n:n.p) for q,g in sorted(groups.items())}

def themes(fr):
    # Follow a continuous part, rewarding explicit melody tracks, attacks and
    # phrase length. A busy inner attack need not steal a held tune.
    result={};last=72;held=0;lastq=-PPQ;qs=list(fr)
    for i,(q,ns) in enumerate(fr.items()):
        def val(n):return 32*(n.role=='lead')+2.8*(n.h=='R')-3*(n.h=='L')+(.072*(n.p-60))+.06*n.v+min(2,(n.e-q)/PPQ)-.16*min(20,abs(n.p-last))+.85*(n==ns[-1])-.24*max(0,55-n.p)
        lead=max(ns,key=val)
        if q<held and lead.role!='lead' and (lead.p<last-4 or lead.h=='L'):continue
        if lead.role!='lead' and all(n.h=='L' for n in ns) and lead.p<last-9 and q-lastq<PPQ and any(n.h=='R' for t in qs[i+1:i+4] if t<q+PPQ for n in fr[t]):continue
        result[q]=lead.p;last,held,lastq=lead.p,lead.e,q
    return result

def melody_grip(notes,pitch,target,h,lim):
    """Actual chord partners that can land together with the planned melody."""
    keys=(target,)
    for n in sorted(notes,key=lambda n:abs(n.p-target)):
        if n.h!=h or n.p==pitch or n.p==target or not 21<=n.p<=108:continue
        trial=tuple(sorted((*keys,n.p)))
        if grip(trial,h,lim) is not None:keys=trial
    return keys

def melody_hands(fr,mel,score,limits=None,*,use_partners=True):
    # Reserve time to move into the next melodic attack before filling either
    # hand with accompaniment. Retain alternatives for an upcoming large leap.
    if limits is None:limits={h:limit('8','度',True) for h in 'LR'}
    states={(None,None):(0,None)}
    onsets=list(fr)
    for q,p in mel.items():
        t=score.seconds(q);source=next(n for n in fr[q] if n.p==p);new={}
        # A hand holding a high theme cannot leave for a low chord halfway
        # through that note. Look up the written voices inside its duration.
        during=onsets[bisect_right(onsets,q-1):bisect_right(onsets,source.e-1)]
        blocked={h:min(12,sum(any((n.p<p-8 if h=='L' else n.p>p+8) for n in fr[at])
                              for at in during)) for h in 'LR'}
        base_pitch=p
        while base_pitch<21:base_pitch+=12
        while base_pitch>108:base_pitch-=12
        touches={(target,h):melody_grip(fr[q],p,target,h,limits[h]) if use_partners else (target,)
                 for target in (base_pitch,base_pitch-12,base_pitch+12) if 21<=target<=108 for h in 'LR'}
        for positions,(base,history) in states.items():
            for target in [base_pitch,base_pitch-12,base_pitch+12]:
                if not 21<=target<=108:continue
                for idx,h in enumerate('LR'):
                    old=positions[idx]
                    keys=touches[target,h]
                    cost=motion(old[0],keys,t-old[1]) if old else 0.
                    if cost is None:continue
                    # The indicated hand in a piano score also reserves the
                    # opposite hand for its accompaniment between melody notes.
                    c=base+cost+.11*(max(0,target-61) if h=='L' else max(0,55-target))+5*(source.h not in ('',h))+7*blocked[h]+55*(target!=p)
                    if history and history[1]!=h:c+=.4
                    pos=list(positions);pos[idx]=(keys,t);pos=tuple(pos)
                    if pos not in new or new[pos][0]>c:new[pos]=(c,(q,h,target,history))
        if not new:raise ValueError('旋律本身的连续换位超出双手原速模型，请核对输入速度。')
        ordered=sorted(new.items(),key=lambda kv:kv[1][0])
        states=dict(ordered[:28])
        # Keep alternatives where a hand started travelling early enough.
        # Lowest past cost alone prunes these during a fast run before a leap.
        for idx in range(2):
            idle=set()
            for pos,state in ordered:
                age=pos[idx][1] if pos[idx] and t-pos[idx][1]<.46 else None
                if age not in idle:
                    states[pos]=state;idle.add(age)
    plan={};targets={};node=min(states.values(),key=lambda x:x[0])[1]
    while node:q,h,p,node=node;plan[q]=h;targets[q]=p
    return plan,targets


def revoice_chord(items,bass,melody,fixed,solutions,redouble=False,invert=False):
    """Keep the source harmony, looking for a playable placement of every voice."""
    # Place the melody and bass first. Octave doublings may never collapse
    # onto one physical key, including when the two voices change hands.
    order=sorted(items,key=lambda n:(n.role!='lead',n is not bass,n.p))
    longest={}
    evidence={}
    for n in order:
        if n.p%12 not in longest or n.e>longest[n.p%12].e:
            longest[n.p%12]=n
        if n.role not in ('string fill','beat bass'):
            evidence[n.p%12]=max(n.e,evidence.get(n.p%12,0))
    if redouble and (len(evidence)<2 or len({n.p%12 for n in items})==len(items)):return None

    def open_spacing(pitches):
        return sum(max(0,b-a-(19 if i==0 else 12)) for i,(a,b) in enumerate(zip(pitches,pitches[1:])))

    states=[(0.,())]
    for i,n in enumerate(order):
        locked=n.role=='lead' or n.p in fixed
        classes={n.p%12}
        if redouble and not locked and n is not bass and n is not longest[n.p%12]:
            # Only change an octave doubling. A replacement must already
            # sound for the full duration. Keep the longest voice of each
            # original class so its harmonic function lasts to its release.
            classes.update(pc for pc,end in evidence.items() if end>=n.e)
        pitches=[n.p] if locked else sorted((p for pc in classes for p in range(21+(pc-21)%12,109,12)),
                                             key=lambda p:(p%12!=n.p%12,abs(p-n.p),p))
        variants={p:n if p==n.p else replace(n,p=p) for p in pitches}
        if not invert and melody is not None and n.role!='lead':
            pitches=[p for p in pitches if (p-melody)*(n.p-melody)>0 or p==n.p==melody]
        partial=i+1<len(order)
        source_spacing=open_spacing(sorted(src.p for src in order[:i+1]))
        candidates={}
        for base,placed in states:
            for p in pitches:
                if any(p==v.p or (not invert and src is bass and p<v.p) for src,v in zip(order,placed)):continue
                cost=base+abs(p-n.p)/12*(7. if n is bass else 2.)
                if invert and melody is not None and n.role!='lead' and (p-melody)*(n.p-melody)<0:
                    cost+=2 if p<melody else 6
                if p%12!=n.p%12:
                    cost+=12+sum(v.p%12==p%12 for v in placed)
                # Compress open intervals gently. An existing written cluster
                # keeps its character, but a new close spacing in the bass
                # or beside the melody is less desirable.
                for src,v in zip(order,placed):
                    gap=abs(v.p-p)
                    if gap>=abs(src.p-n.p):continue
                    if min(v.p,p)<49:cost+=1.5*max(0,5-gap)
                    if gap==1 and (src.role=='lead' or n.role=='lead'):cost+=3
                new=(*placed,variants[p])
                keys=tuple(sorted(v.p for v in new))
                fit=solutions(sorted(new,key=lambda v:v.p),partial)
                if fit is not None:
                    total=cost+fit[0]+.85*max(0,open_spacing(keys)-source_spacing)
                    if keys not in candidates or total<candidates[keys][0]:
                        candidates[keys]=(total,cost,new,fit)
        if not candidates:return None
        best=sorted(candidates.values(),key=lambda row:row[0])
        if not partial:
            _,_,placed,fit=best[0]
            moves=[v.p-src.p for src,v in zip(order,placed) if v.p!=src.p]
            octaves=sum(move%12==0 for move in moves)
            return fit[0],fit[1],octaves,len(moves)-octaves
        # Bound work on orchestral inputs while retaining distinct voicings.
        states=[(cost,new) for _,cost,new,_ in best[:18]]

class MelodyPlacementError(ValueError):
    pass


def arrange(score,limits):
    fr=frames(score);mel=themes(fr)
    try:
        first=arrange_frames(score,limits,fr,mel,use_partners=True)
    except MelodyPlacementError:
        # A written partner used to anticipate a leap may itself have had
        # to move. Replan using just the melody's contact points in that case.
        return arrange_frames(score,limits,fr,mel,use_partners=False)
    missing='需复核的和弦起音'
    if not first[1].get(missing):return first
    try:other=arrange_frames(score,limits,fr,mel,use_partners=False)
    except MelodyPlacementError:return first
    return min((first,other),key=lambda result:(result[1].get(missing,0),-len(result[0].notes)))


def arrange_frames(score,limits,fr,mel,*,use_partners):
    qs=list(fr);output=[];stats=Counter();last={h:((),-20.) for h in 'LR'}
    thin_bars=[]
    source_held={}
    plan,targets=melody_hands(fr,mel,score,limits,use_partners=use_partners)
    reserved={h:sorted(q for q in plan if plan[q]==h) for h in 'LR'}
    touches={q:melody_grip(fr[q],mel[q],targets[q],h,limits[h]) if use_partners else (targets[q],)
             for q,h in plan.items()}
    live={h:[] for h in 'LR'}; prev_color=[];pending_pedal=[];accent=set(score.accents)
    hist=defaultdict(Counter)
    slide_ends=defaultdict(set)
    for slide in score.glissandi:
        slide_ends[slide.q].add(slide.p);slide_ends[slide.end].add(slide.last)
    for q,ns in fr.items():
        for n in ns:hist[q//PPQ][n.p%12]+=n.v/80*min(2,(n.e-q)/PPQ+.2)*(1.4 if n.p==mel.get(q) else 1.)
    for qi,q in enumerate(qs):
        group=fr[q];upper=mel.get(q);tempo=score.seconds(q)
        source_held={p:end for p,end in source_held.items() if end>q}
        source_held.update((n.p,n.e) for n in group)
        for h in 'LR':live[h]=[n for n in live[h] if n.e>q]
        # A repeated key is released immediately before its next attack.
        pitches={n.p for n in group}
        if q in targets:pitches.add(targets[q])
        for h in 'LR':
            for n in live[h]:
                if n.p in pitches:n.e=q
            live[h]=[n for n in live[h] if n.e>q]
        existing_mel=next((n.p for h in 'RL' for n in reversed(live[h]) if n.role=='lead'),None)
        focus=upper if upper is not None else existing_mel
        beat=q//PPQ;pc=hist[beat].copy()
        for near in [beat-1,beat+1]:
            for p,v in hist[near].items():pc[p]+=.32*v
        shapes=[(r,tuple((r+x)%12 for x in shape)) for r in range(12) for shape in [(0,3,7),(0,4,7),(0,5,7),(0,3,6)]]
        root,colors=max(shapes,key=lambda rc:sum(pc[x] for x in rc[1])+.25*pc[rc[0]]+.2*(rc[0]==group[0].p%12))
        chosen=[];used=set(pitches)
        for src in group:
            n=replace(src)
            if n.p==upper:
                n.role='lead';n.p=targets[q]
                if n.p!=upper:stats['旋律八度移位']+=1
            elif n.role=='lead':n.role='piano'
            # Protect original piano and melodic pitches. A sustained ensemble
            # inner voice may move a step into an evidenced shared chord.
            inner=(n.role in ('strings','ensemble','harmony') or (n.role=='piano' and len(group)>=3 and n.p not in (group[0].p,group[-1].p) and n.e-q>=PPQ/4))
            if inner and focus is not None and n.p!=group[0].p and n.p<focus and (focus-n.p) in (1,13) and n.p%12 not in colors:
                opts=[p for p in range(n.p-2,n.p+3) if p%12 in colors and p not in used and focus-p>=3 and pc[p%12]>.28]
                if opts:
                    n.p=min(opts,key=lambda p:abs(p-n.p)+.12*min([8]+[abs(p-v) for v in prev_color]));used.add(n.p);stats['和声微调']+=1
            if not 21<=n.p<=108:
                while n.p<21:n.p+=12
                while n.p>108:n.p-=12
                stats['移入钢琴音域']+=1
            chosen.append(n)
        # A pitched string line can imply a chord. Add quiet inner notes
        # only with a second local pitch class as evidence and available space.
        if any(n.role=='strings' for n in group) and len(group)<4:
            top=max(n.p for n in chosen);pcs={n.p%12 for n in chosen}
            for c in sorted(colors,key=lambda c:-pc[c]):
                if c in pcs or pc[c]<.32 or len(pcs)>=3:continue
                pool=[p for p in range(max(43,top-19),top-2) if p%12==c and all(abs(p-n.p)>2 for n in chosen)]
                if pool:
                    p=min(pool,key=lambda p:abs(p-(top-8)))
                    chosen.append(Note(q,min(n.e for n in group),p,53,'','string fill'));pcs.add(c)
        if q in accent:
            bar=score.bars[bisect_right(score.bars,q)-1];_,num,den=score.meters[bisect_right([m[0] for m in score.meters],q)-1]
            pulse=PPQ*4//den;strong=q==bar or num%2==0 and (q-bar)==num*pulse//2
            if strong and pc[root]>.32:
                existing={n.p for n in chosen};low=min(existing)
                bass=next((p for p in range(min(49,low),32,-1) if p%12==root),None)
                if bass is not None and (low>49 or low%12==root):
                    for p in (bass,bass+7):
                        if p not in existing and not any(0<abs(p-n)<4 for n in existing):
                            chosen.append(Note(q,min(n.e for n in group),p,54,'L','beat bass'));existing.add(p)
        # Keep distinct source voices until voicing is settled. Folding the
        # melody or an out-of-range bass can otherwise erase an octave here.
        chosen.sort(key=lambda n:n.p)
        voices={h:[n for n in group if n.h==h] for h in 'LR'}
        hand_target={h:min(3,len(v)) for h,v in voices.items()} if any(len(v)>=2 for v in voices.values()) else {}
        hand_colors={h:min(2,len({n.p%12 for n in voices[h]})) for h in hand_target}
        def hand_deficit(split):
            return sum(max(0,want-len(split[h]))+max(0,hand_colors[h]-len({n.p%12 for n in split[h]}))
                       for h,want in hand_target.items())
        def importance(n):
            return 100*(n.role=='lead')+23*(n is chosen[0])+10*(n.role=='piano')+3*(n.p%12==root)+.04*n.v-23*(n.role in ('string fill','beat bass'))
        rank=sorted(chosen,key=importance,reverse=True)
        representative={}
        for n in rank:representative.setdefault(n.p%12,n)
        rank.sort(key=lambda n:(n.role=='lead',n is chosen[0],n.role not in ('string fill','beat bass'),
                                n is representative[n.p%12]),reverse=True)
        destinations={}
        for h in 'LR':
            nxt=bisect_right(reserved[h],q)
            if nxt<len(reserved[h]):
                dest=reserved[h][nxt]
                destinations[h]=(touches[dest],score.seconds(dest)-tempo)

        @lru_cache(1024)
        def hand_cost(h,attacks,held,partial):
            keys=tuple(sorted(held+attacks))
            if len(set(keys))!=len(keys):return None
            c=grip(keys,h,limits[h])
            if c is None:return None
            cost=c*.43
            if attacks:
                prev,t=last[h]
                travel=motion(prev,attacks,tempo-t)
                # An added inner key may bridge a leap on a partial chord.
                if travel is None and not partial:return None
                cost+=8 if travel is None else travel
                if h in destinations:
                    future,dt=destinations[h]
                    if motion(attacks,future,dt) is None:
                        if not partial:return None
                        cost+=8
            return cost

        def solutions(items,partial=False):
            best=None
            held={h:tuple(n.p for n in live[h]) for h in 'LR'}
            for cut in range(max(0,len(items)+len(held['R'])-5),min(len(items),5-len(held['L']))+1):
                split={'L':items[:cut],'R':items[cut:]};cost=0
                left=held['L']+tuple(n.p for n in split['L'])
                right=held['R']+tuple(n.p for n in split['R'])
                if left and right and max(left)>=min(right):continue
                for h,ns in split.items():
                    if lead_hand and any(n.role=='lead' for n in ns) and h!=lead_hand:break
                    if not partial and not lead_hand and h==plan.get(q) and not ns and h in destinations:
                        future,dt=destinations[h];prev,t=last[h]
                        if motion(prev,future,tempo-t+dt) is None:break
                    c=hand_cost(h,tuple(n.p for n in ns),held[h],partial)
                    if c is None:break
                    cost+=c+sum(1.5*(n.h not in ('',h))+.095*(max(0,n.p-65) if h=='L' else max(0,56-n.p)) for n in ns)
                else:
                    cost+=20*hand_deficit(split)
                    if best is None or cost<best[0]:best=(cost,split,0,0)
            return best

        def fit_chord(items):
            sol=solutions(items)
            if len(items)<2 or len(items)+sum(map(len,live.values()))>10:return sol
            if sol and not hand_deficit(sol[1]):return sol
            context=(chosen[0],targets.get(q,existing_mel),slide_ends.get(q,()),solutions)
            for options in ({},{'invert':True},{'redouble':True,'invert':True}):
                variant=revoice_chord(items,*context,**options)
                if variant and (sol is None or hand_deficit(variant[1])<hand_deficit(sol[1])):
                    sol=variant
                    if not hand_deficit(sol[1]):break
            return sol

        lead_hand=plan.get(q)
        xs=sorted(rank[:10],key=lambda n:n.p);sol=fit_chord(xs)
        if not sol:
            release=sorted([n for h in 'LR' for n in live[h] if n.role!='lead'],key=lambda n:(n.role=='piano',n.v))
            for n in release:
                before=n.e;n.e=q;live[n.h].remove(n);pending_pedal.append((q,before,n.p));stats['踏板承接长音']+=1
                sol=fit_chord(xs)
                if sol:break
        if not sol:
            # Both hands can be reconsidered after the original assignment
            # failed. The full candidate still has to pass both travel checks.
            if lead_hand:
                lead_hand=None
                sol=fit_chord(xs)
        if not sol:
            kept=[]
            for n in rank:
                if len(kept)==10:break
                trial=sorted(kept+[n],key=lambda v:v.p);check=fit_chord(trial)
                if check:kept=trial;sol=check
                elif n.role=='lead':
                    # Free previous notes if both hands are still engaged.
                    for h in 'LR':
                        for old in list(live[h]):
                            if old.role=='lead':
                                before=old.e;old.e=q;live[h].remove(old);pending_pedal.append((q,before,old.p));stats['踏板承接长音']+=1
                    check=fit_chord(trial)
                    if check:kept=trial;sol=check
                    else:raise MelodyPlacementError(f'第 {bisect_right(score.bars,q)} 小节的旋律跳进在设定速度、跨度下无法保留。请核对速度或放宽手距。')
        if len(group)>=2:
            source_classes={n.p%12 for n in group}
            def thickness(fit):
                split=fit[1] if fit else {'L':[],'R':[]}
                keys=[n.p for ns in split.values() for n in ns]
                count=len(keys);colors_present=len({p%12 for p in keys})
                return (max(0,2-count),max(0,min(2,len(source_classes))-colors_present),
                        max(0,min(3,len(group))-count),max(0,min(3,len(source_classes))-colors_present),
                        -count,hand_deficit(split))
            quality=thickness(sol)
            if any(quality[:4]) or quality[-1]:
                # The earlier hand plan reserves individual melody attacks.
                # Try the full grip in either hand against the actual previous
                # grip and the time needed to reach the next reserved note.
                lead_hand=None
                alternative=fit_chord(xs)
                if alternative and thickness(alternative)<quality:
                    sol=alternative;quality=thickness(sol)
            if any(quality[:4]):
                anchor=next((n for n in rank if n.role=='lead'),rank[0])
                partners=[n for n in rank[:12] if n is not anchor]
                # Prefer original chord colors. For a doubled octave that
                # cannot fit, another voice already sounding at this instant
                # can supply a quiet inner note up to its own release.
                if len(source_classes)==1:
                    for pitch,end in source_held.items():
                        if pitch%12 in colors and pitch%12 not in source_classes:
                            partners.append(Note(q,min(anchor.e,end),pitch,min(anchor.v,68),'','harmony'))
                picked=sol
                for size in range(min(3,len(group)),1,-1):
                    shells=sorted(combinations(partners,size-1),
                                  key=lambda ns:(-len({n.p%12 for n in (anchor,*ns)}),
                                                 chosen[0] not in (anchor,*ns),
                                                 -sum((n.p-root)%12 in (3,4,10,11) for n in ns)))
                    for ns in shells:
                        shell=sorted([anchor,*ns],key=lambda n:n.p)
                        if not slide_ends.get(q,set())<={n.p for n in shell}:continue
                        candidate=fit_chord(shell)
                        if candidate and thickness(candidate)<quality:
                            picked=candidate;quality=thickness(candidate)
                        if not any(quality[:4]):break
                    if not any(quality[:4]):break
                if picked is not sol:stats['按原和声重构齐奏']+=1
                sol=picked
            if any(quality[:4]):
                first=int((score.bars[1]-score.bars[0])*score.meters[0][2]>=4*PPQ*score.meters[0][1])
                bar=bisect_right(score.bars,q)-1+first
                thin_bars.append(str(bar))
        if not sol:stats['简化伴奏音']+=len(chosen);continue
        used_notes=sum((vec for vec in sol[1].values()),[])
        if sol[2] or sol[3]:
            stats['和弦重配（组）']+=1
            stats['伴奏八度移位（音）']+=sol[2]
            stats['更换重复和弦音（音）']+=sol[3]
        stats['简化伴奏音']+=len(chosen)-len(used_notes)
        prev_color=[n.p for n in used_notes if n.role!='lead']
        for h,ns in sol[1].items():
            if ns:last[h]=(tuple(n.p for n in ns),tempo)
            for n in ns:
                n.h=h;live[h].append(n);output.append(n)
                if n.role in ('string fill','beat bass'):stats['弦乐和弦内音' if n.role=='string fill' else '重拍低音支撑']+=1
    pedals=pedal_phrasing(score,output,pending_pedal)
    warnings=list(score.warnings)
    if thin_bars:
        stats['需复核的和弦起音']=len(thin_bars)
        warnings.append('和弦厚度复核：在当前手距与速度下，未能完整保留双音或三音骨架，第 '+
                        '、'.join(dict.fromkeys(thin_bars))+' 小节需要人工核对。')
    return replace(score,notes=output,pedals=pedals,warnings=warnings,origin='离线双手改编').finish(),dict(stats)


def pedal_phrasing(score,output,pending_pedal=()):
    """Bridge short articulation gaps, change with the bass and lift for a written rest."""
    explicit=pedal_intervals(score.pedals,score.bars[-1])
    if explicit and not pending_pedal:return explicit
    end=max(n.e for n in output);frames2=defaultdict(list)
    for n in output:frames2[n.q].append(n)
    cuts={0,end};cuts.update(a for a,b in score.pedals if 0<=a<end);cuts.update(b for a,b in score.pedals if 0<b<=end)
    low=None;start=0;until=0;rests=[]
    for q,ns in sorted(frames2.items()):
        bass=min(n.p for n in ns)
        if q>until and (q-until>=PPQ/2 or score.seconds(q)-score.seconds(until)>.19):
            rests.append((until,q));cuts.update((until,q))
        if q-start>=PPQ*2 or (q-start>=PPQ/2 and bass<56 and low is not None and bass%12!=low):
            cuts.add(q);start=q
        if bass<56:low=bass%12
        until=max(until,max(n.e for n in ns))
    original_edges={v for pair in score.pedals for v in pair}
    for release,held_until,pitch in pending_pedal:
        # Continue a pedal already holding the note, but allow a fresh bass,
        # dissonance or an explicit source pedal change to clear the sound.
        for change in sorted(c for c in cuts if release<=c<held_until):
            if change in original_edges or any(a<=change<b for a,b in rests):break
            new=frames2.get(change,[])
            if any((abs(n.p-pitch) in (1,13) or n.p<50 and (pitch-n.p)%12 in (1,2,6,11)) for n in new):break
            cuts.discard(change)
    points=sorted(cuts);pedals=[[a,b] for a,b in zip(points,points[1:]) if b>a and not any(l<=a and b<=r for l,r in rests)]
    if explicit:
        for release,end,_ in pending_pedal:
            for a,b in pedals:
                if a<=release<b:
                    explicit.append([release,min(b,end)])
                    break
        return pedal_intervals(explicit,score.bars[-1])
    return pedals
