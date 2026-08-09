"""62k 起拍提取：chroma + beat_offset ±8 + 禁止越界(used_notes≥0.8)
输入:
  - 裁剪 WAV: /mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/audio/
  - 检测节拍: results.jsonl (final_beats.cropped_seconds)
  - 音符: raw jsonl → convert_raw_to_sheetsage (含回绕拼接)
输出 (jsonl, 每首一行):
  {song_id, beat_offset, start_sec, margin, score, used_ratio, n_notes, status}
"""
import json, os, sys, argparse
sys.path.insert(0, '/mnt/ssd/lian/Hooktheory-all/音符粗对齐')
from convert_raw_to_sheetsage import convert_record
import numpy as np
import librosa
SR=22050; HOP=110; N_FFT=4096
BEAT_OFFSETS=tuple(range(-8,9))
MIN_USED=0.8
def choose_offset(chroma, onsets, offsets, pcs, beats, dur):
    frame_step=HOP/SR
    bnums=np.arange(len(beats), dtype=np.float64)
    n_total=len(onsets)
    cands=[]
    for bo in BEAT_OFFSETS:
        st=np.interp(onsets+bo, bnums, beats, left=beats[0], right=beats[-1])
        en=np.interp(offsets+bo, bnums, beats, left=beats[0], right=beats[-1])
        valid=(en>0)&(st<dur)
        if not valid.any(): continue
        f0=np.floor(np.maximum(st,0)/frame_step).astype(int); f1=np.ceil(np.minimum(en,dur)/frame_step).astype(int)
        f0=np.clip(f0,0,chroma.shape[1]); f1=np.clip(f1,0,chroma.shape[1])
        valid &= f1>f0
        if not valid.any(): continue
        tot=0.0; fr=0
        for pc,a,b in zip(pcs[valid],f0[valid],f1[valid]):
            tot+=float(chroma[int(pc),a:b].sum()); fr+=b-a
        if fr>0:
            cands.append({'beat_offset':bo,'score':tot/fr,'used':int(valid.sum()),'ratio':valid.sum()/n_total})
    if not cands: return None
    pool=[c for c in cands if c['ratio']>=MIN_USED] or cands
    s=sorted(pool, key=lambda c:(c['score'],-abs(c['beat_offset'])), reverse=True)
    best=s[0]; second=s[1] if len(s)>1 else None
    return {'beat_offset':best['beat_offset'],'score':best['score'],
            'margin':None if second is None else best['score']-second['score'],
            'used_ratio':best['ratio'],'n_used':best['used']}
def process(song_id, wav_path, beats, mel):
    if len(beats)<5 or len(mel)<5:
        return {'song_id':song_id,'status':'skip_too_few'}
    try:
        y,_=librosa.load(wav_path, sr=SR, mono=True)
    except Exception as e:
        return {'song_id':song_id,'status':'audio_error','err':str(e)[:60]}
    chroma=librosa.feature.chroma_stft(y=y, sr=SR, hop_length=HOP, n_fft=N_FFT).astype(np.float64)
    norm=np.linalg.norm(chroma,axis=0,keepdims=True); norm[norm==0]=1.0
    chroma/=norm
    dur=y.shape[0]/SR
    ons=np.array([m['onset'] for m in mel]); offs=np.array([m['offset'] for m in mel])
    pcs=np.array([m['pitch_class'] for m in mel])
    r=choose_offset(chroma, ons, offs, pcs, np.array(beats), dur)
    if r is None:
        return {'song_id':song_id,'status':'no_candidate'}
    start=beats[np.clip(r['beat_offset'],0,len(beats)-1)]
    return {'song_id':song_id,'status':'ok','beat_offset':r['beat_offset'],
            'start_sec':round(float(start),4),'score':round(r['score'],4),
            'margin':round(r['margin'],4) if r['margin'] is not None else None,
            'used_ratio':round(r['used_ratio'],3),'n_notes':len(mel)}
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--limit',type=int,default=0)
    ap.add_argument('--out',default='/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/start_beats_test.jsonl')
    ap.add_argument('--workers',type=int,default=8)
    args=ap.parse_args()
    print("（批量入口：主脚本并行部分在单独 runner 中）")
