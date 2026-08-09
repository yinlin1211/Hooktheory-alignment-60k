# 可复现节拍检测与音频裁剪实验报告
# Reproducible Beat Detection and Audio Cropping Experiment Report

**报告状态 / Status:** Interim report. The 62,161-task full run was still
running when this report was written; all claims about final completion are
therefore excluded.

**报告时间 / Report time:** 2026-08-06 13:30 CST

## 1. 实验目标 / 1. Objective

### 中文

本实验的目标是建立一套可逐步溯源、可重复运行的 Hooktheory 音频裁剪和
节拍检测流程。最终音频边界严格由原始 `syncStart` 和 `syncEnd` 决定，
而不是由 madmom 检测出的最近 beat 或 downbeat 决定。前后各 2 秒只作为
节拍检测上下文，不进入最终裁剪音频。

可复现性的验收标准不是“误差大约小于 5 ms”，而是同一输入和同一环境
重复运行时：

- 起止采样点完全相同；
- context 和 final beat 的采样点完全相同；
- 最终 WAV 的 SHA256 完全相同；
- 失败或跳过原因完全可解释。

### English

The goal is to establish a traceable and reproducible Hooktheory audio
cropping and beat-detection pipeline. The final audio boundary is determined
strictly by the original `syncStart` and `syncEnd` values, not by the nearest
beat or downbeat returned by madmom. Two seconds of padding on each side is
used only as beat-detection context and is never included in the final crop.

The acceptance criterion is stricter than an approximate 5 ms tolerance. For
the same inputs and environment, repeated runs must produce:

- identical crop start and end samples;
- identical context and final beat sample positions;
- identical final WAV SHA256 hashes;
- explicit and reproducible reasons for all failures or skips.

## 2. 输入数据与范围 / 2. Inputs and Scope

### 中文

本次流程使用以下只读输入：

| 项目 | 路径或数量 |
|---|---|
| 完整音频 | `/mnt/ssd/eoin/audio_full` |
| Hooktheory 原始 JSONL | `/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl` |
| SheetSage 代码 | `/mnt/ssd/lian/Hooktheory-all/dhooge/sheetsage` |
| 音频文件数量 | 62,161 |
| JSONL 原始记录数量 | 330,116 |
| 匹配到音频的元数据行数 | 262,434 |
| 去重后的唯一音频任务数 | 62,161 |
| 有效原始 sync 区间 | 62,141 |
| 原始 sync 无效任务 | 20 |

进一步按所有匹配源行的 SHA256 核对后，14,425 个重复音频 ID 的重复行
均为整行字节完全相同，没有发现重复组内部存在不同内容的情况。任务清单
仍采用源文件顺序中的第一条记录作为驱动值，同时保存所有匹配元数据行号
和行 SHA256，避免静默丢失来源信息。

原始 JSONL 文件 SHA256：

```text
538765f6f5fd8eaa0858215dff42b6d446c86c6c84fb54be59086d4fe988f352
```

### English

The following inputs are read-only:

| Item | Path or count |
|---|---|
| Full audio | `/mnt/ssd/eoin/audio_full` |
| Raw Hooktheory JSONL | `/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl` |
| SheetSage source | `/mnt/ssd/lian/Hooktheory-all/dhooge/sheetsage` |
| Audio files | 62,161 |
| Raw JSONL records | 330,116 |
| Metadata rows matching an audio file | 262,434 |
| Unique deduplicated audio tasks | 62,161 |
| Tasks with valid raw sync intervals | 62,141 |
| Tasks with invalid raw sync | 20 |

An additional SHA256 comparison of all matching source lines confirmed that
the duplicate rows for all 14,425 duplicated audio IDs are byte-for-byte
identical. No duplicate group contained different source content. The first
source row in file order still supplies the driver values, while all matching
source line numbers and line SHA256 hashes are preserved.

## 3. 固定处理流程 / 3. Fixed Processing Pipeline

### 中文

### 3.1 sync 时间解释

如果 `isRealTimes` 为真，`syncStart` 和 `syncEnd` 直接解释为秒；如果该
字段缺失或为假，则按照原始裁剪程序的规则，将它们解释为完整音频时长的
比例：

```text
sync_start_seconds = raw_syncStart * source_duration
sync_end_seconds   = raw_syncEnd   * source_duration
```

### 3.2 整数采样边界

输出采样率固定为 44,100 Hz。所有最终边界使用同一个非负时间取整规则：

```text
sample(t) = floor(t * 44100 + 0.5)
```

最终音频使用半开采样区间：

```text
[crop_start_sample, crop_end_sample)
```

因此最终目标长度严格为：

```text
crop_samples = crop_end_sample - crop_start_sample
```

