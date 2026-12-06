"""Common symbolic score, MIDI import, and offline optical score import."""
from bisect import bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass, asdict, field, replace
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import shutil
import zipfile
import xml.etree.ElementTree as ET
import mido
import pymupdf as fitz
from glissando import Glissando,valid_slides,xml_slides

ROOT = Path(__file__).resolve().parent
PPQ = 480

def pedal_intervals(pedals,end=None):
    """Merge overlapping depressions. Adjacent intervals keep their intervening lift."""
    intervals=[]
    for a,b in sorted(pedals):
        a=max(0,a)
        if end is not None:b=min(b,end)
        if b<=a:continue
        if intervals and a<intervals[-1][1]:intervals[-1][1]=max(b,intervals[-1][1])
        else:intervals.append([a,b])
    return intervals

@dataclass
class Note:
    q: int
    e: int
    p: int
    v: int = 76
    h: str = ''
    role: str = 'piano'
    track: str = ''

@dataclass
class Score:
    notes: list
    tempos: list = field(default_factory=lambda:[[0,120.]])
    meters: list = field(default_factory=lambda:[[0,4,4]])
    keys: list = field(default_factory=lambda:[[0,'C']])
    bars: list = field(default_factory=list)
    pedals: list = field(default_factory=list)
    title: str = ''
    origin: str = ''
    tempo_known: bool = True
    warnings: list = field(default_factory=list)
    accents: list = field(default_factory=list)
    glissandi: list = field(default_factory=list)
    # Transcriptions can explicitly show / hide their exact BPM. Older scores
    # retain the ordinary rounded metronome marks for known tempo changes.
    print_bpm: bool | None = None

    def finish(self):
        if not self.notes:raise ValueError('没有识别到可用的有音高音符。')
        for n in self.notes:
            if not 0<=n.p<=127 or n.q<0 or n.e<=n.q:raise ValueError('音符数据无效。')
        self.notes.sort(key=lambda n:(n.q,n.p))
        self.glissandi=valid_slides(self.notes,self.glissandi)
        for name,default in [('tempos',[0,120.]),('meters',[0,4,4]),('keys',[0,'C'])]:
            values={int(p[0]):list(p) for p in [default,*getattr(self,name)]}
            setattr(self,name,[values[k] for k in sorted(values)])
        if any(not 0<x[1]<2000 for x in self.tempos):raise ValueError('速度标记超出范围。')
        if any(n<1 or d<1 for _,n,d in self.meters):raise ValueError('拍号无效。')
        end=max(n.e for n in self.notes)
        bars=sorted(set([0,*self.bars]))
        while bars[-1]<end:
            q=bars[-1];i=bisect_right([x[0] for x in self.meters],q)-1
            _,n,d=self.meters[i];b=q+max(1,round(PPQ*4*n/d))
            if i+1<len(self.meters):b=min(b,self.meters[i+1][0])
            bars.append(b)
        self.bars=bars
        return self

    def seconds(self,q):
        total=0.
        for i,(a,bpm) in enumerate(self.tempos):
            if q<=a:break
            b=min(q,self.tempos[i+1][0]) if i+1<len(self.tempos) else q
            total+=(b-a)*60/(PPQ*bpm)
        return total

    def dump(self):return json.dumps(asdict(self),ensure_ascii=False,separators=(',',':')).encode()

def from_json(raw):
    d=json.loads(raw);d['notes']=[Note(**x) for x in d['notes']]
    d['glissandi']=[Glissando(**x) for x in d.get('glissandi',[])]
    return Score(**d).finish()

