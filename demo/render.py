"""Render the jury cut from captures produced by capture.cjs."""
import argparse
import json
import math
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS, RATE = 1440, 900, 24, 44100
BG = (20, 35, 52)
INK = (244, 248, 253)
MUTED = (183, 201, 224)
ACCENT = (133, 185, 255)


@lru_cache(maxsize=32)
def font(size, bold=False):
    candidates = [
        Path('/System/Library/Fonts/Supplemental') / ('Arial Bold.ttf' if bold else 'Arial.ttf'),
        Path('/usr/share/fonts/truetype/dejavu') / ('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'),
    ]
    return ImageFont.truetype(next(p for p in candidates if p.exists()), size)


def text(draw, x, y, value, size, color=INK, bold=False):
    draw.text((x, y), value, font=font(size, bold), fill=color, anchor='lt')


def draw_dial(draw, t):
    cx, cy, r = 1190, 450, 290
    for i in range(75):
        ang = math.radians(122 + i * 4.2)
        inner = r - (27 if i % 5 == 0 else 10)
        co, si = math.cos(ang), math.sin(ang)
        draw.line((cx + inner*co, cy + inner*si, cx + r*co, cy + r*si),
                  fill=ACCENT if i/75 < t else (56, 78, 104), width=3 if i % 5 == 0 else 1)
    draw.ellipse((cx-208, cy-208, cx+208, cy+208), outline=(44, 64, 88), width=1)
    draw.arc((cx-238, cy-238, cx+238, cy+238), 122, 122 + int(310*t), fill=ACCENT, width=5)
    a = math.radians(122 + 310*t)
    draw.line((cx, cy, cx+204*math.cos(a), cy+204*math.sin(a)), fill=ACCENT, width=5)
    draw.ellipse((cx-12, cy-12, cx+12, cy+12), fill=ACCENT)


def title_card(scene, position):
    im = Image.new('RGB', (W,H), BG)
    d = ImageDraw.Draw(im)
    for x in range(0,W,44):
        for y in range(0,H,44):
            d.ellipse((x,y,x+1,y+1),fill=(44, 62, 83))
    easing = 1-(1-min(position/0.8,1))**3
    draw_dial(d, .14 + .62*easing + .018*math.sin(position*1.2))
    d.rectangle((76,88,100,94), fill=ACCENT)
    text(d, 115, 79, 'ИИКУЗНИЦА   /   ДЕМОНСТРАЦИЯ', 23, MUTED, True)
    x = 70 + int(16*(1-easing))
    for i, line in enumerate(scene['lines']):
        text(d, x, 284+i*109, line, 104, INK, True)
    text(d, 78, 578, scene['subtitle'], 31, MUTED)
    return np.asarray(im)


def screen_header(scene, i, count):
    im = Image.new('RGB',(W,100),BG)
    d = ImageDraw.Draw(im)
    text(d, 36, 17, 'ЦИФРОВОЙ МЕХАНИК', 14, ACCENT, True)
    text(d, 36, 45, scene['heading'], 33, INK, True)
    text(d, W-95, 45, f'{i:02d}/{count:02d}', 20, MUTED)
    return np.asarray(im)


def make_audio(scenes, folder, voice):
    """A quiet, original pulse score under optional Russian narration."""
    total = int(sum(s['frames'] for s in scenes)*RATE/FPS)
    track = np.zeros(total)
    rng = np.random.default_rng(536)
    offset = 0
    for index, scene in enumerate(scenes):
        length = min(round(scene['frames']*RATE/FPS), total-offset)
        t = np.arange(length)/RATE
        pad = np.zeros(length)
        chord = [(110,164.81,220),(130.81,196,261.63),(98,146.83,196)][index%3]
        for hz in chord:
            pad += 0.007*np.sin(2*np.pi*hz*t + .1*np.sin(3*t))
        pad *= np.minimum(1,t/.38)*np.minimum(1,np.maximum(0,(length/RATE-t)/.5))
        track[offset:offset+length] += pad
        for beat in np.arange(.05, length/RATE-.2, .52):
            k = round(beat*RATE)
            s = np.arange(min(round(.17*RATE), length-k))/RATE
            attack = np.minimum(1,s/.009)
            track[offset+k:offset+k+len(s)] += attack*(.036*np.exp(-s*36)*np.sin(2*np.pi*61*s)
                    + .007*np.exp(-s*83)*rng.standard_normal(len(s)))
        if voice and scene.get('narration'):
            # Speech has already been timed to this scene before rendering.
            raw = subprocess.check_output(['ffmpeg','-loglevel','error','-i',str(scene['_voice']),
                                          '-f','f32le','-ac','1','-ar',str(RATE),'-'])
            spoken = np.frombuffer(raw,dtype='<f4')
            start = offset + int(.23*RATE)
            n = min(len(spoken),len(track)-start)
            peak = max(.001,float(np.abs(spoken[:n]).max()))
            track[start:start+n] += spoken[:n]*(.78/peak)
        offset += length
    path = folder/'sound.wav'
    with wave.open(str(path),'wb') as out:
        out.setparams((1,2,RATE,len(track),'NONE','not compressed'))
        out.writeframes((np.clip(track,-.98,.98)*32767).astype('<i2').tobytes())
    return path


