from pathlib import Path
from dataclasses import replace
from datetime import datetime
import argparse
import os
import queue
import shutil
import tempfile
import threading
from contextlib import contextmanager,ExitStack
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from scores import load_score,ROOT
from keyboard import limit,arrange
from engrave import quantize,write_pdf
from assess import book_sections,estimate
from sync_audio import match
from preview import write_mp3
from optical_review import review_score
from practice_review import ScanReviewNeeded
from playback import prepare
from player_window import PlayerWindow
from read_cache import ReadSession

@contextmanager
def working_files():
    with tempfile.TemporaryDirectory(prefix='pianowb-') as directory:
        job=Path(directory)
        try:
            yield job
        except ScanReviewNeeded:
            raise
        except Exception as exc:
            logs=list(job.glob('*.log'))
            if logs:
                try:
                    dest=Path(tempfile.mkdtemp(prefix='pianowb-diagnostics-'))
                    for log in logs:shutil.copyfile(log,dest/log.name)
                except OSError:raise exc
                raise ValueError(f'{exc}\n诊断日志：{dest}') from exc
            raise

def publish(files):
    # Prepare the whole set on the destination volume before exposing either file.
    try:
        with ExitStack() as cleanup:
            staged=[]
            for source,target in files:
                with tempfile.NamedTemporaryFile(dir=target.parent,prefix='.pianowb-',delete=False) as stage:
                    scratch=Path(stage.name)
                    cleanup.callback(scratch.unlink,missing_ok=True)
                    with source.open('rb') as data:shutil.copyfileobj(data,stage)
                staged.append((scratch,target))
            with ExitStack() as rollback:
                for scratch,target in staged:
                    # Windows rename refuses to replace an existing user's file.
                    scratch.rename(target)
                    rollback.callback(target.unlink,missing_ok=True)
                rollback.pop_all()
    except PermissionError as exc:
        raise ValueError(f'结果无法写入「{target.parent}」。请选择具有写权限的输出目录。') from exc

def score_without_countin(s):
    first=min(n.q for n in s.notes)
    if first<=0 or not any(q==first for q,_ in s.tempos):return s
    def shifted(rows):
        start=next(row for row in reversed(rows) if row[0]<=first)
        return [[0,*start[1:]],*[[q-first,*rest] for q,*rest in rows if q>first]]
    return replace(s,notes=[replace(n,q=n.q-first,e=n.e-first) for n in s.notes],
        bars=[q-first for q in s.bars if q>first],tempos=shifted(s.tempos),meters=shifted(s.meters),keys=shifted(s.keys),
        pedals=[[max(0,a-first),b-first] for a,b in s.pedals if b>first],accents=[q-first for q in s.accents if q>=first],
        warnings=[*s.warnings,'制谱从首音开始，已省去首音速度标记之前的无声预备拍。']).finish()

