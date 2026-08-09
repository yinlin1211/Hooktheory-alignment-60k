# vocal-separation: Demucs 人声分离(62,049 首)

62k 数据流水线的音频分离环节:对全部裁剪 WAV 做 Demucs 2-stem 分离
(vocal / 伴奏),**只保存 vocals(MP3,192k)**,供后续 RMVPE 音高提取与
chroma 对齐交叉验证使用。

## 状态

**已完成**(2026-08-09 凌晨,约 8 小时):62,049 首 vocals MP3 全部就绪。

## 代码

`separate_stems.py` — 单进程脚本(每 GPU 跑一个进程):

```bash
# 用法(双卡 4 进程并行)
CUDA_VISIBLE_DEVICES=0 python separate_stems.py --task-file tasks_0.txt --out-dir <dir>
CUDA_VISIBLE_DEVICES=1 python separate_stems.py --task-file tasks_1.txt --out-dir <dir>
CUDA_VISIBLE_DEVICES=0 python separate_stems.py --task-file tasks_2.txt --out-dir <dir>
CUDA_VISIBLE_DEVICES=1 python separate_stems.py --task-file tasks_3.txt --out-dir <dir>
```

要点:
- 模型 `htdemucs`(预训练),fp16 GPU 推理,`apply_model` batch 逐首推理
- 断点续跑:输出 mp3 存在即跳过
- 只写 vocals;novocals 丢弃(内存求和即可)
- 音频通过 ffmpeg 管道从 float32 写 MP3(192k,立体声)
- 输出平铺:`<out>/vocals/<歌名_id>.mp3`

## 实际运行记录(2026-08-08 ~ 08-09)

- 任务清单:62,049 首 wav,分 4 片(每片约 1.55 万),4 进程并行(2 卡)
- 吞吐:~500 首/分钟;单首约 2.3 秒(热缓存)
- 完成统计:p0:15504/15511 | p1:15490/15496 | p2:15513/15518 |
  p3:15519/15524 → **62,049 首全部完成**
- 环境:demucs 4.1.0 + torch(CUDA),2× Tesla V100
- 注意:任务分片文件与进程日志当时在 /tmp + tmux 会话内,未落盘,
  **已随会话删除丢失**;分片可按下方复现方式重新生成

## 输出(大文件,不备份本体)

| 内容 | 本地路径 |
|---|---|
| vocals MP3 | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/stems/vocals/`(62,049 个,约 32GB) |
| 输入 WAV | `/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/audio/`(62,049 个) |

## 复现方式

```bash
# 1. 重新生成任务分片(62,049 个 wav 均分 4 片)
ls /mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/audio/*.wav | split -n l/4 - tasks_
# 2. 起 4 个进程(每卡 2 个),见上方用法
# 3. 断点续跑:已存在 mp3 自动跳过;完成后再跑一遍无副作用
```

## 下游用途

vocal 音频是 RMVPE 音高提取的输入(chroma 起拍 ±1 类错误的交叉验证),
见项目根 README 的流水线总览。