def midi_score(path):
    m=mido.MidiFile(path)
    if m.type==2 or m.ticks_per_beat<=0:raise ValueError('请选择共享拍点时间轴的 MIDI 0 或 MIDI 1 文件。')
    tick=lambda t:round(t*PPQ/m.ticks_per_beat)
    s=Score([],title=path.stem,origin='MIDI',tempo_known=False);notes=[];ped=[]
    for ti,tr in enumerate(m.tracks):
        name=tr.name or f'Track {ti+1}'
        h='R' if re.search(r'right|右手|\bRH\b|\bpiano\W+r\b',name,re.I) else 'L' if re.search(r'left|左手|\bLH\b|\bpiano\W+l\b',name,re.I) else ''
        t=0;held=defaultdict(deque);prog=defaultdict(int);down={}
        for x in tr:
            t+=x.time;q=tick(t)
            if x.type=='set_tempo':s.tempos.append([q,mido.tempo2bpm(x.tempo)]);s.tempo_known=True
            elif x.type=='time_signature':s.meters.append([q,x.numerator,x.denominator])
            elif x.type=='key_signature':s.keys.append([q,x.key])
            elif x.type=='program_change':prog[x.channel]=x.program
            elif x.type=='note_on' and x.channel==9 and x.velocity>=64 and x.note in (35,36,38,40,49,57):
                s.accents.append(q)
            elif x.type in ('note_on','note_off') and x.channel!=9:
                k=(x.channel,x.note)
                if x.type=='note_on' and x.velocity:
                    gm=prog[x.channel]
                    role='lead' if re.search(r'melod|旋律|vocal|solo violin',name,re.I) else 'strings' if 40<=gm<=51 else 'piano' if gm<8 else 'ensemble'
                    held[k].append((q,x.velocity,role))
                elif held[k]:
                    a,v,role=held[k].popleft();notes.append(Note(a,max(a+1,q),x.note,v,h,role,name))
            elif x.type=='control_change' and x.channel!=9 and x.control==64:
                if x.value>=64:down.setdefault(x.channel,q)
                elif x.channel in down:ped.append((down.pop(x.channel),q))
        for (ch,p),seq in held.items():
            for a,v,r in seq:notes.append(Note(a,max(a+1,tick(t)),p,v,h,r,name))
        ped.extend((a,tick(t)) for a in down.values())
    s.notes=notes;s.accents=sorted(set(s.accents));s.pedals=sorted([a,b] for a,b in set(ped) if b>a)
    if not s.tempo_known:s.warnings.append('MIDI 未写速度，按 MIDI 约定先使用 120 BPM。')
    return s.finish()

def xml_root(path):
    raw=path.read_bytes()
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            container=ET.fromstring(z.read('META-INF/container.xml'))
            target=next(x.attrib['full-path'] for x in container.iter() if x.tag.split('}')[-1]=='rootfile')
            raw=z.read(target)
    return ET.fromstring(raw)

def glissando_hands(root):
    """Keep the playing voice of a marked slide when its endpoint changes staff."""
    moved = 0
    for part in root.findall('part'):
        if not any(s.text=='2' for s in part.findall('measure/attributes/staves')):
            continue
        home=defaultdict(set)
        for note in part.iter('note'):
            if note.find('pitch') is not None and not any(note.findall('notations/'+tag) for tag in ('glissando','slide')):
                home[note.findtext('voice')].add(note.findtext('staff'))
        starts = {}
        for note in part.iter('note'):
            voice = note.findtext('voice')
            staff = note.find('staff')
            if not voice or staff is None:continue
            for mark in [*note.findall('notations/glissando'),*note.findall('notations/slide')]:
                key = (mark.tag,voice,mark.get('number','1'))
                if mark.get('type')=='stop':
                    old = starts.pop(key,None)
                    if old is not None and old!=staff.text and home[voice]=={old}:
                        staff.text=old;moved+=1
                elif mark.get('type')=='start':
                    starts[key]=staff.text
    return moved

