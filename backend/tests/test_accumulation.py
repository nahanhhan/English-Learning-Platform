"""平时积累的初始内容、板块隔离和共用答题流程。"""
import json
import re
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.database import Base, get_db
from app.models import (AccumulationEntry, AccumulationGroup, ClassroomEntry, ClassroomGroup,
                        ClassroomSession, AccumulationSessionItem, UserSetting)
from app.routers.classroom import accumulation_router, router
from app.services import classroom as service
from app.services.parts_of_speech import parts_of_speech
from scripts.seed_accumulation import INITIAL_PATH, seed_accumulation


@pytest.fixture
def client_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'accumulation.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI()
    app.include_router(router)
    app.include_router(accumulation_router)

    def connection():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = connection

    @app.exception_handler(service.ClassroomError)
    async def error(request, exc):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    with factory() as db:
        seed_accumulation(db)
    with TestClient(app) as client, factory() as db:
        yield client, db, factory
    engine.dispose()


def action(client, session, kind, value="", request_id=None):
    response = client.post(f"/api/accumulation/sessions/{session['id']}/actions", json={
        "question_id": session["current"]["question_id"], "version": session["version"],
        "request_id": request_id or uuid.uuid4().hex, "action": kind, "value": value,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_notes_cover_all_paragraphs_and_normalized_entries(client_db):
    client, db, _ = client_db
    data = json.loads(INITIAL_PATH.read_text(encoding="utf-8"))
    entries = (
        client.get("/api/accumulation/entries?page=1&page_size=100").json()["items"]
        + client.get("/api/accumulation/entries?page=2&page_size=100").json()["items"]
    )
    assert len(entries) == 137
    assert sum(e["item_type"] == "word" for e in entries) == 106
    assert sum(e["item_type"] == "phrase" for e in entries) == 31
    assert len({e["english"] for e in entries}) == 137
    notes_entries = [e for e in entries if e["source"].startswith("English_notes.docx")]
    assert {int(re.search(r"第(\d+)段", e["source"])[1]) for e in notes_entries} == set(range(1, 123))
    assert data["source_paragraphs"] == 20 and len(data["source_sha256"]) == 64
    by_name = {e["english"]: e for e in entries}
    assert {"utterly", "completely", "conjure up", "be deprived of", "a dirty word", "a body of"} <= by_name.keys()
    assert {"proposition", "underprivileged", "intrigue", "intriguing"} <= by_name.keys()
    assert {"concede", "be well-versed in sth", "indulge in", "unmatchable"} <= by_name.keys()
    assert {"be at odds with", "gratify", "usher in", "conform to", "conform with", "outlet"} <= by_name.keys()
    assert {"healthcare sector", "telemedicine", "offer consultations", "provide consultations", "integration", "facilitate sb in (doing) sth"} <= by_name.keys()
    assert by_name["repute"]["part_of_speech"] == "n."
    assert by_name["reputed"]["part_of_speech"] == "adj."
    assert by_name["intrigue"]["part_of_speech"] == "v. / n."
    assert by_name["gorge"]["part_of_speech"] == "v. / n."
    assert by_name["telemedicine"]["part_of_speech"] == "n."
    assert by_name["integration"]["part_of_speech"] == "n."
    assert by_name["outlet"]["part_of_speech"] == "n."
    assert by_name["presumably"]["part_of_speech"] == "adv."
    assert "整理说明" in by_name["reputed"]["source"]
    assert all(parts_of_speech(e["english"], e["translation"]) for e in entries if e["item_type"] == "word")
    assert db.query(ClassroomEntry).count() == db.query(ClassroomGroup).count() == 0


def test_seed_once_preserves_user_edits_and_deletions(client_db):
    _, db, _ = client_db
    word = db.query(AccumulationEntry).filter_by(english="utterly").one()
    word.translation = "adv. 用户补充释义"
    word.in_mistake_book = True
    word.mistake_consec = 2
    removed = db.query(AccumulationEntry).filter_by(english="completely").one()
    db.delete(removed)
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert word.translation == "adv. 用户补充释义" and word.mistake_consec == 2
    assert not db.query(AccumulationEntry).filter_by(english="completely").count()
    assert db.get(UserSetting, "accumulation_notes_20261028_v1") is not None


@pytest.mark.parametrize("kind", ["word", "phrase"])
def test_choice_spelling_resume_retries_and_three_correct_exit(client_db, kind):
    client, db, factory = client_db
    session = client.post("/api/accumulation/sessions", json={"item_type": kind}).json()
    first = session["current"]
    assert first["item_type"] == kind
    assert len(first["options"]) == len(set(first["options"])) == 4
    wrong = next(option for option in first["options"] if option != first["translation"])
    session = action(client, session, "choice", wrong)
    assert session["current"]["stage"] == "spell" and session["current"]["in_mistake_book"]
    session = action(client, session, "spell", "misspelled")
    resumed = client.get(f"/api/accumulation/sessions/current?item_type={kind}").json()
    assert resumed["current"] == session["current"] and resumed["current"]["spell_wrong"]
    previous = session
    session = action(client, session, "spell", first["english"], "finish-once")
    assert session["current"]["rating"] == "again"
    retried = action(client, previous, "spell", first["english"], "finish-once")
    assert retried["completed"] == session["completed"] == 1
    assert client.get("/api/classroom/sessions/current").json() is None
    for streak in (1, 2, 3):
        session = client.post("/api/accumulation/sessions", json={
            "item_type": kind, "source": "mistake", "restart": True}).json()
        assert session["total"] == 1 and session["current"]["id"] == first["id"]
        session = action(client, session, "choice", session["current"]["translation"])
        session = action(client, session, "spell", first["english"])
        assert session["current"]["in_mistake_book"] == (streak < 3)
        assert session["current"]["mistake_consec"] == (streak if streak < 3 else 0)
    with factory() as reopened:
        assert reopened.get(AccumulationEntry, first["id"]).completed == 4
    assert client.get("/api/accumulation/entries?mistakes=true").json()["total"] == 0
    assert db.query(ClassroomSession).count() == 0


def test_same_names_crud_import_and_delete_are_isolated(client_db):
    client, db, _ = client_db
    names = {}
    for library in ("classroom", "accumulation"):
        response = client.post(f"/api/{library}/groups", json={"name": "同名分组"})
        assert response.status_code == 200
        names[library] = response.json()["id"]
        created = client.post(f"/api/{library}/entries", json={
            "group_id": names[library], "item_type": "word", "english": "sharedword",
            "translation": "n. " + library,
        })
        assert created.status_code == 200
    classroom_entry = client.get("/api/classroom/entries?search=sharedword").json()["items"][0]
    accumulation_entry = client.get("/api/accumulation/entries?search=sharedword").json()["items"][0]
    assert classroom_entry["translation"] != accumulation_entry["translation"]
    changed = client.put(f"/api/accumulation/entries/{accumulation_entry['id']}", json={
        "group_id": names["accumulation"], "item_type": "word", "english": "sharedword",
        "translation": "n. 仅修改积累",
    })
    assert changed.status_code == 200
    assert client.get("/api/classroom/entries?search=sharedword").json()["items"][0] == classroom_entry
    preview = client.post("/api/accumulation/imports/text", json={"text": "newword | 新词"}).json()
    rows = [{**row, "group_id": names["accumulation"]} for row in preview["rows"]]
    for expected in ({"added": 1, "skipped": 0}, {"added": 0, "skipped": 1}):
        assert client.post("/api/accumulation/imports/confirm", json={"rows": rows}).json() == expected
    assert client.get("/api/classroom/entries?search=newword").json()["total"] == 0
    assert client.delete(f"/api/accumulation/groups/{names['accumulation']}").status_code == 200
    assert client.get("/api/accumulation/entries?search=sharedword").json()["total"] == 0
    assert client.get("/api/classroom/entries?search=sharedword").json()["items"][0] == classroom_entry


def test_old_classroom_session_survives_adding_new_library(client_db):
    client, db, _ = client_db
    group = client.post("/api/classroom/groups", json={"name": "既有课内"}).json()["id"]
    for i in range(4):
        assert client.post("/api/classroom/entries", json={"group_id": group, "item_type": "word",
            "english": f"existingword{i}", "translation": f"n. 既有释义{i}"}).status_code == 200
    session = client.post("/api/classroom/sessions", json={"group_id": group}).json()
    old_rows = [(e.id, e.english, e.translation) for e in db.query(ClassroomEntry).order_by(ClassroomEntry.id)]
    seed_accumulation(db)
    accumulated = client.post("/api/accumulation/sessions", json={}).json()
    assert accumulated["total"] == 20
    assert accumulated["composition"] == {"due": 0, "new": 20, "early": 0, "fallback": 0}
    assert client.get(f"/api/classroom/sessions/current?group_id={group}").json() == session
    assert [(e.id, e.english, e.translation) for e in db.query(ClassroomEntry).order_by(ClassroomEntry.id)] == old_rows


@pytest.mark.parametrize("count", [1, 19, 20, 21, 51, 75])
def test_accumulation_round_size_boundaries_and_classroom_unchanged(client_db, count):
    client, db, _ = client_db
    for library in ("accumulation", "classroom"):
        Entry, Group, _, Question = service.library_models(library)
        group = Group(name=f"边界{count}")
        db.add(group)
        db.flush()
        for i in range(count):
            service.save_entry(db, {"group_id": group.id, "item_type": "word",
                "english": f"boundary{i}", "translation": f"n. 边界释义{i}"},
                commit=False, library=library)
        # 单条范围也能从同库其他分组获取干扰项，不能补成额外题目。
        other = Group(name=f"干扰来源{count}")
        db.add(other)
        db.flush()
        service.save_entry(db, {"group_id": other.id, "item_type": "word",
            "english": "distractor", "translation": "n. 不参与本轮"},
            commit=False, library=library)
        db.commit()
        response = client.post(f"/api/{library}/sessions", json={"group_id": group.id})
        assert response.status_code == 200, response.text
        session = response.json()
        expected = min(count, 20) if library == "accumulation" else count
        assert session["total"] == expected
        rows = db.query(Question).filter_by(session_id=session["id"]).all()
        assert len(rows) == len({q.entry_id for q in rows}) == expected
        assert all(db.get(Entry, q.entry_id).group_id == group.id for q in rows)


@pytest.mark.parametrize("kind", ["all", "word", "phrase"])
@pytest.mark.parametrize("source", ["normal", "mistake"])
def test_accumulation_selects_scoped_candidates_then_shuffles_display(client_db, monkeypatch, kind, source):
    client, db, _ = client_db
    group = AccumulationGroup(name="抽样范围")
    db.add(group)
    db.flush()
    for item_type in ("word", "phrase"):
        for i in range(70):
            entry = service.save_entry(db, {"group_id": group.id, "item_type": item_type,
                "english": f"sample {item_type} {i}", "translation": f"{item_type}释义{i}"},
                commit=False, library="accumulation")
            entry.in_mistake_book = i < 60
    db.commit()
    expected = [e.id for e in service.filtered(db, group.id, kind,
        mistakes=source == "mistake", library="accumulation")]
    round_number = 0

    def controlled_shuffle(values):
        nonlocal round_number
        if values and isinstance(values[0], AccumulationEntry):
            round_number += 1
            # 选定相同优先级的前 50 条后，两轮展示顺序仍可不同。
            if round_number == 1:
                values.reverse()
        elif values and isinstance(values[0], str):
            shift = round_number % len(values)
            values[:] = values[shift:] + values[:shift]

    monkeypatch.setattr(service.random, "shuffle", controlled_shuffle)
    body = {"group_id": group.id, "item_type": kind, "source": source}
    orders, answer_positions = [], []
    for restart in (False, True):
        response = client.post("/api/accumulation/sessions", json={**body, "restart": restart})
        assert response.status_code == 200, response.text
        session = response.json()
        assert session["total"] == 50
        rows = db.query(AccumulationSessionItem).filter_by(session_id=session["id"]).order_by(
            AccumulationSessionItem.position).all()
        orders.append([q.entry_id for q in rows])
        assert len(set(orders[-1])) == 50
        positions = {}
        for q in rows:
            options = json.loads(q.options)
            correct = json.loads(q.snapshot)["translation"]
            assert len(options) == len(set(options)) == 4
            assert options.count(correct) == 1
            positions[q.entry_id] = options.index(correct)
        answer_positions.append(positions)
    expected_pool = (expected[:40] + expected[60:70]) if source == "normal" else expected[:50]
    if kind == "all" and source == "normal":
        # 每种类型各有 60 条错题与 10 条新词，共 120 条错题与 20 条新词；取前 40 条错题 + 前 10 条新词。
        due_all = [e.id for e in service.filtered(db, group.id, kind, library="accumulation") if e.in_mistake_book]
        new_all = [e.id for e in service.filtered(db, group.id, kind, library="accumulation") if not e.in_mistake_book]
        expected_pool = due_all[:40] + new_all[:10]
    assert orders == [list(reversed(expected_pool)), expected_pool]
    assert set(answer_positions[0].values()) == {3}
    assert set(answer_positions[1].values()) == {2}
    overlap = set(orders[0]) & set(orders[1])
    assert all(answer_positions[0][i] != answer_positions[1][i] for i in overlap)
    assert [e.id for e in service.filtered(db, group.id, kind,
        mistakes=source == "mistake", library="accumulation")] == expected


@pytest.mark.parametrize("legacy", [False, True])
def test_accumulation_resume_preserves_sample_and_legacy_large_round(client_db, monkeypatch, legacy):
    client, db, factory = client_db
    session = client.post("/api/accumulation/sessions", json={}).json()
    if legacy:
        # 模拟上线前已经保存的 86 题快照；升级不截断旧轮次。
        selected = {q.entry_id for q in db.query(AccumulationSessionItem).filter_by(session_id=session["id"])}
        legacy_entries = db.query(AccumulationEntry).filter(
            AccumulationEntry.id.notin_(selected)
        ).order_by(AccumulationEntry.id).limit(86 - len(selected)).all()
        for position, entry in enumerate(legacy_entries, start=len(selected)):
            db.add(AccumulationSessionItem(session_id=session["id"], entry_id=entry.id,
                position=position, snapshot=json.dumps(service.entry_payload(db, entry, library="accumulation")),
                options=json.dumps([entry.translation, "干扰释义"])))
        db.commit()
    first = session["current"]
    wrong = next(o for o in first["options"] if o != first["translation"])
    session = action(client, session, "choice", wrong)
    session = action(client, session, "spell", "incorrect")
    assert session["total"] == (86 if legacy else 20)

    def snapshot(connection):
        return [(q.id, q.entry_id, q.position, q.snapshot, q.options, q.stage, q.picked, q.spell_wrong)
            for q in connection.query(AccumulationSessionItem).filter_by(session_id=session["id"]).order_by(
                AccumulationSessionItem.position)]

    before = snapshot(db)
    with monkeypatch.context() as patch:
        def must_not_shuffle(values):
            raise AssertionError("续练不能重新抽题或打乱选项")
        patch.setattr(service.random, "shuffle", must_not_shuffle)
        with factory() as reopened:
            assert service.start(reopened, library="accumulation") == session
            assert snapshot(reopened) == before
        assert client.get("/api/accumulation/sessions/current").json() == session
        assert client.post("/api/accumulation/sessions", json={}).json() == session
    restarted = client.post("/api/accumulation/sessions", json={"restart": True}).json()
    assert restarted["total"] == 21 and restarted["id"] != session["id"]
    assert restarted["composition"] == {"due": 1, "new": 20, "early": 0, "fallback": 0}
    db.expire_all()
    entry = db.get(AccumulationEntry, first["id"])
    assert entry.in_mistake_book and entry.mistake_consec == 0 and entry.completed == 0


def test_incremental_notes_preserve_existing_data_and_skip_other_group_duplicates(client_db):
    from scripts.seed_accumulation import UPDATE_PATH
    _, db, _ = client_db
    data = json.loads(UPDATE_PATH.read_text(encoding="utf-8"))
    assert len(data["groups"][0]["entries"]) == 27
    assert data["source_paragraph_range"] == [21, 47]
    # 模拟升级前已有旧批次，以及用户在其他组录入的同一单词。
    old = db.query(AccumulationEntry).filter_by(english="utterly").one()
    old.translation = "adv. 用户自己的解释"
    old.completed, old.in_mistake_book, old.mistake_consec = 7, True, 2
    db.delete(db.query(AccumulationEntry).filter_by(english="completely").one())
    for entry in data["groups"][0]["entries"]:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    group = AccumulationGroup(name="用户自建")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  SCRUTINIZE  ", "translation": "v. 用户自定细查"},
        commit=False, library="accumulation")
    db.delete(db.get(UserSetting, data["version"]))
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert db.query(AccumulationEntry).filter_by(normalized="scrutinize").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="scrutinize").one().translation == "v. 用户自定细查"
    assert (old.translation, old.completed, old.in_mistake_book, old.mistake_consec) == ("adv. 用户自己的解释", 7, True, 2)
    assert not db.query(AccumulationEntry).filter_by(english="completely").count()
    erosion = db.query(AccumulationEntry).filter_by(english="erosion").one()
    assert erosion.translation.startswith("n.") and "erode" in erosion.source
    erosion.translation = "n. 用户补充侵蚀义"
    db.delete(db.query(AccumulationEntry).filter_by(english="turn out").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 135
    assert erosion.translation == "n. 用户补充侵蚀义"
    assert not db.query(AccumulationEntry).filter_by(english="turn out").count()


def test_november_second_batch_upgrade_and_replay(client_db):
    from scripts.seed_accumulation import LATEST_PATH
    _, db, _ = client_db
    batch = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    entries = batch["groups"][0]["entries"]
    assert len(entries) == 17
    assert batch["source_paragraph_range"] == [48, 63]
    assert sum(e["item_type"] == "word" for e in entries) == 15
    assert len(batch["source_sha256"]) == 64
    older = db.query(AccumulationEntry).filter_by(english="scrutinize").one()
    older.translation, older.completed, older.in_mistake_book = "v. 旧词用户释义", 5, True
    for entry in entries:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    db.delete(db.get(UserSetting, batch["version"]))
    group = AccumulationGroup(name="此前自行积累")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  SWELL  ", "translation": "v. 用户释义"},
        commit=False, library="accumulation")
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 137
    assert db.query(AccumulationEntry).filter_by(normalized="swell").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="swell").one().translation == "v. 用户释义"
    assert (older.translation, older.completed, older.in_mistake_book) == ("v. 旧词用户释义", 5, True)
    assert db.query(AccumulationEntry).filter_by(english="resort to sth").one().item_type == "phrase"
    state = db.query(AccumulationEntry).filter_by(english="state").one()
    state.translation = "n. 用户补充状态义"
    state.completed = 3
    db.delete(db.query(AccumulationEntry).filter_by(english="culminate in sth").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert state.translation == "n. 用户补充状态义" and state.completed == 3
    assert not db.query(AccumulationEntry).filter_by(english="culminate in sth").count()


def test_november_fourth_upgrade_preserves_edits_and_skips_duplicates(client_db):
    from scripts.seed_accumulation import NOVEMBER_FOURTH_PATH
    _, db, _ = client_db
    batch = json.loads(NOVEMBER_FOURTH_PATH.read_text(encoding="utf-8"))
    entries = batch["groups"][0]["entries"]
    assert len(entries) == 19 and batch["source_paragraph_range"] == [64, 82]
    assert all(e["item_type"] == "word" for e in entries)
    old = db.query(AccumulationEntry).filter_by(english="devise").one()
    old.translation, old.completed, old.in_mistake_book = "v. 用户旧释义", 6, True
    for entry in entries:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    db.delete(db.get(UserSetting, batch["version"]))
    group = AccumulationGroup(name="此前手动添加")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  WARRANT  ", "translation": "v. 用户自定释义"},
        commit=False, library="accumulation")
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 137
    assert db.query(AccumulationEntry).filter_by(normalized="warrant").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="warrant").one().translation == "v. 用户自定释义"
    assert (old.translation, old.completed, old.in_mistake_book) == ("v. 用户旧释义", 6, True)
    beneficiary = db.query(AccumulationEntry).filter_by(english="beneficiary").one()
    beneficiary.translation, beneficiary.completed = "n. 用户补充受益人", 4
    db.delete(db.query(AccumulationEntry).filter_by(english="motive").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert beneficiary.translation == "n. 用户补充受益人" and beneficiary.completed == 4
    assert not db.query(AccumulationEntry).filter_by(english="motive").count()


def test_november_twenty_third_upgrade_preserves_edits_and_skips_duplicates(client_db):
    from scripts.seed_accumulation import NOVEMBER_TWENTY_THIRD_PATH
    _, db, _ = client_db
    batch = json.loads(NOVEMBER_TWENTY_THIRD_PATH.read_text(encoding="utf-8"))
    entries = batch["groups"][0]["entries"]
    assert len(entries) == 11 and batch["source_paragraph_range"] == [92, 102]
    assert all(e["item_type"] == "word" for e in entries)
    old = db.query(AccumulationEntry).filter_by(english="uphold").one()
    old.translation, old.completed, old.in_mistake_book = "v. 用户旧释义", 6, True
    for entry in entries:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    db.delete(db.get(UserSetting, batch["version"]))
    group = AccumulationGroup(name="此前手动添加")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  PROPOSITION  ", "translation": "n. 用户自定释义"},
        commit=False, library="accumulation")
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 137
    assert db.query(AccumulationEntry).filter_by(normalized="proposition").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="proposition").one().translation == "n. 用户自定释义"
    assert (old.translation, old.completed, old.in_mistake_book) == ("v. 用户旧释义", 6, True)
    underprivileged = db.query(AccumulationEntry).filter_by(english="underprivileged").one()
    underprivileged.translation, underprivileged.completed = "adj. 用户补充弱势群体", 4
    db.delete(db.query(AccumulationEntry).filter_by(english="intriguing").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert underprivileged.translation == "adj. 用户补充弱势群体" and underprivileged.completed == 4
    assert not db.query(AccumulationEntry).filter_by(english="intriguing").count()


def test_november_twenty_fourth_upgrade_preserves_edits_and_skips_duplicates(client_db):
    from scripts.seed_accumulation import NOVEMBER_TWENTY_FOURTH_PATH
    _, db, _ = client_db
    batch = json.loads(NOVEMBER_TWENTY_FOURTH_PATH.read_text(encoding="utf-8"))
    entries = batch["groups"][0]["entries"]
    assert len(entries) == 9 and batch["source_paragraph_range"] == [103, 111]
    assert sum(e["item_type"] == "word" for e in entries) == 7
    assert sum(e["item_type"] == "phrase" for e in entries) == 2
    old = db.query(AccumulationEntry).filter_by(english="intrigue").one()
    old.translation, old.completed, old.in_mistake_book = "v. 用户旧释义", 6, True
    for entry in entries:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    db.delete(db.get(UserSetting, batch["version"]))
    group = AccumulationGroup(name="此前手动添加")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  CONCEDE  ", "translation": "v. 用户自定释义"},
        commit=False, library="accumulation")
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 137
    assert db.query(AccumulationEntry).filter_by(normalized="concede").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="concede").one().translation == "v. 用户自定释义"
    assert (old.translation, old.completed, old.in_mistake_book) == ("v. 用户旧释义", 6, True)
    unmatchable = db.query(AccumulationEntry).filter_by(english="unmatchable").one()
    unmatchable.translation, unmatchable.completed = "adj. 用户补充释义", 4
    db.delete(db.query(AccumulationEntry).filter_by(english="indulge in").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert unmatchable.translation == "adj. 用户补充释义" and unmatchable.completed == 4
    assert not db.query(AccumulationEntry).filter_by(english="indulge in").count()


def test_cet6_tech_medic_upgrade_preserves_edits_and_skips_duplicates(client_db):
    from scripts.seed_accumulation import CET6_TECH_MEDIC_20261211_PATH
    _, db, _ = client_db
    batch = json.loads(CET6_TECH_MEDIC_20261211_PATH.read_text(encoding="utf-8"))
    entries = batch["groups"][0]["entries"]
    assert len(entries) == 10 and batch["source_paragraph_range"] == [6, 14]
    assert sum(e["item_type"] == "word" for e in entries) == 2
    assert sum(e["item_type"] == "phrase" for e in entries) == 8
    old = db.query(AccumulationEntry).filter_by(english="unmatchable").one()
    old.translation, old.completed, old.in_mistake_book = "adj. 用户旧释义", 6, True
    for entry in entries:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    db.delete(db.get(UserSetting, batch["version"]))
    group = AccumulationGroup(name="此前手动添加")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  TELEMEDICINE  ", "translation": "n. 用户自定释义"},
        commit=False, library="accumulation")
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 137
    assert db.query(AccumulationEntry).filter_by(normalized="telemedicine").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="telemedicine").one().translation == "n. 用户自定释义"
    assert (old.translation, old.completed, old.in_mistake_book) == ("adj. 用户旧释义", 6, True)
    integration = db.query(AccumulationEntry).filter_by(english="integration").one()
    integration.translation, integration.completed = "n. 用户补充释义", 4
    db.delete(db.query(AccumulationEntry).filter_by(english="seek medical care").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert integration.translation == "n. 用户补充释义" and integration.completed == 4
    assert not db.query(AccumulationEntry).filter_by(english="seek medical care").count()


def test_december_twelfth_upgrade_preserves_edits_and_skips_duplicates(client_db):
    from scripts.seed_accumulation import DECEMBER_TWELFTH_PATH
    _, db, _ = client_db
    batch = json.loads(DECEMBER_TWELFTH_PATH.read_text(encoding="utf-8"))
    entries = batch["groups"][0]["entries"]
    assert len(entries) == 12 and batch["source_paragraph_range"] == [112, 122]
    assert sum(e["item_type"] == "word" for e in entries) == 8
    assert sum(e["item_type"] == "phrase" for e in entries) == 4
    old = db.query(AccumulationEntry).filter_by(english="telemedicine").one()
    old.translation, old.completed, old.in_mistake_book = "n. 用户旧释义", 6, True
    for entry in entries:
        db.delete(db.query(AccumulationEntry).filter_by(english=entry["english"]).one())
    db.delete(db.get(UserSetting, batch["version"]))
    group = AccumulationGroup(name="此前手动添加")
    db.add(group)
    db.flush()
    service.save_entry(db, {"group_id": group.id, "item_type": "word",
        "english": "  GRATIFY  ", "translation": "v. 用户自定释义"},
        commit=False, library="accumulation")
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 137
    assert db.query(AccumulationEntry).filter_by(normalized="gratify").count() == 1
    assert db.query(AccumulationEntry).filter_by(normalized="gratify").one().translation == "v. 用户自定释义"
    assert (old.translation, old.completed, old.in_mistake_book) == ("n. 用户旧释义", 6, True)
    outlet = db.query(AccumulationEntry).filter_by(english="outlet").one()
    outlet.translation, outlet.completed = "n. 用户补充释义", 4
    db.delete(db.query(AccumulationEntry).filter_by(english="usher in").one())
    db.commit()
    seed_accumulation(db)
    assert db.query(AccumulationEntry).count() == 136
    assert outlet.translation == "n. 用户补充释义" and outlet.completed == 4
    assert not db.query(AccumulationEntry).filter_by(english="usher in").count()


def test_accumulation_srs_transitions_and_quota_allocation(client_db):
    from datetime import date, datetime, timedelta, timezone
    from app.models import AccumulationReviewLog
    from app.services import accumulation_learning as learning

    client, db, _ = client_db
    group = AccumulationGroup(name="SRS调度测试")
    db.add(group)
    db.flush()

    today = date.today()
    yesterday = today - timedelta(days=1)

    due_entries, new_entries, early_entries, today_entries = [], [], [], []
    # 45 条已到期词（越往前的越早到期）
    for i in range(45):
        e = service.save_entry(db, {"group_id": group.id, "item_type": "word",
            "english": f"dueword{i}", "translation": f"n. 到期释义{i}"}, commit=False, library="accumulation")
        e.srs_status = "review"
        e.ease = 2.5
        e.interval_days = 3.0
        e.due_date = yesterday - timedelta(days=(45 - i) % 5)
        e.reps = 2
        e.last_review_date = yesterday - timedelta(days=3)
        due_entries.append(e)

    # 30 条未练新词
    for i in range(30):
        e = service.save_entry(db, {"group_id": group.id, "item_type": "word",
            "english": f"newword{i}", "translation": f"n. 新词释义{i}"}, commit=False, library="accumulation")
        new_entries.append(e)

    # 20 条今天未练的未到期词，其中前 5 条正确率更低（hard/again）
    for i in range(20):
        e = service.save_entry(db, {"group_id": group.id, "item_type": "word",
            "english": f"earlyword{i}", "translation": f"n. 未到期释义{i}"}, commit=False, library="accumulation")
        e.srs_status = "review"
        e.ease = 2.5
        e.interval_days = 5.0
        e.due_date = today + timedelta(days=3)
        e.reps = 2
        e.last_review_date = yesterday
        early_entries.append(e)
    db.flush()

    for i, e in enumerate(early_entries):
        db.add(AccumulationReviewLog(
            entry_id=e.id, session_id=1, question_id=10000 + i,
            choice_correct=(i >= 2), spelling_correct=(i >= 5),
            completed_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1),
        ))

    # 5 条今天刚练过且未到期的词（应受冷却保护，不被用来补空位）
    for i in range(5):
        e = service.save_entry(db, {"group_id": group.id, "item_type": "word",
            "english": f"todayword{i}", "translation": f"n. 今日已练{i}"}, commit=False, library="accumulation")
        e.srs_status = "review"
        e.ease = 2.5
        e.interval_days = 3.0
        e.due_date = today + timedelta(days=3)
        e.reps = 2
        e.last_review_date = today
        today_entries.append(e)
    db.commit()

    # 场景 1：到期 45 + 新词 30 -> 保留 10 个新词 + 40 个到期词
    stats = learning.statistics(db, [e.id for e in due_entries + new_entries + early_entries + today_entries])
    selected, buckets = learning.select_entries(due_entries + new_entries, stats, today=today)
    assert len(selected) == 50
    assert sum(v == "due" for v in buckets.values()) == 40
    assert sum(v == "new" for v in buckets.values()) == 10

    # 场景 2：到期 15 + 新词 30 + 今日未练未到期 20 + 今日已练 5 -> 15 到期 + 20 新词 + 15 低正确率未到期词
    selected2, buckets2 = learning.select_entries(
        due_entries[:15] + new_entries + early_entries + today_entries, stats, today=today
    )
    assert len(selected2) == 50
    assert sum(v == "due" for v in buckets2.values()) == 15
    assert sum(v == "new" for v in buckets2.values()) == 20
    assert sum(v == "early" for v in buckets2.values()) == 15
    early_ids = {e.id for e, b in ((e, buckets2[e.id]) for e in selected2) if b == "early"}
    assert {e.id for e in early_entries[:5]} <= early_ids
    assert not ({e.id for e in today_entries} & {e.id for e in selected2})

    # 场景 3：全部都在今天练过且未到期时，兜底仍可练习
    selected3, buckets3 = learning.select_entries(today_entries, stats, today=today)
    assert len(selected3) == 5 and all(v == "fallback" for v in buckets3.values())

    # 验证 SM-2 推进：good (1 -> 3 -> 7.5), hard (新词 1, 老词 *1.2), again (0 & due=today)
    g1 = learning.advance_srs("new", 2.5, 0.0, 0, 0, "good", today)
    assert (g1["srs_status"], g1["interval_days"], g1["due_date"]) == ("learning", 1.0, today + timedelta(days=1))
    g2 = learning.advance_srs(g1["srs_status"], g1["ease"], g1["interval_days"], g1["reps"], g1["lapses"], "good", today)
    assert (g2["srs_status"], g2["interval_days"], g2["due_date"]) == ("review", 3.0, today + timedelta(days=3))
    g3 = learning.advance_srs(g2["srs_status"], g2["ease"], g2["interval_days"], g2["reps"], g2["lapses"], "good", today)
    assert g3["interval_days"] == 7.5 and g3["due_date"] == today + timedelta(days=8)

    h1 = learning.advance_srs("new", 2.5, 0.0, 0, 0, "hard", today)
    assert (h1["srs_status"], h1["interval_days"], h1["due_date"]) == ("learning", 1.0, today + timedelta(days=1))
    a1 = learning.advance_srs("review", 2.5, 5.0, 3, 0, "again", today)
    assert (a1["srs_status"], a1["interval_days"], a1["due_date"], a1["lapses"]) == ("learning", 0.0, today, 1)


