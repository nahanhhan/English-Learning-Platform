# Why

用户在 `D:\English\六级翻译练习\tech_medic.docx` 第 6 至 14 段整理了科技与医疗主题的六级翻译词汇与搭配（共 9 行：2 个单词、6 个短语及 1 组斜杠并列短语 `Offer/provide consultations`），需要增量录入“平时单词和短语积累”词库并保留既有词汇与学习进度。

# What Changes

- 将 `tech_medic.docx` 第 6 至 14 段整理为独立批次 `backend/data/accumulation_cet6_tech_medic_20261211.json`，归入分组 `六级翻译练习 · 科技与医疗`，其中 `Offer/provide consultations` 拆分为 `offer consultations` 与 `provide consultations`，共 2 个单词和 8 个短语。
- 在 Rust 后端 `backend/src/db.rs` 与 Python 种子脚本 `backend/scripts/seed_accumulation.py` 注册新批次，沿用跨分组去重与一次性导入流程。
- 核对 `telemedicine` 与 `integration` 的 CMU 词典离线美式音标及词性解析，确认均已支持。
- 更新 `backend/tests/test_accumulation.py` 与 `backend/tests/test_phonetics.py` 覆盖新批次、去重与音标验证。

# Impact

本次仅新增积累词库批次、更新注册列表与测试，沿用现有 `daily-vocabulary` 规格，保留用户既有词条修改与学习记录。
