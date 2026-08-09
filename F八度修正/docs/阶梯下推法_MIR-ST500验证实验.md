# 阶梯下推法 × MIR-ST500 八度验证实验（完整记录 + 可运行代码）

> 记录日期：2026-08-07
> 目的：把「八度判定方案.md」里的**阶梯下推法（奇数谐波独有位置判别）**放到 MIR-ST500 真实混音上验证，
> 并与既有「模板法（合格实验，98%）」对照。本文档**自包含**：代码、数据路径、踩坑记录、结果都在里面，
> 另一个 AI 拿到即可复现或继续。

---

## 1. 背景：两种八度判定方法

| | 模板法（合格实验） | 阶梯下推法（八度判定方案.md） |
|---|---|---|
| 谐波证据 | **全部 h1-h6**，sqrt_inv 权重，6 通道 HCQT | **仅奇数 h3,h5,h7**（独有位置） |
| 判别机制 | 音频/谱面谐波堆叠**列归一化点积**（整体相关） | "独有位置点亮"（**独占性**判据） |
| 抗噪能力 | 强（整体证据累加） | 弱（依赖独有位置不被伴奏污染） |
| MIR-ST500 混音结果 | **98%** | 最好 35.5%（20s 窗口） |

关键点：**两种方法都只在音符持续的活动帧上打分**（谱面卷帘 >0 的帧），差别不在时间窗口，在谐波证据。

---

## 2. 数据与产物（绝对路径）

| 路径 | 内容 |
|---|---|
| `/mnt/ssd/lian/给claudecode/论文复现/benchmark/MIR-ST500_cache/` | 500 首，每首一个 `Mixture.m4a`（混音） |
| `/mnt/ssd/lian/给claudecode/论文复现/MIR-ST500_corrected.json` | 标注：`{"<song_id>": [[onset, offset, midi], ...]}`，500 首，音符时序无重叠、97.7% 符合调性 |
| `/mnt/ssd/lian/给claudecode/论文复现/benchmark/MIR-ST500_octave_cache/` | **110 首基础 CQT 缓存**：`<id>.npy`，`log1p(abs(CQT))`，float16，shape `(120, n_frames)`，12 bins/oct，fmin=midi 5，hop=110 @ 22050Hz（≈4.99ms/帧） |
| `/mnt/ssd/lian/给claudecode/论文复现/MIR-ST500_gpu_octave_results/` | **合格实验（模板法）**：500 首全 ok，`per_song/<id>.json` + `segment_results.csv`，窗口 full/120s/60s/40s/30s/20s |
| `/mnt/ssd/lian/给claudecode/论文复现/benchmark/MIR-ST500_octave_exploration/` | 脚本目录：`explore_octaves_by_segments.py`（模板法原脚本）、`fast_gpu_octave.py`（GPU CQT）、`cache_mix_base_cqt.py`（缓存生成） |
| 本实验输出 | `MIR-ST500_ladder_odd_w/`（奇数+权重）、`MIR-ST500_ladder_all/`（全谐波） |

---

## 3. 模板法（合格实验）说明 —— 98% 的方法

1. **音频侧 HCQT**：Mixture.m4a → librosa CQT（SR 22050, hop 110, fmin=midi 5, 12 bpo, 120 bins）→ `log1p(abs)` → 按 h=1..6 平移 `12·log2(h)` bin 生成 6 通道（权重 `1/√h`）→ 拼接 → **列归一化（L2）**
2. **谱面侧模板**：标注音符（midi）按候选移位 s 平移（`midi+12s`）画钢琴卷帘 → 同样生成 6 通道谐波模板（同平移同权重）
3. **打分**：每帧 `Σ_channel(audio_hcqt × template_norm)` → 在**活动帧**（卷帘>0）上按窗口平均 → 5 个移位各得一分
4. **判定**：最高分赢（并列取 |移位| 小）；对照参考移位 0 判对错

结果：full 98.2%（491/500）、120s 98.6%（493/500）、其余窗口 98.0%。

---

## 4. 阶梯下推法说明（本实验要验证的方法）

核心思想（详见 `八度判定方案.md`）：**不追 F0、不做能量 argmax，只看"该八度独有、更高八度解释不了"的谐波位置**。

- 主判据：**奇数谐波能量** `E = E(h3)+E(h5)+E(h7)`（基频 h1 不可靠不参与），第一名/第二名 **≥ 1.35** 才判定
- 辅助：覆盖率（点亮根数）领先 ≥20% 且无饱和迹象才用
- 否则：**弃权**（不硬猜）

