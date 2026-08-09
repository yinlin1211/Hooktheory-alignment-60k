# E旋律粗对齐:chroma 起拍选取(chroma 对齐)

**来源**:`/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/`(62k 全量,8/8)
+ `/mnt/ssd/lian/ds/chroma对齐实验/`(6924 验证实验)
**用途**:从音频确认乐谱起拍位置(beat_offset:谱面拍 0 对应检测节拍的哪个索引),
是 62k 数据集对齐的核心方法。

## 是怎么做的

```
音符(onset/offset 拍) + 检测节拍(final_beats) + 音频 chroma
        │
        ▼ 对 beat_offset ∈ [-8, +8] 打分:
        音符拍 → 检测节拍插值 → 音频秒
        分数 = 音符时段内对应 pitch_class 的 chroma 能量均值
        │
        ▼ 禁止越界规则(核心贡献):
        used_notes / 总音符 < 0.8 → 排除该候选(大偏移把音符推出音频开头)
        │
        ▼ 选最高分:
        起拍 = beat_times[best_offset];margin = top1 − top2(区分度)
```

关键参数:`SR=22050, HOP=110(~5ms), N_FFT=4096, chroma L2 归一化`。

## 验证结果(6924 首,mix 音频)

| 设置 | 准确率 | 错误数 |
|---|---:|---:|
| chroma 原始(±8 全范围) | 94.57% | 376 |
| **+ 禁止越界(used_notes≥0.8)** | **96.22%** | **262** |
| vocal 对照 | 96.50% | 242 |

- mix + 禁止越界 ≈ vocal → 62k 直接用 mix 即可
- 剩余错误:±1 占 54%(chroma 固有缺陷,67% 低置信可过滤;33% 需
  RMVPE 交叉验证)、±5~8 真值远 18%、±2~4 重复乐句 26%

## 文件清单

```
62k全量/                  ← 8/8 全量运行(55,111 首起拍 → aligned 54,873)
  chroma_beat_offset_core.py   核心实现(提取+打分+禁止越界)
  extract_start_beat_62k.py    62k 单首提取
  scripts/run_start_beat_62k.py   62k 多进程入口
  scripts/build_alignment_62k.py  组装 aligned_62k.jsonl(乐谱拍→音频秒)
  scripts/render_err8_v2.py       误差渲染可视化
  report.md                       完整实验报告
6924验证/                 ← 验证实验
  chroma_cqt_stage1_eval.py      6924 评估(原始,vocal 口径)
  mix版/chroma_cqt_stage1_eval.py 6924 评估(mix 口径)
实验日志.md               ← 实验谱系日志
```

## 产物本地路径(不备份本体)

| 产物 | 路径 |
|---|---|
| 起拍结果 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/start_beats_62k.jsonl`(55,111 首) |
| 对齐结果 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl`(54,873 首) |
| 旋律标注 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl`(57,920 首) |

## 相关模块

- 旋律转换(起拍打分的音符输入):`/mnt/ssd/lian/Hooktheory-all/Hooktheory-alignment-60k/B-raw2json/`
- 节拍检测(final_beats):`.../A-audio-crop-and-beat/`
- RMVPE 交叉验证(±1 错误):`.../D-melody-extraction/`
