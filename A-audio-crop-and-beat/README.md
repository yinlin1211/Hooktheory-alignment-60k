# ① 音频裁剪 + 节拍检测 —— 数据使用说明

> 本页回答一个问题：**"我拿到了结果，预测的节拍到底在哪？怎么用它？"**

## 1. 一句话总结

最终产物有**两个文件**，一一对应：

| 产物 | 位置 | 内容 |
|---|---|---|
| **`results.jsonl`** | `裁剪输出/runs/canonical_full_20260806/results.jsonl` | 节拍检测结果，62,161 行，**一行 = 一首歌** |
| **`audio/`** | `裁剪输出/runs/canonical_full_20260806/audio/` | 裁剪好的音频，62,049 个 WAV，文件名与结果行对应 |

**预测节拍在 `results.jsonl` 每行的 `final_beats[]` 数组里。** 每个元素是一个拍点，取 `cropped_seconds` 就是它在裁剪 WAV 里的时间（秒），直接对齐视频时间轴。

```python
import json

r = json.loads(open('results.jsonl').readline())   # 一行 = 一首歌
wav  = 'audio/' + r['audio_file']                  # 这首歌的裁剪音频
beats = r['final_beats']                           # ← 预测节拍（最终产物）
for b in beats:
    t = b['cropped_seconds']        # 画竖线的位置（秒，相对裁剪 wav）
    is_down = b['is_downbeat']      # 是否强拍（每小节第 1 拍）
    bar_pos = b['position_in_bar']  # 小节内位置（从 1 开始）
```

---

## 2. 两组节拍数组，别用错

| 字段 | 含义 | 什么时候用 |
|---|---|---|
| **`final_beats[]`** ✅ | **最终节拍**：检测器输出的节拍中，只保留落在裁剪区间 `[crop_start, crop_end)` 内的部分 | **做可视化 / 训练 / 下游任务，都用这个** |
| `context_beats[]` | 检测器原始输出：整个上下文窗口（裁剪段前后各扩 2 秒 padding）内的**全部**拍子，含 padding 区 | 排查检测器行为、复现原始输出时才用 |

`final_beats` 与 `context_beats` 的每个元素结构相同，字段含义如下：

| 字段 | 含义 |
|---|---|
| `cropped_seconds` | **在裁剪 WAV 里的时间（秒）** ← 视频时间轴用这个 |
| `cropped_sample_44100` | 在裁剪 WAV 里的采样点（44.1 kHz） |
| `source_seconds` | **在原始完整音频里的绝对时间（秒）** ← 对齐原曲视频用这个 |
| `source_sample_44100` | 原始音频里的采样点 |
| `detector_relative_seconds` | 检测器输入窗口内的相对时间（秒） |
| `detector_relative_sample_44100` | 检测器输入窗口内的相对采样点 |
| `is_downbeat` | 是否强拍（每小节第 1 拍） |
| `position_in_bar` | 小节内位置（1 开始；`is_downbeat=true` 的拍 `position_in_bar=1`） |

> 注意：`context_beats` 里**没有** `cropped_*` 字段——它可能落在裁剪区间外，没有"裁剪时间"。

---

## 3. 三个时间坐标系（最容易搞混的点）

同一个时间点有 3 种表达，对应 3 条时间轴：

```
原始完整音频   |←──────── source_seconds（从 0 开始，整首原曲）────────→|
               |                                                        |
               |  padding 2s │     裁剪区间 (sync 段)      │ padding 2s  |
检测器窗口     |←── detector_relative_seconds（从 0 开始）──→|
               |             |                             |             |
裁剪 WAV       |        |←── cropped_seconds（从 0 开始）──→|
                          （你拿到的 audio/xxx.wav 就是这段）
```

换算关系（采样率统一 44.1 kHz）：

```text
source_sample = detection_context_start_sample_44100 + detector_relative_sample_44100
source_sample = crop_start_sample_44100                + cropped_sample_44100
```

配套区间字段：

| 字段 | 含义 |
|---|---|
| `crop_start_sample_44100` / `crop_end_sample_44100` / `crop_samples` | 最终裁剪区间（= Hooktheory 的 syncStart/syncEnd，也见 `resolved_sync_start_seconds` / `resolved_sync_end_seconds`） |
| `detection_context_start_sample_44100` / `detection_context_end_sample_44100` | 检测器输入窗口（裁剪区间 ± `padding_seconds`=2s，越界自动 clamp） |
| `final_start_index_in_context` / `final_end_index_in_context` | `final_beats` 在上下文窗口中的采样点起止（恒等于 crop 区间） |
| `final_beat_count` | 最终节拍数（**显示拍数用它**，别用 `context_beat_count`） |

