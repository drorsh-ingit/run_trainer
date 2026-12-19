"""The training week: Sunday to Saturday, everywhere.

Everything that maps between a plan's week numbers and calendar dates goes through this module.
"""
from collections import Counter
from datetime import date, timedelta

DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
DAY_OFFSETS = {day: offset for offset, day in enumerate(DAYS)}

# Goes into every prompt that writes or edits a plan.
WEEK_RULE = """
## Training week
Every training week runs SUNDAY to SATURDAY: Sunday is the FIRST day of the week and Saturday is the last. List each week's workouts in that order. A Sunday workout comes before the Monday workout of the same week_number, so a Saturday session and the next week's Sunday session are on back-to-back days.
If a race falls early in the week (e.g. on a Sunday), the taper must be finished in the week before it. In the race week itself schedule nothing after the race except rest or recovery.
"""


def next_week_start(today: date) -> date:
    """Where a brand-new plan starts: today if it's a Sunday, otherwise the coming Sunday."""
    return today + timedelta(days=(6 - today.weekday()) % 7)


def week_number_on(week_1_start: date, day: date) -> int:
    """The plan week that `day` falls in."""
    return (day - week_1_start).days // 7 + 1


def scheduled_date(week_1_start: date, week_number: int, day_of_week: str) -> date:
    return week_1_start + timedelta(weeks=week_number - 1, days=DAY_OFFSETS.get(day_of_week, 0))


def race_week_number(goal_date: date, today: date) -> int:
    """The week of a brand-new plan that its race falls in."""
    return max(1, week_number_on(next_week_start(today), goal_date))


def new_plan_dates(goal_date: date | None, today: date) -> str:
    """Tell the model which dates an unsaved plan's weeks will land on."""
    start = next_week_start(today)
    text = f"Today is {today:%A %Y-%m-%d}. Week 1 starts on {start:%A %Y-%m-%d}; weeks run Sunday to Saturday."
    if goal_date:
        text += f" Race day, {goal_date:%A %Y-%m-%d}, falls in week {race_week_number(goal_date, today)}."
    return text


def plan_week_1_start(workouts, today: date) -> date:
    """The Sunday that week 1 of a saved plan starts on.

    Derived from the plan's existing workouts so that changing a plan never moves its start:
    each workout implies a week-1 Sunday (its date, minus its weekday, minus its week number);
    take the most common one. Race workouts are pinned to the goal date rather than to their
    week's calendar, so they're ignored. A plan with no workouts yet starts next Sunday.
    """
    implied = Counter(
        w.scheduled_date - timedelta(days=DAY_OFFSETS[w.day_of_week], weeks=w.week_number - 1)
        for w in workouts
        if w.workout_type != "race" and w.day_of_week in DAY_OFFSETS and w.week_number and w.scheduled_date
    )
    if implied:
        return implied.most_common(1)[0][0]
    return next_week_start(today)


def renumber_monday_plan(plan) -> bool:
    """Convert a plan saved when weeks ran Monday to Sunday. Returns whether it was one.

    No workout changes date. Only Sundays change week: the Sunday that used to close week N now
    opens week N+1. Safe to run repeatedly: a plan already in Sunday weeks is left alone.
    """
    workouts = [w for w in plan.workouts if w.scheduled_date and w.week_number]
    weekdays = [w for w in workouts if w.day_of_week != "Sunday" and w.workout_type != "race"]
    sundays = [w for w in workouts if w.scheduled_date.weekday() == 6]
    if not weekdays or not sundays:
        return False  # without both, the two conventions number the plan identically

    start = plan_week_1_start(weekdays, weekdays[0].scheduled_date)
    sundays = [w for w in sundays if w.workout_type != "race"] or sundays
    one_behind = sum(week_number_on(start, w.scheduled_date) == w.week_number + 1 for w in sundays)
    if one_behind * 2 <= len(sundays):
        return False

    for w in workouts:
        w.week_number = week_number_on(start, w.scheduled_date)
        if w.workout_type == "race":  # pinned to the goal date, so its stored weekday may be off
            w.day_of_week = DAYS[(w.scheduled_date.weekday() + 1) % 7]

    if plan.plan_data and plan.plan_data.get("weeks"):
        race_week = week_number_on(start, plan.goal_date) if plan.goal_date else None
        race_day = DAYS[(plan.goal_date.weekday() + 1) % 7] if plan.goal_date else None
        weeks = _move_sundays_forward(plan.plan_data["weeks"], race_week, race_day)
        plan.plan_data = {**plan.plan_data, "weeks": weeks, "total_weeks": len(weeks)}
        if plan.plan_type == "general":
            plan.plan_duration_weeks = len(weeks)
    return True


def _move_sundays_forward(weeks: list[dict], race_week: int | None, race_day: str | None) -> list[dict]:
    by_number = {w["week_number"]: {**w, "workouts": []} for w in weeks}
    for week in weeks:
        for workout in week.get("workouts", []):
            n = week["week_number"] + (workout.get("day_of_week") == "Sunday")
            if workout.get("type") == "race" and race_week:
                n, workout = race_week, {**workout, "day_of_week": race_day}
            if n not in by_number:  # the last week's Sunday opens a week of its own
                by_number[n] = {**week, "week_number": n, "workouts": []}
            by_number[n]["workouts"].append(workout)
    for week in by_number.values():
        week["workouts"].sort(key=lambda w: DAY_OFFSETS.get(w.get("day_of_week"), 0))
        week["total_km"] = round(sum(w.get("distance_km") or 0 for w in week["workouts"]), 1)
    return [by_number[n] for n in sorted(by_number)]
