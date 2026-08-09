# F八度修正:八度判定

**流程位置**:chroma 粗对齐(E)之后——无八度信息的乐谱与音频完成
对齐后,确定演唱/演奏者实际所在的八度(全局八度偏移,12 的倍数)。

## 主方案:模板法(MIR-ST500 合格实验,98.2%)

**准确率最高的方案**:500 首 MIR-ST500 上 **98.2%(full)/ 98.6%(20s 窗口)**。

```
1. 音频侧:HCQT(6 通道谐波,CQT 平移 12·log2(h) bin,sqrt_inv 权重 1/√h)
2. 谱面侧:标注音符(midi)按候选移位 s 平移(midi+12s)画钢琴卷帘,
   同样生成 6 通道谐波模板(同平移同权重)
3. 打分:每帧 Σ(audio_hcqt × template_norm) → 活动帧上按窗口平均
   → 5 个移位(±24/±12/0)各得一分,取最高
```

代码:`scripts/template/`
- `explore_octaves_by_segments.py`  ← 模板法原脚本
- `fast_gpu_octave.py`              ← GPU CQT 加速版
- `cache_mix_base_cqt.py`           ← CQT 缓存生成
- 结果:`/mnt/ssd/lian/给claudecode/论文复现/MIR-ST500_gpu_octave_results/`
  (500 首全 ok,per_song json + segment_results.csv)

## 参考方案:阶梯下推法(谐波独有位置)

**适用于旋律主导信号**(分离人声、独奏),混音上失效(-2 偏置)。
- 原理:不追踪 F0,只看"该八度独有、更高八度解释不了"的谐波位置
- 混音上:奇数谐波 + sqrt_inv 权重 14.5%/35.5%(MIR-ST500 110 首)
- 分离人声上:8/8 全对(旋律主导场景锋利)
- 代码:`scripts/octave_correct.py`(RMVPE 辅助选八度)、`scripts/apply_octave.py`
- 文档:`docs/八度判定方案.md`、`docs/阶梯下推法_MIR-ST500验证实验.md`

## 62k 部署建议

1. 主用**模板法**(混音直接可用,98.2%)
2. 阶梯下推法可作为分离人声上的补充/交叉验证
3. 产物参考(SOLEA 批):`/mnt/ssd/lian/ds/SOLEA_hooktheory/octave_rmvpe.jsonl`
   `{"ytid": ..., "rmvpe_shift": 48, "rmvpe_conf": 0.978, ...}`

## 参考资料(论文,本地路径)

- `/mnt/ssd/lian/Hooktheory-all/八度/agrawal_arxiv.pdf`(6.5MB,八度估计算法)