44.1 kHz 下一个采样约为 0.0227 ms，因此最终裁剪边界使用的是采样点
级别，而不是浮点毫秒字符串。

### 3.3 规范化 PCM 时间轴

针对每个源文件，FFmpeg 从源文件时间轴开头开始解码，并固定为：

```text
44.1 kHz
mono
float32
source PTS normalized to zero
```

然后按采样点提取 context：

```text
context_start = max(0, crop_start_sample - 2 * 44100)
context_end   = crop_end_sample + 2 * 44100
```

该规范化 context 是本流程的唯一音频时间轴。它被保存为逐条的 float32
WAV，并记录原始 PCM SHA256 和 context WAV SHA256。

### 3.4 节拍检测和最终裁剪共用 context

madmom/`DBNDownBeatTracker` 读取上述同一份规范化 context；最终 PCM16
WAV 也直接从同一份 context 中切出：

```text
final_context_slice =
    context[crop_start_sample - context_start :
            crop_end_sample   - context_start]
```

这一步消除了“检测用 librosa 解码一次、裁剪用 FFmpeg 再解码一次”带来的
时间轴差异。

最终 WAV 固定为：

```text
WAV / PCM signed 16-bit / 44.1 kHz / mono
```

### 3.5 context beat 与 final beat

每个检测节拍保存三种信息：

- detector 相对 context 的时间；
- 完整音频时间轴上的绝对采样点；
- 如果它落在 sync 区间内，则保存裁剪后相对时间和采样点。

最终节拍的选择规则是：

```text
crop_start_sample <= beat_source_sample < crop_end_sample
```

sync 起点位于小节中间时，不人为补一个 0 秒节拍；只保留实际检测到的
节拍，并保留 `position_in_bar` 和 `is_downbeat`。

### 3.6 运行环境

本次运行使用 dhooge 的 SheetSage Docker，但不暴露 GPU：

```text
Docker image:
  chrisdonahue/sheetsage:latest
  image id:
  sha256:4fd8f03a4b8b41f1e548dfab6e71e0ec588768527d0ced77562c089183be77fc

Python: 3.6.9
FFmpeg: 4.3.2
madmom: 0.16.1
Workers: 80 CPU processes
SHEETSAGE_MADMOM_NUM_THREADS: 1
GPU: disabled
```

### English

### 3.1 Sync interpretation

When `isRealTimes` is true, `syncStart` and `syncEnd` are interpreted as
seconds. When the field is absent or false, the original cropping rule is
used and the values are interpreted as fractions of the full-audio duration:

```text
sync_start_seconds = raw_syncStart * source_duration
sync_end_seconds   = raw_syncEnd   * source_duration
```

### 3.2 Integer sample boundaries

The output sample rate is fixed at 44,100 Hz. All non-negative times use one
fixed rounding rule:

```text
sample(t) = floor(t * 44100 + 0.5)
```

The final audio uses the half-open sample interval:

```text
[crop_start_sample, crop_end_sample)
```

The exact target length is therefore:

```text
crop_samples = crop_end_sample - crop_start_sample
```

At 44.1 kHz, one sample is approximately 0.0227 ms. The boundary is therefore
defined in integer samples rather than by a floating-point millisecond string.

### 3.3 Canonical PCM timeline

For each source file, FFmpeg decodes from the beginning of the source timeline
and fixes the representation to:

```text
44.1 kHz
mono
float32
source PTS normalized to zero
```

The context is then extracted by integer sample positions:

```text
context_start = max(0, crop_start_sample - 2 * 44100)
context_end   = crop_end_sample + 2 * 44100
```

This canonical context is saved as a per-item float32 WAV. Both the raw PCM
SHA256 and the context WAV SHA256 are recorded.

### 3.4 Shared context for detection and cropping

madmom/`DBNDownBeatTracker` reads this exact canonical context. The final
PCM16 WAV is also sliced from the same context:

```text
final_context_slice =
    context[crop_start_sample - context_start :
            crop_end_sample   - context_start]
```

This removes timing differences caused by decoding once with librosa for
detection and again with FFmpeg for cropping.

The final WAV format is fixed to:

```text
WAV / PCM signed 16-bit / 44.1 kHz / mono
```

### 3.5 Context beats and final beats

Each detected beat records:

- detector-relative time within the context;
- absolute source-timeline sample position;
- crop-relative time and sample position when it falls inside the sync interval.

The final beat filter is:

```text
crop_start_sample <= beat_source_sample < crop_end_sample
```

No synthetic beat is inserted at time zero when the sync start falls in the
middle of a bar. The detected bar position and downbeat flag are preserved.

### 3.6 Runtime environment

The experiment uses the dhooge SheetSage Docker image without GPU exposure:

```text
Docker image:
  chrisdonahue/sheetsage:latest
  image id:
  sha256:4fd8f03a4b8b41f1e548dfab6e71e0ec588768527d0ced77562c089183be77fc

Python: 3.6.9
FFmpeg: 4.3.2
madmom: 0.16.1
Workers: 80 CPU processes
SHEETSAGE_MADMOM_NUM_THREADS: 1
GPU: disabled
```

## 4. 如何证明可复现 / 4. Reproducibility Evidence

### 中文

### 4.1 双次独立 pilot

同一批 8 条样本被放到两个完全独立的输出目录中运行两次。样本包含
AAC、Opus、48 kHz PCM 和音频边界情况。

两次运行的比较字段包括：

- canonical context 原始 PCM SHA256；
- canonical context WAV SHA256；
- 最终 WAV SHA256；
- madmom 原始输出 SHA256；
- context beat 数组；
- final beat 数组；
- 跳过状态和短缺采样数。

结果：

```text
8 tasks compared
0 content mismatches
7 ok
1 skipped_source_too_short
```

### 4.2 500 条、80 并发验证

验证集使用 500 条确定性任务，包含：

```text
AAC: 163
Opus: 181
PCM: 156
```

验证结果：

```text
499 ok
1 skipped_source_too_short
0 generic errors
```

499 条成功样本全部满足：

```text
output_samples == crop_samples
actual_context_samples >= final_end_index_in_context
```

验证总耗时约 159.98 秒。平均单任务耗时约 14.23 秒，中位数约
13.39 秒，最长约 83.15 秒。输出占用约为：

```text
final audio: 约 956 MB
canonical context: 约 2.2 GB
```

### 4.3 JSONL 逐条落盘

主进程每完成一条任务就追加一行 JSONL 并立即 flush。每条记录包含：

- 原始 metadata 行号和行 SHA256；
- 原始和解析后的 sync；
- source duration 和 source stream 信息；
- context 请求区间和实际区间；
- canonical context 哈希；
- detector 命令、原始输出哈希和 beat 数组；
- final beat 数组；
- 最终 WAV 参数、采样数和 SHA256；
- 状态、错误、跳过原因和耗时。

因此中断后可以根据已有 task ID 续跑，并能区分旧记录、成功记录和真正
失败记录。

### English

### 4.1 Two independent pilots

The same 8 tasks were executed twice into two independent output directories.
The sample set included AAC, Opus, 48 kHz PCM, and source-boundary cases.

The comparison covered:

- canonical context raw PCM SHA256;
- canonical context WAV SHA256;
- final WAV SHA256;
- madmom raw-output SHA256;
- context beat arrays;
- final beat arrays;
- skip status and shortfall sample counts.

Results:

```text
8 tasks compared
0 content mismatches
7 ok
1 skipped_source_too_short
```

### 4.2 500-task, 80-worker validation

The validation set contained 500 deterministic tasks:

```text
AAC: 163
Opus: 181
PCM: 156
```

Results:

```text
499 ok
1 skipped_source_too_short
0 generic errors
```

All 499 successful tasks satisfied:

```text
output_samples == crop_samples
actual_context_samples >= final_end_index_in_context
```

The validation took approximately 159.98 seconds. The mean task time was
approximately 14.23 seconds, the median was 13.39 seconds, and the maximum was
83.15 seconds. Storage use was approximately:

```text
final audio: 956 MB
canonical context: 2.2 GB
```

### 4.3 Per-item JSONL persistence

The parent process appends and flushes one JSON object immediately after every
completed task. Each record contains:

- source metadata line numbers and line SHA256;
- raw and resolved sync values;
- source duration and stream information;
- requested and actual context intervals;
- canonical context hashes;
- detector command, raw-output hash, and beat arrays;
- final beat arrays;
- final WAV format, sample count, and SHA256;
- status, error or skip reason, and elapsed time.

An interrupted run can therefore resume by task ID while retaining explicit
provenance for successes, skips, and failures.

## 5. 遇到的问题与解决方案 / 5. Problems and Resolutions