def write_subtitles(scenes, path, separator=','):
    def timestamp(frames):
        ms = round(frames * 1000 / FPS)
        seconds, millis = divmod(ms, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f'{hours:02}:{minutes:02}:{seconds:02}{separator}{millis:03}'

    offset = 0
    entries = []
    for i, scene in enumerate(scenes, 1):
        end = offset + scene['frames']
        entries.append(f"{i}\n{timestamp(offset)} --> {timestamp(end)}\n{scene['narration']}\n")
        offset = end
    header = 'WEBVTT\n\n' if path.suffix == '.vtt' else ''
    path.write_text(header + '\n'.join(entries), encoding='utf-8')


def detail_crop(frame, bounds):
    if not bounds:
        return frame
    height, width = frame.shape[:2]
    aspect = W / (H - 100)
    crop_width = min(width, max(670, bounds['width'] + 85, (bounds['height'] + 70) * aspect))
    crop_height = min(height, crop_width / aspect)
    left = round(max(0, min(width - crop_width, bounds['x'] + bounds['width'] / 2 - crop_width / 2)))
    top = round(max(0, min(height - crop_height, bounds['y'] + bounds['height'] / 2 - crop_height / 2)))
    return frame[top:top + round(crop_height), left:left + round(crop_width)]


def render(story, output, voice):
    scenes = json.loads(story.read_text())
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        for i, scene in enumerate(scenes):
            duration = scene['seconds']
            if voice and scene.get('narration'):
                audio = temp/f'{i}.aiff'
                subprocess.run(['say','-v',voice,'-r','186','-o',str(audio),scene['narration']],check=True)
                probe = subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration',
                                              '-of','csv=p=0',str(audio)],text=True)
                duration = max(duration,float(probe)+.68)
                scene['_voice'] = audio
            scene['frames'] = math.ceil(duration*FPS)
        sound = make_audio(scenes,temp,voice)
        captions = temp / 'captions.srt'
        write_subtitles(scenes,captions)
        args=['ffmpeg','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{W}x{H}',
              '-r',str(FPS),'-i','-','-i',str(sound),'-i',str(captions),
              '-map','0:v:0','-map','1:a:0','-map','2:s:0','-c:s','mov_text','-metadata:s:s:0','language=rus',
              '-c:v','libx264','-preset','fast','-crf','17',
              '-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart',str(output)]
        proc = subprocess.Popen(args,stdin=subprocess.PIPE)
        try:
            numbered = [s for s in scenes if 'capture' in s]
            for scene in scenes:
                src = None
                if 'capture' in scene:
                    src = cv2.VideoCapture(str(story.parent/scene['capture']))
                    if not src.isOpened(): raise ValueError(scene['capture'])
                    sourcefps = src.get(cv2.CAP_PROP_FPS)
                    src.set(cv2.CAP_PROP_POS_MSEC, 1000*scene.get('start',0))
                    header = screen_header(scene, numbered.index(scene)+1, len(numbered))
                    last_index, frame = -1, None
                for i in range(scene['frames']):
                    pos = i/FPS
                    if src:
                        target = round(min(pos,scene['clip_seconds'])*sourcefps)
                        while last_index < target:
                            ok, newframe = src.read()
                            if ok: frame = newframe
                            last_index += 1
                            if not ok: break
                        if frame is None: raise ValueError('Empty recording')
                        content = cv2.cvtColor(detail_crop(frame,scene.get('focus')),cv2.COLOR_BGR2RGB)
                        width = min(W,round(content.shape[1]*(H-100)/content.shape[0]))
                        height = round(content.shape[0]*width/content.shape[1])
                        resized = cv2.resize(content,(width,height),interpolation=cv2.INTER_AREA)
                        out = np.empty((H,W,3),np.uint8)
                        out[:]=BG
                        out[:100]=header
                        x=(W-width)//2
                        out[100:100+height,x:x+width]=resized
                        out[96:100,:round(W*i/max(1,scene['frames']-1))]=ACCENT
                    else:
                        out=title_card(scene,pos)
                    proc.stdin.write(out.tobytes())
                if src: src.release()
        finally:
            proc.stdin.close()
            result = proc.wait()
        if result: raise RuntimeError(f'FFmpeg returned {result}')
        write_subtitles(scenes, output.with_suffix('.ru.vtt'), separator='.')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('story', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--voice', default='Milena' if shutil.which('say') else '')
    args=parser.parse_args()
    render(args.story,args.output,args.voice)