本实验的**实现要点**（每个都是踩坑换来的，见 §5）：
1. 谐波采样**只取音符持续时段**（onset..offset 帧）
2. **点亮阈值 = max(整曲噪声底×10, 行峰值×2%)**，阈值语义在**线性幅度域**（`expm1` 转换后）
3. 噪声底 = 该 CQT 行在**整曲范围**的中位数（线性域）——**绝不能**在音符窗口内取
4. 时间聚合：音符时段内先**时间平均**（抗颤音），再在频域 ±1 bin（≈±100 cent）内容差取峰
5. 能量按 `1/√h` 加权（与模板法一致，有提升）

---

## 5. 实验历程与踩坑记录（防止重复踩）

| 版本 | 改动 | 结果（full / 20s 正确率） | 病因 |
|---|---|---|---|
| v1 | 原始 E_odd（无阈值） | 0% / 0% | 混音低频能量 → 系统性偏 **-2**（61/110） |
| v2 | 加噪声底阈值（**log 域** ×10） | 0% / 0% | **log1p 域 ×10 是天文数字**，全灭（阈值语义必须在线性域） |
| v3 | 线性域阈值 | 0% / 0% | 噪声底在**音符窗口内**取中位——人声谐波在音符时段大部分帧亮着，把中位数顶高，自己压死自己 |
| v4 | 整曲噪声底 | 6.4% / 30% | 混音伴奏低频尖峰点亮低八度独有位置（-2 偏置仍在） |
| v5 | + sqrt_inv 权重 | 14.5% / **35.5%** | 权重有效 |
| v6 | **全部谐波 1-6** + 权重 | 3.6% / 10% | **共享谐波稀释判别力**（验证了文档 §2.3 的判断），弃权 61-67 首 |

---

## 6. 最终结果表（110 首，混音，对照参考移位 0）

| 配置 | full | 120s | 60s | 40s | 30s | 20s |
|---|---|---|---|---|---|---|
| 阶梯法 奇数（无权重） | 6.4% | 15.5% | 21.8% | 22.7% | 25.5% | 30.0% |
| 阶梯法 奇数 + sqrt_inv | 14.5% | 20.9% | 28.2% | 27.3% | 33.6% | **35.5%** |
| 阶梯法 全部 1-6 + sqrt_inv | 3.6% | 2.7% | 7.3% | 9.1% | 10.0% | 10.0% |
| **模板法（合格实验，500 首）** | **98.2%** | **98.6%** | 98.0% | 98.0% | 98.0% | 98.0% |

---

## 7. 诊断结论

1. **阶梯下推法的前提在密集混音上被破坏**：它假设"独有位置只有真八度能解释"，但伴奏（贝斯/鼓等低频内容）会把低八度的独有位置点亮 → -2 偏置。
2. **全部谐波稀释判别力**（3.6%→10% 远差于奇数 14.5%→35.5%）——实证支持文档里"共享偶次谐波撑大候选分"的担忧。**奇数谐波选择是对的**。
3. **两种方法差距的本质**：模板法 = 整体谐波相关的鲁棒匹配；阶梯法 = 独占位置判据（在旋律主导信号上更锋利，8/8 全对；在混音上失效）。
4. **方法定位**：阶梯下推法适用于**旋律主导信号**（分离人声、独奏、干净旋律）。真实流水线（669 首）里步骤 2 本来就做人声分离，所以部署场景下它仍然成立；但**直接上混音不行**。

---

## 8. 完整可运行代码（standalone）

> 依赖：仅 `numpy`（+ 已有缓存和标注文件）。不依赖 librosa（缓存已算好 CQT）。
> 若测试新数据，需先生成同格式缓存（生成脚本见 §9 末尾）。

