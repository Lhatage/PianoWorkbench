"""Single-hand attack gestures and a short, score-specific playing trial."""
from bisect import bisect_right
from collections import defaultdict,deque
from dataclasses import dataclass
from itertools import groupby

from keyboard import grip
from scores import PPQ

SECOND = 1_000_000
CHORD = '连续双音／和弦'
FINGER = '常规指序'
MIXED = '单双音交替'
LEAP = '快速换位'
SPAN = '宽指型'
LIMIT = '指型超限疑点'
COORD = '交替接音'
HANDS = {'L':'左手','R':'右手','B':'双手'}


@dataclass(frozen=True)
class Attack:
    q: int
    release: int
    us: int
    pitches: tuple
    held: tuple


@dataclass(frozen=True)
class Peak:
    count: int
    first: Attack
    last: Attack


def windows(attacks):
    """Yield the fullest half-open one-second window ending at each attack."""
    left = 0
    for right, event in enumerate(attacks):
        while event.us - attacks[left].us >= SECOND:
            left += 1
        yield left, right


def gesture_runs(attacks, score, hand, limit):
    start = 0
    previous_kind = None
    for i, event in enumerate(attacks):
        kind = CHORD if len(event.pitches) >= 2 else FINGER
        if kind == FINGER and (len(event.held) >= 5 or limit and grip(event.held,hand,limit) is None):
            kind = None
        join = i > 0 and kind == previous_kind and kind is not None
        if join:
            prev = attacks[i-1]
            rest = event.q - prev.release
            if rest >= PPQ or (rest > 0 and score.seconds(event.q)-score.seconds(prev.release) >= 1):
                join = False
            elif kind == FINGER:
                pair = tuple(sorted(set(prev.pitches + event.pitches)))
                held_through = set(prev.held).intersection(event.held)
                transition = tuple(sorted(held_through.union(pair)))
                join = grip(transition,hand,limit) is not None if limit else len(transition)<=5 and pair[-1]-pair[0]<=12
        if not join:
            if previous_kind and i-start >= 2:
                yield previous_kind, attacks[start:i]
            start = i
        previous_kind = kind
    if previous_kind and len(attacks)-start >= 2:
        yield previous_kind, attacks[start:]


