# Why

用户在 `D:\English\English_notes.docx` 第 112 至 122 段新增了日常积累的单词与短语（共 11 段：8 个单词、2 个常规短语及 1 组斜杠并列短语 `conform to/with`），需要增量录入“平时单词和短语积累”词库并保留既有词汇与学习进度。

# What Changes

- 将 `English_notes.docx` 第 112 至 122 段整理为独立批次 `backend/data/accumulation_notes_20261212.json`，归入分组 `English notes · 日常积累`，其中 `conform to/with` 拆分为 `conform to` 与 `conform with` 两条收录，共 8 个单词和 4 个短语（12 条词条）。
- 在 Rust 后端 `backend/src/db.rs` 与 Python 种子脚本 `backend/scripts/seed_accumulation.py` 注册新批次，沿用跨分组去重与一次性导入流程。
- 核对新词的 CMU 词典离线美式音标、词性解析与 WordNet 英文释义，确认均已内置支持。
- 更新 `backend/tests/test_accumulation.py` 与 `backend/tests/test_phonetics.py` 覆盖新批次、去重与音标验证。

# Impact

本次仅新增积累词库批次、更新注册列表与测试，沿用现有 `daily-vocabulary` 规格，保留用户既有词条修改与学习记录。