```python
#!/usr/bin/env python3
"""阶梯下推法（奇数谐波判别）八度实验 —— standalone 版。
用法:
  python3 ladder_mirst500.py --cache-dir MIR-ST500_octave_cache \
      --labels MIR-ST500_corrected.json --out-dir out --harmonics odd
"""
from __future__ import annotations

import argparse
import json
import math
import time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

# ---------- 常量（与缓存生成一致） ----------
SR = 22050
HOP_LENGTH = 110
FMIN_MIDI = 5
BINS_PER_OCTAVE = 12
FRAME_STEP = HOP_LENGTH / SR          # ≈ 4.99 ms/帧
SETTINGS = [("full", None), ("120s", 120.0), ("60s", 60.0),
            ("40s", 40.0), ("30s", 30.0), ("20s", 20.0)]
RATIO = 1.35          # 主判据比值阈值（八度判定方案.md 真实测试逼出）
COV_LEAD = 1.20       # 覆盖率辅助判据领先倍数
TOL_BINS = 1          # 12 bpo 下 ±1 bin ≈ ±100 cent


def extract_notes(raw_notes):
    """标注 -> (onsets, offsets, midis)。标注格式: [[onset, offset, midi], ...]"""
    onsets, offsets, midis = [], [], []
    for note in raw_notes:
        if not isinstance(note, list) or len(note) < 3:
            continue
        onset, offset, midi = float(note[0]), float(note[1]), int(round(note[2]))
        if not (np.isfinite(onset) and np.isfinite(offset)):
            continue
        if offset <= onset:
            continue
        onsets.append(onset); offsets.append(offset); midis.append(midi)
    return (np.asarray(onsets, dtype=np.float64),
            np.asarray(offsets, dtype=np.float64),
            np.asarray(midis, dtype=np.int64))


def make_windows(duration, window_seconds, rng):
    """与模板法实验相同的窗口切法（最少窗口、随机分布重叠、首尾贴边界）。"""
    if window_seconds is None or duration <= window_seconds:
        return [(0.0, float(duration))]
    count = int(math.ceil(duration / window_seconds))
    if count <= 1:
        return [(0.0, float(duration))]
    total_overlap = count * window_seconds - duration
    gap_count = count - 1
    overlap_parts = rng.dirichlet(np.ones(gap_count)) * total_overlap
    gaps = window_seconds - overlap_parts
    starts = [0.0]
    for gap in gaps[:-1]:
        starts.append(starts[-1] + float(gap))
    starts.append(float(duration - window_seconds))
    windows = [(float(start), float(min(start + window_seconds, duration)))
               for start in starts]
    windows[0] = (0.0, windows[0][1])
    windows[-1] = (windows[-1][0], float(duration))
    return windows


def harmonic_bin(hz: float, fmin_hz: float) -> float:
    return BINS_PER_OCTAVE * math.log2(hz / fmin_hz)


def note_odd_energy(base, fmin_hz, onset, offset, midi, shift,
                    harmonics, floor_song):
    """一个音符在候选移位下的 E_odd 与点亮数（只取音符持续时段）。

    点亮阈值 = max(整曲噪声底×10, 行峰值×2%)，语义在【线性幅度域】：
    - 噪声底 = 该 CQT 行在整曲范围的中位数（线性域）
    - 行峰值 = 该行在音符窗口内的最大值
    """
    shifted = midi + 12 * shift
    f0 = 440.0 * 2.0 ** ((shifted - 69.0) / 12.0)
    f0i = max(0, int(math.floor(onset / FRAME_STEP)))
    f1 = min(base.shape[1], int(math.ceil(offset / FRAME_STEP)))
    if f1 <= f0i:
        return 0.0, 0.0
    seg = base[:, f0i:f1]
    n_bins = base.shape[0]
    seg_lin = np.expm1(seg).astype(np.float32)   # log1p -> 线性
    seg_mean_lin = seg_lin.mean(axis=1)          # 先时间平均（抗颤音）
    e_sum = 0.0
    lit = 0
    for h in harmonics:
        b = harmonic_bin(f0 * h, fmin_hz)
        b0 = max(0, int(math.floor(b)) - TOL_BINS)
        b1 = min(n_bins - 1, int(math.ceil(b)) + TOL_BINS)
        if b1 <= b0:
            continue
        peak = float(seg_mean_lin[b0:b1 + 1].max())
        thresh = max(float(floor_song[b0:b1 + 1].max()) * 10.0,
                     float(seg_mean_lin[b0:b1 + 1].max()) * 0.02)
        if peak >= thresh and peak > 0:
            lit += 1
            e_sum += peak / math.sqrt(h)         # sqrt_inv 权重
    return e_sum, lit


def song_energy_curves(base, onsets, offsets, midis, shift,
                       harmonics, floor_song, fmin_hz):
    """逐帧 E 与点亮计数曲线（只累加音符持续时段）。"""
    n_frames = base.shape[1]
    e_curve = np.zeros(n_frames, dtype=np.float64)
    lit_curve = np.zeros(n_frames, dtype=np.int32)
    for onset, offset, midi in zip(onsets, offsets, midis):
        e, lit = note_odd_energy(base, fmin_hz, float(onset), float(offset),
                                 int(midi), shift, harmonics, floor_song)
        f0i = max(0, int(math.floor(float(onset) / FRAME_STEP)))
        f1 = min(n_frames, int(math.ceil(float(offset) / FRAME_STEP)))
        if f1 > f0i:
            e_curve[f0i:f1] += e
            lit_curve[f0i:f1] += lit
    return e_curve, lit_curve


def judge_shift(scores, lits, shifts):
    """阶梯下推法判定：主判据比值>=RATIO；否则覆盖率辅助；否则弃权。"""
    valid = [(s, scores[s]) for s in shifts if np.isfinite(scores[s])]
    if not valid:
        return {"pred_shift": None, "method": "no_data"}
    valid.sort(key=lambda x: -x[1])
    best_s, best_sc = valid[0]
    second_sc = valid[1][1] if len(valid) > 1 else 0.0
    if best_sc <= 0:
        return {"pred_shift": None, "method": "no_signal"}
    if second_sc <= 0:
        return {"pred_shift": best_s, "method": "main_solo"}
    if best_sc / second_sc >= RATIO:
        return {"pred_shift": best_s, "method": "main_ratio",
                "ratio": best_sc / second_sc}
    lv = sorted([(s, lits[s]) for s in shifts], key=lambda x: -x[1])
    b1, c1 = lv[0]
    c2 = lv[1][1] if len(lv) > 1 else 0.0
    if b1 == best_s and c1 >= COV_LEAD * max(c2, 1e-9):
        return {"pred_shift": best_s, "method": "coverage_aux",
                "ratio": best_sc / second_sc}
    return {"pred_shift": None, "method": "abstain",
            "ratio": best_sc / second_sc}


def evaluate_song(song_id, raw_notes, cache_dir, out_dir, shifts,
                  harmonics, seed, resume):
    out_path = out_dir / "per_song" / f"{song_id}.json"
    if resume and out_path.is_file():
        try:
            cached = json.loads(out_path.read_text(encoding="utf-8"))
            if cached.get("status") == "ok":
                return cached
        except Exception:
            pass

    started = time.time()
    try:
        onsets, offsets, midis = extract_notes(raw_notes)
        if len(onsets) == 0:
            raise RuntimeError("No valid notes in corrected label")

        base = np.load(cache_dir / f"{song_id}.npy").astype(np.float32)
        n_frames = base.shape[1]
        duration = n_frames * FRAME_STEP
        fmin_hz = 440.0 * 2.0 ** ((FMIN_MIDI - 69.0) / 12.0)
        # 整曲级噪声底（线性域中位数，每 bin）——门控阈值用，不随音符窗口变
        floor_song = np.median(np.expm1(base).astype(np.float32), axis=1)

        curves = {}
        for shift in shifts:
            curves[shift] = song_energy_curves(
                base, onsets, offsets, midis, shift, harmonics,
                floor_song, fmin_hz)

        settings_output = {}
        for setting_index, (setting, window_seconds) in enumerate(SETTINGS):
            rng = np.random.default_rng(
                seed + int(song_id) * 1009 + setting_index * 9176)
            windows = make_windows(duration, window_seconds, rng)
            win_scores, win_lits = {}, {}
            for shift in shifts:
                e_curve, lit_curve = curves[shift]
                es, ls = [], []
                for start, end in windows:
                    f0i = max(0, int(math.floor(start / FRAME_STEP)))
                    f1 = min(n_frames, int(math.ceil(end / FRAME_STEP)))
                    if f1 <= f0i:
                        es.append(0.0); ls.append(0.0)
                    else:
                        seg_e = e_curve[f0i:f1]
                        seg_l = lit_curve[f0i:f1]
                        active = seg_e > 0
                        es.append(float(seg_e[active].mean()) if active.any() else 0.0)
                        ls.append(float(seg_l[active].mean()) if active.any() else 0.0)
                win_scores[shift] = float(np.mean(es))
                win_lits[shift] = float(np.mean(ls))
            judge = judge_shift(win_scores, win_lits, shifts)
            settings_output[setting] = {"window_count": len(windows),
                                        "judge": judge}
        out_path.parent.mkdir(parents=True, exist_ok=True)
        result = {
            "song_id": song_id, "status": "ok",
            "cache_file": f"{song_id}.npy",
            "duration_sec": duration, "note_count": len(onsets),
            "candidate_shifts": shifts, "reference_shift": 0,
            "harmonics": list(harmonics), "ratio_threshold": RATIO,
            "method": "ladder_odd_harmonics",
            "settings": settings_output,
            "elapsed_sec": round(time.time() - started, 3),
        }
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        return result
    except Exception as exc:
        return {"song_id": song_id, "status": "error",
                "error": str(exc)[:300], "traceback": traceback.format_exc()[-1500:]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--seed", type=int, default=20260801)
    parser.add_argument("--min-shift", type=int, default=-2)
    parser.add_argument("--max-shift", type=int, default=2)
    parser.add_argument("--harmonics", choices=["odd", "all"], default="odd")
    args = parser.parse_args()
    harmonics = (1, 2, 3, 4, 5, 6) if args.harmonics == "all" else (3, 5, 7)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "per_song").mkdir(parents=True, exist_ok=True)
    labels = json.load(open(args.labels, encoding="utf-8"))
    cached_ids = sorted(p.stem for p in args.cache_dir.glob("*.npy"))
    cached_ids = [sid for sid in cached_ids if sid in labels]
    shifts = list(range(args.min_shift, args.max_shift + 1))
    print(f"songs={len(cached_ids)} shifts={shifts} "
          f"harmonics={args.harmonics}", flush=True)

    started = time.time()
    results = []
    ctx = __import__("multiprocessing").get_context("fork")
    with ProcessPoolExecutor(max_workers=max(1, min(args.workers, len(cached_ids))),
                             mp_context=ctx) as ex:
        futures = {ex.submit(evaluate_song, sid, labels[sid], args.cache_dir,
                             args.out_dir, shifts, harmonics, args.seed,
                             args.resume): sid for sid in cached_ids}
        for i, fut in enumerate(as_completed(futures), 1):
            sid = futures[fut]
            try:
                r = fut.result()
            except Exception as exc:
                r = {"song_id": sid, "status": "error", "error": str(exc)}
            results.append(r)
            if i % 25 == 0 or i == len(futures):
                ok = sum(1 for x in results if x.get("status") == "ok")
                print(f"progress={i}/{len(futures)} ok={ok} "
                      f"elapsed={time.time() - started:.0f}s", flush=True)

    ok = [r for r in results if r.get("status") == "ok"]
    err = [r for r in results if r.get("status") != "ok"]
    print(f"\ndone songs={len(results)} ok={len(ok)} errors={len(err)}")
    for r in err[:5]:
        print("  ERROR", r.get("song_id"), r.get("error", "")[:150])
    print("\n各窗口设置判定统计（对照参考移位 0）:")
    for setting, _ in SETTINGS:
        preds = Counter(); methods = Counter()
        for r in ok:
            j = r["settings"].get(setting, {}).get("judge", {})
            preds[j.get("pred_shift")] += 1
            methods[j.get("method")] += 1
        n = len(ok); n0 = preds.get(0, 0); abst = preds.get(None, 0)
        print(f"  {setting:6s} 正确 {n0:3d}/{n} ({n0/n*100:5.1f}%)  弃权 {abst:3d}  "
              f"判定方法: {dict(methods)}")


if __name__ == "__main__":
    main()
```

