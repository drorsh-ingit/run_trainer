# Fix: "Adjust a plan" chat returns "Load failed"

## Root causes found
1. **Revision always fails validation (primary).** `chat_plan_revision._slim_plan()` strips
   `description` from each workout before sending the plan to the model. The model mirrors that
   structure and returns workouts WITHOUT `description`, but `ClaudePlanResponse` requires it →
   182 "description Field required" validation errors on every adjust. Reproduced via curl.
2. **Stream can drop → Safari shows "Load failed".** During the long Claude call the SSE stream
   sends nothing after "Thinking…", and the DB-save path (`_save_workouts`/`commit`) runs OUTSIDE
   the try/except. A dropped/idle connection or a save exception aborts the stream mid-flight;
   Safari surfaces that as the network error "Load failed".

## Plan
- [ ] Keep `description` in `_slim_plan` so the model preserves/edits real descriptions and
      produces schema-valid output.
- [ ] Add SSE heartbeat during the model call so long revisions don't idle-timeout the connection.
- [ ] Wrap the DB-save path in try/except and emit a clean `error` event instead of crashing the stream.
- [ ] Add backend tests (pytest): `_slim_plan` retains description; endpoint error paths.
- [ ] Verify a real adjust succeeds end-to-end via curl.

## Review

Three distinct, compounding bugs made "Adjust a plan" fail. All fixed and verified end-to-end
against a real running server (general plan #2, 12 weeks → succeeds and persists; race plan #1,
46 weeks → streams with heartbeats, no connection drop).

1. **Validation crash (race plans).** `chat_plan_revision` stripped `description` from each
   workout before showing the plan to the model; the model mirrored that and returned workouts
   with no `description`, failing `ClaudePlanResponse` (182 errors). Fix: keep `description` in
   `_slim_plan_for_revision` (extracted to module level for testing).

2. **500 on general plans.** The endpoint always built a `race`-type `PlanCreateRequest`, which
   requires `goal_distance_km`; general plans (and race plans past their date) 500'd before
   streaming. Fix: `_plan_to_context_request()` uses `model_construct` to rehydrate stored plans
   of any type without re-running create-time validators.

3. **Dropped stream → "Load failed".** During the long (30s–5min) model call the SSE stream sent
   nothing, and the DB save reused the request session (closed once the endpoint returns, before
   the generator streams). Fixes: run the model call on a worker thread and emit `: keepalive`
   heartbeats every 10s; do the save on a fresh `SessionLocal()` re-fetching the plan by id; wrap
   the save in try/except so failures become a clean `error` event instead of aborting the socket.

Tests: `backend/tests/test_plan_revision.py` (9 tests) — slim-plan retains description, context
rehydration for general/past-date plans. Full suite: 29 passed.

### Known limitation (not fixed — user chose "just the bug fix")
Adjusting a large plan regenerates the ENTIRE plan, so a 46-week plan takes ~3–5 min. Heartbeats
keep it from failing, but a future change could regenerate only affected weeks / stream incrementally.

## Follow-up fix (production Postgres) — FK violation on save
Surfaced only after the clean error event above exposed it (SQLite hid it — no FK enforcement).
Adjusting a plan deleted+recreated all planned_workouts, violating the FK from workout_activities
(and workout_feedback) → "Couldn't save the revised plan: ForeignKeyViolation ... Key (id)=(700)".

Fix: `_replace_plan_workouts` detaches linked activities/feedback, deletes+recreates the workouts,
then re-links each child to the new workout on the same date. No activity/feedback rows are
deleted (no data loss); children whose date no longer has a workout are left unmatched (a
supported state). Verified with `tests/test_plan_workout_replace.py` running SQLite with
foreign_keys=ON to mirror Postgres. Full suite: 33 passed.

## Fix: "Save Changes" does nothing after re-assessing a plan (2026-11-26)
- [x] Reproduce: `tests/test_assess_apply.py` (SQLite with foreign_keys=ON) — FK violation on save
- [x] Backend: `assess_apply` carries linked activities/feedback over instead of deleting under them
- [x] Backend: don't re-add already-past days of the current week (duplicate workouts)
- [x] Frontend: show save errors while the Proposed Changes preview is open
- [x] Full backend suite: 37 passed; frontend tsc clean

### Review
Root cause: `assess_apply` bulk-deleted workouts from today onwards; today's workout already had a
synced activity, so Postgres rejected the delete (same FK as the earlier chat-adjust bug) → HTTP 500.
The UI only rendered `assessError` when the preview was closed, so the failure was invisible.
Fix: split `_replace_plan_workouts` into `_detach_children` / `_relink_children` and reuse them in a
new `_apply_revised_weeks`; relink now skips workouts that already hold an activity/feedback.
Not verified in the browser or against production Postgres (would need a live AI assess run).

