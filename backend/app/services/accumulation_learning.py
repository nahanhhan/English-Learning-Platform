"""积累词汇的真实作答统计与 SM-2 间隔重复到期调度。"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction

from sqlalchemy import and_, case, func, select

from ..models import AccumulationEntry, AccumulationReviewLog as Log, UserSetting

MAX_ROUND = 50
NEW_MIN = 10
NEW_MAX = 20


@dataclass(frozen=True)
class LearningStats:
    attempts: int = 0
    correct: int = 0
    points_all: int = 0
    recent_attempts: int = 0
    recent_correct: int = 0
    points_recent: int = 0
    last_practiced_at: datetime | None = None

    def mastery_score(self, in_mistake_book: bool = False) -> float:
        """分级熟练度（0.0~1.0）：全对=1.0，仅拼错=0.5，选错=0.0；近期10次占80%，全部占20%。"""
        if not self.attempts or not self.recent_attempts:
            return 0.0 if in_mistake_book else 0.5
        recent_ratio = Fraction(self.points_recent, 2 * self.recent_attempts)
        all_ratio = Fraction(self.points_all, 2 * self.attempts)
        return float(Fraction(4, 5) * recent_ratio + Fraction(1, 5) * all_ratio)

    def payload(self):
        return {
            "recent_accuracy": self.recent_correct / self.recent_attempts if self.recent_attempts else None,
            "recent_attempts": self.recent_attempts,
            "last_practiced_at": self.last_practiced_at.isoformat() + "Z" if self.last_practiced_at else None,
        }


def statistics(db, entry_ids):
    """批量获取累计及最近十次统计，不把整份历史加载到内存。"""
    if not entry_ids:
        return {}
    correct = case((and_(Log.choice_correct, Log.spelling_correct), 1), else_=0)
    points = case((and_(Log.choice_correct, Log.spelling_correct), 2), (Log.choice_correct, 1), else_=0)
    window = dict(partition_by=Log.entry_id)
    ranked = select(
        Log.entry_id,
        correct.label("correct"),
        points.label("points"),
        func.count().over(**window).label("attempts"),
        func.sum(correct).over(**window).label("total_correct"),
        func.sum(points).over(**window).label("total_points"),
        func.max(Log.completed_at).over(**window).label("latest"),
        func.row_number().over(**window, order_by=(Log.completed_at.desc(), Log.id.desc())).label("position"),
    ).where(Log.entry_id.in_(entry_ids)).subquery()
    rows = db.execute(select(ranked).where(ranked.c.position <= 10)).mappings()
    collected = {}
    for row in rows:
        value = collected.setdefault(row["entry_id"], {
            "attempts": row["attempts"],
            "correct": row["total_correct"],
            "points_all": row["total_points"],
            "last_practiced_at": row["latest"],
            "recent_attempts": 0,
            "recent_correct": 0,
            "points_recent": 0,
        })
        value["recent_attempts"] += 1
        value["recent_correct"] += row["correct"]
        value["points_recent"] += row["points"]
    return {entry_id: LearningStats(**value) for entry_id, value in collected.items()}


def advance_srs(status: str, ease: float, interval_days: float, reps: int, lapses: int,
                rating: str, review_date: date):
    """根据 SM-2 规则推进单条积累词汇的复习周期。"""
    ease = 2.5 if not ease or ease <= 0 else ease
    is_new = (status or "new") == "new" or (interval_days or 0.0) <= 0.0
    if rating == "again":
        ease = max(1.3, ease - 0.2)
        next_status, next_interval, next_lapses, offset = "learning", 0.0, (lapses or 0) + 1, 0
    elif rating == "hard":
        ease = max(1.3, ease - 0.05)
        if is_new:
            next_status, next_interval = "learning", 1.0
        else:
            next_status, next_interval = "review", max(1.0, interval_days * 1.2)
        next_lapses, offset = lapses or 0, max(1, int(round(next_interval)))
    else:
        if is_new:
            next_status, next_interval = "learning", 1.0
        elif interval_days < 3.0:
            next_status, next_interval = "review", 3.0
        else:
            next_status, next_interval = "review", interval_days * ease
        next_lapses, offset = lapses or 0, max(1, int(round(next_interval)))
    return {
        "srs_status": next_status,
        "ease": ease,
        "interval_days": next_interval,
        "due_date": review_date + timedelta(days=offset),
        "reps": (reps or 0) + 1,
        "lapses": next_lapses,
        "last_review_date": review_date,
    }


def backfill_accumulation_srs(db, today: date | None = None):
    """将已有积累作答日志和旧版累计次数幂等回填为 SRS 状态。"""
    key = "accumulation_srs_backfill_v1"
    if db.get(UserSetting, key) is not None:
        return
    today = today or date.today()
    for entry in db.query(AccumulationEntry).order_by(AccumulationEntry.id).all():
        if (entry.srs_status or "new") != "new":
            continue
        logs = (db.query(Log)
                .filter_by(entry_id=entry.id)
                .order_by(Log.completed_at.asc(), Log.id.asc())
                .all())
        if logs:
            state = {"srs_status": "new", "ease": 2.5, "interval_days": 0.0,
                     "due_date": today, "reps": 0, "lapses": 0, "last_review_date": today}
            for log in logs:
                rating = ("good" if log.choice_correct and log.spelling_correct else
                          "hard" if log.choice_correct else "again")
                local_date = log.completed_at.replace(tzinfo=timezone.utc).astimezone().date()
                state = advance_srs(state["srs_status"], state["ease"], state["interval_days"],
                                    state["reps"], state["lapses"], rating, local_date)
            state["reps"] = max(state["reps"], entry.completed or 0)
            for field, val in state.items():
                setattr(entry, field, val)
        elif (entry.completed or 0) > 0:
            if entry.in_mistake_book:
                entry.srs_status, entry.ease, entry.interval_days = "learning", 2.5, 0.0
                entry.lapses = 1
            else:
                entry.srs_status, entry.ease, entry.interval_days = "review", 2.5, float(min(entry.completed, 3))
                entry.lapses = 0
            entry.due_date = today
            entry.reps = entry.completed
            entry.last_review_date = None
    db.add(UserSetting(key=key, value="1"))
    db.commit()


def select_entries(entries, stats, source="normal", today: date | None = None):
    """按到期复习优先 + 10~20 新词配额 + 今日未练薄弱词补齐的规则选题，返回 (词条列表, 分桶映射)。"""
    today = today or date.today()

    def mastery(entry):
        return stats.get(entry.id, LearningStats()).mastery_score(bool(entry.in_mistake_book))

    def ease_of(entry):
        return entry.ease if getattr(entry, "ease", None) and entry.ease > 0 else 2.5

    def status_of(entry):
        return getattr(entry, "srs_status", None) or "new"

    def reps_of(entry):
        return max(getattr(entry, "reps", 0) or 0, entry.completed or 0)

    if source == "mistake":
        ordered = sorted(
            entries,
            key=lambda e: (
                not (status_of(e) != "new" and (e.due_date is None or e.due_date <= today)),
                e.due_date or today,
                e.mistake_consec or 0,
                mastery(e),
                e.id,
            ),
        )[:MAX_ROUND]
        return ordered, {e.id: "due" for e in ordered}

    due_bucket, new_bucket, early_bucket, today_fallback = [], [], [], []
    for entry in entries:
        status = status_of(entry)
        is_due = bool(entry.in_mistake_book) or (status != "new" and (entry.due_date is None or entry.due_date <= today))
        if is_due:
            due_bucket.append(entry)
        elif status == "new":
            new_bucket.append(entry)
        elif getattr(entry, "last_review_date", None) != today:
            early_bucket.append(entry)
        else:
            today_fallback.append(entry)

    due_bucket.sort(key=lambda e: (not bool(e.in_mistake_book), e.due_date or today, mastery(e), ease_of(e), e.id))
    new_bucket.sort(key=lambda e: (not bool(e.in_mistake_book), e.id))
    early_bucket.sort(key=lambda e: (
        mastery(e),
        e.due_date or today,
        (e.last_review_date is not None, e.last_review_date or date.min),
        reps_of(e),
        ease_of(e),
        e.id,
    ))
    today_fallback.sort(key=lambda e: (mastery(e), e.interval_days or 0.0, ease_of(e), e.id))

    reserved_new = min(len(new_bucket), NEW_MIN)
    due_taken = due_bucket[:MAX_ROUND - reserved_new]
    new_limit = min(NEW_MAX, MAX_ROUND - len(due_taken))
    new_taken = new_bucket[:new_limit]
    early_limit = MAX_ROUND - len(due_taken) - len(new_taken)
    early_taken = early_bucket[:early_limit]

    selected = due_taken + new_taken + early_taken
    buckets = {
        **{e.id: "due" for e in due_taken},
        **{e.id: "new" for e in new_taken},
        **{e.id: "early" for e in early_taken},
    }
    if not selected:
        selected = today_fallback[:MAX_ROUND]
        buckets = {e.id: "fallback" for e in selected}
    return selected, buckets


def record_completion(db, session, question, translation):
    # 调用者已经在同一事务内取得轮次版本写锁；唯一题目编号再防止重复记次。
    choice_ok = question.picked == translation
    spell_ok = not question.spell_wrong
    entry = db.get(AccumulationEntry, question.entry_id)
    if entry is not None:
        rating = "good" if choice_ok and spell_ok else "hard" if choice_ok else "again"
        state = advance_srs(
            getattr(entry, "srs_status", "new"),
            getattr(entry, "ease", 2.5),
            getattr(entry, "interval_days", 0.0),
            getattr(entry, "reps", 0),
            getattr(entry, "lapses", 0),
            rating,
            date.today(),
        )
        for field, value in state.items():
            setattr(entry, field, value)
    db.add(Log(entry_id=question.entry_id, session_id=session.id, question_id=question.id,
               choice_correct=choice_ok,
               spelling_correct=spell_ok,
               completed_at=datetime.now(timezone.utc).replace(tzinfo=None)))
