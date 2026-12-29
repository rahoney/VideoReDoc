from __future__ import annotations

import json
import math
import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path

from .cancel import check_cancelled, run_cancellable


def _python_bin_dirs() -> tuple[Path, ...]:
    exe = Path(sys.executable)
    dirs: list[Path] = [exe.parent]
    with suppress(OSError):
        dirs.append(exe.resolve().parent)
    dirs.append(Path(sys.base_prefix) / "bin")
    return tuple(dict.fromkeys(dirs))


def executable(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for folder in _python_bin_dirs():
        p = folder / name
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    raise ValueError(f"{name} 실행 파일 필요")


TEXT_SUBTITLE_CODECS = frozenset({
    'subrip', 'srt', 'ass', 'ssa', 'mov_text', 'webvtt', 'text', 'ttml',
})

_LANGUAGE_MAP = {
    'ko': 'ko', 'kor': 'ko',
    'en': 'en', 'eng': 'en',
    'ja': 'ja', 'jpn': 'ja',
}


def normalize_language(tag):
    if not isinstance(tag, str):
        return None
    base = tag.strip().lower().split('-', 1)[0].split('_', 1)[0]
    if not base or base in {'und', 'unknown', 'zxx', 'mis'}:
        return None
    return _LANGUAGE_MAP.get(base, base)


def probe_media(video):
    r = run_cancellable(
        [
            executable('ffprobe'), '-v', 'error',
            '-show_entries',
            'format=duration:stream=index,codec_type,codec_name,channels:stream_tags=language,title:stream_disposition=default,forced,hearing_impaired',
            '-of', 'json', str(video),
        ],
        capture_output=True, text=True, check=True,
    )
    payload = json.loads(r.stdout)
    seconds = float(payload['format']['duration'])
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('영상 길이 오류')
    audio_streams = []
    subtitles = []
    for stream in payload.get('streams', []):
        kind = stream.get('codec_type')
        tags = stream.get('tags') or {}
        disp = stream.get('disposition') or {}
        if kind == 'audio':
            audio_streams.append({
                'index': int(stream['index']),
                'codec_name': str(stream.get('codec_name') or '').lower(),
                'channels': int(stream.get('channels') or 0),
                'language': normalize_language(tags.get('language')),
                'raw_language': tags.get('language'),
                'default': bool(disp.get('default')),
            })
        elif kind == 'subtitle':
            subtitles.append({
                'index': int(stream['index']),
                'codec_name': str(stream.get('codec_name') or '').lower(),
                'language': normalize_language(tags.get('language')),
                'raw_language': tags.get('language'),
                'title': tags.get('title'),
                'default': bool(disp.get('default')),
                'forced': bool(disp.get('forced')),
                'hearing_impaired': bool(disp.get('hearing_impaired')),
            })
    primary_audio = (
        max(
            audio_streams,
            key=lambda a: (1 if a['default'] else 0, a['channels'], -a['index']),
        )
        if audio_streams
        else None
    )
    primary_audio_language = None
    if len(audio_streams) == 1:
        primary_audio_language = audio_streams[0]['language']
    elif len(audio_streams) > 1:
        defaults = [a for a in audio_streams if a['default']]
        if len(defaults) == 1:
            primary_audio_language = defaults[0]['language']
        else:
            langs = {a['language'] for a in audio_streams if a['language']}
            if len(langs) == 1 and all(a['language'] is not None for a in audio_streams):
                primary_audio_language = next(iter(langs))
            else:
                primary_audio_language = 'ambiguous'
    return {
        'duration': seconds,
        'has_audio': bool(audio_streams),
        'audio_streams': audio_streams,
        'primary_audio_index': primary_audio['index'] if primary_audio else None,
        'primary_audio_language': primary_audio_language,
        'subtitle_streams': subtitles,
    }


def probe(video):
    return probe_media(video)['duration']


def candidates(video,duration,*,start=0.,end=None):
    """pHash stable boundaries/transients + motion samples, no cross-scene dedup."""
    import numpy as np
    from PIL import Image
    import imagehash
    end=duration if end is None else end
    if not 0<=start<end<=duration:raise ValueError('후보 탐색 시각 범위 오류')
    span=end-start
    r=run_cancellable([executable('ffmpeg'),'-v','error','-ss',str(start),'-i',str(video),'-t',str(span),'-vf','fps=1,scale=320:180','-f','rawvideo','-pix_fmt','gray','-'],capture_output=True,check=True)
    size=320*180
    if len(r.stdout)%size:raise ValueError('불완전한 프레임 스트림')
    hashes=[imagehash.phash(Image.fromarray(np.frombuffer(r.stdout[i:i+size],np.uint8).reshape(180,320)),hash_size=16) for i in range(0,len(r.stdout),size)]
    if not hashes:raise ValueError('후보 프레임 없음')
    runs=[];run_start=0
    for i in range(1,len(hashes)):
        if hashes[i]-hashes[i-1]>26:runs.append((run_start,i-1));run_start=i
    runs.append((run_start,len(hashes)-1))
    keys={0,len(hashes)-1};motion=[]
    for s,e in runs:
        if e-s<1:motion.append(s);continue
        if motion:keys.update(motion[4::5]);keys.add(motion[-1]);motion=[]
        keys.update((s,e))
        for i in range(s+1,e):
            if min(hashes[i]-hashes[s],hashes[i]-hashes[e])>=14:keys.add(i)
    if motion:keys.update(motion[4::5]);keys.add(motion[-1])
    keys.update(range(0,int(span),30))
    return sorted({round(start+min(t,math.floor(span*10)/10),1) for t in keys}|{max(round(start,1),math.floor((end-.05)*10)/10)})


def prepare_frames(video,out,times,width=1280,quality=85,*,progress=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    for i,t in enumerate(times,1):
        check_cancelled()
        target=out/f't{t:07.1f}.webp'
        if target.exists():
            if progress:progress(i,len(times))
            continue
        temp=out/f'.t{t:07.1f}.tmp.webp'
        try:
            run_cancellable([executable('ffmpeg'),'-v','error','-ss',str(t),'-i',str(video),'-frames:v','1',
                            '-vf',f'scale={width}:-2','-c:v','libwebp','-quality',str(quality),'-y',str(temp)],check=True)
            if not temp.exists():raise ValueError(f'영상에서 {t}초 프레임을 얻지 못했습니다')
            temp.replace(target)
        finally:temp.unlink(missing_ok=True)
        if progress:progress(i,len(times))


class MaterialTimes(list):
    """Candidate timestamps plus a local, reproducible grouping audit."""
    def __init__(self,values,audit):super().__init__(values);self.audit=audit


def material_groups(frames,*,start=0.,end=None,threshold=14,fine_threshold=48,safety_seconds=30):
    """Group adjacent layouts; caption masking affects comparison images only.

    Original images, ordering and repeated A→B→A material are preserved. Small
    one-second scene inserts get their own group; this remains a 1fps detector.
    """
    import cv2
    import numpy as np
    from PIL import Image
    import imagehash
    if not len(frames):raise ValueError('후보 프레임 없음')
    end=start+len(frames) if end is None else end
    hashes=[];fine_hashes=[];light_canvas=[];occlusion=[]
    for frame in frames:
        image=frame.copy();h,w=image.shape
        _,_,stats,_=cv2.connectedComponentsWithStats((image<30).astype('uint8')*255,8)
        boxes=[]
        for x,y,rw,rh,area in stats[1:]:
            if y>h*.65 and 10<=rh<=h*.22 and rw>w*.25 and area/(rw*rh)>.65:
                image[y:y+rh,x:x+rw]=128;boxes.append([int(x),int(y),int(rw),int(rh)])
        comparison=Image.fromarray(image)
        hashes.append(imagehash.phash(comparison,hash_size=8))
        fine_hashes.append(imagehash.phash(comparison,hash_size=16))
        light_canvas.append(float(np.mean(image>200))>=.35);occlusion.append(boxes)
    groups=[];anchor=0
    for i in range(1,len(hashes)):
        if hashes[i]-hashes[anchor]>threshold or (light_canvas[i] and light_canvas[anchor] and fine_hashes[i]-fine_hashes[anchor]>fine_threshold):
            groups.append((anchor,i-1));anchor=i
    groups.append((anchor,len(hashes)-1))
    times=set();audit=[]
    for s,e in groups:
        # Later annotations and the final typed value are part of the material.
        # A clean early frame must not replace its completed later state.
        chosen=e
        key=round(min(start+chosen,end-.1),1);times.add(key)
        audit.append(dict(start=round(start+s,1),end=min(end,round(start+e+1,1)),representative=key,frames=e-s+1,
                          representative_caption_boxes=occlusion[chosen]))
    # Independent safety samples inside long layouts, without re-reading every
    # subtitle change. Semantic speech hints are added by the focused runner.
    safety=[]
    for s,e in groups:
        for i in range(s+safety_seconds,e+1,safety_seconds):
            key=round(min(start+i,end-.1),1);times.add(key);safety.append(key)
    return MaterialTimes(sorted(times),dict(algorithm='adjacent-layout-caption-mask-v2',fps=1,hash_size=8,threshold=threshold,fine_hash_size=16,fine_threshold=fine_threshold,fine_light_fraction=.35,
                         frames_scanned=len(frames),masked_caption_frames=sum(bool(x) for x in occlusion),groups=audit,safety_times=safety,
                         limitation='1fps/저해상도 비교는 매우 짧거나 작은 변화의 완전 포착을 보증하지 않음'))


def focused_candidates(video,duration,*,start=0.,end=None):
    import numpy as np
    end=duration if end is None else end
    if not 0<=start<end<=duration:raise ValueError('후보 탐색 시각 범위 오류')
    r=run_cancellable([executable('ffmpeg'),'-v','error','-ss',str(start),'-i',str(video),'-t',str(end-start),
                      '-vf','fps=1,scale=384:216','-f','rawvideo','-pix_fmt','gray','-'],capture_output=True,check=True)
    size=384*216
    if len(r.stdout)%size:raise ValueError('불완전한 프레임 스트림')
    frames=np.frombuffer(r.stdout,np.uint8).reshape(-1,216,384)
    return material_groups(frames,start=start,end=end)
