"""Build the portable Windows executable and a clean, self-contained source snapshot."""
import argparse
import hashlib
import importlib.metadata as metadata
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
VERSION = '1.4.1'
NAME = 'MidwayOverlay'
BASE = f'{NAME}-v{VERSION}'
BUILD = HERE/'.build'/'bundle'
OUT = HERE/'release'/('v'+VERSION)
RUNTIME = ('main.py','onboarding.py','overlay_ui.py','display_layout.py','model.py','souvenirs.py','screen.py','shop_highlight.py',
           'roundocr.py','shopocr.py','round-ocr.ps1','gsi.py','obs_source.py','obs.html','data.json',
           'branding/midway.png','branding/midway.ico','diagnostics.py','diagnosis_ui.py',
           'shortcuts.py','shortcut_ui.py','quickcheck.py',
           'tests/fixtures/shop.png','tests/native-backstage-header.png','tests/fixtures/offer-hover.png',
           'tests/fixtures/phase-backstage.png','tests/fixtures/phase-countdown.png','tests/fixtures/phase-star.png')
SOURCE = ('README.md','.gitignore','使用说明.md','requirements.txt','requirements-build.txt','build_release.py',
          'obs_install.py','Dota-GSI.cmd','setup-gsi.cmd','launch.cmd',
          'branding/midway.svg','branding/build-icon.cjs','packaging/version.txt',
          'packaging/快速开始.txt','packaging/第三方说明.txt','RELEASE_NOTES.md',
          'docs/welcome.png','docs/watch.png','docs/heroes.png','docs/display.png',
          'tests/check_display.py','tests/check_onboarding.py','tests/check_overlay.py','tests/check_obs.py','tests/check_diagnostics.py',
          'tests/check_souvenirs.py','tests/check_backstage.py','tests/check_shopocr.py',
          'tests/fixtures/offer-components.png','tests/fixtures/offer-limited.png','tests/fixtures/held-720.png',
          'tests/check_shortcuts.py','docs/shortcuts.png',
          'tests/native-act-finale-header.png','docs/diagnostics.png','docs/shop-names.png',
          'tests/native-shop-act-finale.png','tests/native-shop-initial.png',
          'tests/native-shop-next-backstage.png','tests/native-shop-reroll.png')

def plain_png(data):
    """Keep original image pixels and colour profile. Strip the embedded authoring history."""
    assert data[:8]==b'\x89PNG\r\n\x1a\n'
    out=bytearray(data[:8])
    p=8
    while p<len(data):
        n=struct.unpack_from('>I',data,p)[0]
        kind=data[p+4:p+8]
        end=p+n+12
        if end>len(data):
            raise ValueError('Invalid PNG')
        if kind not in (b'tEXt',b'iTXt',b'zTXt',b'eXIf',b'tIME'):
            out+=data[p:end]
        p=end
        if kind==b'IEND':
            return bytes(out)
    raise ValueError('Missing end of PNG')

def snapshot(dest,full=True):
    assets=sorted(p.relative_to(HERE).as_posix() for p in (HERE/'assets').glob('*.png')
                  if re.fullmatch(r'(hero|item)_[a-zA-Z0-9_]+\.png',p.name))
    if not assets or len(assets)!=len(list((HERE/'assets').glob('*.png'))):
        raise ValueError('Check the game icon manifest')
    for rel in (*RUNTIME,*assets,*(SOURCE if full else ())):
        src=HERE/rel
        if not src.resolve().is_relative_to(HERE) or not src.is_file():
            raise ValueError('Missing source file: '+rel)
        dst=dest/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        blob=src.read_bytes()
        dst.write_bytes(plain_png(blob) if rel.endswith('.png') else blob)
    return len(assets)

