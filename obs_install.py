"""Install one transparent source into the existing DOTA2 scene, only while OBS is closed."""
from configparser import ConfigParser
from datetime import datetime
from pathlib import Path
import argparse
import ctypes
from ctypes import wintypes
import json
import os
import time
import uuid

from obs_source import PAGE,URL


NAME='迷乱奇境 · 小窗与商店高亮'
APP=Path(os.environ['APPDATA'])/'obs-studio'
STATE=Path(os.environ['LOCALAPPDATA'])/'MidwayOverlay'


def obs_running():
    class Entry(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('usage',wintypes.DWORD),('pid',wintypes.DWORD),
                  ('heap',ctypes.c_size_t),('module',wintypes.DWORD),('threads',wintypes.DWORD),
                  ('parent',wintypes.DWORD),('priority',wintypes.LONG),('flags',wintypes.DWORD),
                  ('name',wintypes.WCHAR*260)]
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    proc=Entry()
    proc.size=ctypes.sizeof(proc)
    for fn in (kernel.Process32FirstW,kernel.Process32NextW):
        fn.argtypes=[wintypes.HANDLE,ctypes.POINTER(Entry)]
    snap=kernel.CreateToolhelp32Snapshot(2,0)
    if snap in (None,ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.Process32FirstW(snap,ctypes.byref(proc)):
            raise ctypes.WinError(ctypes.get_last_error())
        while True:
            if proc.name.casefold() in ('obs64.exe','obs32.exe'):
                return True
            if not kernel.Process32NextW(snap,ctypes.byref(proc)):
                if ctypes.get_last_error()!=18:
                    raise ctypes.WinError(ctypes.get_last_error())
                return False
    finally:
        kernel.CloseHandle(snap)


def read_ini(path):
    config=ConfigParser(strict=False,interpolation=None)
    config.read(path,encoding='utf-8-sig')
    return config


def current_config():
    prefs=read_ini(APP/'global.ini')['Basic']
    collection=APP/'basic/scenes'/(prefs['SceneCollectionFile']+'.json')
    profile=read_ini(APP/'basic/profiles'/prefs['ProfileDir']/'basic.ini')['Video']
    return collection,(profile.getint('BaseCX'),profile.getint('BaseCY'))


def prepare(config,dimensions,scene_id=None,game_id=None):
    sources=config['sources']
    scene=next((s for s in sources if s['id']=='scene' and
                (s['uuid']==scene_id if scene_id else s['name']==config['current_scene'])),None)
    game=next((s for s in sources if s['id']=='game_capture' and
               (s['uuid']==game_id if game_id else s['name']=='DOTA2')),None)
    if not scene or not game or 'dota2' not in game['settings'].get('window','').lower():
        raise ValueError('找不到指定的 DOTA2 游戏采集，未修改场景。')
    settings=scene['settings']
    items=settings['items']
    pos=next((i for i,row in enumerate(items) if row.get('source_uuid')==game['uuid'] or
              (not row.get('source_uuid') and row['name']==game['name'])),None)
    if pos is None:
        raise ValueError('该场景已经不含 DOTA2，未修改场景。')
    identity=scene['uuid'],game['uuid']
    existing=next((s for s in sources if s['id']=='browser_source' and
                   (s['settings'].get('url','').rstrip('/')==URL or
                    s['settings'].get('local_file','').replace('\\','/').lower()==PAGE.as_posix().lower())),None)
    if existing and any(i.get('source_uuid')==existing['uuid'] or i['name']==existing['name'] for i in items):
        return identity,False
    if not existing:
        if any(s['name']==NAME for s in sources):
            raise ValueError('OBS 已有同名的其他来源，未覆盖。')
        width,height=dimensions
        existing=dict(name=NAME,uuid=str(uuid.uuid4()),id='browser_source',versioned_id='browser_source',
                      prev_ver=game.get('prev_ver',0),enabled=True,muted=True,mixers=0,volume=1.0,
                      flags=0,balance=.5,monitoring_type=0,hotkeys={},private_settings={},
                      settings=dict(is_local_file=True,local_file=PAGE.as_posix(),url=URL,width=width,height=height,
                                    shutdown=True,restart_when_active=True,reroute_audio=False,
                                    webpage_control_level=0,fps=30,fps_custom=False,
                                    css='body {background: transparent; margin: 0; overflow: hidden}'))
        sources.append(existing)
    next_id=max([settings.get('id_counter',0)]+[entry.get('id',0) for entry in items])+1
    transform={key:items[pos][key] for key in ('pos','rot','scale','align','bounds_type','bounds_align',
               'bounds','crop_left','crop_top','crop_right','crop_bottom','scale_filter') if key in items[pos]}
    overlay=dict(transform,name=existing['name'],source_uuid=existing['uuid'],id=next_id,
                 locked=True,visible=True,group_item_backup=False,blend_method='default',blend_type='normal',
                 private_settings={},show_transition={'duration':0},hide_transition={'duration':0})
    items.insert(pos+1,overlay)
    settings['id_counter']=next_id
    return identity,True


def save_status(state,**details):
    STATE.mkdir(parents=True,exist_ok=True)
    path=STATE/'obs-install-status.json'
    record=dict(state=state,time=datetime.now().isoformat(timespec='seconds'),**details)
    path.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    return record


def install(collection,dimensions,identity):
    if obs_running():
        raise RuntimeError('OBS 仍在运行，未写入场景。')
    original=collection.read_bytes()
    data=json.loads(original.decode('utf-8-sig'))
    _,changed=prepare(data,dimensions,*identity)
    if not changed:
        return save_status('already_installed')
    folder=STATE/'obs-backups'
    folder.mkdir(parents=True,exist_ok=True)
    backup=folder/(collection.stem+'-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.json')
    backup.write_bytes(original)
    if backup.read_bytes()!=original:
        raise IOError('OBS 备份校验失败。')
    temp=collection.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    try:
        temp.write_text(json.dumps(data,ensure_ascii=False,indent=4),encoding='utf-8')
        if json.loads(temp.read_text(encoding='utf-8'))!=data:
            raise IOError('新场景校验失败。')
        if obs_running() or collection.read_bytes()!=original:
            raise RuntimeError('OBS 已重新启动或场景有新修改，未覆盖。')
        os.replace(temp,collection)
        if json.loads(collection.read_text(encoding='utf-8-sig'))!=data:
            raise IOError('OBS 文件写入后校验失败，原场景有备份。')
    finally:
        temp.unlink(missing_ok=True)
    return save_status('installed',backup=str(backup),dimensions=dimensions)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--wait',action='store_true')
    args=parser.parse_args()
    collection,dimensions=current_config()
    data=json.loads(collection.read_text(encoding='utf-8-sig'))
    identity,changed=prepare(data,dimensions)
    if args.check:
        return {'running':obs_running(),'pending':changed,'size':dimensions,'valid':not prepare(data,dimensions,*identity)[1]}
    if not changed:
        return save_status('already_installed')
    if obs_running() and args.wait:
        save_status('waiting_for_obs_exit',pid=os.getpid(),dimensions=dimensions)
        while obs_running():
            time.sleep(1)
    return install(collection,dimensions,identity)


if __name__=='__main__':
    try:
        result=main()
    except Exception as exc:
        result=save_status('error',reason=str(exc))
        if __import__('sys').stdout:
            print(result)
        raise SystemExit(1)
    if __import__('sys').stdout:
        print(result)
