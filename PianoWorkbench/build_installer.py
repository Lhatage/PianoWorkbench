"""Build the x64 per-user installer with the Windows Installer SDK in CPython 3.12."""
import argparse
import importlib.metadata as metadata
import json
import msilib as msi
from msilib import schema, sequence
from pathlib import Path
import sys
import uuid
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parent
VERSION = '1.7.1'
NS = uuid.UUID('b7d0ab3b-c077-45cd-90f7-1db5eeaac801')

def guid(name):
    return '{' + str(uuid.uuid5(NS, name)).upper() + '}'

def tree(source, dest, excluded=()):
    for file in sorted(source.rglob('*')):
        rel = file.relative_to(source)
        if file.is_file() and not set(rel.parts).intersection((*excluded, '__pycache__')) and file.suffix != '.pyc':
            yield (dest / rel).as_posix(), file

def dependencies(lily):
    base = Path(sys.base_prefix)
    for name in ['python.exe','pythonw.exe','python3.dll','python312.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt']:
        yield 'runtime/' + name, base / name
    for name in ['DLLs','Lib','tcl']:
        yield from tree(base / name, Path('runtime') / name, ('site-packages','idle_test','test','tests'))
    pending = ['music21','mido','scipy','PyMuPDF','imageio-ffmpeg','onnxruntime']
    done = set()
    while pending:
        dist = metadata.distribution(pending.pop())
        key = dist.metadata['Name'].lower().replace('_','-')
        if key in done:
            continue
        done.add(key)
        pending.extend(r.name for r in map(Requirement, dist.requires or []) if not r.marker or r.marker.evaluate())
        for rel in sorted(dist.files or ()):
            if '..' in rel.parts or '__pycache__' in rel.parts or rel.suffix == '.pyc':
                continue
            if key in ('scipy','numpy','matplotlib','networkx') and 'tests' in rel.parts:
                continue
            if key == 'music21' and rel.parts[:2] == ('music21','corpus') and rel.suffix not in ('.py','.json'):
                continue
            source = Path(dist.locate_file(rel))
            if source.is_file():
                yield 'runtime/Lib/site-packages/' + rel.as_posix(), source
    yield from tree(ROOT / 'engines', Path('engines'), ('lilypond',))
    yield from tree(lily, Path('engines/lilypond'))

def cabinet(files, cache, number, start):
    rows = []
    items = []
    for i, (dest, file) in enumerate(sorted(dict(files).items()), start + 1):
        fid = f'F{i:05}'
        rows.append([i, fid, dest, file.stat().st_size])
        items.append((str(file.resolve()), fid))
    path = cache / f'data{number}.cab'
    print(f'Compressing {len(rows)} files -> {path.name}', flush=True)
    msi.FCICreate(str(path), items)
    return rows

def build(cache, output):
    engine = json.loads((cache / 'files.json').read_text())
    files = [(f.name, f) for f in ROOT.glob('*.py') if f.name != Path(__file__).name]
    files += [('Guide.md',ROOT / '使用说明.md'), ('Launch.cmd',ROOT / 'Launch.cmd')]
    files += [('ZhihuGuide.md',ROOT / '知乎接入与部署.md')]
    icon_name = 'PianoWorkbench.ico'
    icon = ROOT / icon_name
    files.append((icon_name, icon))
    files.extend(tree(ROOT / 'library', Path('library')))
    files.extend(tree(ROOT / 'zhihu_static', Path('zhihu_static')))
    files.extend(tree(ROOT / 'audio', Path('audio')))
    files.extend(tree(ROOT/'transcription_model',Path('transcription_model')))
    application = cabinet(files, cache, 2, len(engine))
    rows = engine + application
    db = msi.init_database(str(output), schema, 'PianoWorkbench Zhihu', guid(VERSION), VERSION, 'PianoWorkbench')
    for table in sequence.tables:
        data = [row for row in getattr(sequence,table) if row[0] not in ('ExitDialog','FatalError','UserExit')]
        if table=='InstallExecuteSequence':
            data=[(action,cond,1510 if action=='RemoveExistingProducts' else seq) for action,cond,seq in data]
        msi.add_data(db,table,data)
    # Keep this edition independent of the locally customized 1.7.0 install.
    upgrade_code = guid('product/zhihu')
    msi.add_data(db,'Property',[('UpgradeCode',upgrade_code), ('ARPNOMODIFY','1'),('SecureCustomProperties','PREVIOUSVERSIONS')])
    msi.add_data(db,'Upgrade',[(upgrade_code,None,VERSION,None,1,None,'PREVIOUSVERSIONS')])
    msi.add_data(db,'Feature',[('Main',None,'PianoWorkbench',None,1,1,'APPDIR',0)])
    dirs = {'':'APPDIR'}
    # Keep each release in its own directory. During MSI costing a native
    # library from the outgoing release must not suppress a new component.
    directory = [('TARGETDIR',None,'SourceDir'),('LocalAppDataFolder','TARGETDIR','.'),('Apps','LocalAppDataFolder','Programs'),
                 ('ProductRoot','Apps','PIANOWB|PianoWorkbench'),('APPDIR','ProductRoot','REL'+VERSION.replace('.','')+'|'+VERSION),
                 ('ProgramMenuFolder','TARGETDIR','.'),('DesktopFolder','TARGETDIR','.')]
    components = {}
    file_rows = []
    for i, fid, dest, size in rows:
        p = Path(dest)
        parent = ''
        for piece in p.parts[:-1]:
            sub = (parent + '/' + piece).lstrip('/')
            if sub not in dirs:
                did = f'D{len(dirs):05}'
                directory.append((did,dirs[parent],did+'|'+piece))
                dirs[sub] = did
            parent = sub
        did = dirs[parent]
        if did not in components:
            components[did] = ('C'+did, guid('component/'+VERSION+'/'+parent),did,256,None,fid)
        file_rows.append((fid,'C'+did,fid+'.BIN|'+p.name,size,None,None,512,i))
    msi.add_data(db,'Directory',directory)
    msi.add_data(db,'Component',list(components.values()))
    msi.add_data(db,'FeatureComponents',[('Main',c[0]) for c in components.values()])
    msi.add_data(db,'File',file_rows)
    shortcut=('PWB171|PianoWorkbench 1.7.1','CAPPDIR','[APPDIR]runtime\\pythonw.exe',
              '-E -s -B "[APPDIR]app.py"','PianoWorkbench Zhihu',None,icon_name,0,1,'APPDIR')
    msi.add_data(db,'Icon',[(icon_name,msi.Binary(str(icon)))])
    msi.add_data(db,'Property',[('ARPPRODUCTICON',icon_name)])
    msi.add_data(db,'Shortcut',[('Workbench','ProgramMenuFolder',*shortcut),('DesktopWorkbench','DesktopFolder',*shortcut)])
    for i, group in enumerate((engine, application),1):
        name = f'data{i}.cab'
        msi.add_data(db,'Media',[(i,group[-1][0],None,'#'+name,None,None)])
        msi.add_stream(db,name,str(cache / name))
    db.Commit()
    print(output, flush=True)

if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--cache', type=Path, required=True)
    cli.add_argument('--lilypond', type=Path)
    cli.add_argument('--output', type=Path)
    args = cli.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    if args.lilypond:
        if not (args.lilypond / 'bin/lilypond.exe').is_file():
            cli.error('Invalid LilyPond installation')
        rows = cabinet(dependencies(args.lilypond), args.cache, 1, 0)
        (args.cache / 'files.json').write_text(json.dumps(rows))
    if args.output:
        build(args.cache, args.output.resolve())
