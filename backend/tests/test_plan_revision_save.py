"""DB-backed tests for saving a revised plan (Adjust chat and Re-assess "Save Changes").

Both flows save through routers.plans._apply_revised_weeks. Covered here:

- Production bug (Postgres): "Save Changes" did nothing because deleting today's workout while a
  synced activity still referenced it raised ForeignKeyViolation. Local SQLite doesn't enforce
  FKs, so these tests run SQLite WITH foreign_keys=ON to mirror Postgres.
- Days of the current week that are already behind us must not be duplicated.
- The plan's start date never moves, past workouts are never rewritten, and a revision may make
  the plan longer or shorter.
"""
import os
import sys
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database import Base
from models.models import TrainingPlan, PlannedWorkout, WorkoutActivity, WorkoutFeedback, User
from schemas import AssessApplyRequest, ClaudePlanResponse
from routers.plans import assess_apply, _apply_revised_weeks
from services.weeks import DAYS, next_week_start



@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _week(week_number, label):
    return {
        "week_number": week_number, "theme": f"{label} wk{week_number}", "total_km": 35.0,
        "workouts": [
            {"day_of_week": d, "type": "easy", "description": f"{label} wk{week_number} {d}", "distance_km": 5.0}
            for d in DAYS
        ],
    }


def _seed(db):
    """A 3-week plan, a workout every day. Week 1 is last week, week 2 is the current week."""
    today = date.today()
    week1_sunday = _week1_sunday()

    user = User(username="u", hashed_password="x")
    db.add(user); db.flush()
    plan = TrainingPlan(user_id=user.id, plan_type="general", plan_duration_weeks=3,
                        schedule_description="daily",
                        plan_data={"summary": "s", "total_weeks": 3, "weeks": [_week(n, "old") for n in (1, 2, 3)]})
    db.add(plan); db.flush()

    by_date = {}
    for wk in (1, 2, 3):
        for i, d in enumerate(DAYS):
            day = week1_sunday + timedelta(weeks=wk - 1, days=i)
            w = PlannedWorkout(plan_id=plan.id, week_number=wk, day_of_week=d, scheduled_date=day,
                               workout_type="easy", description=f"old wk{wk} {d}")
            db.add(w)
            by_date[day] = w
    db.flush()

    def _activity(day, sid):
        a = WorkoutActivity(plan_id=plan.id, workout_id=by_date[day].id, strava_activity_id=sid,
                            name="Run", start_date=datetime.combine(day, datetime.min.time()))
        db.add(a)
        return a

    # Today's run is already synced (the production trigger), plus one from last week.
    today_act = _activity(today, "today")
    past_day = week1_sunday
    past_act = _activity(past_day, "past")
    today_fb = WorkoutFeedback(workout_id=by_date[today].id, perceived_effort=5, feeling="good")
    db.add(today_fb)
    db.commit()
    return plan, user, today, past_day, today_act.id, past_act.id, today_fb.id


def _apply(db, plan, user):
    # The revision covers the current week onwards, like the assess flow sends.
    body = AssessApplyRequest(revised_plan_data={
        "summary": "revised", "total_weeks": 2, "weeks": [_week(2, "new"), _week(3, "new")],
    })
    return assess_apply(plan.id, body, db, user)


def _workouts(db, plan):
    return db.query(PlannedWorkout).filter(PlannedWorkout.plan_id == plan.id).all()


def test_save_succeeds_when_todays_workout_has_a_synced_activity(db):
    plan, user, today, _, today_act_id, _, today_fb_id = _seed(db)

    _apply(db, plan, user)  # raised IntegrityError (FK) before the fix

    # No synced data lost, and today's run/feedback follow today's new workout.
    assert db.query(WorkoutActivity).count() == 2
    assert db.query(WorkoutFeedback).count() == 1
    new_today = [w for w in _workouts(db, plan) if w.scheduled_date == today]
    assert len(new_today) == 1
    assert new_today[0].description.startswith("new ")
    assert db.get(WorkoutActivity, today_act_id).workout_id == new_today[0].id
    assert db.get(WorkoutFeedback, today_fb_id).workout_id == new_today[0].id


