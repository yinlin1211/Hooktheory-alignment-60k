# Chroma 起拍选取 + 禁止越界规则
# Chroma Start-Beat Selection with No-Out-of-Bounds Rule

**日期 / Date:** 2026-08-08
**目录 / Directory:** `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/`
**实验数据 / Data:** 6924 首 release 集（mix 音频）

---

## 1. 目标 / 1. Objective

### 中文

用 chroma 从音频中确认乐谱的**起拍位置**（beat_offset：乐谱拍 0 对应
检测节拍的哪个索引），用于 62k 数据集的起拍确认。
本文记录方法、实验结果，以及"**禁止越界**"（used_notes 比例过滤）
规则——它把 6924 上的起点准确率从 94.57% 提升到 96.22%。

### English

Use audio chroma to confirm the **start beat** (beat_offset: which detected
beat corresponds to score beat 0) for the 62k dataset.
This report documents the method, results, and the
"**no-out-of-bounds**" rule (used_notes ratio filter), which improves
start accuracy on 6924 from 94.57% to 96.22%.

---

## 2. 方法 / 2. Method

### 2.1 Chroma 提取 / Chroma extraction

```python
SR = 22050; HOP = 110 (~4.99ms); N_FFT = 4096
chroma = librosa.feature.chroma_stft(y, sr, hop_length=110, n_fft=4096, tuning=0)
chroma = 列 L2 归一化
```

### 2.2 打分与搜索 / Scoring and search

```
对 beat_offset ∈ -8..+8:
  音符 (onset+offset, offset+offset) → 检测节拍插值 → 音频秒
  分数 = 音符时段内对应 pitch_class 的 chroma 能量均值
  记录 used_notes（起点 >= 0 的有效音符数）
选分数最高 → 起拍 = beat_times[best_offset]
margin = top1 − top2（区分度）
```

### 2.3 禁止越界规则（核心贡献）/ No-out-of-bounds rule (key contribution)

```python
候选的 used_notes / 总音符 < 0.8  → 排除该候选
（无合格候选时退回全候选；实测未发生）
```

**动机**：大偏移（±8 拍）把部分音符推出音频开头之外（起点<0），
used_notes 骤降，剩余少数音符打分可能**虚高**（误选 ±8）。
禁止越界 = 排除"越界截断"的候选。

---

## 3. 实验结果 / 3. Results (6924, mix audio)

### 3.1 准确率 / Accuracy

| 设置 / Setting | 准确率 / Accuracy | 错误数 |
|---|---:|---:|
| 原始（±8 全范围） | **94.57%** | 376 |
| **+ 禁止越界（used_notes≥0.8）** | **96.22%** | **262** |
| 对照：vocal 音频（原始规则） | 96.50% | 242 |

**关键结论**：mix + 禁止越界（96.22%）≈ vocal（96.50%）——
62k 用 mix 音频即可接近 vocal 效果，无需 vocal 分离。

### 3.2 修复来源 / What got fixed

- 修复 **114 首**（±8 错误的 86% 靠 used_notes 过滤识别 + 其他越界错误）
- 正确歌 used_notes 全部 = 100%（零误伤）

### 3.3 剩余错误分析 / Remaining errors (262)

| 幅度 | 数量 | 占比 | 原因 |
|---|---:|---:|---|
| ±1 | 142 | 54% | 相邻拍 chroma 相似（特征极限）；61% margin<0.02 |
| ±2~4 | 69 | 26% | 重复乐句 / 音符证据不足 |
| ±5~8 | 48 | 18% | 真值本身在 ±4 外（chroma 未找到真值位置） |
| >8 | 3 | 1% | 极端 |

- **67% 剩余错误 margin<0.02（低置信）** → 可标记"不采用"
- **33% 自信选错**（margin≥0.05）→ 需 RMVPE 交叉验证

### 3.4 错误机制 / Error mechanisms

1. **±8 = 边界截断**：offset 过大把音符推出音频 → used_notes 骤降（如 20→11）
   → 分数虚高。指纹 = used_notes 比例（<0.8 排除，筛 86% 零误伤）。
2. **±1 = 相邻拍相似**：旋律长音/重复/级进 → ±1 拍 chroma 分数几乎一样
   → margin 低（60% <0.02）。与分辨率无关（5ms 帧远超需求；
   4185 实验 hop 512→110 仅提升 margin 0.0908→0.0954）。
3. **±5~8 = 真值远**：相位差大的歌，chroma 在范围内找不到真值位置。

---

## 4. 代码 / 4. Code

- `chroma_beat_offset_core.py`：核心实现（提取 + 打分 + 禁止越界）
- 6924 实验脚本（原始）：
  `/mnt/ssd/lian/ds/chroma对齐实验/6924-chroma-cqt-stage1/chroma_cqt_stage1_eval.py`
- mix 版运行：
  `/mnt/ssd/lian/ds/chroma对齐实验/6924-chroma-cqt-stage1-mix/`

### 禁止越界离线重算（用 meta 候选模拟，无需重跑 chroma）

```python
valid = [c for c in cands if c["used_notes"] / n_total >= 0.8]
new_best = max(valid, key=lambda c: (c["score"], -abs(c["beat_offset"])))
```

结果：原错误 376 → 新错误 262（修复 114），准确率 94.57% → 96.22%。

---

## 5. 62k 应用建议 / 5. Application to 62k

```
输入: 62k 裁剪 WAV + 检测节拍(final_beats) + melody 音符
流程: chroma(hop=110) → beat_offset -8..+8 打分
      → used_notes≥0.8 禁止越界 → 选最高分
输出: {song_id, beat_offset, margin, used_ratio, 起拍秒}
分级: margin≥0.05 采用 | 0.02~0.05 低置信标记 | <0.02 不采用(RMVPE/跳过)
预期: 准确率 ~96%（mix，含 margin 分级后高置信子集更高）
```

---

## 6. 结论 / 6. Conclusion

### 中文

1. chroma（hop=110）在 6924 mix 上起拍准确率 94.57%。
2. **禁止越界（used_notes≥0.8）提升到 96.22%**，修复 114 首、零误伤。
3. mix + 禁止越界 ≈ vocal 效果——62k 可直接用 mix。
4. 剩余错误：54% 是 ±1（chroma 极限，67% 低置信可标记），
   18% 真值远；自信选错（33%）需 RMVPE 交叉。

### English

1. Chroma (hop=110) achieves 94.57% start accuracy on 6924 (mix).
2. **No-out-of-bounds rule (used_notes≥0.8) raises it to 96.22%**
   (114 fixed, zero false positives).
3. Mix + no-out-of-bounds ≈ vocal performance — usable directly on 62k.
4. Remaining errors: 54% are ±1 (chroma limit, 67% low-confidence,
   filterable), 18% have far truth offsets; confident errors (33%)
   need RMVPE cross-validation.
