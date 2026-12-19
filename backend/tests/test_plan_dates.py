"""Pure-logic tests for where a plan sits on the calendar (no DB).

The week-1 anchor must come from the plan's own workouts so that revising a plan never moves
its start date, and the calendar text handed to the coach must mark weeks correctly.
"""
import os
import sys
from datetime import date, timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routers.plans import _plan_calendar
from services.weeks import (
    new_plan_dates, next_week_start, plan_week_1_start, race_week_number, scheduled_date,
)

WEEK1 = date(2026, 9, 20)   # a Sunday
TODAY = date(2026, 11, 26)  # Thursday of week 10


def _w(week, day, workout_type="easy", on=None):
    return SimpleNamespace(week_number=week, day_of_week=day, workout_type=workout_type,
                           scheduled_date=on or scheduled_date(WEEK1, week, day))


def test_week_runs_sunday_to_saturday():
    assert scheduled_date(WEEK1, 1, "Sunday") == WEEK1
    assert scheduled_date(WEEK1, 1, "Saturday") == WEEK1 + timedelta(days=6)
    assert scheduled_date(WEEK1, 2, "Sunday") == WEEK1 + timedelta(days=7)


def test_new_plan_starts_on_sunday():
    assert next_week_start(date(2026, 11, 22)) == date(2026, 11, 22)  # Sunday -> same day
    assert next_week_start(date(2026, 11, 23)) == date(2026, 11, 29)  # Monday
    assert next_week_start(TODAY) == date(2026, 11, 29)
    assert next_week_start(date(2026, 11, 28)) == date(2026, 11, 29)  # Saturday


def test_race_week_is_the_week_the_race_falls_in():
    # From TODAY, week 1 is Sun 2026-11-29 to Sat 2026-12-05.
    assert race_week_number(date(2026, 12, 5), TODAY) == 1   # Saturday closes week 1
    assert race_week_number(date(2026, 12, 6), TODAY) == 2   # Sunday opens week 2
    assert race_week_number(date(2026, 11, 27), TODAY) == 1  # sooner than week 1
    text = new_plan_dates(date(2026, 12, 6), TODAY)
    assert "Week 1 starts on Sunday 2026-11-29" in text
    assert "Sunday 2026-12-06, falls in week 2" in text


def test_anchor_comes_from_existing_workouts_not_from_today():
    workouts = [_w(1, "Monday"), _w(3, "Wednesday"), _w(10, "Sunday")]
    assert plan_week_1_start(workouts, TODAY) == WEEK1


def test_anchor_works_when_week_1_is_missing():
    assert plan_week_1_start([_w(7, "Friday"), _w(8, "Tuesday")], TODAY) == WEEK1


def test_anchor_ignores_race_workout_pinned_to_goal_date():
    # Race is stored on the goal date, which need not match its week/day arithmetic.
    race = _w(12, "Sunday", workout_type="race", on=date(2026, 12, 19))
    assert plan_week_1_start([race, _w(2, "Tuesday"), _w(3, "Tuesday")], TODAY) == WEEK1


def test_anchor_takes_the_majority_when_a_workout_is_off_pattern():
    moved = _w(4, "Monday", on=WEEK1 + timedelta(weeks=3, days=3))  # manually moved
    assert plan_week_1_start([moved, _w(1, "Monday"), _w(2, "Monday")], TODAY) == WEEK1


def test_empty_plan_starts_next_sunday():
    assert plan_week_1_start([], TODAY) == date(2026, 11, 29)


def _plan(goal_date=None, weeks=12):
    return SimpleNamespace(
        goal_date=goal_date,
        workouts=[_w(n, "Monday") for n in range(1, weeks + 1)],
        plan_data={"weeks": [{"week_number": n} for n in range(1, weeks + 1)]},
    )


def test_calendar_marks_completed_current_and_upcoming_weeks():
    text = _plan_calendar(_plan(), TODAY)
    assert "Today is Thursday 2026-11-26" in text
    assert "- Week 9: Sun 2026-11-15 to Sat 2026-11-21 (completed)" in text
    assert "- Week 10: Sun 2026-11-22 to Sat 2026-11-28 (CURRENT WEEK)" in text
    assert "- Week 11: Sun 2026-11-29 to Sat 2026-12-05 (upcoming)" in text
    assert text.count("CURRENT WEEK") == 1


def test_calendar_states_whether_the_end_date_is_fixed():
    assert "no fixed end date" in _plan_calendar(_plan(), TODAY)
    race = _plan_calendar(_plan(goal_date=date(2026, 12, 13)), TODAY)
    assert "Race day is Sunday 2026-12-13, in week 13, and is fixed" in race
