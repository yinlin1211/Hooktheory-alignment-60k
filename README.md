# Hooktheory-alignment-60k

62k Hooktheory 对齐数据集流水线的可复现备份(2026-08 构建)。
目标:raw 数据 + 音频 → 乐谱拍与音频秒的完整对齐(alignment),供旋律提取/训练使用。

---

## 完整流程与状态总览

```
raw JSONL (62,161 首) + 源音频 (audio_full/)
        │
        ▼
① 音频裁剪 + 节拍检测 ── A-audio-crop-and-beat/  ✅ 已完成
   → 62,049 首裁剪 wav + final_beats (results.jsonl,1.7GB)
   → 实测可复现:备份脚本重跑 3 首逐位一致(仅 tmp 路径/时间戳不同)
        │
        ▼
② 旋律转换 ── B-raw2json/  ✅ 已完成(部分)
   → melodies_62k.jsonl:57,920 首转换成功(pitch_class/octave/onset/offset)
   → 旋律分布:有旋律 55,111(95.2%) / 只有和弦 2,809(4.8%)
   → 与官方 12,783 首重合歌逐音符验证一致
   ╰→ ②' 回绕歌 4,129 首被跳过 ── B1-wrap-around/  ❌ 待处理
        (段边界 beat 重置,转换脚本已备,95.03% 验证方案已写)
        │
        ▼
③ Demucs 人声分离 ── C-vocal-separation/  ✅ 完成(2026-08-10)
   → 62,048 首 vocals MP3(放弃 1 首 2.4h 异常音频)
   → 输出: out/vocals/(3 卡并行,断点续跑)
        │
        ▼
④ 旋律提取 ── D-melody-extraction/  ✅ 完成(2026-08-10)
   → chroma 起拍:55,111 首起拍 → aligned_62k.jsonl 54,873 首(禁止越界规则 96.22%)
   → RMVPE 音高 f0:62,048 首全覆盖(ds/rmvpe_demucs_f0/,100Hz,0=无音)
   → 最终数据集(官方 hooktheory.json 格式标准):hooktheory_full_62k.jsonl
     (54,873 首 / 273.8 万音符,自包含:音符+对齐+打分+final_beats 检测拍+路径+音频,
      精简版 hooktheory_aligned_62k.jsonl,格式见下文「⑤ 对齐结果怎么用」)
        │
        ▼
⑤ 旋律粗对齐 ── E旋律粗对齐/  ✅ 已完成(第一阶段)
   → chroma 起拍选取 + 禁止越界规则(used_notes≥0.8)
   → 6924 验证:94.57% → 96.22%(mix),≈ vocal 96.50%
        │
        ▼
⑥ 八度修正 ── F八度修正/  ⏳ 部分(SOLEA 批已跑,62k 待做)
   → 主方案:模板法(HCQT 谐波模板打分,MIR-ST500 500 首 98.2%)
   → 参考:阶梯下推法(旋律主导信号,分离人声 8/8 全对)
   → 产物:octave_rmvpe.jsonl(rmvpe_shift/conf,SOLEA 批 19k 已出)
        │
        ▼
⑦ 精对齐 ── ⏳ 待启动(③④ 已完成,可开跑)
   → ① vocal vs 伴奏 chroma 打分比较(判旋律在哪条轨)
   → ② 人声旋律歌 → RMVPE 精对齐(±1 错误 97/102 RMVPE 胜)
   → ③④ voiced 比例判据 + 6924 真值标定阈值
   → 方案见 E旋律粗对齐/README.md「对齐计划」
```

### 状态速查表