def process(mode,source,directory,left,right,mp3=None,apply_speed=False,bpm=None,update=lambda s:None,measures=None,meter='4/4',*,print_bpm=True,reads=None,on_annotated=None,recording='piano',keep_holds=True):
    source=Path(source).resolve();directory=Path(directory).resolve()
    if not source.is_file():raise ValueError('请选择存在的输入文件。')
    if mode=='扒谱':
        if source.suffix.lower()!='.mp3':raise ValueError('扒谱模式需要 MP3 录音。')
        from transcribe import transcribe
        from engrave import grids
        directory.mkdir(parents=True,exist_ok=True)
        with working_files() as tmp:
            s,summary=transcribe(source,tmp,bpm,meter,update,reads=reads,recording=recording,keep_holds=keep_holds,
                                 limits={h:value or limit('8','度',True) for h,value in [('L',left),('R',right)]})
            s.print_bpm=print_bpm
            update('正在排版双手五线谱与踏板记号…')
            out=tmp/'result.pdf'
            write_pdf(s,grids(s)[0],tmp,out)
            target=directory/f'{source.stem}_扒谱_{datetime.now():%Y%m%d_%H%M%S_%f}.pdf'
            publish([(out,target)])
            return target,summary+('\n谱首已标注四分音符 BPM。' if print_bpm else '\n谱首速度标记已隐藏。')
    if mode=='练习':
        from practice import write_practice
        with working_files() as tmp:
            return write_practice(source,measures,{'L':left,'R':right},tmp,update,reads=reads,on_annotated=on_annotated)
    midi=source.suffix.lower() in ('.mid','.midi')
    assessing=mode in ('评估','负荷峰值')
    if assessing and source.suffix.lower()!='.pdf':raise ValueError('评估模式需要 PDF 钢琴谱。')
    if mp3 and (not midi or not Path(mp3).is_file() or Path(mp3).suffix.lower()!='.mp3'):raise ValueError('原曲接口需要一份 MIDI 和一份存在的 MP3。')
    if mode=='速度检查' and not mp3:raise ValueError('请同时选择 MIDI 和原曲 MP3。')
    if mode not in ('速度检查','负荷峰值'):directory.mkdir(parents=True,exist_ok=True)
    sections=[]
    if assessing:
        if reads is None:sections=book_sections(source)
        else:
            if reads.sections is None:reads.sections=book_sections(source)
            sections=reads.sections
    if sections:
        import pymupdf
        summaries=[];reports=[]
        with working_files() as tmp,pymupdf.open(source) as book:
            for i,(title,first,last) in enumerate(sections):
                prefix=f'第 {i+1}/{len(sections)} 首「{title}」'
                fragment=tmp/f'piece-{i+1}.pdf'
                with pymupdf.open() as part:
                    part.insert_pdf(book,from_page=first-1,to_page=last-1)
                    part.save(fragment)
                # A reference opening tempo belongs only to the opening piece.
                # Each following piece reads its own printed tempo.
                _,detail=process(mode,fragment,tmp,left,right,bpm=bpm if i==0 else None,
                                 update=lambda message:update(prefix+'　'+message),
                                 reads=reads.section(first,last,title) if reads else None)
                lines=detail.splitlines()
                heading=f'{title}（原 PDF 第 {first}–{last} 页）'
                if mode=='评估':summaries.append(heading+'　'+next(line for line in lines if line.startswith('整体判断')))
                reports.append('\n'.join([heading,*lines[1:]]))
            if mode=='负荷峰值':return None,'\n\n'.join(reports)
            body='\n'.join([source.stem,f'分曲难度评估　共 {len(sections)} 首',*summaries,'','\n\n'.join(reports)])
            file=tmp/'collection.txt';file.write_text(body,encoding='utf-8-sig')
            target=directory/f'{source.stem}_分曲评估_{datetime.now():%Y%m%d_%H%M%S_%f}.txt'
            publish([(file,target)])
        return target,body
    with working_files() as tmp:
        update('正在读取音符与速度标记…');initial=load_score(source,tmp,update,reads=reads);messages=[]
        s,review=review_score(source,initial,tmp,{'L':left,'R':right},update,reads=reads)
        if bpm is not None:
            if not 10<=bpm<=400:raise ValueError('参考速度请填写 10 至 400 之间的 BPM。')
            first=min(n.q for n in s.notes) if midi else 0
            start=next(v for q,v in reversed(s.tempos) if q<=first)
            ratio=bpm/start;s.tempos=[[q,t*ratio] for q,t in s.tempos];s.tempo_known=True
            s.warnings=[w for w in s.warnings if '默认按 120 BPM' not in w and '先使用 120 BPM' not in w]
            s.warnings.append(f'起始速度由用户指定为 {bpm:g} BPM，后续速度比例保留。')
        if mp3:
            update('正在比对 MIDI 和原曲的音高、起音与局部速度…');sync=match(s,mp3);messages.append(sync['message'])
            if mode=='速度检查':return None,messages[0]
            if apply_speed and sync['reliable'] and abs(sync['speed']-1)>=.012:
                s.tempos=[[q,b*sync['speed']] for q,b in s.tempos];messages.append('已将可信的速度比例用于本次改编。')
            else:messages.append('本次保留 MIDI 的速度图。')
        if mode=='改编':
            update('正在匹配手型、分配旋律与调整和声…')
            if s.origin.startswith('Audiveris'):
                import pymupdf
                from glissando import transfer_slides
                from practice import scan_layout
                folder=tmp if s is initial else tmp/'review'
                try:
                    with pymupdf.open(source) as original:
                        from headmap import strip_marks
                        strip_marks(original)
                        printed=scan_layout(original,folder,s,reads).score
                    transfer_slides(s,printed)
                except (ValueError,KeyError):
                    s.warnings.append('部分印刷符号未能与识谱坐标对齐，仅采用已配对的滑奏记号。')
            if midi:s=score_without_countin(s)
            s,parts=quantize(s);s,edits=arrange(s,{'L':left,'R':right})
            changes='；'.join(f'{k} {v}' for k,v in edits.items() if v)
            messages.append('改编结果　'+(changes or '原有音符可在当前跨度内分配给双手。'))
            update('正在排版双手谱与踏板记号…');out=tmp/'result.pdf';write_pdf(s,parts,tmp,out,{'L':left,'R':right})
            update('正在按改编谱的速度、力度和踏板生成钢琴试听…')
            write_mp3(s,out.with_suffix('.mp3'))
        elif assessing:
            update('正在逐手检查起音、持键、换位与难点…')
            if mode=='负荷峰值':return None,estimate(s,{'L':left,'R':right},review,peaks_only=True)
            body=estimate(s,{'L':left,'R':right},review);out=tmp/'result.txt';out.write_text(body,encoding='utf-8-sig');messages.append(body)
        else:raise ValueError('模式无效。')
        name=f'{source.stem}_{mode}_{datetime.now():%Y%m%d_%H%M%S_%f}'+out.suffix
        target=directory/name;files=[(out,target)]
        if mode=='改编':
            audio=target.with_suffix('.mp3')
            files.append((out.with_suffix('.mp3'),audio))
            messages.append(f'钢琴试听 MP3　{audio}')
        publish(files)
        if mode=='改编':messages.extend([f'输入文件　{source.name}',*s.warnings])
        return target,'\n'.join(messages)

