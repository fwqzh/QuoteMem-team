import assert from "node:assert/strict";
import {test} from "node:test";
import configure from "./extension.mjs";

test("handoff tools stay in the configured Room and retry with the same operation", async () => {
  const registered = new Map();
  const original = globalThis.fetch;
  const prior = {...process.env};
  Object.assign(process.env, {TEAM_WORKSPACE: "lab", TEAM_TOKEN: "test", TEAM_ROOM_ID: "ops"});
  const calls = [];
  try {
    globalThis.fetch = async (url, req) => {
      calls.push({url, body: JSON.parse(req.body), id: req.headers["Idempotency-Key"]});
      return Response.json({room_id: "ops"});
    };
    configure({on() {}, registerTool(tool) { registered.set(tool.name, tool); }});
    await registered.get("memory_handoff").execute("1", {key: "gateway", room_id: "foreign"});
    const proposal = {key: "gateway", operation_id: "evt-1", record: "Decision: Friday", source: "sync"};
    for (let i = 0; i < 2; i++) await registered.get("memory_handoff_propose").execute("2", proposal);
    assert.match(calls[0].url, /handoffs\/read$/);
    assert.equal(calls[0].body.room_id, "ops");
    assert.equal(calls[1].id, "evt-1");
    assert.deepEqual(calls[1], calls[2]);
    assert.equal(calls[1].body.operation_id, undefined);
    await registered.get("memory_handoff_capture").execute("3", {text: "Decision: Friday"});
    assert.match(calls[3].url, /handoffs\/capture$/);
    assert.deepEqual(calls[3].body, {room_id: "ops", text: "Decision: Friday"});
    assert.equal(registered.has("memory_handoff_confirm"), false);
  } finally {
    globalThis.fetch = original;
    for (const name of ["TEAM_WORKSPACE", "TEAM_TOKEN", "TEAM_ROOM_ID"]) {
      if (prior[name] === undefined) delete process.env[name]; else process.env[name] = prior[name];
    }
  }
});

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
