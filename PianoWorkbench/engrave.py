from bisect import bisect_left,bisect_right
from collections import defaultdict
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import json,os,shutil,subprocess
import pymupdf as fitz
from scores import PPQ,ROOT,page_digest
from headmap import with_anchors,collect_anchors

def grids(score):
    times=sorted({x for n in score.notes for x in (n.q,n.e)})
    parts={};legal=set(score.bars)
    for a,b in zip(score.bars,score.bars[1:]):
        for t in range(a,b,PPQ):
            end=min(b,t+PPQ);vals=times[bisect_left(times,t):bisect_left(times,end)]
            def error(div):
                unit=PPQ/div
                return sum(min(abs((x-t)/unit-round((x-t)/unit))*unit,45) for x in vals)/max(1,len(vals))+.75*div+1.7*(div%3==0)
            div=min((2,3,4,6,8,12,16),key=error)
            parts[t]=(end,div);legal.update(range(t,end,PPQ//div));legal.add(end)
    return parts,sorted(legal)

def quantize(score):
    # Exporters sometimes include the same recording pre-roll in both notes
    # and all later key changes. Recover bar one only when both agree.
    changes=[q for q,_ in score.keys if q>0]
    if score.origin=='MIDI' and len(score.meters)==1 and changes:
        barlen=PPQ*4*score.meters[0][1]//score.meters[0][2]
        phase=sorted(q%barlen for q in changes)[len(changes)//2]
        first=min(n.q for n in score.notes)
        if 0<phase<PPQ//2 and abs(first-phase)<PPQ*.06 and all(abs(q%barlen-phase)<PPQ*.05 for q in changes):
            shift=min(phase,first)
            score=replace(score,notes=[replace(n,q=n.q-shift,e=n.e-shift) for n in score.notes],bars=[],
                tempos=[[max(0,q-shift),v] for q,v in score.tempos],keys=[[max(0,q-shift),v] for q,v in score.keys],
                accents=[max(0,q-shift) for q in score.accents],
                pedals=[[max(0,a-shift),b-shift] for a,b in score.pedals if b>shift],
                warnings=[*score.warnings,f'按首音与转调位置对齐谱面，省去录音片头 {score.seconds(shift):.2f} 秒。']).finish()
    parts,grid=grids(score)
    def snap(q):
        i=bisect_left(grid,q);return min(grid[max(i-1,0):i+1],key=lambda t:abs(t-q))
    end=grid[-1];notes=[]
    for n in score.notes:
        a=snap(n.q)
        if a>=end:a=grid[-2]
        b=max(grid[bisect_right(grid,a)],snap(n.e))
        notes.append(replace(n,q=a,e=b))
    last=max(n.e for n in notes);bars=score.bars
    if score.origin=='MIDI':bars=bars[:bisect_left(bars,last)+1]
    slides=[replace(g,q=snap(g.q),end=snap(g.end)) for g in score.glissandi]
    return replace(score,notes=notes,bars=bars,glissandi=slides,accents=sorted({snap(q) for q in score.accents}),pedals=[[snap(a),snap(b)] for a,b in score.pedals if snap(b)>snap(a)]).finish(),parts

def lily():
    bundled=ROOT/'engines/lilypond/bin/lilypond.exe'
    if bundled.is_file():return str(bundled)
    programs=Path.home()/'AppData/Local/Programs/PianoWorkbench'
    installed=sorted(programs.glob('*/engines/lilypond/bin/lilypond.exe'),key=lambda f:f.stat().st_mtime,reverse=True)
    options=[os.environ.get('LILYPOND_BIN'),shutil.which('lilypond'),*installed,Path.home()/'Documents/deepseek-harness/default-workspace/bili-transcribe/lp/lilypond-2.26.0/bin/lilypond.exe']
    for p in options:
        if p and Path(p).is_file():return str(p)
    raise ValueError('未找到 LilyPond。请设置 LILYPOND_BIN 为 lilypond.exe 的完整路径。')

def quote(s):return '"'+str(s).replace('\\',' ').replace('"','’').replace('\n',' ')+'"'
def spell(p,sharp):
    names=('c cis d dis e f fis g gis a ais b' if sharp else 'c des d ees e f ges g aes a bes b').split()
    oct=p//12-4;return names[p%12]+"'"*max(oct,0)+','*max(-oct,0)
def keycode(name):
    minor=name.endswith('m');k=name.rstrip('m')
    return k[0].lower()+{'b':'es','#':'is','':''}.get(k[1:],'')+' '+('\\minor' if minor else '\\major')

def readable_duration(cur,length,base,dotted,barstart,barend,meter,rest=False):
    """Expose beat boundaries without changing any note's sounding duration.

    Strong-beat dotted rhythms remain dotted. Weak-position notes are tied
    across beats, and rests are grouped by beats. Compound meters use dotted
    quarter pulses, so ordinary 6/8 notation is not broken into 3/4.
    """
    num,den=meter
    compound=den==8 and num>=6 and num%3==0
    pulse=PPQ*3//2 if compound else PPQ*4//den
    relative=cur-barstart
    boundary=min(barend,barstart+(relative//pulse+1)*pulse)
    if relative%pulse and cur+length>boundary:return False
    if rest and cur+length>boundary and (relative or length!=barend-barstart):return False
    if dotted and not compound and relative%base:return False
    return True

def write_pdf(score,parts,temp,target,limits=None):
    total=score.bars[-1]
    tempo={}
    for q,bpm in score.tempos:
        if not q and (not score.tempo_known or score.print_bpm is False):continue
        if score.print_bpm is True and not float(bpm).is_integer():
            # LilyPond's numeric tempo syntax accepts integers; keep the decimal
            # in a metronome markup and the actual playback rate in the score.
            tempo[q]=r'\tempo \markup \concat { \note {4} #UP " = '+str(bpm)+'" }'
        else:tempo[q]=r'\tempo 4 = '+str(round(bpm))
    meter={q:(n,d) for q,n,d in score.meters};keys=dict(score.keys)
    # Meter or tempo changes inside a beat from imported MIDI are printed
    # at the nearest available score subdivision.
    points=sorted({*score.bars,*parts})
    def near(q):return min(points[max(0,bisect_left(points,q)-1):bisect_left(points,q)+1],key=lambda t:abs(t-q))
    tempo={near(q):v for q,v in tempo.items()};keys={near(q):v for q,v in keys.items()}
    def voice(h):
        ons=defaultdict(dict);offs=defaultdict(set)
        for n in score.notes:
            if n.h==h:ons[n.q][n.p]=n;offs[n.e].add(n.p)
        boundaries=sorted({*ons,*offs,*tempo,*keys,*meter,*score.bars,total})
        active={};tokens=[];trip=False;cur=0;bar=0;sharp=False
        # Limit ledger lines. Switching carries a reading cost so that one
        # ordinary leap does not produce two unnecessary clef changes.
        init='treble' if h=='R' else 'bass';states={init:(0,())}
        for q,group in sorted(ons.items()):
            nxt={}
            for state in ('bass','treble','octave'):
                lo,hi=(18,26) if state=='bass' else (30,38)
                steps=[7*(p//12-1)+(0,1,1,2,2,3,4,4,5,5,6,6)[p%12]-7*(state=='octave') for p in group]
                lines=max(max(0,(lo-p)//2,(p-hi)//2) for p in steps)
                nxt[state]=min((v+.51*lines**2+.3*(state!=init)+.5*(state=='octave')+(8 if 'bass' in (old,state) else 4)*(old!=state),
                    path+((q,old,state),) if old!=state else path) for old,(v,path) in states.items())
            states=nxt
        registers={q:(r'\ottava #0 ' if old=='octave' else '')+(r'\clef '+('bass' if new=='bass' else 'treble')+' ' if 'bass' in (old,new) else '')+(r'\ottava #1' if new=='octave' else '') for q,old,new in min(states.values())[1]}
        tripstarts=sorted(t for t,(_,div) in parts.items() if div%3==0)
        while cur<total:
            if cur==score.bars[bar+1]:bar+=1;tokens.append('|\n')
            if cur in meter:tokens.append('\\time %d/%d'%meter[cur])
            if cur==0 and pickup:tokens.append(pickup)
            if cur==score.bars[bar] and bar:
                if score.origin=='钢琴录音扒谱' and h=='R' and bar%4==0:
                    tokens.append(r'\break')
                _,num,den=score.meters[bisect_right([m[0] for m in score.meters],cur)-1]
                curr=score.bars[bar+1]-cur
                previous=cur-score.bars[bar-1]
                if curr*den!=4*PPQ*num or (bar>1 and previous!=curr):
                    frac=Fraction(curr,4*PPQ)
                    tokens.append(f'\\set Timing.measureLength = #(ly:make-moment {frac.numerator} {frac.denominator})')
            if cur in tempo and h=='R':tokens.append(tempo[cur])
            if cur in keys:
                k=keys[cur];tokens.append('\\key '+keycode(k));sharp=('#' in k or k in ('G','D','A','E','B','Em','Bm','F#m','C#m'))
            if cur in registers:tokens.append(registers[cur])
            barstart=score.bars[bar];beat=barstart+((cur-barstart)//PPQ)*PPQ
            if score.origin=='钢琴录音扒谱' and cur==beat and cur>barstart:
                tokens.append(r'\allowBreak')
            stop,div=parts[beat]
            if cur==beat and div%3==0:tokens.append('\\tuplet 3/2 {');trip=True
            for p in offs[cur]:active.pop(p,None)
            active.update(ons.get(cur,{}))
            lim=boundaries[bisect_right(boundaries,cur)]
            if trip:lim=min(lim,stop)
            else:
                idx=bisect_right(tripstarts,cur)
                if idx<len(tripstarts):lim=min(lim,tripstarts[idx])
            factor=Fraction(2,3) if trip else Fraction(1)
            vals=[]
            _,current_num,current_den=score.meters[bisect_right([m[0] for m in score.meters],cur)-1]
            checked=score.origin in ('钢琴录音扒谱','器乐合奏扒谱') and not trip
            for den in (1,2,4,8,16,32,64,128):
                for dot in (False,True):
                    d=Fraction(4*PPQ,den)*factor*(Fraction(3,2) if dot else 1)
                    if d.denominator==1 and d<=lim-cur and (checked or cur==beat or d<=stop-cur):
                        if checked and not readable_duration(cur,int(d),Fraction(4*PPQ,den),dot,
                                barstart,score.bars[bar+1],(current_num,current_den),not active):continue
                        vals.append((int(d),str(den)+('.' if dot else '')))
            if vals:
                length,mark=max(vals)
            else:
                # An irregular residual at a pickup, imported barline or tuplet.
                length=min(lim,stop)-cur
                mark='64*'+str(Fraction(length*64,4*PPQ)/factor)
            ps=sorted(active);tied={p for p in ps if active[p].e>cur+length}
            all_tied=bool(ps) and len(tied)==len(ps)
            names=[spell(p,sharp)+('~' if p in tied and not all_tied else '') for p in ps]
            token='r' if not names else names[0] if len(names)==1 else '<'+' '.join(names)+'>'
            tokens.append(token+mark+('~' if all_tied else ''));cur+=length
            if trip and cur==stop:tokens.append('}');trip=False
        return ' '.join(tokens)
    marks=defaultdict(list)
    for a,b in score.pedals:
        if 0<=a<b<=total:marks[a].append('\\sustainOn');marks[b].insert(0,'\\sustainOff')
    cuts=sorted({0,total,*marks,*score.bars});ped='\n'.join('s1*'+str(Fraction(b-a,4*PPQ))+' '+' '.join(marks[a]) for a,b in zip(cuts,cuts[1:]))+' <> '+' '.join(marks[total])
    # Declare pickup measure length when the source explicitly supplies one.
    pickup=''
    barlen=score.meters[0][1]*4*PPQ//score.meters[0][2]
    if score.bars[1]<barlen:pickup='\\partial 1*'+str(Fraction(score.bars[1],4*PPQ))+' '
    src=r'''\version "2.26.0"
#(set-default-paper-size "a4")
#(set-global-staff-size 16.5)
\header { title = \markup \override #'(font-name . "Microsoft YaHei") TITLE subtitle = \markup \override #'(font-name . "Microsoft YaHei") SUBTITLE tagline = ##f }
\paper {
  left-margin = 14\mm right-margin = 14\mm
  max-systems-per-page = 5
  system-system-spacing.padding = 4
  ragged-last-bottom = ##t
}
\score { \new PianoStaff <<
\new Staff { \numericTimeSignature \clef treble UPPER \bar "|." }
\new Staff { \numericTimeSignature \clef bass LOWER \bar "|." }
\new Dynamics { \set pedalSustainStyle = #'mixed PEDALS }
>> \layout {} }'''
    subtitle={'钢琴录音扒谱':'纯钢琴录音扒谱','器乐合奏扒谱':'器乐录音 · 钢琴独奏'}.get(score.origin,'双手钢琴改编')
    if limits:
        def span(lim):
            if lim.semitones==12:return '八度'
            return f'{lim.semitones} 半音' if lim.semitones is not None else f'{lim.cm:g} cm'
        left,right=span(limits['L']),span(limits['R'])
        subtitle+=' · '+('双手'+left if left==right else f'左手 {left} / 右手 {right}')
    src=src.replace('UPPER',voice('R')).replace('LOWER',voice('L')).replace('PEDALS',ped).replace('SUBTITLE',quote(subtitle)).replace('TITLE',quote(score.title))
    job=Path(temp).resolve()
    path=job/'layout.ly';path.write_text(with_anchors(src),encoding='utf8')
    env=dict(os.environ,TMP=str(job),TEMP=str(job),TMPDIR=str(job))
    options=dict(cwd=job,env=env,capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    command=[lily(),'-dno-point-and-click','-o','printed','layout.ly']
    run=subprocess.run(command,**options)
    first_log=(run.stdout+run.stderr).decode('utf8','replace')
    # The PS backend in LilyPond 2.26 can reopen an exclusively held Guile
    # temp file on Windows. Cairo writes PDF directly and preserves head links.
    if run.returncode and 'open-fdes' in first_log and ('ermission denied' in first_log or '(13)' in first_log):
        run=subprocess.run([command[0],'-dbackend=cairo',*command[1:]],**options)
    if run.returncode or not (job/'printed.pdf').is_file():
        log=(run.stdout+run.stderr).decode('utf8','replace')
        (job/'lilypond.log').write_text(first_log+'\n'+log if first_log!=log else log,encoding='utf8')
        lines=[s for s in log.splitlines() if any(w in s.lower() for w in ('permission denied','error:','error while','fatal','错误'))]
        raise ValueError('LilyPond 制谱失败。\n'+'\n'.join(lines[-3:])[:450])
    with fitz.open(Path(temp)/'printed.pdf') as pdf:
        heads=collect_anchors(pdf)
        from glissando import print_lines
        print_lines(pdf,heads,score.glissandi)
        pdf.embfile_add('piano-workbench-heads.json',json.dumps(heads,separators=(',',':')).encode())
        pdf.embfile_add('piano-workbench.json',score.dump(),desc='与本谱一致的可编辑音符和速度')
        pdf.embfile_add('piano-workbench-pages.json',json.dumps([page_digest(pg) for pg in pdf]).encode(),desc='排版页面核对')
        pdf.save(target,garbage=3,deflate=True)