---

## 9. 运行方法

```bash
# 从缓存跑（110 首，几十秒）
python3 ladder_mirst500.py \
  --cache-dir /mnt/ssd/lian/给claudecode/论文复现/benchmark/MIR-ST500_octave_cache \
  --labels   /mnt/ssd/lian/给claudecode/论文复现/MIR-ST500_corrected.json \
  --out-dir  /mnt/ssd/lian/给claudecode/论文复现/benchmark/MIR-ST500_ladder_repro \
  --harmonics odd     # 或 all（全部谐波 1-6，对照用）

# 对照合格实验（模板法）结果：
#   /mnt/ssd/lian/给claudecode/论文复现/MIR-ST500_gpu_octave_results/segment_results.csv
```

### 若要测试新数据集：先生成同格式 CQT 缓存

缓存格式：`log1p(abs(CQT))`，float16，shape `(120, n_frames)`，12 bins/octave，fmin=midi 5，hop=110 @ 22050Hz。

```python
import librosa, numpy as np
def make_cache(mp3_path, out_npy):
    y, sr = librosa.load(mp3_path, sr=22050, mono=True)
    cqt = librosa.cqt(y, sr=22050, hop_length=110,
                      fmin=librosa.midi_to_hz(5), n_bins=120,
                      bins_per_octave=12)
    np.save(out_npy, np.log1p(np.abs(cqt)).astype(np.float16))
```

---

## 10. 下一步方向（未做）

1. **窗口局部噪声底**：噪声底随 20s 窗口移动（当前是整曲级），可能再压一点伴奏尖峰
2. **分离人声上测**：阶梯法在旋律主导信号上才是 8/8 全对的设计场景；真实管线步骤 2 有人声分离
3. **36 bpo 高分辨率 CQT**：文档参数建议 36 bins/octave（±3 bin ≈ ±100 cent），当前 12 bpo 的 ±1 bin 精度较粗
4. **阈值扫描**：RATIO 1.35 是在干净信号上逼出来的，混音场景可能需重扫
5. **h3/h5/h7 权重扫描**：sqrt_inv 之外可试别的衰减曲线
