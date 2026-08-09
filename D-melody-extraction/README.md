# melody-extraction: 旋律提取(chroma 起拍 + RMVPE 音高)

62k 数据流水线的旋律提取环节,含两条线:**chroma 起拍提取**(8/8 已完成全量)
和 **RMVPE 音高提取**(7/7 跑过一批 userclip,Demucs 全量后的批次待办)。

## 一、chroma 起拍提取(已完成,62k 全量)

从音频 chroma 确认乐谱**起拍位置**(beat_offset:谱面拍 0 对应检测节拍的
哪个索引),是 62k 对齐的核心方法。

```
scripts (chroma/):
  chroma_beat_offset_core.py   ← 核心实现(提取+打分+禁止越界规则)
  extract_start_beat_62k.py    ← 62k 单首提取(音符→chroma 打分,beat_offset ±8)
  run_start_beat_62k.py        ← 62k 多进程入口
  render_err8_v2.py            ← ±8 误差歌渲染可视化
  build_alignment_62k.py       ← 组装 aligned_62k.jsonl(乐谱拍→音频秒映射)
```

运行结果(6924 验证集,mix 音频):

| 设置 | 准确率 |
|---|---|
| chroma 原始(±8 全范围) | 94.57% |
| **+ 禁止越界(used_notes≥0.8)** | **96.22%** |
| vocal 对照 | 96.50% |

- 62k 实际产出 55,111 首起拍 → 组装 aligned_62k 54,873 首
- 剩余错误:±1 占 54%(chroma 固有缺陷,67% 低置信可过滤,33% 需 RMVPE
  交叉验证);±5~8 真值远 18%
- 详细方法见 `docs/chroma_report.md`

## 二、RMVPE 音高提取(一批已完成,Demucs 批次待办)

从人声提取 F0 音高(10ms/frame,Hz,0=unvoiced),用于 chroma ±1 错误
的交叉验证。

```
scripts (rmvpe/):
  rmvpe_extract.py        ← 提取脚本(复用 STARS 的 RMVPE 模型)
  rmvpe_shard0~3.log      ← 7/7 批次运行日志(4 shard 全部 FINISHED)
```

**7/7 已跑批次**(userclip 输入):
- 输入:`/mnt/ssd/zyhuang/Hooktheory_stems_melband_roformer_userclip/`
  (`*_vocals.flac`,melband roformer 分离的 userclip 批)
- 输出:`/mnt/ssd/lian/ds/rmvpe_hooktheory_f0/`(**19,451 个** `*_f0.npy`,212MB)
- 完成统计:shard0:4863 | shard1:4864 | shard2:4862 | shard3:4862
  (约 7.5 首/s,各 ~11 分钟)

**待办(Demucs 全量批次)**:Demucs 62,049 首 vocals(8/9 完成,
`C-vocal-separation/` 见仓库)之后的 RMVPE 提取尚未跑。跑法:

```bash
# 输入换成 Demucs vocals,输出到新目录
CUDA_VISIBLE_DEVICES=0 python rmvpe_extract.py --shard 0 --num-shards 4 \
  --input-dir <demucs_vocals_dir> --pattern "*.mp3" --output-dir <out>
```

依赖:STARS RMVPE 模型 `/mnt/ssd/lian/ds/STARS-main/checkpoints/rmvpe/model.pt`。

## 产物本地路径(不备份本体)

| 产物 | 路径 |
|---|---|
| 起拍结果 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/start_beats_62k.jsonl`(8.8MB,55,111 首) |
| 对齐结果 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl`(33MB,54,873 首) |
| RMVPE f0 | `/mnt/ssd/lian/ds/rmvpe_hooktheory_f0/`(19,451 个 npy,212MB) |
| RMVPE 模型 | `/mnt/ssd/lian/ds/STARS-main/checkpoints/rmvpe/model.pt` |
