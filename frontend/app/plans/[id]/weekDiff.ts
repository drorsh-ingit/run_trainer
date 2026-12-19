export type DiffWorkout = {
  day_of_week: string;
  type: string;
  description?: string;
  distance_km?: number | null;
  distance_label?: string | null;
  duration_minutes?: number | null;
  is_optional?: boolean;
};

export type DiffWeek = { week_number: number; theme?: string; total_km?: number; workouts?: DiffWorkout[] };

/** One line of the preview: a kept week (both sides), an added one (no `old`) or a removed one (no `new`). */
export type WeekPair =
  | { old: DiffWeek; new: DiffWeek }
  | { old: null; new: DiffWeek }
  | { old: DiffWeek; new: null };

// Cost of leaving a week unpaired. Above 0.5, so removing one week and adding another in its place
// always costs more than pairing them (at most 1): a rewritten week shows as changed, not swapped.
const UNPAIRED = 0.6;

function workoutDistance(a: DiffWorkout, b: DiffWorkout): number {
  if (a.type !== b.type) return 1;
  const kmA = a.distance_km ?? 0;
  const kmB = b.distance_km ?? 0;
  const longest = Math.max(kmA, kmB);
  return longest === 0 ? 0 : Math.abs(kmA - kmB) / longest;
}

/** 0 = the same week, 1 = nothing in common. */
function weekDistance(a: DiffWeek, b: DiffWeek): number {
  const byDay = (w: DiffWeek) => new Map((w.workouts ?? []).map(x => [x.day_of_week, x]));
  const daysA = byDay(a);
  const daysB = byDay(b);
  const days = new Set([...daysA.keys(), ...daysB.keys()]);
  let total = 0;
  for (const day of days) {
    const x = daysA.get(day);
    const y = daysB.get(day);
    total += x && y ? workoutDistance(x, y) : 1;
  }
  const workouts = days.size === 0 ? 0 : total / days.size;
  const theme = (a.theme ?? "") === (b.theme ?? "") ? 0 : 1;
  return (workouts + theme) / 2;
}

/**
 * Line up the old and revised weeks by content, keeping their order (a minimum-cost alignment).
 *
 * Comparing by week number isn't enough once a revision can insert or drop weeks: everything after
 * the insertion is renumbered, so every later week would look changed.
 */
export function alignWeeks(oldWeeks: DiffWeek[], newWeeks: DiffWeek[]): WeekPair[] {
  const n = oldWeeks.length;
  const m = newWeeks.length;

  // cost[i][j]: cheapest way to line up oldWeeks[i..] with newWeeks[j..]
  const cost = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  const pairCost = (i: number, j: number) => weekDistance(oldWeeks[i], newWeeks[j]) + cost[i + 1][j + 1];
  for (let i = n; i >= 0; i--) {
    for (let j = m; j >= 0; j--) {
      if (i === n) cost[i][j] = (m - j) * UNPAIRED;
      else if (j === m) cost[i][j] = (n - i) * UNPAIRED;
      else cost[i][j] = Math.min(pairCost(i, j), UNPAIRED + cost[i + 1][j], UNPAIRED + cost[i][j + 1]);
    }
  }

  const pairs: WeekPair[] = [];
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && cost[i][j] === pairCost(i, j)) {
      pairs.push({ old: oldWeeks[i++], new: newWeeks[j++] });
    } else if (i < n && cost[i][j] === UNPAIRED + cost[i + 1][j]) {
      pairs.push({ old: oldWeeks[i++], new: null });
    } else if (j < m) {
      pairs.push({ old: null, new: newWeeks[j++] });
    } else {
      pairs.push({ old: oldWeeks[i++], new: null });
    }
  }
  return pairs;
}