| 环节 | 模块 | 状态 | 产物(本地路径见下文) |
|---|---|---|---|
| ① 裁剪+节拍 | `A-audio-crop-and-beat/` | ✅ 已完成 | 62,049 wav + results.jsonl |
| ② 旋律转换 | `B-raw2json/` | ✅ 已完成(部分) | melodies_62k.jsonl(57,920 首) |
| ②' 回绕歌 | `B1-wrap-around/` | ❌ 待处理 | 4,129 首未转换 |
| ③ Demucs 分离 | `C-vocal-separation/` | ✅ 完成 | 62,048 vocals MP3(2026-08-10) |
| ④ RMVPE | `D-melody-extraction/` | ✅ 完成 | 62,048 f0 全覆盖(2026-08-10) |
| ⑤ chroma 粗对齐 | `E旋律粗对齐/` | ✅ 已完成 | aligned(54,873) + 最终数据集 hooktheory_aligned_62k.jsonl(官方格式) |
| ⑥ 八度修正 | `F八度修正/` | ⏳ 部分 | SOLEA 批 octave_rmvpe.jsonl 已出;62k 待做 |
| ⑦ 精对齐 | `E旋律粗对齐/` | ⏳ 待启动 | ③④ 已完成,方案见 E旋律粗对齐/README.md |

---

## 目录结构

```
Hooktheory-alignment-60k/
├── README.md                  ← 本文件:流程总览 + 状态 + 复现
├── A-audio-crop-and-beat/     ← ① 音频裁剪和节拍检测(完成,实测可复现) 📖 数据使用说明见其 README.md
├── B-raw2json/                ← ② 旋律转换:raw JSONL → 旋律标注
├── B1-wrap-around/            ← ②' 回绕歌特别处理(4,129 首,待处理)
├── C-vocal-separation/        ← ③ Demucs 分离(完成,62,048 vocals)
│   ├── scripts/               ← 分离脚本(v1 逐首 / v2 批量+双输出)
│   ├── logs/                  ← 运行日志(断点续跑记录)
│   └── out/                   ← 输出:vocals/ + novocals/(mp3,gitignore)
├── D-melody-extraction/       ← ④ 旋律提取:chroma 起拍(✅) + RMVPE 音高(✅ 62,048 f0)
│   ├── chroma/                ← chroma 起拍提取代码
│   └── rmvpe/                 ← RMVPE 提取脚本(f0 输出版 + 批量版)
├── E旋律粗对齐/               ← ⑤ 旋律粗对齐 + ⑦ 精对齐方案
│   ├── 62k全量/               ← chroma 起拍核心代码 + 报告
│   ├── 6924验证/              ← 评估脚本(原始 + mix)
│   ├── Sample-check/          ← 渲染检查(chroma+MIDI+节拍视频/图,render_check*.py)
│   └── README.md              ← 含精对齐方案待办清单
├── G和弦对齐/                 ← ⑤ 最终数据集打包(完整/精简/扁平 3 版 + 和弦验证报告,
│   │                            jsonl 超 GitHub 100MB 上限已 gitignore, 本地完整保留)
│   ├── hooktheory_full_62k.jsonl      完整自包含记录(790MB)
│   ├── hooktheory_aligned_62k.jsonl   官方格式(音符+和弦+对齐,462MB)
│   ├── melody_notes_aligned_62k.jsonl 扁平 notes 版(434MB)
│   ├── 和弦验证报告.md                闭环 99.92%/音符级 100% + 全量统计
│   └── scripts/                       生成脚本(同 E旋律粗对齐/62k全量/scripts/)
└── 存档_rmvpe_octave_detection/ ← 4/28 RMVPE 代码存档(17k 首那套)
```

## 复现步骤

```bash
# ① 节拍检测(详见 A-audio-crop-and-beat/README.md)
cd A-audio-crop-and-beat/scripts
./run_full.sh    # 路径按机器调整:METADATA / AUDIO_DIR / SHEETSAGE

# ② 旋律转换(详见 B-raw2json/README.md)
python3 B-raw2json/convert_melody_62k.py

# ②' 回绕歌(待办,详见 B1-wrap-around/README.md)
cd B1-wrap-around && python3 convert_wrap_62k.py

# ③ 分离(详见 C-vocal-separation/scripts/separate_stems_v2.py)
CUDA_VISIBLE_DEVICES=1 python separate_stems_v2.py --shard 0 --num-shards 2 ...

# ④ RMVPE(详见 D-melody-extraction/rmvpe/run_rmvpe_demucs_batch.py)
CUDA_VISIBLE_DEVICES=1 python run_rmvpe_demucs_batch.py --shard 0 --num-shards 6 --batch-size 8 ...

# ⑤ chroma 粗对齐(详见 E旋律粗对齐/62k全量/)
python3 extract_start_beat_62k.py ... && python3 build_alignment_62k.py ...
# ⑤' 合并最终数据集(官方格式, melodies_62k.jsonl × aligned_62k.jsonl)
python3 E旋律粗对齐/62k全量/scripts/merge_notes_seconds_62k.py
```

