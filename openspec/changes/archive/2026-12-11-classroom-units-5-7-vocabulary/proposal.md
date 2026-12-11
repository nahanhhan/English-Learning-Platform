# Why

用户提供了第七单元《Last man down: the fireman's story》（第 96–101 页）和第五单元（第 79–83 页）的课本词汇照片，并明确要求第五单元仅录入《I, we, they》的单词和短语，需要将两部分内容增量加入“课内生词和短语”模块并保留既有词库与学习进度。

# What Changes

- 新增独立批次 `backend/data/classroom_units_5_7_20261211.json`，包含分组 `I, we, they`（27 个单词、6 条短语）与 `Last man down: the fireman's story`（46 个单词、14 条短语），多词名词词条 `nuclear family` 与 `turnout coat` 归入短语，排除第五单元 `Proper names` 与 `Destination Europe`。
- 在 Rust 后端 `backend/src/db.rs` 与 Python 种子脚本 `backend/scripts/seed_classroom.py` 注册新批次，保留既有课内数据与学习进度。
- 在 `backend/src/dictionary.rs`、`backend/app/services/phonetics.py` 与 `backend/app/services/english_definitions.py` 补充 `housemate`、`raring`、`rockslide`、`best-seller` 美式音标及 `versus`、`raring`、`fleetingly`、`amid`、`best-seller` 的 Merriam-Webster 来源英文释义。
- 更新 `backend/tests/test_classroom.py`、`backend/tests/test_phonetics.py` 与 `backend/tests/test_parts_of_speech.py` 覆盖新单元批次、音标、词性与英文释义校验。

# Impact

仅增量新增课内词汇批次及缺失音标/英文释义映射，不修改数据库表结构或既有学习记录。
