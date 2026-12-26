/** Reads the replies of slow AI requests, and still gets the answer if the connection drops. */

export type AiEvent = { type: string; [key: string]: unknown };

const POLL_MS = 3000;
// The server sends something every 10 seconds, so a longer silence means the connection is dead
const SILENCE_MS = 35_000;
const GIVE_UP_MS = 10 * 60 * 1000;

type Fetcher = (path: string) => Promise<Response>;

/** Parses the events in `buf`, returning them with whatever incomplete text is left over. */
export function parseEvents(buf: string): { events: AiEvent[]; rest: string } {
  const lines = buf.split("\n");
  const rest = lines.pop() ?? "";
  const events: AiEvent[] = [];
  for (const line of lines) {
    if (!line.startsWith("data: ")) continue;
    try { events.push(JSON.parse(line.slice(6))); } catch { /* ignore malformed */ }
  }
  return { events, rest };
}

/** Reads the next chunk, failing if the connection has gone silent. */
async function readChunk(reader: ReadableStreamDefaultReader<Uint8Array>, silenceMs: number) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const silence = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error("The connection was lost. Please try again.")), silenceMs);
  });
  try {
    return await Promise.race([reader.read(), silence]);
  } finally {
    clearTimeout(timer);
  }
}

/** Asks for the result of a job until it is ready. A phone may still be offline, so failures retry. */
async function waitForJob(fetcher: Fetcher, path: string, pollMs: number): Promise<AiEvent> {
  const deadline = Date.now() + GIVE_UP_MS;
  while (Date.now() < deadline) {
    const res = await fetcher(path).catch(() => null);
    if (res?.ok) {
      const job = await res.json().catch(() => null);
      if (job?.done) return job.event;
    } else if (res?.status === 404) {
      throw new Error("The server restarted before this finished. Reload the page, then try again.");
    }
    await new Promise(r => setTimeout(r, pollMs));
  }
  throw new Error("This is taking too long. Reload the page to check whether the change was made.");
}

/**
 * Passes each event of an AI reply to `onEvent`. If the connection drops, which phones do when they
 * lock or switch apps, waits for the server to finish and passes on the result it kept.
 */
export async function readAiEvents(
  res: Response, planId: string, fetcher: Fetcher, onEvent: (event: AiEvent) => void,
  { pollMs = POLL_MS, silenceMs = SILENCE_MS } = {},
): Promise<void> {
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let jobId: unknown = null;
  let finished = false;
  // Keep the screen on while waiting, where the browser allows it
  const wakeLock = await globalThis.navigator?.wakeLock?.request("screen").catch(() => null);

  try {
    try {
      while (true) {
        const { done, value } = await readChunk(reader, silenceMs);
        if (done) break;
        const parsed = parseEvents(buf + decoder.decode(value, { stream: true }));
        buf = parsed.rest;
        for (const event of parsed.events) {
          if (event.type === "job") { jobId = event.id; continue; }
          if (event.type !== "status") finished = true;
          onEvent(event);
        }
      }
    } catch (err) {
      reader.cancel().catch(() => {});
      if (!jobId) throw err;
    }
    if (!finished) {
      if (!jobId) throw new Error("The connection was lost. Please try again.");
      onEvent({ type: "status", message: "Reconnecting…" });
      onEvent(await waitForJob(fetcher, `/plans/${planId}/jobs/${jobId}`, pollMs));
    }
  } finally {
    wakeLock?.release().catch(() => {});
  }
}