---

## 4. 做可视化视频的标准姿势

```python
import json, numpy as np
import librosa
import matplotlib.pyplot as plt

r   = json.loads(open('results.jsonl').readline())
y, sr = librosa.load('audio/' + r['audio_file'])     # 播放/分析的音频

beats = [b['cropped_seconds'] for b in r['final_beats']]
downs = {b['cropped_seconds']: b['is_downbeat'] for b in r['final_beats']}

fig, ax = plt.subplots(figsize=(12, 3))
ax.plot(np.arange(len(y)) / sr, y, lw=0.3, alpha=0.6)
for t in beats:
    ax.axvline(t, color='#e03131' if downs[t] else '#666666',
               lw=2.0 if downs[t] else 0.8, alpha=0.9)
ax.set_xlim(0, len(y) / sr)
plt.show()
```

要点：

- **播放 `audio/xxx.wav`，竖线画在 `cropped_seconds`** —— 最直接、零换算
- 强拍 `is_downbeat=true` 画粗线/换色，配合 `position_in_bar` 可在图上标 "1 2 3 4"
- 如果要对齐的是**原曲完整视频**，改用 `source_seconds`
- 想显示 BPM / 拍号：`bpm_hint`、`meter_hint`（均来自 Hooktheory 元数据）
- 回连 Hooktheory 元数据：`hooktheory_id`、`song`、`task_id`（`task_id` = `audio_file` 去掉 `.wav`）

**仓库里已有现成实现**：`Sample-check/render_check_video.py` 就是这么用的（`final_beats` 画节拍网格线 + 每拍叠加 2kHz 咔哒声，输出检查视频）。可直接参照。

---

## 5. 数据质量（用之前先过滤）

62,161 行按 `status` 分布：

| status | 数量 | 含义 | 有 final_beats 吗 |
|---|---|---|---|
| `ok` | **62,049** | 正常 | ✅ 有 |
| `skipped_source_too_short` | 83 | 原曲太短（< 裁剪需求） | ❌ 无 |
| `invalid_raw_sync` | 20 | 元数据 sync 时间非法 | ❌ 无 |
| `sync_out_of_source_range` | 9 | sync 区间超出音频范围 | ❌ 无 |

```python
rows = [json.loads(l) for l in open('results.jsonl')]
ok   = [r for r in rows if r['status'] == 'ok']          # 62,049 首
```

节拍数统计（`ok` 行内）：`final_beat_count` 中位数 33（min 0 / max 1020），**个别歌可能为 0 拍，画图前判空**。

---

## 6. 常见坑速查

1. **`context_beat_count` ≠ `final_beat_count`**：前者是上下文窗口（含 2s padding）里的拍数，展示用后者。
2. **非 `ok` 的行没有 `final_beats`**：先按 `status` 过滤。
3. **`cropped_seconds` 只对 `audio/` 里的 wav 有效**：对原曲视频要用 `source_seconds`。
4. **文件名对应关系**：`audio_file` = `task_id` + `.wav` = `audio/` 下的文件名，一一对应。
5. **音频规格**：44.1 kHz / 单声道 / pcm_s16le，`cropped_sample_44100` 均按 44.1 kHz 计。

---

## 7. 流水线复现（简要）

```
raw 元数据 (62,161 唯一任务) ── ① prepare_tasks.py → tasks.jsonl
        ▼
② ffmpeg 解码 sync 区间（44100Hz mono float32，前后各 2s padding）
        ▼
③ SheetSage Docker：DBNDownBeatTracker (madmom)，BPM 用元数据 hint ±20%
        ▼
④ 裁剪：只保留 [crop_start, crop_end) 内的拍子 → final_beats
        ▼
⑤ 追加写 results.jsonl（断点续跑：已存在的 task_id 自动跳过）
```

关键配置：`44100 Hz 单声道 pcm_s16le`、`padding 2s`、`80 workers`、代码 sha256 锁定。运行细节见 `docs/README.md`（英文版管线描述）与 `scripts/`。