class PlayingTrial:
    def __init__(self,score):
        self.score = score
        self.peaks = {}
        self.loads = defaultdict(dict)
        self.attacks = defaultdict(int)
        self.jumps = {}
        self.entries = defaultdict(dict)

    def measure(self,event):
        return bisect_right(self.score.bars,event.q)-1

    def observe(self,measure,hand,skill,value):
        loads = self.loads[measure]
        key = (hand,skill)
        loads[key] = max(value,loads.get(key,0))

    def observe_jump(self,m,hand,gap,dt):
        speed = gap/max(.06,dt)
        if speed > self.loads[m].get((hand,LEAP),0):
            self.observe(m,hand,LEAP,speed)
            self.jumps[m,hand] = (gap,dt)

    def add_hand(self,hand,attacks,limit):
        for kind,run in gesture_runs(attacks,self.score,hand,limit):
            for l,r in windows(run):
                key = (hand,kind)
                n = r-l+1
                if key not in self.peaks or n > self.peaks[key].count:
                    self.peaks[key] = Peak(n,run[l],run[r])
            for m,chunk in groupby(run,key=self.measure):
                notes = list(chunk)
                if len(notes)>=2:
                    self.observe(m,hand,kind,max(r-l+1 for l,r in windows(notes)))
        for m,chunk in groupby(attacks,key=self.measure):
            notes = list(chunk)
            self.attacks[m] += len(notes)
            entries = self.entries[m]
            for event in notes:
                entries[event.us] = 'B' if event.us in entries else hand
            # Require both textures within the same window, including isolated chords.
            last_single = last_chord = -1
            for l,r in windows(notes):
                if len(notes[r].pitches)>1:last_chord=r
                else:last_single=r
                if min(last_single,last_chord)>=l:
                    self.observe(m,hand,MIXED,r-l+1)

    def trial_bars(self):
        for m,entries in self.entries.items():
            switches=deque()
            previous=None
            for t,hand in sorted(entries.items()):
                if previous and {previous[1],hand}=={'L','R'}:
                    switches.append(previous[0])
                while switches and t-switches[0]>=SECOND:
                    switches.popleft()
                if len(switches)>=2:self.observe(m,'B',COORD,len(switches))
                previous=t,hand
        maxima = {}
        for loads in self.loads.values():
            for key,v in loads.items():
                maxima[key] = max(v,maxima.get(key,0))
        # Relative coverage selects representative bars. The scales decide
        # which demands warrant a separate excerpt, not an examination grade.
        scales = {CHORD:4,FINGER:7,MIXED:14,LEAP:70,SPAN:18,LIMIT:1,COORD:7}
        weights = {k:min(2.5,v/scales[k[1]]) for k,v in maxima.items() if v}
        for k in weights:
            if k[1]==LIMIT:weights[k]=3
        def fraction(m,k):
            return self.loads[m].get(k,0)/maxima[k]
        missing = set(weights)
        picked = []
        while self.attacks and len(picked)<3:
            candidates = [m for m in self.attacks if m not in picked and
                          (not picked or any(fraction(m,k)>=.8 for k in missing))]
            if not candidates:break
            def rank(m):
                total = sum(weights[k]*fraction(m,k)**2 for k in weights if k in missing)
                covered = sum(weights[k] for k in weights if k in missing and fraction(m,k)>=.8)
                return (covered if picked else total),total,self.attacks[m],-m
            m = max(candidates,key=rank)
            features = sorted((k for k in weights if k in missing and fraction(m,k)>0),
                              key=lambda k:(fraction(m,k)<.8,-weights[k]*fraction(m,k)**2))
            picked.append((m,features[:3]))
            missing = {k for k in missing if fraction(m,k)<.8 and weights[k]>=.65}
            if not missing:break
        return picked, sorted(missing)

    def peak_line(self,hand,kind,bar,tm):
        title = '和弦型' if kind==CHORD else '常规型'
        peak = self.peaks.get((hand,kind))
        if peak is None:return f'　{title}　未形成连续片段。'
        a,b = bar(peak.first.q),bar(peak.last.q)
        bars = str(a) if a==b else f'{a}–{b}'
        return f'　{title}　{peak.count} 次/1 秒，第 {bars} 小节（{tm(peak.first.us/SECOND)} 起）。'

    def advice(self,bar,tm):
        selected,missing = self.trial_bars()
        result = ['','试弹建议']
        if not selected:
            return result+['未找到可定位的左右手起音，请先核对声部或分手记录。']
        cues = {
            CHORD:'用小幅回弹接下一组，听每组双音或和弦是否齐响、重音是否落准',
            FINGER:'先定指序，贴键交替触键，听首尾是否均匀、换指处是否抢拍',
            MIXED:'保持单音之间的脉动，双音落下后立即接回单音',
            LEAP:'先只弹跳进前后的落点，再补回中间音，检查落地后能否准时接下去',
            SPAN:'把最宽的一组慢放到键上，检查内声部能否同时按稳',
            LIMIT:'先慢速核对分手、松键和踏板。手型仍够不到时，先调整分手再提速',
            COORD:'用节拍器定住拍点，把左右手交接处圈出，合手听交接处有没有抢拍或空隙',
        }
        for i,(m,features) in enumerate(selected):
            q=self.score.bars[m]
            heading='首选试弹' if i==0 else '补测'
            result.append(f'{heading}　第 {bar(q)} 小节（{tm(self.score.seconds(q))} 起）。')
            if features:
                evidence = []
                for h,k in features:
                    label = HANDS[h]+k
                    val = self.loads[m][h,k]
                    if k in (CHORD,FINGER,MIXED):label+=f' {val} 次/1 秒'
                    elif k==COORD:label+=f'（1 秒内换手 {val} 次）'
                    elif k==SPAN:label+=f' {val:.1f} cm'
                    elif k==LEAP:
                        gap,dt=self.jumps[m,h];label+=f'（{dt:.2f} 秒内移 {gap} 半音）'
                    evidence.append(label)
                result.append('　小节内实测　'+'、'.join(evidence)+'。')
                result.append('　'+cues[features[0][1]]+'。')
            else:result.append('　按谱数拍，核对每个落点的音高、起音与松键。')
            if i==0 and self.score.tempo_known:
                t=bisect_right([x[0] for x in self.score.tempos],q)-1
                bpm=self.score.tempos[t][1]
                result.append(f'　该处四分音符 = {bpm:g} BPM。可从约 {max(1,round(bpm*.6))} BPM 分手起步，再合手逐步回到谱速。')
        if not self.score.tempo_known:
            result.append('　起始速度待核对。先以能保持触键均匀的速度试弹，确认谱速后再做原速测试。')
        if missing:
            extra=[]
            for h,k in missing:
                m=max(self.attacks,key=lambda m:self.loads[m].get((h,k),0))
                extra.append(f'{HANDS[h]}{k}（第 {bar(self.score.bars[m])} 小节）')
            result.append('上述试弹未充分覆盖　'+'、'.join(extra)+'。')
        result.append('通过参考　各试弹小节能按谱速连续弹稳 3 遍，节拍、旋律层次和落键都清楚，再从前一小节接入并连到下一小节（如有）。衔接同样稳定，就可以开始全曲连弹。')
        if len(self.score.bars)>3:
            m=selected[0][0]
            end=min(len(self.score.bars)-2,m+3);start=max(0,end-3)
            result.append(f'全曲复核　先连弹第 {bar(self.score.bars[start])}–{bar(self.score.bars[end])} 小节，听节拍能否保持、力度是否均匀，再通奏检查其余段落和耐力。')
        return result