## 大文件本地路径(不备份本体,运行时按需读取)

| 文件 | 本地路径 | 大小 |
|---|---|---|
| raw 元数据 | `/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl` | 330,116 行 |
| 源音频 | `/mnt/ssd/eoin/audio_full/` | 62,161 个 wav |
| 任务清单 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/tasks.jsonl` | 87MB |
| 检测结果 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl` | 1.7GB |
| 裁剪音频 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/audio/` | 62,049 个 wav |
| 分离输出(v2) | `C-vocal-separation/out/vocals/` + `novocals/`(本仓库,gitignore) | 2×32GB mp3 |
| 旋律标注 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl` | 57,920 首 |
| 起拍结果 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/start_beats_62k.jsonl` | 55,111 首 |
| 对齐结果 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl` | 54,873 首 |
| 完整自包含记录 | `G和弦对齐/hooktheory_full_62k.jsonl`（打包版）\| `chroma对齐报告/hooktheory_full_62k.jsonl`（流水线版） | 54,873 首(790MB,音符+和弦+对齐+打分+final_beats+路径+音频) |
| 官方格式(音符+和弦+对齐) | `G和弦对齐/hooktheory_aligned_62k.jsonl`（打包版）\| `chroma对齐报告/...`（流水线版） | 54,873 首 / 273.8 万音符 + 81.8 万和弦(462MB) |
| 逐音符扁平版(旧) | `G和弦对齐/melody_notes_aligned_62k.jsonl`（打包版）\| `chroma对齐报告/...`（流水线版） | 54,873 首 / 273.8 万音符 + 81.8 万和弦(434MB) |
| RMVPE f0(7/7 批) | `/mnt/ssd/lian/ds/rmvpe_hooktheory_f0/` | 19,451 个 npy |
| RMVPE f0(62k 批) | `/mnt/ssd/lian/ds/rmvpe_demucs_f0/` | 62,048 个 npy(~600MB) |
| 可视化频谱图 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/visualization_10/spectrogram/` | 21MB |

## 节拍检测流水线(从音频到 final_beats,细节)

```
raw 元数据 (330,116 行 / 62,161 唯一任务)
        ▼
[1] prepare_tasks.py        读取元数据 + 音频目录 → tasks.jsonl + 审计
        ▼
[2] ffmpeg 读取音频         sync 区间解码(44100Hz mono float32,2s padding)
        ▼
[3] SheetSage Docker        DBNDownBeatTracker (madmom),BPM = raw ±20%
        ▼
[4] 裁剪 final_beats        [crop_start, crop_end) → cropped_seconds
        ▼
[5] results.jsonl           62,049 首 ok,含全部审计字段
```

关键配置:44100Hz 单声道 pcm_s16le、padding 2s、80 workers、sha256 锁定代码。

## ① 节拍检测结果怎么用（results.jsonl 数据说明）

> 完整说明（含三个时间坐标系图解、字段表、可视化代码、数据质量）：**见 [`A-audio-crop-and-beat/README.md`](A-audio-crop-and-beat/README.md)**

**预测节拍在哪：每行的 `final_beats[]`。** 取 `cropped_seconds` 就是它在裁剪 WAV（`audio/xxx.wav`）里的秒数，直接对齐视频时间轴。

```python
import json
r = json.loads(open('results.jsonl').readline())   # 一行 = 一首歌
wav   = 'audio/' + r['audio_file']                 # 该歌裁剪音频
beats = r['final_beats']                           # ← 预测节拍（最终产物）
for b in beats:
    t  = b['cropped_seconds']    # 画竖线位置（秒，相对裁剪 wav）
    d  = b['is_downbeat']        # 强拍(每小节第1拍)画粗线/换色
    p  = b['position_in_bar']    # 小节内位置 1-4，可标注
    s  = b['source_seconds']     # 对齐原曲视频时用它
