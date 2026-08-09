# 回绕歌特别处理(wrap-around songs)

**状态:待处理** — 4,129 首回绕歌在 62k 全量转换时被跳过,未进入
`melodies_62k.jsonl`。本文档记录全部研究结论与处理方案,供以后特别处理。

## 什么是回绕歌

Hooktheory 乐谱按"段"(section)组织,段边界处**拍号重置回 1**(beat 序列
下降),而不是全局累加。检测方法(与 `convert_melody_62k.py` 一致):

```python
is_wrap = any(beats[k] < beats[k-1] for k in range(1, len(beats)))
```

- **规模**:62,049 首中 **4,129 首(6.7%)**
- **典型例子**:
  - `Nara_kygzeGVBmKB`(3/4 拍):beat `[2,3,5,...,24, 2,3,...,24, 2,3,...]`,同一乐句重复 3 遍,每段从 beat 2 起(弱起)、到 24 止,中间缺拍
  - `Heaven Piercing Giga Drill_ZwxKkLGDxed`(4/4):`[1,...,28, 3,...,31]`,标准 32 拍段

## 为什么难(核心:段偏移不可靠推导)

| 发现 | 说明 |
|---|---|
| 偏移 ≠ 固定 32 拍 | 24/45/48/36/4 均出现;多段回绕累加(32→64) |
| max_beat 预测不了偏移 | 实测 max_beat=31→偏移32、25→32、29→32 |
| 偏移 = 重复乐句的真实长度 | 与末音符位置、弱起位置无关 |
| 弱起常见 | 段2 首 beat 不总为 1.0(3.5/7.0/1.5/2.0 都见过) |
| 缺拍乐句低估长度 | 3/4 拍歌 kygzeGVBmKB 乐句实际 24 拍,min/max 差只有 22 |
| 末音符跨网格 | JNgqlRAnmrz 末音符 (4.0,0.5) 使 smax=4.5,公式 (smax−1.0) 算出 3.5,差 0.5 拍 |

## 已验证的解决方案(98 首验证集)

1. **段归属**:相邻音符**单调性判断**(`beat < last` 即切段),修复后时间
   一致率 77.75% → 91.94%
2. **段偏移公式**:`seg_offset = floor(smax) − 1`(smax = 段内 max_end),
   时间一致率升至 **95.03%**,歌曲级 94.9%,pitch_class 100%
   —— 该逻辑已实现于 `convert_raw_to_sheetsage.py` 的 `convert_melody`,
   **全量运行时被跳过,未应用**

## 音频侧验证(2026-08-09,4,117 首有音频的回绕歌)

- **段间无缝,直接接上**:回绕歌检测节拍间隔均匀性(0.2% 有异常间隔)与
  非回绕歌(0.02%)无本质差异 → 段与段之间一拍接一拍,无空拍/静音
- **endBeat 口径 = 最后一段的结束拍**(`max(beat+duration)`),不是全局
  展开总拍;音频裁剪区间按主段长度对齐
- 抽查:Aspertia City endBeat=57 vs 检测 56 拍 ✓(差 1 拍属边界余量)

## 特别处理方案(待办清单)

1. **跑 `convert_wrap_62k.py`** 转换 4,129 首 → `wrap_melodies_62k.jsonl`
   (与 melodies_62k.jsonl 同格式,可直接合并)
2. **评估残余边界案例**:统计 4,129 首中命中以下情形的数量:
   - 非 4/4 拍(meters numBeats ≠ 4)
   - 末段末音符 duration 使 smax 含小数网格余量(JNgqlRAnmrz 类)
   - 段首 beat ≠ 1.0(弱起)
3. **交叉验证**:对低置信/边界案例,用音频(chroma 起拍 / RMVPE 音高)验证
   拼接后的 onset 是否落在实际音符上
4. **合并**:wrap_melodies_62k.jsonl + melodies_62k.jsonl → 完整 62k 旋律标注

## 相关参考

- 核心实现:`../B-raw2json/convert_raw_to_sheetsage.py`(`convert_melody` 函数)
- 全量跳过逻辑:`../B-raw2json/convert_melody_62k.py`(is_wrap → continue)
- 验证报告:`../B-raw2json/docs/转换验证报告.md`(98 首验证集的对比方法)