def test_only_today_onwards_is_replaced_and_no_day_is_duplicated(db):
    plan, user, today, *_ = _seed(db)

    _apply(db, plan, user)

    workouts = _workouts(db, plan)
    dates = [w.scheduled_date for w in workouts]
    assert len(dates) == len(set(dates)) == 21  # one per day, same as before
    for w in workouts:
        expected = "new " if w.scheduled_date >= today else "old "
        assert w.description.startswith(expected), (w.scheduled_date, w.description)


def test_past_workout_keeps_its_activity(db):
    plan, user, _, past_day, _, past_act_id, _ = _seed(db)
    past_workout_id = db.get(WorkoutActivity, past_act_id).workout_id

    _apply(db, plan, user)

    assert db.get(WorkoutActivity, past_act_id).workout_id == past_workout_id
    assert db.get(PlannedWorkout, past_workout_id).scheduled_date == past_day


def test_plan_data_weeks_are_merged(db):
    plan, user, *_ = _seed(db)

    out = _apply(db, plan, user)

    themes = [w["theme"] for w in out.plan_data["weeks"]]
    assert themes == ["old wk1", "new wk2", "new wk3"]
    assert out.plan_data["total_weeks"] == 3


def test_activity_left_unmatched_when_its_date_has_no_workout_anymore(db):
    plan, user, today, _, today_act_id, _, _ = _seed(db)

    # Revision with no workout today (only on some other weekday of each week).
    other_day = (today + timedelta(days=1)).strftime("%A")
    weeks = [_week(n, "new") for n in (2, 3)]
    for w in weeks:
        w["workouts"] = [x for x in w["workouts"] if x["day_of_week"] == other_day]
    body = AssessApplyRequest(revised_plan_data={"summary": "r", "total_weeks": 2, "weeks": weeks})
    assess_apply(plan.id, body, db, user)

    assert db.get(WorkoutActivity, today_act_id).workout_id is None  # unmatched, but...
    assert db.query(WorkoutActivity).count() == 2                    # ...nothing lost


def test_empty_revision_is_rejected_and_changes_nothing(db):
    from fastapi import HTTPException
    plan, user, *_ = _seed(db)

    with pytest.raises(HTTPException) as exc:
        assess_apply(plan.id, AssessApplyRequest(
            revised_plan_data={"summary": "r", "total_weeks": 0, "weeks": []}), db, user)

    assert exc.value.status_code == 422
    assert len(_workouts(db, plan)) == 21


# ---- Plan length and dates -------------------------------------------------

def _revise(db, plan, week_numbers, label="new", **kwargs):
    revised = ClaudePlanResponse.model_validate({
        "summary": "revised summary", "total_weeks": len(week_numbers),
        "weeks": [_week(n, label) for n in week_numbers],
    })
    _apply_revised_weeks(db, plan, revised, date.today(), **kwargs)
    db.commit()
    db.refresh(plan)


def _week1_sunday():
    """The Sunday of last week."""
    this_week = next_week_start(date.today() - timedelta(days=6))
    return this_week - timedelta(weeks=1)


def test_adding_a_week_extends_the_plan(db):
    plan, *_ = _seed(db)

    _revise(db, plan, [2, 3, 4])

    workouts = _workouts(db, plan)
    assert len(workouts) == 28
    week4 = sorted(w.scheduled_date for w in workouts if w.week_number == 4)
    assert week4[0] == _week1_sunday() + timedelta(weeks=3)
    assert week4[-1] == _week1_sunday() + timedelta(weeks=3, days=6)
    assert plan.plan_data["total_weeks"] == 4
    assert plan.plan_duration_weeks == 4  # general plan: the stored length follows
    assert [w["week_number"] for w in plan.plan_data["weeks"]] == [1, 2, 3, 4]