```

每行关键字段：

| 字段 | 含义 |
|---|---|
| `audio_file` / `output_audio_path` | 对应 `audio/` 下的 wav（文件名 = `task_id` + `.wav`） |
| `final_beats[]` | **最终节拍**（只含裁剪区间内）：`cropped_seconds`(裁剪 wav 内时间) / `source_seconds`(原曲时间) / `is_downbeat` / `position_in_bar` |
| `context_beats[]` | 检测器原始输出（含前后 2s padding 的全部拍子，排查用，**无** `cropped_*` 字段） |
| `final_beat_count` | 最终拍数（显示用它，别用 `context_beat_count`） |
| `crop_start/end_sample_44100` | 裁剪区间（= syncStart/syncEnd） |
| `bpm_hint` / `meter_hint` | 元数据 BPM / 拍号提示 |
| `hooktheory_id` / `song` | 回连 Hooktheory 元数据 |

**数据质量**：62,161 行中 `status=ok` 62,049 首（有 `final_beats`）；其余 112 首无节拍
（`skipped_source_too_short` 83 / `invalid_raw_sync` 20 / `sync_out_of_source_range` 9），**用前先过滤**：

```python
rows = [json.loads(l) for l in open('results.jsonl')]
ok   = [r for r in rows if r['status'] == 'ok']      # 62,049 首
```

现成参考实现：`Sample-check/render_check_video.py`（chroma + MIDI + 节拍网格检查视频，直接消费 `final_beats`）。

## ⑤ 对齐结果怎么用（最终数据集,官方 hooktheory.json 格式标准）

**完整自包含记录** `hooktheory_full_62k.jsonl`：每首一行 = 元数据/路径/音频信息 +
打分 + 裁剪节拍检测（final_beats）+ 对齐 + 音符，所有信息一个文件拿齐：

```json
{"song_id": "My Shit_yvmrrN_VmOW", "hooktheory_id": 1398502, "song": "My Shit",
 "audio_file": "...", "source_audio_path": "...", "output_audio_path": "...",
 "bpm_hint": 78, "source_duration_seconds": 182.4,
 "sync_start_seconds": 9.12, "sync_end_seconds": 33.76,      // 裁剪区间(原曲坐标)
 "final_beats": [{"cropped_seconds": 0.15, "source_seconds": 9.272,
                  "detector_relative_seconds": 2.15, "is_downbeat": true,
                  "position_in_bar": 1}, ...],                 // madmom 裁剪检测拍
 "alignment": {"refined": {"beats": [...], "times": [...]}},
 "beat_offset": 0, "start_sec": 0.15, "margin": 0.0749,
 "used_ratio": 1.0, "n_notes": 71, "score": 0.4368,           // 打分信息
 "annotations": {"num_beats": 32, "meters": [...], "keys": [...],
                 "melody": [...],
                 "harmony": [{"onset": 0, "offset": 1.5, "root_pitch_class": 10,
                              "root_position_intervals": [4, 3], "inversion": 0,
                              "onset_seconds": 0.15, "offset_seconds": 1.305}, ...]}}
```

- `final_beats`：madmom 在**裁剪音频**上的检测拍，每拍同时带三个坐标系
  （`cropped_seconds` 视频轴 / `source_seconds` 原曲轴 / `detector_relative_seconds`
  检测器轴）+ `is_downbeat` / `position_in_bar`；对齐映射就是它的子集
  （`alignment.times[k] = final_beats[beat_offset + beats[k]]`，逐拍核对 0 不一致）。
- 精简版 `hooktheory_aligned_62k.jsonl`（音符+对齐，无 final_beats/路径/打分）与
  `melody_notes_aligned_62k.jsonl`（扁平 notes 形式）同源，二选一或搭配用。
- 生成：`E旋律粗对齐/62k全量/scripts/build_full_record_62k.py`（完整版）、
  `merge_notes_seconds_62k.py`（精简版）。

结构与官方 `hooktheory.json`（服务器 `Hooktheory-all/hooktheory.json`，26,175 首那套）
一致——秒放在 `alignment`（每拍一个），音符放在 `annotations`（用乐谱拍）：

```json
{"song_id": "My Shit_yvmrrN_VmOW",
 "alignment": {"refined": {"beats": [0,1,2,...], "times": [0.15,0.92,1.69,...]}},
 "annotations": {"num_beats": 32, "meters": [...], "keys": [...],
   "melody": [{"onset": 3.5, "offset": 3.75, "octave": 0, "pitch_class": 7,
               "onset_seconds": 2.84, "offset_seconds": 3.035}],
   "harmony": []}}