def xml_score(path):
    from music21 import converter,stream,chord,tempo,meter,key
    root=xml_root(path)
    # Map performed measures back to printed MusicXML numbers, including repeats.
    numbered={m.get('number'):j for j,m in enumerate(root.find('part').findall('measure'))}
    crossed=glissando_hands(root)
    # Some exporters only put numeric tempo on <sound>. Make it an explicit
    # direction at the same location for the symbolic parser, including repeats.
    for measure in root.findall('.//part/measure'):
        for element in list(measure):
            sound=element if element.tag=='sound' else element.find('sound') if element.tag=='direction' else None
            if sound is None or not sound.get('tempo') or element.find('.//metronome') is not None:continue
            direction=element
            if element is sound:
                direction=ET.Element('direction')
                measure.insert(list(measure).index(sound),direction)
                measure.remove(sound);direction.append(sound)
            dt=ET.Element('direction-type');direction.insert(0,dt)
            metro=ET.SubElement(dt,'metronome')
            ET.SubElement(metro,'beat-unit').text='quarter'
            ET.SubElement(metro,'per-minute').text=sound.get('tempo')
    tree=converter.parseData(ET.tostring(root,encoding='utf-8'),format='musicxml')
    try:
        if tree.recurse().getElementsByClass('Repeat'):tree=tree.expandRepeats()
    except Exception:pass
    s=Score([],title=path.stem,origin='MusicXML',tempo_known=False)
    order=[]
    for i,part in enumerate(tree.parts):
        h=('R' if i%2==0 else 'L') if len(tree.parts)>=2 else ''
        held={}
        for measure in part.getElementsByClass(stream.Measure):
            base=round(float(measure.offset)*PPQ)
            if i==0:
                s.bars.append(base)
                name=str(measure.measureNumberWithSuffix())
                idx=numbered.get(name,numbered.get(str(measure.number),len(order)))
                order.append((idx,base))
            for el in measure.recurse():
                q=base+round(float(el.getOffsetInHierarchy(measure))*PPQ)
                if isinstance(el,tempo.MetronomeMark) and el.getQuarterBPM() and not el.numberImplicit:
                    s.tempos.append([q,float(el.getQuarterBPM())])
                    if q==0:s.tempo_known=True
                elif isinstance(el,meter.TimeSignature):s.meters.append([q,el.numerator,el.denominator])
                elif isinstance(el,key.KeySignature):
                    fifths=['Cb','Gb','Db','Ab','Eb','Bb','F','C','G','D','A','E','B','F#','C#']
                    s.keys.append([q,fifths[max(0,min(14,7+el.sharps))]])
                elif getattr(el,'isNote',False) or isinstance(el,chord.Chord):
                    dur=round(float(el.duration.quarterLength)*PPQ)
                    if dur<=0:continue
                    for tone in (el.notes if isinstance(el,chord.Chord) else [el]):
                        p=int(tone.pitch.midi);tie=tone.tie.type if tone.tie else ''
                        if tie in ('continue','stop') and p in held and abs(held[p].e-q)<=1:
                            held[p].e=q+dur
                            if tie=='stop':held.pop(p)
                        else:
                            n=Note(q,q+dur,p,int(el.volume.velocity or 76),h);s.notes.append(n)
                            if tie in ('start','continue'):held[p]=n
                            else:held.pop(p,None)
    if crossed:s.warnings.append(f'谱中有 {crossed} 个跨谱表滑奏终点，已按滑奏起始声部归手。')
    s.glissandi=xml_slides(root,order,PPQ)
    return s.finish()

def read_movements(files):
    movements=[xml_score(p) for p in files]
    first=movements[0]
    for following in movements[1:]:
        offset=first.bars[-1]
        for n in following.notes:
            n.q+=offset;n.e+=offset
        first.notes.extend(following.notes)
        first.glissandi.extend(replace(g,q=g.q+offset,end=g.end+offset) for g in following.glissandi)
        for name in ('meters','keys','tempos','bars'):
            data=getattr(following,name)
            if name=='tempos' and not following.tempo_known:data=[m for m in data if m[0]]
            getattr(first,name).extend(([x[0]+offset,*x[1:]] for x in data) if name!='bars' else (x+offset for x in data))
        first.finish()
    if len(files)>1:first.warnings.append(f'识谱器导出了 {len(files)} 段，已按原编号顺序拼接。')
    return first

def optical_score(path,job,page_count,update,*,review=False,review_dpi=None,reads=None):
    def read():
        return _optical_score(path,job,page_count,update,review,review_dpi)
    if reads is None:return read()
    return reads.score(('optical',review,review_dpi),job,update,read)

