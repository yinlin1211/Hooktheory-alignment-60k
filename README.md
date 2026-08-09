# Hooktheory-alignment-60k

62k Hooktheory 对齐数据集流水线的可复现备份(2026-08 构建)。

## 目录结构

```
Hooktheory-alignment-60k/
├── README.md                  ← 本文件:流水线总览 + 复现步骤
├── A-audio-crop-and-beat/     ← ① 音频裁剪和节拍检测
├── B-raw2json/                ← ② 旋律转换:raw JSONL → 旋律标注
├── B-wrap-around/             ← ②' 回绕歌特别处理(旋律转换阶段的分支,4,129 首待处理)
├── C-vocal-separation/        ← ③ Demucs 人声分离(62,049 首,已完成)
├── D-melody-extraction/       ← ④ 旋律提取:chroma 起拍 + RMVPE 音高
└── 存档_chroma对齐/           ← chroma 对齐归档(62k 全量代码 + 6924 验证 + 实验日志)
    ├── scripts/               ← 核心代码 (prepare_tasks.py / process_tasks.py / run_full.sh)
    ├── config/                ← 运行配置 (run_config.json / input_audit.json,含 sha256)
    ├── logs/                  ← 全量运行日志 (full.log)
    ├── docs/                  ← 报告 (README / report.md / 实验报告)
    ├── visualization/         ← 裁剪一致性可视化 (build_viz.py + 前端 + data/svl)
    └── detector-src/          ← SheetSage (Donahue 2022) 检测器源码 + Docker 配置
                                (tasks.jsonl 任务清单运行时会自动生成,未备份)
```
```

## 节拍检测流水线(从音频到 final_beats)

```
raw 元数据 (unprocessed_hooktheory.jsonl, 330,116 行 / 62,161 唯一任务)
        │
        ▼
[1] prepare_tasks.py          读取元数据 + 音频目录,生成任务清单 tasks.jsonl
        │                     (去重、sync 区间校验,产出 input_audit.json 审计)
        ▼
[2] ffmpeg 读取音频           从源 wav (audio_full/) 按 sync 区间解码
        │                     (44100 Hz 单声道 float32,atrim 到 crop 区间 + 2s padding)
        ▼
[3] SheetSage Docker 检测节拍 容器内 DBNDownBeatTracker (madmom)
        │                     BPM 范围 = raw BPM ±20%,4/4 拍提示
        ▼
[4] 裁剪 final_beats          把 context 检测节拍筛选进 [crop_start, crop_end) 区间
        │                     减去 crop_start → cropped_seconds
        ▼
[5] results.jsonl            每任务一行 JSON,含 final_beats / context_beats / 全部审计字段
                             62,049 首 ok(62,161 任务)
```

关键配置(见 `config/run_config.json`):
- 采样率 44100 Hz 单声道,输出 pcm_s16le,padding 2 秒
- 检测器 `DBNDownBeatTracker`,meter 提示 4 拍/小节,BPM 范围 = 提示值 ±20%
- 80 workers 并行,逐任务追加写 results.jsonl
- `code_bundle_sha256` 锁定代码版本(process_tasks.py + beat_track.py + utils.py)

## 复现步骤

```bash
# 1. 准备输入(路径需按当前机器调整)
METADATA=/path/to/unprocessed_hooktheory.jsonl   # raw 元数据(330k 行)
AUDIO_DIR=/path/to/audio_full                    # 源音频(62,161 个 wav)

# 2. 跑全量流水线(等价于 run_full.sh)
cd A-audio-crop-and-beat/scripts
./run_full.sh    # 会自动:prepare_tasks.py 生成 tasks.jsonl → 检查 Docker 镜像 → 80 进程并行处理

# 3. 校验可复现性
# run_config.json 里的 metadata_sha256 / code_bundle_sha256 应与实际输入一致
sha256sum $METADATA
sha256sum sheetsage/beat_track.py sheetsage/utils.py scripts/*.py
```

依赖:Docker 镜像 `chrisdonahue/sheetsage:latest`(id 见 run_config.json)、
ffmpeg、Python 3(concurrent.futures, 80 workers)。检测器源码在 `detector-src/`。

## 输出格式(results.jsonl 每行)

```json
{
  "task_id": "歌曲名_id", "status": "ok",
  "bpm_hint": 118, "meter_hint": 4,
  "final_beat_count": 56,
  "final_beats": [{"cropped_seconds": 0.11, "is_downbeat": true, "position_in_bar": 1, ...}],
  "context_beats": [68 个检测器原始节拍],
  "source_duration_seconds": 166.3,        // 源音频时长
  "crop_start_sample_44100": ..., "crop_end_sample_44100": ...,
  "sync_mode": "youtube-sync-mode-test",   // 用户标注 sync 区间
  "detector_command": [...], "canonical_decode_command": [...]
}
```

## 大文件本地路径(不备份本体,运行时按需读取)

| 文件 | 本地路径 | 大小 |
|---|---|---|
| raw 元数据 | `/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl` | 330,116 行 |
| 源音频 | `/mnt/ssd/eoin/audio_full/` | 62,161 个 wav |
| 任务清单 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/tasks.jsonl` | 87MB |
| 检测结果 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl` | 1.7GB |
| 裁剪音频 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/audio/` | 62,049 个 wav |
| vocal stems | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/stems/vocals/` | 62,049 个 mp3 (32GB) |
| 可视化频谱图 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/visualization_10/spectrogram/` | 21MB |
| 可视化产物 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/visualization_10/viz.html` 等 | 38MB / 54MB zip |

## 已知限制

- 4,129 首回绕歌(beat 在段边界重置)在全量运行前被 `convert_melody_62k.py` 跳过,
  节拍检测本身对它们仍正常(有音频的都检测了)
- 上游流程(旋律转换、chroma 起拍、Demucs 分离)不在本目录,见 Hooktheory-all 项目根