def test_accumulation_srs_backfill_replays_logs_and_legacy_entries(client_db):
    from datetime import date, datetime, timedelta, timezone
    from app.models import AccumulationReviewLog
    from app.services import accumulation_learning as learning

    _, db, _ = client_db
    utterly = db.query(AccumulationEntry).filter_by(english="utterly").one()
    completely = db.query(AccumulationEntry).filter_by(english="completely").one()
    repute = db.query(AccumulationEntry).filter_by(english="repute").one()

    # utterly 有 2 次全对日志；completely 只有旧版 completed=4 无日志；repute 在错题本无日志
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(AccumulationReviewLog(entry_id=utterly.id, session_id=1, question_id=90001,
                                 choice_correct=True, spelling_correct=True, completed_at=now_utc - timedelta(days=5)))
    db.add(AccumulationReviewLog(entry_id=utterly.id, session_id=2, question_id=90002,
                                 choice_correct=True, spelling_correct=True, completed_at=now_utc - timedelta(days=4)))
    utterly.completed = 2
    completely.completed = 4
    repute.completed = 2
    repute.in_mistake_book = True
    db.commit()

    learning.backfill_accumulation_srs(db, today=date.today())
    db.expire_all()

    assert utterly.srs_status == "review" and utterly.interval_days == 3.0 and utterly.reps == 2
    assert completely.srs_status == "review" and completely.interval_days == 3.0 and completely.due_date == date.today()
    assert repute.srs_status == "learning" and repute.interval_days == 0.0 and repute.due_date == date.today()
