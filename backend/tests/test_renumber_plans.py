"""Converting plans saved when weeks ran Monday to Sunday (pure logic, no DB)."""
import copy
import os
import sys
from datetime import date, timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.weeks import renumber_monday_plan, scheduled_date

MONDAY = date(2026, 3, 16)
MONDAY_OFFSETS = {"Monday": 0, "Tuesday": 1, "Thursday": 3, "Saturday": 5, "Sunday": 6}


def _plan(days, weeks=3, plan_type="race", date_of=None, race=None, race_label="Sunday"):
    date_of = date_of or (lambda n, d: MONDAY + timedelta(weeks=n - 1, days=MONDAY_OFFSETS[d]))
    data = [{"week_number": n, "theme": f"T{n}", "total_km": 5.0 * len(days),
             "workouts": [{"day_of_week": d, "type": "easy", "distance_km": 5.0} for d in days]}
            for n in range(1, weeks + 1)]
    rows = [SimpleNamespace(week_number=n, day_of_week=d, workout_type="easy", scheduled_date=date_of(n, d))
            for n in range(1, weeks + 1) for d in days]
    if race:
        rows.append(SimpleNamespace(week_number=weeks, day_of_week=race_label, workout_type="race", scheduled_date=race))
        data[-1]["workouts"].append({"day_of_week": race_label, "type": "race", "distance_km": 10.0})
    return SimpleNamespace(plan_type=plan_type, plan_duration_weeks=weeks, goal_date=race, workouts=rows,
                           plan_data={"summary": "s", "total_weeks": weeks, "weeks": data})


def _days(plan):
    return {w["week_number"]: [x["day_of_week"][:3] for x in w["workouts"]] for w in plan.plan_data["weeks"]}


def test_sundays_move_to_the_next_week_and_no_date_changes():
    plan = _plan(["Tuesday", "Saturday", "Sunday"])
    dates = [w.scheduled_date for w in plan.workouts]

    assert renumber_monday_plan(plan)

    assert [w.scheduled_date for w in plan.workouts] == dates
    start = MONDAY - timedelta(days=1)
    assert all(w.scheduled_date == scheduled_date(start, w.week_number, w.day_of_week) for w in plan.workouts)
    assert _days(plan) == {1: ["Tue", "Sat"], 2: ["Sun", "Tue", "Sat"], 3: ["Sun", "Tue", "Sat"], 4: ["Sun"]}
    assert [w["total_km"] for w in plan.plan_data["weeks"]] == [10.0, 15.0, 15.0, 5.0]
    assert plan.plan_data["total_weeks"] == 4


def test_running_it_again_changes_nothing():
    plan = _plan(["Tuesday", "Sunday"], plan_type="general")
    assert renumber_monday_plan(plan)
    assert plan.plan_duration_weeks == 4
    before = copy.deepcopy(plan)
    assert not renumber_monday_plan(plan)
    assert plan == before


def test_a_plan_already_in_sunday_weeks_is_left_alone():
    plan = _plan(["Sunday", "Tuesday"], date_of=lambda n, d: scheduled_date(date(2026, 3, 15), n, d))
    before = copy.deepcopy(plan)
    assert not renumber_monday_plan(plan)
    assert plan == before


def test_a_plan_without_sundays_needs_no_change():
    plan = _plan(["Monday", "Thursday"])
    before = copy.deepcopy(plan)
    assert not renumber_monday_plan(plan)
    assert plan == before


def test_a_sunday_race_moves_even_when_training_never_falls_on_sunday():
    plan = _plan(["Tuesday", "Saturday"], race=MONDAY + timedelta(weeks=2, days=6))
    assert renumber_monday_plan(plan)
    assert plan.workouts[-1].week_number == 4
    assert _days(plan)[4] == ["Sun"]
    assert not renumber_monday_plan(plan)


def test_a_race_stored_under_the_wrong_weekday_is_corrected():
    # The race was always pinned to the goal date, even when the coach had labelled it Saturday.
    plan = _plan(["Tuesday", "Sunday"], race=MONDAY + timedelta(weeks=2, days=6), race_label="Saturday")
    assert renumber_monday_plan(plan)
    assert (plan.workouts[-1].week_number, plan.workouts[-1].day_of_week) == (4, "Sunday")
    assert _days(plan)[3] == ["Sun", "Tue"]
    assert {"day_of_week": "Sunday", "type": "race", "distance_km": 10.0} in plan.plan_data["weeks"][3]["workouts"]
