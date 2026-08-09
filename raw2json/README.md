# raw2json: raw JSONL → 旋律标注转换(进入工作流的代码)

62k 数据流水线的旋律转换环节。输入 raw JSONL(Eoin 爬取),输出
`melodies_62k.jsonl`(参与后续 RMVPE / chroma 重跑工作流的旋律标注)。

## 流水线位置

```
raw JSONL (unprocessed_hooktheory.jsonl, 62,161 首)
        │
        ▼
[convert_melody_62k.py]  ← 62k 全量入口(本目录)
        │  对每首: 回绕检测 → 通过则 convert_record 转换;回绕则跳过
        ▼
melodies_62k.jsonl  (57,920 首转换成功,4,129 首回绕歌被跳过)
        │
        ▼  下游工作流
chroma 起拍提取 → aligned_62k.jsonl → RMVPE 提取/交叉验证
```

## 文件清单

| 文件 | 角色 |
|---|---|
| `convert_melody_62k.py` | **62k 全量转换入口**(实际运行过的):读取 raw + 检测结果,逐首转换,回绕歌跳过 |
| `convert_raw_to_sheetsage.py` | **核心转换器**(自包含,纯标准库):raw 记录 → sheetsage 格式(melody/keys/meters),含回绕分段逻辑 |
| `eoin_convert/` | Eoin 原始实现(melody_convert / basic / internal / sheetsage_translate),转换逻辑的参考来源 |
| `docs/转换验证报告.md` | 与官方 Donahue 数据集 12,783 首重合歌的逐音符验证(未变歌曲上完全正确) |

## 输出格式(melodies_62k.jsonl 每行)

```json
{
  "id": "歌曲名_id",
  "melody": [{"onset": 3.5, "offset": 3.75, "octave": 0, "pitch_class": 7}, ...],
  "keys": [...],
  "meters": [...],
  "num_beats": 71
}
```

- 音符坐标为**谱面拍**(onset 从 0 起,beat 1 对应 onset 0)
- 回绕歌(段边界 beat 重置)由 `convert_raw_to_sheetsage.py` 的
  分段 + 段偏移(`floor(smax)−1`)逻辑拼接,98 首验证集上时间一致率 95.03%

## 重跑方式

```bash
# 前置: raw 数据 + 检测结果(ok 任务集合)
python3 convert_melody_62k.py   # 内部路径按需修改(RAW / P / OUT)

# 或单首测试转换
python3 -c "
import sys; sys.path.insert(0, '.')
from convert_raw_to_sheetsage import convert_record
import json
d = json.load(open('单条记录.jsonl'))
print(json.dumps(convert_record(d), ensure_ascii=False))
"
```

## 已知限制(待办)

- **4,129 首回绕歌被跳过**,未进入 melodies_62k.jsonl(验证过的回绕逻辑
  在验证集 98 首上达到 95.03% 时间一致率,尚未应用于 62k 全量)
- 残余边界案例:JNgqlRAnmrz 类末音符 duration 越过乐句网格(0.5 拍误差)、
  3/4 拍缺拍乐句、弱起段
