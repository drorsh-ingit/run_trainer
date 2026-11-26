"""Regression tests for saving an assessed ("Adjust plan") revision.

Production bug (Postgres): clicking "Save Changes" did nothing. assess_apply ran
    DELETE FROM planned_workouts WHERE plan_id = ... AND scheduled_date >= today
but today's workout already had a synced activity, and workout_activities.workout_id
references planned_workouts.id with no ON DELETE -> ForeignKeyViolation -> HTTP 500
(which the UI then hid). Local SQLite doesn't enforce FKs, so it never showed up there.

A second bug in the same path: the revision covers the whole current week, so days
already behind us were re-added on top of their existing workouts (duplicates).

These tests run SQLite WITH foreign_keys=ON to mirror Postgres.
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
from schemas import AssessApplyRequest
from routers.plans import assess_apply

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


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
    week1_monday = today - timedelta(days=today.weekday(), weeks=1)

    user = User(username="u", hashed_password="x")
    db.add(user); db.flush()
    plan = TrainingPlan(user_id=user.id, plan_type="general", plan_duration_weeks=3,
                        schedule_description="daily",
                        plan_data={"summary": "s", "total_weeks": 3, "weeks": [_week(n, "old") for n in (1, 2, 3)]})
    db.add(plan); db.flush()

    by_date = {}
    for wk in (1, 2, 3):
        for i, d in enumerate(DAYS):
            day = week1_monday + timedelta(weeks=wk - 1, days=i)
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
    past_day = week1_monday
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
