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
  scripts/merge_notes_seconds_62k.py  合并逐音符秒级标注(melodies × aligned)
  scripts/build_full_record_62k.py    合并完整自包含记录(+final_beats/路径/打分)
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
| 完整自包含记录 | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/hooktheory_full_62k.jsonl`(54,873 首,音符+和弦+对齐+打分+final_beats+路径+音频,`scripts/build_full_record_62k.py` 生成) |
| 官方格式(音符+和弦+对齐) | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/hooktheory_aligned_62k.jsonl`(54,873 首 / 273.8 万音符 + 81.8 万和弦,`scripts/merge_notes_seconds_62k.py` 生成) |
| 逐音符扁平版(旧) | `/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melody_notes_aligned_62k.jsonl`(同上) |

## 两段式对齐计划(待办,2026-08-09 设计)

**目标**:chroma 粗对齐整体已 96.22%,但 ±1 类错误(占剩余错误 54%)是
chroma 固有缺陷。计划:第一段 chroma 粗对齐,第二段对"人声旋律歌"用
RMVPE 精对齐。

```
① vocal vs 伴奏 chroma 打分比较  → 自动判定旋律在哪条轨(谁高用谁)
        │
        ▼ 伴奏 chroma 赢 = 非人声旋律歌 → 保持现状(chroma 兜底)
        ▼ vocal chroma 赢 = 人声旋律歌 → 进入第二段
② RMVPE 精对齐(人声旋律歌)
        │  用 RMVPE f0 打分替代/仲裁 chroma(±1 错误 97/102 RMVPE 胜)
        ▼
③ voiced 比例判据:melody_voiced = 旋律音符时段内 (f0>0) 帧占比
        │  高 → 人声旋律;低 → 非人声旋律
        ▼
④ 阈值标定:用 6924 真值(官方对齐)标定 melody_voiced 分界
```

### 待办清单

- [ ] **① vocal vs 伴奏 chroma 打分比较**(伴奏轨正在生成:
  `C-vocal-separation/` Demucs v2 双输出,2026-08-09 夜启动,预计次日晨完成)
  - 对每首歌:score_voc = chroma 打分(vocals)、score_acc = chroma 打分(伴奏)
  - 判定 score_voc > score_acc → 人声旋律
  - 6924 子集(5,251 首有 7/7 批伴奏 flac)可先行验证判据区分度
- [ ] **② vocal 好的歌换 RMVPE 精对齐**:RMVPE f0 打分(音符时段
  f0→pitch_class 匹配率 × voiced),对人声旋律歌仲裁 chroma 的 beat_offset
- [ ] **③ voiced 判据**:melody_voiced = Σ(音符时段 voiced 比例 × 时长)/Σ(时长);
  短音符统计不稳,建议按时长加权或只统计 ≥2 拍长音符
- [ ] **④ 6924 真值标定阈值**:统计 melody_voiced 分布与"哪种方法选对"的
  关系,找准确率交叉点;边界带(0.3~0.5)退回 chroma 兜底
- [ ] **量纲对齐**:chroma 打分(能量均值)与 RMVPE 打分(匹配率)指标不同,
  不能直接 max 比较——优先 voiced 门控切换,或候选内 min-max 归一化/排序融合

### 为什么这么做(已有证据)

- ±1 失败样本:RMVPE 97/102 胜 chroma(6924 裁判实验)→ vocal 歌 RMVPE 更准
- 非人声旋律歌:vocals 轨无旋律,f0 基本全 0,chroma(mix/伴奏)兜底
- vocal 对照 96.50% ≈ mix 96.22% → 混合后应同时优于两者(各取所长)

## 相关模块

- 旋律转换(起拍打分的音符输入):`/mnt/ssd/lian/Hooktheory-all/Hooktheory-alignment-60k/B-raw2json/`
- 节拍检测(final_beats):`.../A-audio-crop-and-beat/`
- RMVPE 交叉验证(±1 错误):`.../D-melody-extraction/`
