import assert from "node:assert/strict";
import { test } from "node:test";
import { alignWeeks, type DiffWeek, type WeekPair } from "./weekDiff.ts";

function week(n: number, theme: string, longRun: number, easy = 6): DiffWeek {
  return {
    week_number: n,
    theme,
    workouts: [
      { day_of_week: "Tuesday", type: "easy", distance_km: easy },
      { day_of_week: "Thursday", type: "tempo", distance_km: 8 },
      { day_of_week: "Saturday", type: "long_run", distance_km: longRun },
    ],
  };
}

const plan = [week(5, "Build", 16), week(6, "Build", 18), week(7, "Peak", 22), week(8, "Taper", 12)];
const renumber = (weeks: DiffWeek[]) => weeks.map((w, i) => ({ ...w, week_number: 5 + i }));
/** "5>5" kept, "+6" added, "-7" removed */
const show = (pairs: WeekPair[]) =>
  pairs.map(p => (p.old && p.new ? `${p.old.week_number}>${p.new.week_number}` : p.new ? `+${p.new.week_number}` : `-${p.old!.week_number}`));

test("an unchanged plan pairs week for week", () => {
  assert.deepEqual(show(alignWeeks(plan, plan)), ["5>5", "6>6", "7>7", "8>8"]);
});

test("an inserted week is the only addition; later weeks are matched to their old selves", () => {
  const revised = renumber([plan[0], week(0, "Recovery", 10, 4), ...plan.slice(1)]);
  assert.deepEqual(show(alignWeeks(plan, revised)), ["5>5", "+6", "6>7", "7>8", "8>9"]);
});

test("a dropped week is shown where it was, not at the end", () => {
  const revised = renumber([plan[0], plan[2], plan[3]]);
  assert.deepEqual(show(alignWeeks(plan, revised)), ["5>5", "-6", "7>6", "8>7"]);
});

test("inserting one week and dropping another is recognised although the length is unchanged", () => {
  const long = [...plan.slice(0, 2), week(7, "Hills", 20), week(8, "Peak", 24), week(9, "Taper", 12)];
  const revised = renumber([week(0, "Recovery", 8, 3), long[0], long[1], long[3], long[4]]);
  assert.deepEqual(show(alignWeeks(long, revised)), ["+5", "5>6", "6>7", "-7", "8>8", "9>9"]);
});

test("a rewritten week is a change, not a removal plus an addition", () => {
  const rewritten: DiffWeek = { week_number: 6, theme: "Rest", workouts: [{ day_of_week: "Monday", type: "rest" }] };
  assert.deepEqual(show(alignWeeks(plan, [plan[0], rewritten, plan[2], plan[3]])), ["5>5", "6>6", "7>7", "8>8"]);
});

test("scaling every week down still pairs them in order", () => {
  const scaled = plan.map(w => ({ ...w, workouts: w.workouts!.map(x => ({ ...x, distance_km: x.distance_km! * 0.8 })) }));
  assert.deepEqual(show(alignWeeks(plan, scaled)), ["5>5", "6>6", "7>7", "8>8"]);
});

test("handles empty sides", () => {
  assert.deepEqual(alignWeeks([], []), []);
  assert.deepEqual(show(alignWeeks([], [plan[0]])), ["+5"]);
  assert.deepEqual(show(alignWeeks([plan[0]], [])), ["-5"]);
});