def _optical_score(path,job,page_count,update,review,review_dpi):
    exe=ROOT/'engines/omr/Audiveris/Audiveris.exe'
    if not exe.exists():raise ValueError('未找到本地 Audiveris 识谱组件，请修复安装。')
    config=job/'settings'
    languages=config/'AudiverisLtd/audiveris/config/tessdata';languages.mkdir(parents=True,exist_ok=True)
    from tempo_reader import LANG,staff
    shutil.copyfile(LANG/'eng.traineddata',languages/'eng.traineddata')
    env=dict(os.environ,APPDATA=str(config),LOCALAPPDATA=str(config),TESSDATA_PREFIX=str(languages),TMPDIR=str(job),TEMP=str(job),TMP=str(job))
    source=job/'input-score.pdf'
    from headmap import strip_marks
    with fitz.open(path) as pdf:
        if strip_marks(pdf):pdf.save(source,deflate=True)
        else:shutil.copyfile(path,source)
        max_side=max(max(pg.rect.width,pg.rect.height) for pg in pdf)
        system=next((hit for i in range(min(4,len(pdf))) if (hit:=staff(pdf[i]))),None)
    # Give the note head and the staff lines enough pixels relative to each
    # other. A fixed page DPI treats pocket scores and large print differently.
    max_dpi=max(96,min(450,round(6000*72/max_side)))
    dpi=min(max_dpi,max(180,round(25*72/system[2]))) if system else min(max_dpi,360)
    if review:
        original=dpi
        # An unusually large page can cap the first read at 96 dpi.
        # The check needs a genuinely different raster even at that cap.
        dpi=max(72,round(original*.73))
        if type(review) is int and abs(dpi-review)<.10*review:
            dpi=original
        if review_dpi is not None:
            dpi=max(72,min(max_dpi,review_dpi))
    reasons=[]
    for attempt in ((1,) if review else (1,2)):
        out=job/f'omr-{attempt}';out.mkdir(exist_ok=True)
        if attempt==2:
            update('首次识谱未取得完整乐谱，正在以灰度页面重试…')
            source=job/'normalized.pdf'
            with fitz.open(job/'input-score.pdf') as pdf, fitz.open() as raster:
                for pg in pdf:
                    scale=min(4,4000/max(pg.rect.width,pg.rect.height))
                    pix=pg.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False)
                    raster.new_page(width=pg.rect.width,height=pg.rect.height).insert_image(pg.rect,pixmap=pix)
                raster.save(source,deflate=True)
        resolution=dpi if attempt==1 else min(max_dpi,max(150,round(dpi*.75)))
        run=subprocess.run([str(exe),'-batch','-transcribe','-export','-constant',
            f'org.audiveris.omr.image.ImageLoading.pdfResolution={resolution}',
            '-output',str(out),'--',str(source)],cwd=job,env=env,capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        log=(run.stdout+run.stderr).decode('utf8','replace')
        (job/f'audiveris-{attempt}.log').write_text(log,encoding='utf8')
        files=list(out.rglob('*.mxl')) or list(out.rglob('*.musicxml'))
        def order(p):return [int(k) if k.isdigit() else k for k in re.split(r'(\d+)',p.stem)]
        try:
            if run.returncode or not files:raise ValueError(f'识谱进程返回 {run.returncode}，得到 {len(files)} 段乐谱')
            pages=0
            for f in files:
                part=xml_root(f).find('part')
                if part is not None:
                    measures=part.findall('measure')
                    pages+=bool(measures)+sum(m.find("print[@new-page='yes']") is not None for m in measures[1:])
            if pages<page_count:
                raise ValueError(f'仅有 {pages}/{page_count} 页可核对；请单独移除封面、空白页或检查漏识页')
            s=read_movements(sorted(files,key=order))
            s.title=path.stem;s.origin=f'Audiveris 光学识谱，输入 {page_count} 页（{resolution} dpi）'
            s.warnings.append('光学识谱可能误读分手、八度线和延音线。请对照原谱复核疑似超限位置。')
            errors=[line for line in log.splitlines() if any(w in line.lower() for w in ('abnormal','not valid','invalid sheet','no timeoffset','no time offset'))]
            if errors:s.warnings.append(f'识谱器报告了 {len(errors)} 条异常节奏或页面提示。')
            return s
        except (ValueError,KeyError,ET.ParseError,zipfile.BadZipFile) as exc:
            reasons.append(str(exc))
        except Exception as exc:
            # music21 uses different exception types for malformed OMR output.
            if not type(exc).__module__.startswith('music21'):raise
            reasons.append(str(exc))
    raise ValueError('未取得完整乐谱。'+reasons[-1][:250])

def page_digest(page):
    scale=min(2,2600/max(page.rect.width,page.rect.height))
    pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False)
    digest=hashlib.sha256(f'{page.rect}|{pix.width}x{pix.height}|'.encode('ascii'))
    digest.update(pix.samples_mv)
    return digest.hexdigest()

