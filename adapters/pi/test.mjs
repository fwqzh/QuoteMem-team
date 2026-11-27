import assert from "node:assert/strict";
import {test} from "node:test";
import configure from "./extension.mjs";

function fixture(t, respond) {
  const original = globalThis.fetch;
  const environment = {TEAM_WORKSPACE: "test", TEAM_TOKEN: "test", TEAM_URL: "http://127.0.0.1:8770"};
  const previous = Object.fromEntries(Object.keys(environment).map(key => [key, process.env[key]]));
  const events = new Map();
  const tools = new Map();
  const commands = new Map();
  Object.assign(process.env, environment);
  globalThis.fetch = async (url, options) => {
    const path = new URL(url).pathname.split("/").slice(4).join("/");
    const result = await respond(path, JSON.parse(options.body), options.headers);
    return new Response(JSON.stringify(result), {status: 200});
  };
  t.after(() => {
    globalThis.fetch = original;
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });
  configure({
    on: (name, listener) => events.set(name, listener),
    registerTool: definition => tools.set(definition.name, definition),
    registerCommand: (name, command) => commands.set(name, command),
  });
  return {context: events.get("context"), tools, commands};
}

test("context follows the latest user text and marks an outage without stale data", async t => {
  const requests = [];
  const {context} = fixture(t, (path, body) => {
    requests.push({path, body});
    switch (requests.length) {
      case 1:
        return {context_id: "first", generation: 1, items: [{revision_id: "r1", assertion: "old"}]};
      case 2:
        return {context_id: "first", base_generation: 1, generation: 2, remove: ["r1"],
                upsert: [{revision_id: "r2", assertion: "new"}], order: ["r2"]};
      case 3:
        return {context_id: "second", generation: 1, items: [{revision_id: "r3", assertion: "other"}]};
      default:
        throw new Error("offline");
    }
  });
  const user = {role: "user", content: "How did the migration go?"};
  const first = await context({messages: [user]});
  assert.match(first.messages.at(-1).content, /old/);
  const second = await context(first);
  assert.equal(second.messages.length, 2);
  assert.match(second.messages.at(-1).content, /new/);
  assert.doesNotMatch(second.messages.at(-1).content, /old/);

  const topic = {role: "user", content: [{type: "image", data: "fixture"}, {type: "text", text: "Budget?"}]};
  const changed = await context({messages: [...second.messages, topic]});
  assert.equal(changed.messages.length, 3);
  assert.match(changed.messages.at(-1).content, /other/);
  assert.deepEqual(requests.map(request => [request.path, request.body.query]), [
    ["contexts", user.content], ["contexts/first/refresh", undefined], ["contexts", "Budget?"],
  ]);
  const failed = await context(changed);
  assert.deepEqual(failed.messages.slice(0, -1), [user, topic]);
  const marker = JSON.parse(failed.messages.at(-1).content.split("\n")[1]);
  assert.deepEqual(marker, [{kind: "unavailable", message: "shared memory temporarily unavailable"}]);
});

test("memory_share only proposes and the human command confirms the exact version", async t => {
  const version = "a".repeat(32);
  let approvals = 0;
  const {context, tools, commands} = fixture(t, (path, body, headers) => {
    if (path === "rooms/list") return {items: [{room_id: "team-id", name: "team", kind: "team"}]};
    if (path === "publications") {
      assert.equal(body.room_id, "team-id");
      assert.equal(body.source, "conversation:explicit-share");
      assert.match(headers["Idempotency-Key"], /^[a-f0-9]{64}$/);
      return {version_id: version, key: body.key, assertion: body.assertion, state: "proposed"};
    }
    if (path === `publications/versions/${version}/confirm`) {
      approvals++;
      assert.equal(headers["Idempotency-Key"], `confirm-${version}`);
      return {version_id: version, state: "confirmed"};
    }
    if (path === "contexts") return {context_id: "id", generation: 1, items: []};
    if (path === "contexts/id/refresh") {
      return {context_id: "id", base_generation: 1, generation: 1, remove: [], upsert: [], order: []};
    }
    assert.fail(path);
  });
  const user = {role: "user", content: "Share the migration decision."};
  const result = await tools.get("memory_share").execute("call-id", {key: "migration", assertion: "Ready"});
  assert.match(result.content[0].text, /\/team-confirm/);
  const view = await context({messages: [user]});
  assert.match(view.messages.at(-1).content, /"kind":"pending_publication"/);
  assert.equal(approvals, 0);

  const calls = [];
  const command = commands.get("team-confirm");
  const ui = {ui: {notify: (message, level) => calls.push([message, level])}};
  await command.handler("wrong-version", ui);
  assert.equal(approvals, 0);
  await command.handler(version, ui);
  assert.equal(approvals, 1);
  assert.deepEqual(calls.at(-1), ["Publication confirmed.", "info"]);
  assert.deepEqual((await context(view)).messages, [user]);
});
