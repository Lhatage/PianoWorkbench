"""Display-only paper tint, type hierarchy, and native ttk control skins."""
from tkinter import font as tkfont
from PIL import Image, ImageDraw, ImageTk

DESK='#f2f1e9'
SHEET='#fbf9f0'
PAPER_ALT='#f6f4ea'
SAGE_SOFT='#e7efe9'
SAGE_TINT='#f0f5f0'
INK='#252b27'
MUTED='#55665d'
ACCENT='#245b46'
ACCENT_DARK='#184535'
ACCENT_SOFT='#6e9a83'
BORDER='#c3c7b9'
CARD_BORDER='#d8dcd0'
TRACK='#dbdfd2'
SERIF='PaperHeading'
BODY='PaperBody'
TITLE='PaperTitle'
LATIN='PaperLatin'
SMALL='PaperSmall'
MEDIUM='PaperMedium'
SECTION='PaperSection'
HERO='PaperHero'
SUBTLE='PaperSubtle'
BADGE='PaperBadge'

def typography(root):
    families={s.casefold():s for s in tkfont.families(root)}
    def choose(*options):
        return next((families[s.casefold()] for s in options if s.casefold() in families),options[-1])
    song=choose('Noto Serif SC','思源宋体','华文中宋','SimSun')
    medium_song=choose('Noto Serif SC SemiBold','Noto Serif SC Medium',song)
    sans=choose('Noto Sans SC','Microsoft YaHei UI','Segoe UI')
    sans_medium=choose('Noto Sans SC Medium',sans)
    numerals=choose('Segoe UI','Arial')
    latin=choose('Georgia','Times New Roman')
    specs={BODY:(sans,10), MEDIUM:(sans_medium,10), SMALL:(numerals,10),
           SUBTLE:(sans,9), BADGE:(sans_medium,8),
           SERIF:(medium_song,17),SECTION:(medium_song,15),TITLE:(medium_song,28),HERO:(medium_song,22),LATIN:(latin,35),
           'PaperCaption':(song,13),'PaperStage':(song,13),'PaperCurrentStage':(medium_song,13)}
    root.paper_fonts=[tkfont.Font(root=root,name=name,family=f,size=size)
                      for name,(f,size) in specs.items()]
    for name in ('TkDefaultFont','TkTextFont','TkMenuFont','TkHeadingFont'):
        tkfont.nametofont(name,root).configure(family=sans,size=10)

_color=bytes.fromhex(SHEET[1:])
_table=[max(0,v-round((255-component)*max(0,(v-180)/75))) for component in _color for v in range(256)]

def paper_image(master,pix):
    # The tint affects highlights only; black notation and dark annotations
    # retain their original RGB values. No PDF bytes are edited.
    bitmap=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
    return ImageTk.PhotoImage(bitmap.point(_table),master=master)

