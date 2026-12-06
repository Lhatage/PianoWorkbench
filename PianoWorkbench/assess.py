from bisect import bisect_left,bisect_right
from collections import defaultdict
from dataclasses import replace
import numpy as np
import re
import pymupdf
from keyboard import distances,grip,hand_events
from scores import PPQ
from trial import Attack,PlayingTrial,CHORD,FINGER,LEAP,SPAN,LIMIT,SECOND

LEVELS=((1.95,'入门至考级 1–2 级'),(3.15,'约 3–4 级'),(4.7,'约 5–6 级'),
        (6.1,'约 7–8 级'),(7.6,'约 9–10 级'),(9.0,'十级高段至十级以上'),
        (11.4,'高于常规十级，接近专业训练曲目的技术负荷'),
        (float('inf'),'高于常规十级，专业钢琴训练中偏难'))

def book_sections(path):
    """Recognize piece bookmarks corroborated by independent printed title pages."""
    try:document=pymupdf.open(path)
    except (RuntimeError,ValueError):return []
    with document as doc:
        if doc.needs_pass or 'piano-workbench.json' in doc.embfile_names():return []
        top=[(name.strip(),page) for depth,name,page in doc.get_toc() if depth==1]
        pages=[p for _,p in top]
        if len(top)<2 or pages!=sorted(set(pages)) or pages[0]<1 or pages[-1]>len(doc):return []
        hits=0
        def normalize(text):return re.sub(r'[\W_]+','',text).casefold()
        for name,page in top:
            leaf=doc[page-1]
            rect=leaf.rect
            header=leaf.get_text(clip=pymupdf.Rect(0,0,rect.width,rect.height*.33))
            title=normalize(name.split('(')[0])
            if len(title)>=3 and title in normalize(header):
                # Bookmarks such as “Verse 2” or “第3章” also occur within a single piece.
                if re.fullmatch(r'(?:intro|verse|chorus|bridge|coda|variation|section|page|第)[\divx一二三四五六七八九十章节页段]*',title):continue
                hits+=1
        if hits<max(2,(len(top)+1)//2):return []
        return [(name,page,pages[i+1]-1 if i+1<len(top) else len(doc)) for i,(name,page) in enumerate(top)]

def level(index):
    return next(label for ceiling,label in LEVELS if index<=ceiling)

def repeating_figure(events):
    """Recognize a recurring single-note fingering pattern in one hand position."""
    if len(events)<6 or any(e[2]!=1 for e in events):return False
    pitches=[e[6][0] for e in events]
    if not 3<=len(set(pitches))<=7 or max(pitches)-min(pitches)>12:return False
    gaps=np.diff([e[0] for e in events])
    if np.percentile(gaps,80)>1.3*np.percentile(gaps,20):return False
    for period in range(3,min(7,len(pitches)//2)+1):
        if sum(a==b for a,b in zip(pitches,pitches[period:]))>=.8*(len(pitches)-period):
            return True
    return False

def passage_grades(records,duration):
    """Compare time-local workloads, keeping the most demanding passage visible."""
    windows=defaultdict(lambda:defaultdict(list))
    for hand,events in records.items():
        for event in events:
            block=int(event[0]//2)
            for start in range(max(0,block-1),block+1):
                windows[start][hand].append(event)
    seconds=max(1.,min(duration,4.))
    weights=[]
    for start,hands in windows.items():
        costs=[]
        for events in hands.values():
            # A slow succession of chords does not demand the same rebound
            # speed as a fast one. Distinct pitches at one attack still count once.
            count=len(events)
            chords=sum(e[2]>=2 for e in events)
            large=sum(e[2]>=3 for e in events)
            widths=sorted(e[3] for e in events)
            width=widths[int((count-1)*.8)]
            jumps=sum(min(1.5,gap/12)*min(1,.24/max(.06,dt))
                      for _,_,_,_,gap,dt,_ in events if gap>=7 and dt<.45)
            attack_weight=.68 if repeating_figure(events) else .78
            costs.append((attack_weight*count+.32*chords+.12*large)/seconds
                         +.12*max(0,min(width,24)-15)+min(1.5,jumps/seconds))
        coordination=.25*min(1,min(map(len,hands.values()))/(3*seconds)) if len(hands)==2 else 0.
        weights.append((max(costs)+coordination,start))
    values=[cost for cost,_ in weights]
    typical,hard=np.percentile(values,[80,95])
    peak,block=max(weights,key=lambda item:(item[0],-item[1]))
    overall=.70*typical+.30*hard+min(.65,.20*(peak-hard))
    return level(overall),level(peak),2*block

def estimate(score,limits,review=None,*,peaks_only=False):
    labels={'L':'左手','R':'右手'}
    groups=defaultdict(list)
    for n in score.notes:groups[n.q].append(replace(n))
    guessed=0;centers={'L':49,'R':72}
    for q,ns in sorted(groups.items()):
        ns.sort(key=lambda n:n.p);unknown=[n for n in ns if not n.h]
        if not unknown:continue
        guessed+=len(unknown)
        def cost(cut):
            result=0
            for h,part in [('L',unknown[:cut]),('R',unknown[cut:])]:
                ps=[n.p for n in part]+[n.p for n in ns if n.h==h]
                if ps:result+=abs(np.mean(ps)-centers[h])*.16+max(0,max(ps)-min(ps)-12)*1.5+max(0,len(ps)-5)*8
            return result
        cut=min(range(len(unknown)+1),key=cost)
        for i,n in enumerate(unknown):n.h='L' if i<cut else 'R'
        for h in labels:
            ps=[n.p for n in ns if n.h==h]
            if ps:centers[h]=.75*centers[h]+.25*np.mean(ps)
    records=defaultdict(list);results={};hot=defaultdict(dict);constraints=[]
    trial=PlayingTrial(score)
    pickup=int(score.bars[1]*score.meters[0][2] < 4*PPQ*score.meters[0][1])
    def bar(q):return bisect_right(score.bars,q)-pickup
    def tm(t):
        minutes,tenths=divmod(round(t*10),600)
        return f'{minutes}:{tenths/10:04.1f}'
    duration=score.seconds(max(n.e for n in score.notes))
    for h in labels:
        prev=();last=-10;lim=limits[h];bad=[];wide=(0,0,()); leaps=[];chords=0;attacks=[]
        for q,vec,held in hand_events(groups,h):
            shape=tuple(sorted(held))
            t=score.seconds(q);ps=tuple(sorted(set(n.p for n in vec)))
            event=Attack(q,max(n.e for n in vec),round(t*SECOND),ps,shape)
            attacks.append(event);m=trial.measure(event)
            width=max(distances(shape,1),default=0.);wide=max(wide,(width,q,shape));chords+=len(ps)>1
            gap=max(0,min(ps)-max(prev),min(prev)-max(ps)) if prev else 0
            dt=t-last
            if gap>=7 and dt<.45:
                travel=gap/max(.06,dt);leaps.append((travel,q,gap,dt))
                if len(attacks)>=2 and trial.measure(attacks[-2])==m:
                    trial.observe_jump(m,h,gap,dt)
            supported=True
            if lim and grip(shape,h,lim) is None:
                bad.append((q,shape))
                supported=review is None or (m,h,q-score.bars[m]) in review.agreed
                if supported:trial.observe(m,h,LIMIT,1)
            if supported:
                if width>=min(14,lim.cm*.8 if lim else 14):trial.observe(m,h,SPAN,width)
            records[h].append((t,q,len(ps),width if supported else 0.,gap,dt,ps))
            prev,last=ps,t
        trial.add_hand(h,attacks,lim)
        rec=records[h];ts=[x.us for x in attacks]
        def peak(w):
            best=(0,0)
            for i,t in enumerate(ts):
                num=bisect_left(ts,t+w*SECOND)-i
                if num>best[0]:best=num,i
            return best
        n,i=peak(1);n4,i4=peak(4)
        four=n4/min(4,max(.25,duration))
        results[h]=(n,four,chords/max(1,len(rec)),wide,leaps,bad,ts[i]/SECOND if ts else 0)
        if bad and review is None:
            q,ps=bad[0];constraints.append(f'{labels[h]}有 {len(bad)} 次起音时的完整指型超限，首次在第 {bar(q)} 小节（{tm(score.seconds(q))}，MIDI 音高 {"/".join(map(str,ps))}）。')
        if peaks_only:continue
        for idx in range(len(score.bars)-1):
            a=score.bars[idx];b=score.bars[min(len(score.bars)-1,idx+2)]
            z=[v for v in rec if a<=v[1]<b]
            if not z:continue
            seconds=max(.15,score.seconds(b)-score.seconds(a))
            hot[idx][h]=(len(z)/seconds,sum(v[2]>=2 for v in z)/len(z),max(v[3] for v in z),max([0]+[v[4] for v in z if v[5]<.23]),sum(v[2] for v in z))
    if peaks_only:
        txt=[score.title or '钢琴谱','双手负荷与起音峰值',
              '按每只手实际新按的键计数，齐奏一组计一次。和弦型取连续双音或和弦，常规型取可用手指交替衔接的连续单音。',
              '两项各取同类连续片段中最密的 1 秒。混合段和孤立起音计入总峰值。实际用指与回弹方式可在试弹时核对。']
        for h,(n,f,ratio,wide,leaps,bad,t0) in results.items():
            if not records[h]:txt.append(labels[h]+'　无音符。');continue
            txt.append(labels[h])
            txt.extend(trial.peak_line(h,k,bar,tm) for k in (CHORD,FINGER))
            qualifier='主读法的' if review else ''
            txt.append(f'　含混合段的总峰值 {n} 次/1 秒（{tm(t0)} 起），最密 4 秒窗口约 {f:.1f} 次/秒。双音或和弦占起音的 {ratio:.0%}。{qualifier}最宽持键指型的最小估算距离 {wide[0]:.1f} cm，在第 {bar(wide[1])} 小节。')
            if leaps:
                _,q,g,dt=max(leaps);txt.append(f'　快速换位例：第 {bar(q)} 小节，相邻两组琴键最近相距 {g} 半音，起音间隔 {dt:.2f} 秒。')
            if limits[h] is None:txt.append('　手跨度未填写，未作个人可达性判定。')
            elif not bad and review is None:txt.append('　所填跨度下，逐次持键指型均通过指对模型检查。')
        return '\n'.join(txt)
    rating,peak_rating,peak_t=passage_grades(records,duration)
    score2=lambda v:v[0]*(1+.55*v[1])+.16*max(0,v[2]-13)+.28*v[3]
    ranks=sorted(hot,key=lambda b:-sum(score2(v) for v in hot[b].values()))
    picked=[]
    for b in ranks:
        if all(abs(b-i)>2 for i in picked):picked.append(b)
        if len(picked)>=4:break
    qualifier='' if score.tempo_known else '（速度待确认，条件估计）'
    txt=[score.title or '钢琴谱','离线难度评估','',f'整体判断　{rating}{qualifier}',
         f'局部最高技术负荷　{peak_rating}{qualifier}，{tm(peak_t)}–{tm(min(duration,peak_t+4))}。',
         '评级依据　每两秒检查一个四秒段，在同一手、同一段内合算起音、和弦、常见持键宽度和跳进。整体以反复出现的较难段为主，另列最高负荷段。',
         f'输入依据　{score.origin}',f'速度依据　起始四分音符 = {score.tempos[0][1]:g} BPM，{len(score.tempos)} 个速度位置；{len(score.bars)-1} 小节。']
    if not score.tempo_known:
        txt.append('谱中未确认速度，以上为假定速度下的条件判断。可填写速度后重算。')
        alternatives=[]
        for factor in (.8,1.2):
            scaled={h:[(t/factor,q,n,w,gap,dt/factor,ps) for t,q,n,w,gap,dt,ps in events]
                    for h,events in records.items()}
            result=passage_grades(scaled,duration/factor)[0]
            alternatives.append(f'{score.tempos[0][1]*factor:g} BPM 时{result}')
        txt.append('速度敏感性　'+'，'.join(alternatives)+'。两档速度仅用于比较。')
    if guessed:txt.append(f'有 {guessed} 个音缺少明确手别，已按音区与前后位置推断。')
    if review is not None:
        txt.append('个人适配　'+review.summary())
        txt.append('两次识谱使用同一引擎。仅一次读到的超限及拍数冲突处已列入逐处核对。')
    elif constraints:
        nbad=sum(len(v[5]) for v in results.values())
        inferred=score.origin.startswith('Audiveris') or guessed
        if inferred:txt.append(f'个人适配　识别结果中有 {nbad} 处疑似超限，请先对照谱面的分手、八度线及松键时刻。')
        else:txt.append(f'个人适配　按谱中分手与实际持键，有 {nbad} 处超出所填手距或指对限制。')
    elif all(limits.values()):
        txt.append('个人适配　所填跨度下，左右手各有 0 处持键指型超限。')
    txt.append('持键按谱面松键计算。踏板续响的音无需继续用手按住。'+(' 首个弱起记为第 0 小节。' if pickup else ''))
    txt+=constraints+(review.details() if review else [])+trial.advice(bar,tm)+['','难点与练习']
    for b in sorted(picked):
        h=max(hot[b],key=lambda h:score2(hot[b][h]));rate,ratio,width,jump,keys=hot[b][h]
        lastbar=min(b+2,len(score.bars)-1)-pickup;firstbar=b+1-pickup;span=f'{firstbar}–{lastbar}' if firstbar!=lastbar else str(lastbar)
        label=f'第 {span} 小节（{tm(score.seconds(score.bars[b]))}），{labels[h]}'
        if jump>=8:
            guide=f'有快速换位，最近的两组键也相隔 {jump} 半音。先只弹出发音和落点，能连续三次准确落键后，再补回和弦内音。'
        elif ratio>.44:
            guide=f'和弦占起音的 {ratio:.0%}。先只弹旋律与低音，唱出主线，再用更轻的触键逐个加回中间音。'
        elif width>16:
            guide=f'指型估算宽度达 {width:.1f} cm。先慢速找好两端位置，再加中间指，检查长音是否可以由踏板承接。'
        elif rate>4:
            guide=f'起音约 {rate:.1f} 次/秒。按一拍分组，先练每组第一音，再做长短、短长两种节奏，最后恢复均分。'
        else:guide='先数拍唱出旋律，再分手核对时值。连弹时保留乐句的呼吸。'
        txt.append(label+'　'+guide)
    txt+=['','以上为基于节奏密度、复音、跳进和手型的离线估计。级别为类比，演奏层次、耐力和实际指法需结合试奏。',*score.warnings]
    return '\n'.join(txt)