def checked_page_digest(pdf,index,reads=None):
    if reads is None:return page_digest(pdf[index])
    if index not in reads.page_digests:reads.page_digests[index]=page_digest(pdf[index])
    return reads.page_digests[index]

def library_key(pdf,path,reads=None):
    library=ROOT/'library'
    with path.open('rb') as stream:key=hashlib.file_digest(stream,'sha256').hexdigest()
    direct=library/(key+'.json')
    if direct.is_file():return key,'PDF 与本地排版底稿指纹完全一致'
    manifest=library/'pages.json'
    if not manifest.exists() or not len(pdf):return
    candidates=json.loads(manifest.read_bytes()).get(checked_page_digest(pdf,0,reads),[])
    for item in candidates:
        if len(item['pages'])==len(pdf) and all(checked_page_digest(pdf,i,reads)==item['pages'][i] for i in range(1,len(pdf))):
            return item['score'],'逐页核对谱面图像，与本地排版底稿一致'

def library_score(pdf,path,reads=None):
    match=library_key(pdf,path,reads)
    if match:
        key,origin=match
        s=from_json((ROOT/'library'/(key+'.json')).read_bytes());s.origin=origin;return s

def load_score(path,temp,update=lambda s:None,*,reads=None):
    if reads is None:return _load_score(path,temp,update)
    return reads.score('input',Path(temp),update,lambda:_load_score(path,temp,update,reads))

def _load_score(path,temp,update,reads=None):
    path=Path(path)
    if path.suffix.lower() in ('.mid','.midi'):return midi_score(path)
    if path.suffix.lower()!='.pdf':raise ValueError('请选择 MIDI 或 PDF 文件。')
    try:document=fitz.open(path)
    except (RuntimeError,ValueError) as exc:raise ValueError('PDF 文件损坏或格式无效，无法打开。') from exc
    with document as pdf:
        if pdf.needs_pass:raise ValueError('请先解锁 PDF。')
        from headmap import strip_marks
        if strip_marks(pdf):
            path=Path(temp)/'practice-base.pdf'
            pdf.save(path,deflate=True)
        names=pdf.embfile_names()
        if 'piano-workbench.json' in names:
            try:
                valid='piano-workbench-pages.json' not in names or json.loads(pdf.embfile_get('piano-workbench-pages.json'))==[checked_page_digest(pdf,i,reads) for i in range(len(pdf))]
                if valid:
                    s=from_json(pdf.embfile_get('piano-workbench.json'));s.origin='PDF 内嵌音符';return s
            except (ValueError,TypeError,KeyError,RuntimeError):pass
        page_count=len(pdf)
        known=library_score(pdf,path,reads)
        if known:return known
        from tempo_reader import opening_tempo
        update('正在核对首行五线谱上方的速度与拍值…')
        try:mark=opening_tempo(pdf);ocr_error=''
        except (OSError,RuntimeError) as exc:mark=None;ocr_error=f'速度图像识别未完成：{exc}'
    update(f'正在离线识谱，共 {page_count} 页。复杂谱面可能需要几分钟。')
    s=optical_score(path,Path(temp).resolve(),page_count,update)
    if mark:
        s.tempos[0]=[0,mark.quarter];s.tempo_known=True
        s.warnings.append(f'第 {mark.page} 页起始速度标记为「{mark.label}」，折合四分音符 {mark.quarter:g} BPM。')
    elif ocr_error:s.warnings.append(ocr_error)
    if not s.tempo_known:s.warnings.append('未能从谱面确认速度，默认按 120 BPM 估算；可填入原谱速度后重算。')
    return s