def skin_controls(root,style):
    # Paint scalable image elements while retaining ttk's input, focus,
    # dropdown, scrolling, keyboard and automation behavior.
    cache=[]
    root.paper_elements=cache
    dpi=max(.85,min(2.5,root.winfo_fpixels('1i')/96))
    def pixels(v):return max(1,round(v*dpi))
    def art(w,h,box,r,fill,edge=None,chevron=False,checked=False):
        ratio=4
        width,height=pixels(w),pixels(h)
        bitmap=Image.new('RGBA',(width*ratio,height*ratio))
        draw=ImageDraw.Draw(bitmap)
        def xy(coords):return tuple(round(v*dpi*ratio) for v in coords)
        if chevron:
            draw.line(xy((4,7,8,11,12,7)),fill=fill,width=max(3,round(1.4*dpi*ratio)),joint='curve')
        else:
            draw.rounded_rectangle(xy(box),radius=round(r*dpi*ratio),fill=fill,outline=edge,width=max(1,round(dpi*ratio)))
            if checked:
                draw.line(xy((4.5,9,7.5,12,13,5.5)),fill=SHEET,width=round(1.6*dpi*ratio),joint='curve')
        img=ImageTk.PhotoImage(bitmap.resize((width,height),Image.Resampling.LANCZOS),master=root)
        cache.append(img)
        return img
    def field(fill,edge):
        return art(24,24,(.5,.5,23.4,23.4),6,fill,edge)
    style.element_create('Paper.field','image',field(SHEET,BORDER),
                         ('disabled',field('#eeeee6','#d7dace')),
                         ('focus',field(SHEET,ACCENT)),('active',field(SHEET,'#9aab99')),
                         border=pixels(7),sticky='nsew')
    style.element_create('Paper.downarrow','image',art(18,18,(),0,ACCENT,chevron=True),
                         ('disabled',art(18,18,(),0,'#a9afa4',chevron=True)),sticky='e')
    style.layout('TCombobox',[('Paper.field',{'sticky':'nsew','children':[
        ('Paper.downarrow',{'side':'right','sticky':'e'}),
        ('Combobox.padding',{'sticky':'nsew','children':[('Combobox.textarea',{'sticky':'nsew'})]})]})])
    style.layout('TEntry',[('Paper.field',{'sticky':'nsew','children':[
        ('Entry.padding',{'sticky':'nsew','children':[('Entry.textarea',{'sticky':'nsew'})]})]})])
    for kind in ('TCombobox','TEntry'):
        style.configure(kind,padding=(1,0),fieldbackground=SHEET,foreground=INK)
        style.map(kind,fieldbackground=[('disabled','#eeeee6'),('readonly',SHEET)],
                  foreground=[('disabled','#757e72')],selectbackground=[('readonly',SHEET)],
                  selectforeground=[('readonly',INK)])
    for key,value in {'background':SHEET,'foreground':INK,'selectBackground':'#dce8d9',
                      'selectForeground':ACCENT,'relief':'flat','borderWidth':0,'font':BODY}.items():
        root.option_add('*TCombobox*Listbox.'+key,value)
    root.option_add('*TCombobox*Font',BODY)
    def check(fill,edge,checked=False):
        return art(22,18,(1,1,16,16),4,fill,edge,checked=checked)
    style.element_create('Paper.indicator','image',check(SHEET,'#99a394'),
                         ('disabled','selected',check('#a2b09f','#a2b09f',True)),
                         ('disabled',check('#eeeee6',BORDER)),
                         ('selected',check(ACCENT,ACCENT,True)),
                         ('active',check(SHEET,ACCENT)))
    style.layout('TCheckbutton',[('Checkbutton.padding',{'sticky':'nsew','children':[
        ('Paper.indicator',{'side':'left','sticky':'w'}),
        ('Checkbutton.focus',{'side':'left','sticky':'w','children':[('Checkbutton.label',{'sticky':'w'})]})]})])
    for orientation in ('Vertical','Horizontal'):
        vert=orientation=='Vertical'
        width,height=(14,26) if vert else (26,14)
        box=(4,2,10,24) if vert else (2,4,24,10)
        def thumb(color):return art(width,height,box,3,color)
        base='Paper'+orientation
        style.element_create(base+'.thumb','image',thumb('#9aa997'),
                             ('pressed',thumb(ACCENT)),('active',thumb('#62836b')),
                             border=pixels(6),sticky='nsew')
        style.element_create(base+'.trough','image',art(14,14,(0,0,14,14),0,DESK),
                             border=pixels(3),padding=0,sticky='nsew')
        style.layout(orientation+'.TScrollbar',[(base+'.trough',{'sticky':'nsew','children':[(base+'.thumb',{'sticky':'nsew'})]})])
    style.element_create('PaperScale.trough','image',art(24,22,(0,10,24,12),1,TRACK),
                         border=(pixels(4),0),sticky='ew')
    def knob(fill,edge):return art(20,22,(3,4,17,18),7,fill,edge)
    style.element_create('PaperScale.slider','image',knob(SHEET,ACCENT),
                         ('pressed',knob(ACCENT,ACCENT)),('focus',knob('#d2e2d5',ACCENT)),
                         ('active',knob('#d2e2d5',ACCENT)),sticky='')
    style.layout('Horizontal.TScale',[('PaperScale.trough',{'sticky':'ew','children':[
        ('PaperScale.slider',{'side':'left','sticky':''})]})])
