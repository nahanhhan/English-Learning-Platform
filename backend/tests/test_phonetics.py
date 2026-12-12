import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.phonetics import american_ipa


def test_american_ipa_is_offline_normalized_and_marks_unknown():
    assert american_ipa(" BEARER ") == american_ipa("bearer")
    assert american_ipa("bearer") and "r" in american_ipa("bearer")
    assert "oʊ" in american_ipa("go")
    assert american_ipa("unknownclassroomzzzzz") == ""
    assert american_ipa("") == ""


def test_all_initial_classroom_words_have_american_phonetics():
    data_dir = Path(__file__).resolve().parent.parent / "data"
    assert american_ipa("housemate") == "ˈhaʊs.meɪt"
    assert american_ipa("raring") == "ˈrer.ɪŋ"
    assert american_ipa("rockslide") == "ˈrɑkˌslaɪd"
    assert american_ipa("best-seller") == "ˌbestˈsel.ɚ"
    missing = []
    for filename in ("classroom_initial.json", "classroom_how_we_listen.json", "classroom_units_5_7_20261211.json"):
        data = json.loads((data_dir / filename).read_text(encoding="utf-8"))
        missing.extend(
            english
            for group in data["groups"]
            for english, _ in group["words"]
            if not american_ipa(english)
        )
    assert missing == []


def test_british_spelling_keeps_same_american_pronunciation():
    assert american_ipa("omelette") == american_ipa("omelet")
    assert american_ipa("wilful") == american_ipa("willful")


def test_accumulation_missing_american_pronunciations_are_offline_available():
    assert american_ipa('benefaction') == 'ˌben.əˈfæk.ʃən'
    assert american_ipa('lamentation') == 'ˌlæm.enˈteɪ.ʃən'
    assert american_ipa('would-be') == 'ˈwʊd.bi'
    assert american_ipa('underprivileged') == 'ˌʌn.dɚˈprɪv.əl.ɪdʒd'
    assert american_ipa('unmatchable') == 'ˌʌnˈmætʃ.ə.bəl'
    assert american_ipa('telemedicine')
    assert american_ipa('integration')
    for word in ('gratify', 'presumably', 'appalling', 'amiable', 'usher', 'exert', 'conform', 'outlet'):
        assert american_ipa(word)
    assert american_ipa('ill-reputed') == american_ipa('ill reputed')
    assert american_ipa('ill-reputed')
    paths = (Path(__file__).resolve().parent.parent / 'data').glob('accumulation*.json')
    missing = []
    for path in paths:
        for group in json.loads(path.read_text(encoding='utf-8'))['groups']:
            missing.extend(e['english'] for e in group['entries']
                if e['item_type'] == 'word' and not american_ipa(e['english']))
    assert missing == []
