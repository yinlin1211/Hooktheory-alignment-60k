# F八度修正:八度判定(谐波独有位置阶梯下推法)

**流程位置**:chroma 粗对齐(E)之后——无八度信息的乐谱与音频完成
对齐后,确定演唱/演奏者实际所在的八度(全局八度偏移,12 的倍数)。

## 原理(详见 docs/八度判定方案.md)

**不追踪 F0,不做能量 argmax,只看"该八度独有、更高八度解释不了"的谐波位置。**

- 谐波永远是基频的整数倍 → 永远在基频上面 → "最低的显著成分"就是基频所在八度
- 但基频可能缺失(高通录音、弱基频乐器)→ 用谐波结构判定,不用基频本身
- 相邻八度谐波大量重合 → 只有"该八度独有"的位置有判别力(阶梯下推)

## 算法代码

| 文件 | 功能 |
|---|---|
| `scripts/octave_correct.py` | **RMVPE 辅助最优八度选择**(核心):搜索 SHIFT(12 的倍数),
  最大化乐谱旋律(转置后)与 vocal RMVPE f0 的一致性,输出全局八度偏移 |
| `scripts/apply_octave.py` | 应用八度偏移到旋律 |
| `scripts/cqt_octave_correction.py` | CQT chroma 八度修正(4185 实验版) |

## 产物(SOLEA 批,本地路径)

- `/mnt/ssd/lian/ds/SOLEA_hooktheory/octave_rmvpe.jsonl`
  `{"ytid": ..., "rmvpe_shift": 48, "rmvpe_conf": 0.978, "old_shift": 48, "agree_old": true}`
- `/mnt/ssd/lian/ds/SOLEA_hooktheory研究offset/octave_rmvpe.jsonl`(offset 研究版)

## 验证

- `docs/阶梯下推法_MIR-ST500验证实验.md`:MIR-ST500 上的验证实验(20926 字节)
- 参考资料(论文,本地路径):`/mnt/ssd/lian/Hooktheory-all/八度/agrawal_arxiv.pdf`(6.5MB)