def test_dropping_a_week_shortens_the_plan(db):
    plan, *_ = _seed(db)

    _revise(db, plan, [2])

    workouts = _workouts(db, plan)
    assert {w.week_number for w in workouts} == {1, 2}
    assert max(w.scheduled_date for w in workouts) == _week1_sunday() + timedelta(weeks=1, days=6)
    assert [w["week_number"] for w in plan.plan_data["weeks"]] == [1, 2]
    assert plan.plan_data["total_weeks"] == 2
    assert plan.plan_duration_weeks == 2


def test_full_plan_revision_keeps_start_date_and_past_workouts(db):
    """The Adjust chat returns the whole plan; it used to restart it from the next week."""
    plan, _, today, *_ = _seed(db)
    past_ids = {w.id for w in _workouts(db, plan) if w.scheduled_date < today}

    _revise(db, plan, [1, 2, 3, 4], replace_summary=True)

    workouts = _workouts(db, plan)
    assert min(w.scheduled_date for w in workouts) == _week1_sunday()  # start did not move
    assert {w.id for w in workouts if w.scheduled_date < today} == past_ids  # past rows untouched
    assert all(w.description.startswith("old ") for w in workouts if w.scheduled_date < today)
    assert all(w.description.startswith("new ") for w in workouts if w.scheduled_date >= today)
    dates = [w.scheduled_date for w in workouts]
    assert len(dates) == len(set(dates)) == 28
    # plan_data: the completed week keeps its stored content, the rest is the revision.
    assert [w["theme"] for w in plan.plan_data["weeks"]] == ["old wk1", "new wk2", "new wk3", "new wk4"]
    assert plan.plan_data["summary"] == "revised summary"


def test_reassess_keeps_the_plan_summary(db):
    plan, *_ = _seed(db)

    _revise(db, plan, [2, 3])

    assert plan.plan_data["summary"] == "s"


def test_revision_starting_in_a_later_week_leaves_earlier_days_alone(db):
    plan, _, today, *_ = _seed(db)

    _revise(db, plan, [3])

    week3_start = _week1_sunday() + timedelta(weeks=2)
    for w in _workouts(db, plan):
        expected = "new " if w.scheduled_date >= week3_start else "old "
        assert w.description.startswith(expected), (w.scheduled_date, w.description)
    assert len(_workouts(db, plan)) == 21


def test_race_plan_keeps_a_race_workout_on_race_day(db):
    plan, *_ = _seed(db)
    race_day = _week1_sunday() + timedelta(weeks=2, days=6)  # Saturday of week 3
    plan.plan_type, plan.goal_date, plan.goal_distance = "race", race_day, 10.0
    plan.plan_duration_weeks = None
    db.commit()

    _revise(db, plan, [2, 3])  # the revision has no "race" workout at all

    on_race_day = [w for w in _workouts(db, plan) if w.scheduled_date == race_day]
    assert [w.workout_type for w in on_race_day] == ["race"]
    assert plan.plan_duration_weeks is None  # only general plans track a duration


def test_race_pinned_to_its_date_gets_that_dates_week_number(db):
    plan, *_ = _seed(db)
    race_day = _week1_sunday() + timedelta(weeks=3)  # a Sunday: first day of week 4
    plan.plan_type, plan.goal_date, plan.goal_distance = "race", race_day, 10.0
    db.commit()

    _revise(db, plan, [2, 3])

    race = next(w for w in _workouts(db, plan) if w.workout_type == "race")
    assert (race.week_number, race.day_of_week) == (4, "Sunday")


def test_post_race_recovery_weeks_are_kept(db):
    """Coached race plans include recovery weeks after the race; saving must not drop them."""
    plan, *_ = _seed(db)
    race_day = _week1_sunday() + timedelta(weeks=2, days=5)
    plan.plan_type, plan.goal_date, plan.goal_distance = "race", race_day, 10.0
    db.commit()

    _revise(db, plan, [2, 3, 4])

    assert len([w for w in _workouts(db, plan) if w.week_number == 4]) == 7