from paper_style import BODY, LATIN, SHEET, TITLE

class Window:
    def __init__(self,root):
        from studio import Studio,theme,FIELDS
        self.root=root;root.title('琴谱工房')
        app_icon = Path(__file__).with_name('PianoWorkbench.ico')
        if os.name == 'nt' and app_icon.is_file():
            root.iconbitmap(default=str(app_icon))
            root.iconbitmap(str(app_icon))
        width,height=root.winfo_screenwidth(),root.winfo_screenheight()
        root.geometry(f'{min(1020,width-60)}x{min(760,height-100)}')
        root.minsize(min(780,width-40),min(595,height-85))
        theme(root)
        self.mode=tk.StringVar(value='改编');self.file=tk.StringVar();self.mp3=tk.StringVar();self.directory=tk.StringVar()
        self.split=tk.BooleanVar();self.apply=tk.BooleanVar();self.bpm=tk.StringVar()
        self.print_bpm=tk.BooleanVar(value=True)
        self.measures=tk.StringVar();self.meter=tk.StringVar(value='4/4')
        self.left=tk.StringVar();self.right=tk.StringVar();self.lunit=tk.StringVar(value='度');self.runit=tk.StringVar(value='度')
        self.status=tk.StringVar(value='就绪');self.output=None;self.busy=False;self.events=queue.Queue()
        self.player=None;self.player_key=None;self.last_arrangement=None;self.last_transcription=None
        self.read_session=ReadSession()
        self.preview_view='只看乐谱'
        self.play_on_open=False
        from score_desk import compose
        self.options=tk.Toplevel(root)
        self.options.withdraw();self.options.title('文件与详细设置')
        self.options.transient(root);self.options.protocol('WM_DELETE_WINDOW',self.options.withdraw)
        body=ttk.Frame(self.options,padding=16);body.pack(fill='both',expand=True);body.columnconfigure(1,weight=1)
        def row(r,title,var,action):
            label=ttk.Label(body,text=title);label.grid(row=r,column=0,sticky='w',padx=(0,12),pady=5)
            box=ttk.Entry(body,textvariable=var);box.grid(row=r,column=1,sticky='ew',padx=(0,7))
            btn=ttk.Button(body,text='选择…',command=action);btn.grid(row=r,column=2,sticky='ew')
            return label,box,btn
        self.inputrow=row(2,'输入文件',self.file,self.select);self.aud=row(3,'原曲 MP3',self.mp3,self.select_audio)
        self.outrow=row(4,'输出目录',self.directory,self.select_output)
        self.practicebar=ttk.Frame(body);self.practicebar.grid(row=3,columnspan=3,sticky='ew',pady=5)
        ttk.Label(self.practicebar,text='练习小节').pack(side='left',padx=(0,12))
        ttk.Entry(self.practicebar,textvariable=self.measures,width=22).pack(side='left')
        ttk.Label(self.practicebar,text='例如 2、5–8、12；弱起小节填 0').pack(side='left',padx=8)
        hands=ttk.LabelFrame(body,text='手的跨度',padding=(10,7));hands.grid(row=5,columnspan=3,sticky='ew',pady=9)
        self.hands=hands
        self.handlabel=ttk.Label(hands,text='双手');self.handlabel.grid(row=0,column=0,padx=5)
        def controls(c,var,unit):
            e=ttk.Entry(hands,textvariable=var,width=7);e.grid(row=0,column=c,padx=3)
            u=ttk.Combobox(hands,textvariable=unit,values=('度','半音','cm'),width=6,state='readonly');u.grid(row=0,column=c+1,padx=3);return e,u
        controls(1,self.left,self.lunit)
        self.rlabel=ttk.Label(hands,text='右手');self.rlabel.grid(row=0,column=3,padx=(19,4))
        self.rentry,self.rcombo=controls(4,self.right,self.runit)
        ttk.Checkbutton(hands,text='分别设置左右手',variable=self.split,command=self.refresh).grid(row=0,column=6,padx=12)
        self.hint=ttk.Label(hands);self.hint.grid(row=1,columnspan=7,sticky='w',pady=(5,0))
        line=ttk.Frame(body);line.grid(row=6,columnspan=3,sticky='ew',pady=(0,5))
        self.speedrow=line
        self.bpmlabel=ttk.Label(line);self.bpmlabel.pack(side='left')
        ttk.Entry(line,width=8,textvariable=self.bpm).pack(side='left',padx=8)
        self.applycheck=ttk.Checkbutton(line,text='改编时采用可信的原曲速度校正',variable=self.apply);self.applycheck.pack(side='left',padx=9)
        self.meterbox=ttk.Frame(line)
        self.recording=tk.StringVar(value='纯钢琴（推荐）');self.keep_holds=tk.BooleanVar(value=True)
        self.transbar=ttk.Frame(body);self.transbar.grid(row=3,columnspan=3,sticky='w',pady=5)
        ttk.Label(self.transbar,text='录音类型').pack(side='left',padx=(0,12))
        ttk.Combobox(self.transbar,textvariable=self.recording,values=('纯钢琴（推荐）','器乐合奏／弦乐／电吉他'),state='readonly',width=22).pack(side='left')
        self.holdcheck=ttk.Checkbutton(self.transbar,text='钢琴独立长音按录音保留',variable=self.keep_holds)
        self.holdcheck.pack(side='left',padx=8)
        self.recording.trace_add('write',lambda *_:self.refresh())
        ttk.Label(self.meterbox,text='拍号').pack(side='left')
        ttk.Combobox(self.meterbox,textvariable=self.meter,values=('4/4','3/4','2/4','6/8'),state='readonly',width=5).pack(side='left',padx=6)
        ttk.Checkbutton(self.meterbox,text='在谱首写入 BPM',variable=self.print_bpm).pack(side='left',padx=8)
        self.artist=tk.StringVar()
        self.artist.trace_add('write',lambda *_:self.refresh() if hasattr(self,'shell') else None)
        ttk.Label(body,text='作者／艺人').grid(row=7,column=0,sticky='w')
        ttk.Entry(body,textvariable=self.artist).grid(row=7,column=1,sticky='ew')
        ttk.Button(body,text='完成',command=self.options.withdraw).grid(row=7,column=2,sticky='e')
        self.next_action=None
        from line_nav import Navigation
        self.nav=Navigation(root,lambda:self.studio.show_home(),lambda:self.studio.show_library())
        self.shell=compose(self,root)
        self.file.trace_add('write',lambda *x:self.input_changed());self.refresh();root.after(120,self.poll)
        self.studio=Studio(self,self.shell)
        self.studio.defaults={k:getattr(self,k).get() for k in FIELDS}
        root.protocol('WM_DELETE_WINDOW',self.close)
    def refresh(self):
        mode=self.mode.get();split=self.split.get();audio=mode=='改编' and Path(self.file.get()).suffix.lower() in ('.mid','.midi')
        from score_desk import QUESTIONS
        self.settings_title.configure(text=mode+'设置');self.question.configure(text=QUESTIONS[mode])
        for frame in (self.quick_input,self.quick_bars,self.quick_hand):frame.pack_forget()
        if mode=='扒谱':self.quick_input.pack(fill='x')
        if mode=='练习':self.quick_bars.pack(fill='x')
        if mode!='扒谱' or not self.recording.get().startswith('纯钢琴'):self.quick_hand.pack(fill='x')
        self.quick_right.configure(state='normal' if split else 'disabled')
        self.quick_hand_label.configure(text='左手跨度' if split else '双手跨度')
        self.quick_unit.configure(state='readonly' if split else 'disabled')
        for widget in self.right_span_widgets:
            if split:widget.grid()
            else:widget.grid_remove()
        name=Path(self.file.get()).stem[:22] or '我的曲目'
        self.title.configure(text=name,font=LATIN if name.isascii() else TITLE)
        self.byline.configure(text=self.artist.get().strip() or {'.pdf':'钢琴谱','.mp3':'录音','.mid':'MIDI','.midi':'MIDI'}.get(Path(self.file.get()).suffix.lower(),''))
        if self.next_action and (self.next_action[0]!=mode or self.busy):self.advance.pack_forget()
        elif self.next_action:self.advance.pack(side='bottom',fill='x',pady=4)
        suffix=Path(self.file.get()).suffix.lower()
        allowed={'.mp3':('扒谱',),'.mid':('改编',),'.midi':('改编',),'.pdf':('改编','评估','练习')}.get(suffix)
        from line_nav import STAGES
        self.rail.allowed=() if self.busy else (allowed or STAGES)
        self.rail.paint()
        self.handlabel.configure(text='左手' if split else '双手');self.rentry.configure(state='normal' if split else 'disabled');self.rcombo.configure(state='readonly' if split else 'disabled')
        practice=mode=='练习'
        transcribing=mode=='扒谱'
        self.bpmlabel.configure(text='四分音符 BPM（留空自动）' if transcribing else '参考起始 BPM（可选）')
        self.inputrow[0].configure(text='录音 MP3' if transcribing else '输入文件')
        for widget in (*self.aud,*self.outrow,self.speedrow):
            if practice:widget.grid_remove()
            else:widget.grid()
        if transcribing:
            self.transbar.grid()
            self.holdcheck.configure(state='normal' if self.recording.get().startswith('纯钢琴') else 'disabled')
            if self.recording.get().startswith('纯钢琴'):self.hands.grid_remove()
            else:self.hands.grid()
            for widget in self.aud:widget.grid_remove()
            self.applycheck.pack_forget();self.meterbox.pack(side='left');self.compare.pack_forget()
        else:
            self.transbar.grid_remove()
            self.hands.grid();self.meterbox.pack_forget()
            if not self.applycheck.winfo_manager():self.applycheck.pack(side='left',padx=9)
        if practice:
            self.practicebar.grid();self.compare.pack_forget()
        else:
            self.practicebar.grid_remove()
            if mode=='改编' and not self.compare.winfo_manager():self.compare.pack(fill='x',pady=3)
        if mode=='评估':
            self.compare.pack_forget();self.peaks.pack(fill='x',pady=3)
            self.peaks.configure(state='normal' if self.file.get().strip() and not self.busy else 'disabled')
        else:self.peaks.pack_forget()
        self.listen.configure(state='normal' if self.file.get().strip() and not self.busy else 'disabled')
        if mode in ('改编','评估'):
            self.waterfall.pack(side='left',after=self.listen,padx=(4,0))
            self.waterfall.configure(state=self.listen.cget('state'))
        else:self.waterfall.pack_forget()
        self.hint.configure(text=('留空按八度。' if mode!='评估' else '留空则不判断个人跨度限制。')+'  八度 = 12 半音；度数按自然音阶从下方音起算。')
        self.run.configure(text={'改编':'生成 PDF 和 MP3','评估':'生成难度报告','练习':'标注指法并覆盖原 PDF','扒谱':'从 MP3 生成钢琴谱 PDF'}[mode],state='disabled' if self.busy else 'normal')
        for w in (*self.aud[1:],self.applycheck,self.compare):w.configure(state='normal' if audio and not self.busy else 'disabled')
        if not audio:
            for w in self.aud:w.grid_remove()
            self.applycheck.pack_forget()
            self.compare.pack_forget()
        self.inputrow[1].configure(state='disabled' if self.busy else 'normal')
        self.inputrow[2].configure(state='disabled' if self.busy else 'normal')

    def clear_result(self):
        self.next_action=None;self.advance.pack_forget()
        self.report_switch.pack_forget()
        self.output=None;self.openbtn.state(['disabled'])
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.configure(state='disabled')

    def input_changed(self):
        if self.player:self.player.close()
        self.clear_result();self.refresh()
        self.paper.load(self.file.get(),self.mode.get());self.book.select(self.paper)

    def next_stage(self):
        if self.busy or not self.next_action:return
        _,mode,path=self.next_action
        self.mode.set(mode);self.file.set(str(path))
        self.bpm.set('')
        self.status.set('已接入上一阶段的谱面')
        self.studio.save()
    def select(self):
        ext={'改编':'*.mid *.midi *.pdf','扒谱':'*.mp3'}.get(self.mode.get(),'*.pdf')
        p=filedialog.askopenfilename(filetypes=[('录音 MP3' if ext=='*.mp3' else '琴谱文件',ext)])
        if p:
            self.studio.save()
            self.studio.origin=p
            self.file.set(p)
    def select_audio(self):
        p=filedialog.askopenfilename(filetypes=[('原曲 MP3','*.mp3')])
        if p:self.mp3.set(p)
    def select_output(self):
        p=filedialog.askdirectory()
        if p:self.directory.set(p)
    def start(self,mode):
        if self.busy:return
        preview=mode=='预览'
        if preview:mode=self.mode.get()
        try:
            src=self.file.get().strip()
            if not src:raise ValueError('请先选择输入文件。')
            default_span=mode not in ('评估','负荷峰值')
            no_span=mode=='速度检查' or (mode=='扒谱' and self.recording.get().startswith('纯钢琴'))
            ls,rs=(None,None) if no_span else (limit(self.left.get(),self.lunit.get(),default_span),limit(self.right.get() if self.split.get() else self.left.get(),self.runit.get() if self.split.get() else self.lunit.get(),default_span))
            audio=self.mp3.get().strip() if mode in ('改编','速度检查') and Path(src).suffix.lower() in ('.mid','.midi') else None
            bars=self.measures.get().strip()
            meter=self.meter.get() if mode=='扒谱' else '4/4'
            print_bpm=self.print_bpm.get() if mode=='扒谱' else True
            recording='band' if mode=='扒谱' and not self.recording.get().startswith('纯钢琴') else 'piano'
            keep_holds=self.keep_holds.get() if mode=='扒谱' and recording=='piano' else True
            if mode=='练习' and not bars and not preview:raise ValueError('请填写练习小节。')
            args=(mode,src,self.directory.get().strip() or str(Path(src).parent),ls,rs,audio,self.apply.get(),float(self.bpm.get()) if mode!='练习' and self.bpm.get().strip() else None)
            def stamp(path):
                f=Path(path).resolve()
                st=f.stat()
                return str(f),st.st_size,st.st_mtime_ns
            if not Path(src).is_file():raise ValueError('请选择存在的输入文件。')
            settings=(mode,ls,rs,stamp(audio) if audio else None,args[-2:],bars if mode=='练习' else '',meter,print_bpm,recording,keep_holds)
        except (OSError,ValueError) as e:messagebox.showerror('输入',str(e));return
        def progress(msg):self.events.put(('status',msg))
        def current_input():
            previous=self.read_session.token
            reads=self.read_session.select(src)
            if self.read_session.token is not previous:
                self.last_arrangement=self.last_transcription=None
                self.events.put(('source_changed',None))
            return reads,(self.read_session.token,self.read_session.digest,*settings)
        if preview:
            self.busy=True;self.refresh();progress('正在准备同步预览…')
            def build_preview():
                session=None
                try:
                    reads,key=current_input()
                    if self.player_key==key:
                        self.events.put(('raise_player',key))
                        return
                    session=tempfile.TemporaryDirectory(prefix='pianowb-player-')
                    folder=Path(session.name)
                    pdf=Path(src)
                    audio_file=None
                    if mode=='改编':
                        pair=self.last_arrangement
                        if pair and pair[0]==key and all(p.is_file() for p in pair[1:3]) and tuple(stamp(p) for p in pair[1:3])==pair[3]:
                            _,pdf,audio_file,_=pair
                        else:
                            pdf,_=process(mode,src,folder,ls,rs,audio,args[-2],args[-1],progress,reads=reads)
                            audio_file=pdf.with_suffix('.mp3')
                    elif mode=='扒谱':
                        saved=self.last_transcription
                        if saved and saved[0]==key and saved[1].is_file() and stamp(saved[1])==saved[2]:pdf=saved[1]
                        else:pdf,_=process(mode,src,folder,ls,rs,bpm=args[-1],meter=meter,update=progress,print_bpm=print_bpm,reads=reads,recording=recording,keep_holds=keep_holds)
                    elif pdf.suffix.lower()!='.pdf':raise ValueError('评估和练习预览需要 PDF 琴谱。')
                    data=prepare(mode,pdf,folder,{'L':ls,'R':rs},progress,measures=bars,
                                 bpm=args[-1] if mode=='评估' else None,exported=audio_file,
                                 reads=reads if mode in ('评估','练习') else None)
                    data.title=Path(src).stem
                    self.events.put(('player',(key,data,session)))
                except Exception as e:
                    if session:session.cleanup()
                    self.events.put(('error',str(e)))
            threading.Thread(target=build_preview,daemon=True).start()
            return
        self.busy=True
        self.studio.save()
        if mode!='负荷峰值':
            self.output=None;self.openbtn.configure(text='打开结果');self.openbtn.state(['disabled'])
        self.refresh()
        def worker():
            try:
                reads,key=current_input()
                result=process(*args,update=progress,measures=bars,meter=meter,print_bpm=print_bpm,
                               reads=reads,on_annotated=self.read_session.annotated,recording=recording,keep_holds=keep_holds)
                if mode=='改编':
                    pdf=result[0]
                    audio_file=pdf.with_suffix('.mp3')
                    self.last_arrangement=key,pdf,audio_file,(stamp(pdf),stamp(audio_file))
                elif mode=='扒谱':self.last_transcription=key,result[0],stamp(result[0])
                self.events.put((mode,result,recording))
            except ScanReviewNeeded as e:self.events.put(('review',(Path(src).resolve(),str(e))))
            except Exception as e:self.events.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()
    def poll(self):
        from score_desk import sync_transport
        if self.shell.winfo_ismapped():sync_transport(self)
        while not self.events.empty():
            tag,value,*context=self.events.get()
            if tag=='status':self.status.set(value);continue
            if tag=='source_changed':
                if self.player:self.player.close()
                self.output=None;self.openbtn.state(['disabled'])
                continue
            self.busy=False;self.refresh()
            if tag=='raise_player':
                if self.player and self.player_key==value:
                    self.player.set_view(self.preview_view)
                    self.player.win.deiconify();self.player.win.lift()
                    if self.play_on_open and not self.player.running:self.player.toggle()
                    self.play_on_open=False
                    self.status.set('同步预览已就绪')
                else:self.status.set('预览已关闭')
                continue
            if tag=='player':
                key,data,session=value
                def release(session=session):
                    session.cleanup()
                    self.player=None;self.player_key=None
                try:
                    if self.player:self.player.close()
                    self.player=PlayerWindow(self.root,data,release)
                    self.player.set_view(self.preview_view)
                    self.player_key=key
                    if self.play_on_open:self.player.toggle()
                    self.play_on_open=False
                    self.status.set('同步预览已就绪')
                    continue
                except Exception as exc:
                    release()
                    tag,value='error',str(exc)
            if tag=='负荷峰值':
                win=tk.Toplevel(self.root);win.title('双手负荷与起音峰值');win.geometry('710x430')
                box=tk.Text(win,wrap='word',padx=14,pady=12,font=BODY,bg=SHEET)
                scroll=ttk.Scrollbar(win,orient='vertical',command=box.yview);box.configure(yscrollcommand=scroll.set)
                scroll.pack(side='right',fill='y');box.pack(fill='both',expand=True)
                box.insert('end',value[1]);box.configure(state='disabled')
                self.status.set('负荷峰值已显示');continue
            if tag=='error':self.status.set('处理失败');value=str(value)
            elif tag=='review':
                self.output,value=value;self.status.set('所选小节待核谱')
                self.openbtn.configure(text='打开原谱');self.openbtn.state(['!disabled'])
            else:
                self.output,value=value;self.status.set('完成'+('　'+self.output.name if self.output else ''))
                if self.output:self.openbtn.state(['!disabled'])
                if tag in ('扒谱','改编','评估'):
                    following=('改编' if tag=='扒谱' and context and context[0]=='band'
                               else '练习' if tag=='评估' else '评估')
                    self.next_action=(tag,following,self.file.get() if tag=='评估' else self.output)
                    self.advance.configure(text='继续'+following+' →')
                    self.refresh()
                    self.studio.save()
            if tag in ('改编','扒谱','练习') and self.output and self.output.suffix.lower()=='.pdf':
                self.paper.load(self.output,tag);self.book.select(self.paper)
            else:self.book.select(1)
            self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('end',value);self.text.configure(state='disabled')
            self.report_switch.pack(side='bottom',anchor='w',pady=3)
        self.root.after(120,self.poll)
    def close(self):
        if self.busy:messagebox.showinfo('处理中','请等待当前操作完成后关闭窗口。')
        else:
            if self.player:self.player.close()
            self.studio.save()
            self.read_session.clear()
            self.root.destroy()

