import assert from "node:assert/strict";
import { test } from "node:test";
import { parseEvents, readAiEvents, type AiEvent } from "./aiStream.ts";

const sse = (e: AiEvent) => `data: ${JSON.stringify(e)}\n\n`;
const JOB = sse({ type: "job", id: "j1" });
const STATUS = sse({ type: "status", message: "Thinking…" });
const PLAN = { type: "plan", message: "Done" };
const FAST = { pollMs: 1, silenceMs: 30 };

/** A reply that sends `chunks`, then closes, breaks like Safari, or goes silent. */
function reply(chunks: string[], end: "close" | "break" | "silent") {
  const queue = chunks.map(c => new TextEncoder().encode(c));
  return new Response(new ReadableStream({
    pull(c) {
      const next = queue.shift();
      if (next) c.enqueue(next);
      else if (end === "close") c.close();
      else if (end === "break") c.error(new TypeError("Load failed"));
      else return new Promise(() => {});
    },
  }));
}

async function run(res: Response, answers: (Response | Error)[] = []) {
  const events: AiEvent[] = [], paths: string[] = [];
  await readAiEvents(res, "7", async path => {
    paths.push(path);
    const next = answers.shift();
    if (!next) throw new Error("unexpected request");
    if (next instanceof Error) throw next;
    return next;
  }, e => events.push(e), FAST);
  return { types: events.map(e => e.type), last: events.at(-1), paths };
}

test("an event split across chunks is kept until it is complete", () => {
  const { events, rest } = parseEvents(`: keepalive\n\n${STATUS}data: {"ty`);
  assert.deepEqual(events.map(e => e.type), ["status"]);
  assert.equal(rest, 'data: {"ty');
});

test("an uninterrupted reply never asks for the job", async () => {
  const { types, paths } = await run(reply([JOB + STATUS, sse(PLAN)], "close"));
  assert.deepEqual(types, ["status", "plan"]);
  assert.deepEqual(paths, []);
});

for (const end of ["break", "close", "silent"] as const) {
  test(`the result is still delivered when the connection ends early (${end})`, async () => {
    const { last, paths } = await run(reply([JOB + STATUS], end), [
      new TypeError("Load failed"), // the phone is still offline
      Response.json({ done: false, event: null }),
      Response.json({ done: true, event: PLAN }),
    ]);
    assert.deepEqual(last, PLAN);
    assert.deepEqual(new Set(paths), new Set(["/plans/7/jobs/j1"]));
  });
}

test("a server restart is explained", async () => {
  await assert.rejects(run(reply([JOB], "break"), [new Response("{}", { status: 404 })]), /server restarted/);
});

test("a connection that breaks before the work starts is reported", async () => {
  await assert.rejects(run(reply([], "break")), /Load failed/);
});
