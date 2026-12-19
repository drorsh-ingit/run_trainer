/** The training week runs Sunday to Saturday. Index matches Date.getDay(). */
export const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** A copy of `workouts` ordered Sunday to Saturday. */
export function sortByDay<T extends { day_of_week: string }>(workouts: T[]): T[] {
  return [...workouts].sort((a, b) => DAY_NAMES.indexOf(a.day_of_week) - DAY_NAMES.indexOf(b.day_of_week));
}
