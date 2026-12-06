"""Capture notehead positions without changing the printed notation."""
import re
import pymupdf as fitz

PREFIX='https://pianowb.invalid/head/'
MARK='PianoWorkbench.practice.v1/'
HEAD_LAYOUT=r"""
\context {
  \Voice
  \override NoteHead.stencil =
    #(lambda (head)
       (let* ((ink (ly:note-head::print head))
              (x (ly:stencil-extent ink X))
              (y (ly:stencil-extent ink Y))
              (event (event-cause head))
              (pitch (ly:event-property event 'pitch))
              (when (grob::when head)))
         (if (and (ly:pitch? pitch) (ly:moment? when))
             (let ((uri (format #f "https://pianowb.invalid/head/~a/~a"
                                (round (* 1920 (ly:moment-main when)))
                                (+ 60 (ly:pitch-semitones pitch)))))
               (ly:stencil-add ink (ly:make-stencil (list 'url-link uri x y) x y)))
             ink)))
}
"""

def with_anchors(source):
    return re.sub(r'\\layout\s*\{',lambda m:m[0]+HEAD_LAYOUT,source)

def collect_anchors(pdf):
    positions=[]
    for page in pdf:
        for link in page.get_links():
            uri=link.get('uri','')
            if not uri.startswith(PREFIX):continue
            q,p=map(int,uri[len(PREFIX):].split('/'))
            rect=link['from']
            x,y=(rect.x0+rect.x1)*.5,(rect.y0+rect.y1)*.5
            positions.append([q,p,page.number,round(x,2),round(y,2)])
            page.delete_link(link)
    return positions

def strip_marks(pdf):
    previous=[]
    for page in pdf:
        for ann in list(page.annots() or []):
            info=ann.info
            if info.get('title')!='PianoWorkbench' or not info.get('subject','').startswith(MARK):continue
            fields=info['subject'][len(MARK):].split('/')
            if len(fields)!=5:continue
            bar,q,p,hand,f=fields
            try:record=int(bar),int(q),int(p),hand,int(f)
            except ValueError:continue
            previous.append((record,page.number,ann.xref))
            page.delete_annot(ann)
    return previous