if __name__=='__main__':
    import sys
    if len(sys.argv)==1:
        root=tk.Tk();Window(root);root.mainloop()
    else:
        p=argparse.ArgumentParser();p.add_argument('mode',choices=['arrange','assess','peaks','check','practice','transcribe']);p.add_argument('source');p.add_argument('--output');p.add_argument('--mp3');p.add_argument('--apply-speed',action='store_true');p.add_argument('--bpm',type=float);p.add_argument('--measures');p.add_argument('--meter',choices=['4/4','3/4','2/4','6/8'],default='4/4')
        p.add_argument('--recording',choices=['piano','band'],default='piano')
        p.add_argument('--keep-holds',action=argparse.BooleanOptionalAction,default=True)
        p.add_argument('--print-bpm',action=argparse.BooleanOptionalAction,default=None,help='扒谱时在 PDF 谱首写入四分音符速度（默认开启）')
        for h in ['left','right']:p.add_argument('--'+h,default='');p.add_argument('--'+h+'-unit',choices=['cm','度','半音'],default='度')
        a=p.parse_args();m={'arrange':'改编','assess':'评估','peaks':'负荷峰值','check':'速度检查','practice':'练习','transcribe':'扒谱'}[a.mode]
        if m!='扒谱' and a.print_bpm is not None:p.error('--print-bpm / --no-print-bpm 仅用于扒谱模式')
        default_span=m not in ('评估','负荷峰值')
        target,msg=process(m,a.source,a.output or Path(a.source).resolve().parent,limit(a.left,a.left_unit,default_span),limit(a.right,a.right_unit,default_span),a.mp3,a.apply_speed,a.bpm,print,a.measures,a.meter,print_bpm=a.print_bpm is not False,recording=a.recording,keep_holds=a.keep_holds)
        print(msg);print(target if target else '')
