import assert from "node:assert/strict";
import { test } from "node:test";
import { sortByDay } from "./week.ts";

test("workouts are ordered Sunday to Saturday without changing the input", () => {
  const input = [{ day_of_week: "Monday" }, { day_of_week: "Saturday" }, { day_of_week: "Sunday" }];
  assert.deepEqual(sortByDay(input).map(w => w.day_of_week), ["Sunday", "Monday", "Saturday"]);
  assert.equal(input[0].day_of_week, "Monday");
});