def freeze():
    if os.name!='nt' or struct.calcsize('P')!=8:
        raise SystemExit('Build on Windows x64 with 64-bit Python.')
    BUILD.mkdir(parents=True,exist_ok=True)
    freeze_dir=Path(tempfile.mkdtemp(prefix='compile-',dir=BUILD)).resolve()
    source=freeze_dir/'app'
    print('Bundling',snapshot(source,False),'game icons',flush=True)
    cmd=[sys.executable,'-m','PyInstaller','--noconfirm','--noupx','--onefile','--windowed',
         '--name',NAME,'--icon',str(source/'branding/midway.ico'),'--version-file',str(HERE/'packaging/version.txt'),
         '--workpath',str(freeze_dir/'obj'),'--specpath',str(freeze_dir/'spec'),'--distpath',str(BUILD/'bin')]
    for folder in ('assets','branding','tests'):
        cmd.extend(['--add-data',str(source/folder)+':'+folder])
    for filename in ('data.json','obs.html','round-ocr.ps1'):
        cmd.extend(['--add-data',str(source/filename)+':.'])
    subprocess.run([*cmd,str(source/'main.py')],cwd=source,check=True)

def notices(dest):
    directory=dest/'licenses'
    directory.mkdir(exist_ok=True)
    for dep in ('Pillow','numpy','PyInstaller'):
        d=metadata.distribution(dep)
        entries=[f for f in d.files if '/licenses/' in str(f) and d.locate_file(f).is_file()]
        if not entries:
            raise RuntimeError('No notices for '+dep)
        with (directory/(dep+'.txt')).open('w',encoding='utf-8') as out:
            out.write(f'{dep} {d.version}\n')
            for f in entries:
                out.write('\n--- '+str(f).split('/licenses/')[-1]+' ---\n\n')
                out.write(d.locate_file(f).read_text(encoding='utf8',errors='replace')+'\n')
    shutil.copyfile(Path(sys.base_prefix)/'LICENSE.txt',directory/'Python.txt')
    tk=next((Path(sys.base_prefix)/'tcl').glob('tk*/license.terms'))
    shutil.copyfile(tk,directory/'Tcl-Tk.txt')

def zip_folder(root,output):
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=8) as z:
        for f in sorted(root.rglob('*')):
            if f.is_file():
                z.write(f,(Path(NAME)/f.relative_to(root)).as_posix())
    with zipfile.ZipFile(output) as z:
        if z.testzip() is not None:
            raise RuntimeError('Archive verification failed')

def package():
    exe=BUILD/'bin'/f'{NAME}.exe'
    if not exe.is_file(): raise SystemExit('Build the executable first')
    if OUT.exists() and any(OUT.iterdir()):
        raise SystemExit('Output directory is not empty. Keep the previous release and choose a new --output folder.')
    OUT.mkdir(parents=True,exist_ok=True)
    src,win=OUT/NAME,OUT/'Windows'
    win.mkdir()
    snapshot(src)
    shutil.copyfile(exe,win/exe.name)
    for rel in ('obs.html','使用说明.md','packaging/快速开始.txt','packaging/第三方说明.txt'):
        shutil.copyfile(HERE/rel,win/Path(rel).name)
    notices(win)
    archives=[]
    for folder,suffix in ((win,'Windows-x64'),(src,'Source')):
        target=OUT/(BASE+'-'+suffix+'.zip')
        zip_folder(folder,target)
        archives.append(target)
        print(target.name,target.stat().st_size,flush=True)
    sums=[hashlib.sha256(f.read_bytes()).hexdigest()+'  '+f.name for f in archives]
    (OUT/'SHA256SUMS.txt').write_text('\n'.join(sums)+'\n',encoding='ascii')
    shutil.copyfile(HERE/'RELEASE_NOTES.md',OUT/'RELEASE_NOTES.md')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path)
    phases=parser.add_mutually_exclusive_group()
    phases.add_argument('--freeze-only',action='store_true')
    phases.add_argument('--package-only',action='store_true')
    opts=parser.parse_args()
    if opts.output: OUT=opts.output.resolve()
    if not opts.package_only:freeze()
    if not opts.freeze_only:package()