```

**与官方格式的对应**（服务器 hooktheory.json schema）：

| 官方字段 | 我们的字段 | 说明 |
|---|---|---|
| `alignment.refined.beats/times` | 同左 | 官方有 `user`/`refined` 两级，我们只有最终 chroma 对齐一级，归入 `refined` |
| `annotations.melody[].onset/offset` | 同左 | 乐谱拍，0 起，与官方一致 |
| `annotations.melody[].octave/pitch_class` | 同左 | octave 为 raw 相对八度（几乎全 0），真实音高需 F八度修正的 anchor 偏移（见下） |
| `annotations.num_beats/meters/keys` | 同左 | 同 melodies_62k.jsonl |
| `annotations.harmony` | ✅ 同左 | 官方格式和弦，源自 processed_hooktheory.jsonl（54,452 首有和弦，81.8 万个），加秒字段 |
| 音符秒字段 | **扩展**：`onset_seconds`/`offset_seconds` | 官方没有逐音符秒（官方靠 alignment 换算）；应你要求直接给出，等价于对 `alignment.refined` 插值 |

**秒的换算规则**（与官方格式一致）：`times[k]` = 乐谱拍 `beats[k]` 的音频秒
（**cropped_seconds 坐标系**，对齐裁剪视频；原曲秒 = 加裁剪偏移）。
音符落在拍上 → 直接取；分数拍 → 相邻对齐拍线性插值；拍范围外 → 按边缘拍速外推，
外推音符带 `"extrapolated": true`（54,873 首中 36,208 首含外推音符，占 6.4% 音符；
严格用可先过滤）。

**来源链路**（对齐是什么）：
```
madmom 节拍检测(final_beats, results.jsonl) → chroma 起拍选 beat_offset
→ aligned_62k.jsonl(times[k] = final_beats[beat_offset + beats[k]], 逐拍核对 0 不一致)
→ 本文件(音符 × 对齐, 插值/外推得秒)
```

**拍级中间件** `aligned_62k.jsonl`（调试/质检用，含 `beat_offset`/`start_sec`/
`margin`/`used_ratio`/`n_notes`/`score`）：每首的乐谱拍→音频秒映射，覆盖范围 =
检测节拍区间，区间外按边缘拍速外推。

**扁平版** `melody_notes_aligned_62k.jsonl`（旧格式，同一数据的 `notes` 扁平形式，
两文件内容一致，二选一即可）。

生成：`E旋律粗对齐/62k全量/scripts/merge_notes_seconds_62k.py`。

## 待办总览(按依赖顺序)

1. ✅ **③ Demucs 分离完成**(8/10,62,048 vocals,放弃 1 首 2.4h 异常)
2. ✅ **④ RMVPE 62k 全量完成**(8/10,62,048 f0,ds/rmvpe_demucs_f0/)
3. ⏳ **⑦ 精对齐(待启动,③④ 已完成)**:
   - vocal vs 伴奏 chroma 打分比较(6924 子集 5,251 首可先行)
   - 人声旋律歌 RMVPE 精对齐
   - voiced 判据 + 6924 标定阈值(计划见 E旋律粗对齐/README.md)
4. ❌ **B1 回绕歌转换**(4,129 首,脚本已备)
- **Sample-check 渲染的 MIDI 范围窄**(如 My Shit 仅 7 半音):raw 相对八度标注
  octave 几乎全 0,非渲染压缩。需 F八度修正(octave_rmvpe.jsonl 的 shift)
  定每首 anchor 后,MIDI 才落在真实音高区。
- aligned_62k.jsonl 已补 score 字段(源自 start_beats_62k.jsonl)。
