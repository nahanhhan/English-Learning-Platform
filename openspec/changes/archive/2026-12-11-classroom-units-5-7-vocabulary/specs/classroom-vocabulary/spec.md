## ADDED Requirements

### Requirement: 第五单元 I, we, they 与第七单元 Last man down: the fireman's story 照片词汇

系统 SHALL 将第五单元《I, we, they》（第 79–83 页，排除 Proper names 与 Destination Europe）以及第七单元《Last man down: the fireman's story》（第 96–101 页）的生词和短语作为独立批次增量加入同名课内分组。`nuclear family` 与 `turnout coat` SHALL 作为短语录入，各单词 SHALL 提供词性、美式音标与英文释义（WordNet 未收录词条提供 Merriam-Webster 来源注释）。导入 SHALL 保留已有课文分组、词条修改及学习记录，并在批次完成后保持幂等。

#### Scenario: 从既有课内词库增量导入
- **WHEN** 已有前三个课内分组并存在学习记录
- **THEN** 增量加入第五单元《I, we, they》（27 个单词、6 条短语）和第七单元《Last man down: the fireman's story》（46 个单词、14 条短语），原有记录保持不变

#### Scenario: 排除非目标栏目并保持幂等
- **WHEN** 导入后再次启动或用户修改删除其中词条后重启
- **THEN** `Swedish`、`Destination Europe` 等非目标栏词条不纳入，且已导入批次不重复写入或恢复用户删除项
