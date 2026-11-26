import assert from "node:assert/strict";
import {test} from "node:test";
import configure from "./extension.mjs";

test("request context replaces a managed block and drops it on outage", async () => {
  process.env.TEAM_WORKSPACE = "test";
  process.env.TEAM_TOKEN = "test";
  process.env.TEAM_CONTEXT_QUERY = "migration";
  const events = new Map();
  let call = 0;
  const original = globalThis.fetch;
  globalThis.fetch = async () => {
    call++;
    if (call === 3) throw new Error("offline");
    const body = call === 1
      ? {context_id: "id", generation: 1, items: [{revision_id: "r1", assertion: "old"}]}
      : {context_id: "id", base_generation: 1, generation: 2, remove: ["r1"],
         upsert: [{revision_id: "r2", assertion: "new"}], order: ["r2"]};
    return new Response(JSON.stringify(body), {status: 200});
  };
  try {
    configure({on: (name, callback) => events.set(name, callback)});
    const first = await events.get("context")({messages: [{role: "user", content: "hello"}]});
    assert.match(first.messages[1].content, /old/);
    const second = await events.get("context")(first);
    assert.equal(second.messages.length, 2);
    assert.match(second.messages[1].content, /new/);
    assert.doesNotMatch(second.messages[1].content, /old/);
    const third = await events.get("context")(second);
    assert.deepEqual(third.messages, [{role: "user", content: "hello"}]);
  } finally {
    globalThis.fetch = original;
  }
});
