"""±8 误差样本渲染 v2：上=chroma+起拍线, 下=RMVPE F0 + MIDI 覆盖(真值/预测)"""
import csv, json, os, glob
import librosa, librosa.display
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
OUT='/mnt/ssd/lian/ds/chroma对齐实验/查看样本'
CSV='/mnt/ssd/lian/ds/chroma对齐实验/6924-chroma-cqt-stage1-mix/alignment_results.csv'
BEATS_JSON='/mnt/ssd/lian/hooktheory_beatthis/madmon_melody/outputs/madmom_clip0_eoin_priors_19451/refined_by_song_id.json'
ANN='/home/eoin/sheetsage-data/hooktheory/Hooktheory_with_added_refinements.json'
RMVPE_ROOT='/mnt/ssd/lian/ds/rmvpe_hooktheory_f0'
SR=22050; HOP=110; N_FFT=4096; FPS=100.0
with open(BEATS_JSON) as f: beats_data=json.load(f)
with open(ANN) as f: ann=json.load(f)
rows=[]
with open(CSV) as f:
    for row in csv.DictReader(f): rows.append(row)
err8=[r for r in rows if r.get('beat_offset_error') in ('8','-8')][:10]
def midi_to_hz(m): return 440.0*2**((m-69)/12)
os.makedirs(OUT, exist_ok=True)
for r in err8:
    sid=r['song_id']
    mix=r.get('source_mixture_path','')
    if not mix or not os.path.exists(mix): print(f"跳过 {sid}"); continue
    beats=beats_data.get(sid)
    if not beats: print(f"跳过 {sid}: 无节拍"); continue
    btimes=np.array(beats['times']); step=float(np.median(np.diff(btimes)))
    pred=int(r['pred_beat_offset']); rel=int(r['release_beat_offset'])
    def start_sec(off):
        if off<0: return btimes[0]+off*step
        if off>=len(btimes): return btimes[-1]+(off-len(btimes)+1)*step
        return btimes[off]
    ps,rs=start_sec(pred),start_sec(rel)
    f0_file=glob.glob(f'{RMVPE_ROOT}/**/*{sid}*_f0.npy', recursive=True)
    f0=None
    if f0_file:
        a=np.load(f0_file[0]); f0=a.astype(float)
    mel=ann.get(sid,{}).get('annotations',{}).get('melody') or []
    anchor=int(r['release_anchor']) if r.get('release_anchor') not in ('','None') else 4
    y,sr2=librosa.load(mix, sr=SR, mono=True)
    chroma=librosa.feature.chroma_stft(y=y, sr=sr2, hop_length=HOP, n_fft=N_FFT)
    dur=y.shape[0]/sr2
    fig,(ax1,ax2)=plt.subplots(2,1,figsize=(14,9),sharex=True,gridspec_kw={'height_ratios':[1,1]})
    librosa.display.specshow(chroma, sr=sr2, hop_length=HOP, x_axis='time', ax=ax1, cmap='magma')
    for b in btimes:
        if 0<=b<dur: ax1.axvline(b,color='white',alpha=0.15,lw=0.4)
    ax1.axvline(rs,color='lime',lw=2.5,label=f'真值 offset={rel} @{rs:.2f}s')
    ax1.axvline(ps,color='red',lw=2.5,ls='--',label=f'预测 offset={pred} @{ps:.2f}s')
    ax1.legend(loc='upper right',fontsize=9)
    ax1.set_title(f"{sid}  err={r['beat_offset_error']} margin={float(r['pred_beat_margin']):.3f}")
    if f0 is not None:
        tf=np.arange(len(f0))/FPS
        voiced=f0>0
        ax2.plot(tf[voiced], f0[voiced], color='blue', lw=0.8, alpha=0.7, label='RMVPE F0')
    ax2.set_yscale('log'); ax2.set_ylim(80,2000)
    for off,color,ls in [(rel,'cyan','-'),(pred,'red','--')]:
        for n in mel:
            ons=n['onset']+off; offs=n['offset']+off
            b0=np.interp(ons, np.arange(len(btimes)), btimes); b1=np.interp(offs, np.arange(len(btimes)), btimes)
            midi=(anchor+n['octave'])*12+n['pitch_class']
            ax2.barh(midi_to_hz(midi), max(b1-b0,1e-3), left=b0, height=midi_to_hz(midi)*0.06,
                     color=color, alpha=0.35 if ls=='-' else 0.2, edgecolor=color, lw=0.5)
    ax2.set_ylabel('Hz (log)')
    ax2.legend(loc='upper right',fontsize=9)
    ax2.set_xlim(0,dur)
    plt.tight_layout()
    out=os.path.join(OUT, f"{sid}_err{r['beat_offset_error']}_v2.png")
    plt.savefig(out, dpi=100); plt.close()
    print(f"已保存 {out}")
print("完成")