## Flexible plan length + stable dates when adjusting / reassessing (2026-11-26)
- [x] `_plan_week_1_start`: anchor week 1 from the plan's own workouts (adjust used to restart at next Monday)
- [x] `_apply_revised_weeks` is the single save path for Adjust chat and Re-assess; replaces only from today on
- [x] Revisions may add/remove weeks; `total_weeks` and (general plans) `plan_duration_weeks` follow
- [x] `_plan_calendar`: coach is told today's date, each week's dates/status, and whether the end is fixed
- [x] Prompts: length rules for adjust, reassess Q&A and reassess build; race day stays fixed
- [x] Preview: "Plan length: N → M weeks", "new" badge, removed weeks
- [x] Tests: `test_plan_dates.py` (pure), `test_plan_revision_save.py` (DB, FK on; replaces
      `test_assess_apply.py` + `test_plan_workout_replace.py`). Full suite: 49 passed

### Review
Verified with real model calls on a scratch copy of the dev DB (general plan, mid-way):
- Adjust "Please repeat week 3" → repeat inserted as next week, 12 → 13 weeks, start date and past
  workouts unchanged.
- Re-assess "add a recovery week, one week longer" → 13 → 14 weeks, saved, no duplicate days.

Finished 2026-12-19:
- [x] Preview matches weeks by content (`frontend/app/plans/[id]/weekDiff.ts`), so an inserted or
      dropped week no longer makes every later week look changed; moved weeks say "was week N".
- [x] Frontend tests: `npm test` (Node's built-in runner, no new dependency), 7 tests.
- [x] Race plan, real model, scratch DB: Adjust and Re-assess each inserted a recovery week and
      dropped another; stayed 8 weeks, race day fixed, past workouts and synced activities kept.
- [x] Re-assess preview and Save checked in the browser.

Not verified: production Postgres.
Known gap: moving a race date from chat.

## Weeks run Sunday to Saturday everywhere (2026-12-19)
- [x] `backend/services/weeks.py` owns all week/date arithmetic; new plans start on a Sunday
- [x] Every plan prompt states the Sunday-Saturday week and the real dates of week 1 and race day
- [x] Race plans: the race stays in its own week; post-race recovery weeks are kept (the prompts
      had wrongly said the race must be in the final week)
- [x] Saved plans are converted at backend startup (`renumber_monday_plan`): no date changes, Sundays
      move to the next week number. Runs once per plan, a no-op afterwards
- [x] Plan page shows the plan's own week numbers instead of counting the groups it draws

### Review
Conversion checked on a copy of the dev DB: every date unchanged, second run a no-op. Real model
(scratch DB): built a plan with a Sunday race, then inserted a recovery week; taper finished the
week before, race and recovery weeks stayed put. Plan page and calendar checked in the browser.
Not verified: production Postgres. Workouts already pushed to Garmin/Intervals keep their old
"Week N" titles until pushed again.

## Switch to Claude Opus 5.5 and Sonnet 5.5 (2026-12-19)
- [x] Model list lives in `backend/services/ai_models.py` and `frontend/app/lib/aiModels.ts`
- [x] Plans saved with Opus 5 / Sonnet 4.6 use the successor automatically; no data change
- [x] Both new models think by default, which counts toward max_tokens: `_call_model` adds headroom
- [x] Truncated and declined answers now raise a clear error
- [x] Step generation and match scoring use Sonnet 5.5 at low effort; everything else, default effort

### Review
Every request type run for real on scratch data: adjust, assess, build and coach start on both
models, plus match scoring and workout steps on Sonnet 5.5. Dropdowns checked in the browser.
Not verified: a 46-week plan on the new models.

## Intervals.icu: pull each run's steps (2026-12-24)
- [x] `fetch_laps` saves the watch's steps for every matched run; drops stray laps under 5 s
- [x] Steps are fetched once per run and reused on later pulls
- [x] A failed steps request doesn't fail the pull; it is retried on the next one
- [x] Scoring prompt: auto-laps can split one planned step into several

### Review
Pulled 23 real runs into a database copy. Scored a real fartlek three times each way against a
matching plan: 60-62 without steps, 82-86 with. Laps checked in the browser.
Known gap: one run has no distance in Intervals.icu and shows as 0.0 km.

## Adjust Plan: "Load failed" on the phone (2026-12-26)
Production logs, 2026-12-25 12:58 and 22:37: an iPhone's connection to `/plans/7/chat` dropped after
62s and 32s while the AI was still working. The finished answer was thrown away.
- [x] `services/jobs.py`: adjust and re-assess finish on the server and keep their result for an hour
- [x] `lib/aiStream.ts`: the page reconnects and picks up the result; keeps the screen on meanwhile
- [x] One change at a time per plan, so a retry can't apply the same change twice
- [x] Unexpected server errors now carry CORS headers, so the page can show them
- [x] Each AI request logs start, disconnect, finish and pickup, plus model time and tokens

### Review
Real 46-week adjustment (118s) with the connection cut at 16s: the page recovered and the plan was
saved correctly. Re-assess recovered from a cut at 3s.
Not covered: creating a new plan still loses its answer if the connection drops. Jobs live in memory,
so a deploy in the middle of a change still loses it.