| 问题 / Problem | 解决方案 / Resolution |
|---|---|
| full 音频容器混合，扩展名都是 `.wav` 但实际包含 AAC、Opus 和 PCM | 不依据扩展名判断格式；用 FFmpeg/ffprobe 读取实际音频流，并统一建立 canonical PCM 时间轴。 / Do not trust the extension; inspect the actual stream and build one canonical PCM timeline. |
| 最终 WAV 曾出现计划 1,129,789 samples、实际 1,129,539 samples 的情况 | 不补静音；不再使用独立的 seek-and-duration crop。先生成 canonical context，再从同一 PCM 按整数 sample 切片。若实际源确实覆盖不到 syncEnd，则跳过并记录。 / Do not add silence and do not use an independent seek-and-duration crop. Slice from the canonical context; skip and record a true source shortfall. |
| 前后 2 秒在音频开头或结尾不可用 | 这是预期边界情况。只要 sync 区间本身可覆盖，就继续检测并记录 context 被截短；如果 syncEnd 本身不可覆盖，则不检测并跳过。 / This is expected at source boundaries. Continue if the sync interval is covered; otherwise skip before detection. |
| 检测和裁剪使用不同解码路径可能造成 ms 级偏移 | madmom 和 final crop 共用同一份 canonical context。 / Use the same canonical context for both madmom and final cropping. |
| JSONL 存在重复记录 | 匹配音频 ID 的重复源行已通过 SHA256 证明整行完全相同；按 ID 确定性去重，同时保留所有源行号和行哈希。 / SHA256 proved that duplicate source rows for matched audio IDs are byte-identical; deduplicate by ID while retaining all source references. |
| 旧方法的部分结果可能与新方法混合 | 新 canonical 全量使用独立目录 `canonical_full_20260806`；旧目录保留但不续用。 / The canonical full run uses a separate directory; the old partial run is not reused. |
| 长 context 任务耗时较长 | 500 条验证中的最长任务约 83 秒，已确认不是死锁；正式运行记录每条耗时，后续可增加 detector timeout。 / The longest validation task took about 83 seconds and completed; per-task timing is recorded, and a detector timeout can be added if needed. |

## 6. 当前全量状态 / 6. Current Full-run Status

### 中文

正式全量输出目录：

```text
/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806
```

报告生成时的日志 checkpoint：

```text
3,500 / 62,161 completed
3,497 ok
3 skipped_source_too_short
0 generic errors at the checkpoint
```

全量容器：

```text
canonical_full_20260806
```

该全量运行仍在后台执行，因此最终成功数、最终跳过数、最终耗时和最终磁盘
占用必须等任务结束后再统计。

### English

The canonical full-run output directory is:

```text
/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806
```

The log checkpoint at report-generation time was:

```text
3,500 / 62,161 completed
3,497 ok
3 skipped_source_too_short
0 generic errors at the checkpoint
```

The full-run container is:

```text
canonical_full_20260806
```

The full run was still active when this report was generated. Final success
counts, final skip counts, total runtime, and final disk usage must be reported
after completion.

## 7. 结论与限制 / 7. Conclusion and Limitations

### 中文

在当前已完成的证据范围内，这套流程已经证明了**同一固定输入、同一固定
Docker/FFmpeg/代码环境下的采样点级可复现性**。关键原因不是把时间保留
到更多小数位，而是：

1. 用整数采样点定义边界；
2. 用同一 canonical PCM 同时完成检测和裁剪；
3. 保存中间 context、节拍、输出和源数据哈希；
4. 对源音频实际不足的情况不补数据，而是显式跳过；
5. 用独立双跑和 500 条混合格式验证进行验收。

这证明的是处理流程的可重复性，不等价于证明 madmom 的音乐语义节拍判断
始终正确。madmom 原生节拍输出约为 10 ms 网格；本实验保证的是裁剪和
记录过程可重复，而不是把节拍检测准确度提升到 1 ms。

### English

Within the evidence completed so far, the pipeline demonstrates sample-level
reproducibility for the same fixed inputs, Docker image, FFmpeg version, and
code. The result is achieved not by printing more decimal places, but by:

1. defining boundaries in integer samples;
2. using one canonical PCM timeline for both detection and cropping;
3. hashing the source metadata, canonical context, detector output, and final WAV;
4. skipping true source shortfalls instead of fabricating audio;
5. validating with two independent runs and a 500-task mixed-format test.

This establishes reproducibility of the processing pipeline. It does not prove
that madmom's musical beat interpretation is always semantically correct.
Madmom's native beat output is approximately a 10 ms grid; this experiment
guarantees repeatability of the crop and record generation, not 1 ms detector
accuracy.

## 8. 复现实验所需文件 / 8. Files Required for Reproduction

```text
/mnt/ssd/lian/Hooktheory-all/裁剪输出/scripts/prepare_tasks.py
/mnt/ssd/lian/Hooktheory-all/裁剪输出/scripts/process_tasks.py
/mnt/ssd/lian/Hooktheory-all/裁剪输出/scripts/run_full.sh
/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/run_config.json
/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/tasks.jsonl
```

The full run configuration records the image digest, source metadata SHA256,
worker count, CPU-thread environment, padding, output format, integer boundary
rule, final-beat rule, and per-record JSONL persistence rule.
