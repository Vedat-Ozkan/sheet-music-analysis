import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { afterEach, test } from "node:test";
import worker from "./worker.js";

const OURS = { "x-answered-by": "sheet-music-analysis" };
const CLOUD_RUN_REFUSAL = () => new Response("Rate exceeded.", { status: 429 });
const realFetch = globalThis.fetch;
const realLog = console.log;

function env() {
  const kept = new Map();
  return { PROXY_KEY: "key", ADDRESS_SALT: "salt", kept,
           UPLOADS: { get: async (k) => kept.get(k) ?? null, put: async (k, v) => { kept.set(k, v); } } };
}

function origin(...answers) {
  const seen = [];
  globalThis.fetch = async (request) => {
    seen.push({ url: request.url, method: request.method, key: request.headers.get("x-proxy-key"),
                ownTest: request.headers.get("x-own-test"), ownUiDomain: request.headers.get("x-own-ui-domain"),
                body: request.method === "GET" ? null : await request.text() });
    return answers.shift()();
  };
  return seen;
}

function logged() {
  const lines = [];
  console.log = (line) => lines.push(JSON.parse(line));
  return lines;
}

afterEach(() => {
  globalThis.fetch = realFetch;
  console.log = realLog;
});

const call = (body = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}') =>
  new Request("https://mcp.sheetmusicanalysis.com/mcp", { method: "POST", body });

test("a request Cloud Run refused is sent once more, with the same body, and the refusal is logged", async () => {
  const seen = origin(CLOUD_RUN_REFUSAL, () => new Response("answer", { status: 200, headers: OURS }));
  const lines = logged();
  const response = await worker.fetch(call(), env());
  assert.equal(response.status, 200);
  assert.equal(await response.text(), "answer");
  assert.equal(seen.length, 2);
  assert.deepEqual(seen.map((s) => s.body), [seen[0].body, seen[0].body]);
  assert.equal(seen[0].body, '{"jsonrpc":"2.0","id":1,"method":"tools/list"}');
  assert.ok(seen.every((s) => s.key === "key" && s.url === "https://sheet-music-analysis-cx6osvvmya-uc.a.run.app/mcp"));
  assert.equal(lines.length, 1);
  assert.deepEqual({ ...lines[0], waited_ms: 0 },
                   { event: "cloud_run_refused", method: "POST", path: "/mcp", status: 429, waited_ms: 0, retry_status: 200, rescued: true });
});

test("a 500 from Cloud Run is retried too", async () => {
  const seen = origin(() => new Response("", { status: 500 }), () => new Response("answer", { status: 200, headers: OURS }));
  logged();
  assert.equal((await worker.fetch(call(), env())).status, 200);
  assert.equal(seen.length, 2);
});

for (const status of [429, 500, 503]) {
  test(`our server's own ${status} is passed on and never retried`, async () => {
    const seen = origin(() => new Response("ours", { status, headers: OURS }));
    const lines = logged();
    const response = await worker.fetch(call(), env());
    assert.equal(response.status, status);
    assert.equal(await response.text(), "ours");
    assert.equal(seen.length, 1);
    assert.deepEqual(lines, []);
  });
}

test("a 503 without our mark is not taken for a refusal", async () => {
  const seen = origin(() => new Response("", { status: 503 }));
  assert.equal((await worker.fetch(call(), env())).status, 503);
  assert.equal(seen.length, 1);
});

test("a second refusal is passed on after one retry and logged as not rescued", async () => {
  const seen = origin(CLOUD_RUN_REFUSAL, CLOUD_RUN_REFUSAL);
  const lines = logged();
  assert.equal((await worker.fetch(call(), env())).status, 429);
  assert.equal(seen.length, 2);
  assert.equal(lines[0].rescued, false);
  assert.equal(lines[0].retry_status, 429);
});

test("an upload refused by Cloud Run is sent again whole and counted once", async () => {
  const file = "x".repeat(3 * 1024 * 1024);
  const seen = origin(CLOUD_RUN_REFUSAL, () => new Response("{}", { status: 200, headers: OURS }));
  logged();
  const settings = env();
  const upload = new Request("https://mcp.sheetmusicanalysis.com/upload?id=abc", { method: "POST", body: file });
  assert.equal((await worker.fetch(upload, settings)).status, 200);
  assert.deepEqual(seen.map((s) => s.body.length), [file.length, file.length]);
  assert.deepEqual([...settings.kept.values()], ["1"]);
});

test("a GET refused by Cloud Run is retried without a body", async () => {
  const seen = origin(CLOUD_RUN_REFUSAL, () => new Response("png", { status: 200, headers: OURS }));
  logged();
  const response = await worker.fetch(new Request("https://mcp.sheetmusicanalysis.com/files/page.png"), env());
  assert.equal(await response.text(), "png");
  assert.deepEqual(seen.map((s) => [s.method, s.body]), [["GET", null], ["GET", null]]);
});

test("a streamed answer is handed on as it comes", async () => {
  let push;
  const stream = new ReadableStream({ start(controller) { push = controller; } });
  origin(() => new Response(stream, { status: 200, headers: { ...OURS, "content-type": "text/event-stream" } }));
  const reader = (await worker.fetch(call(), env())).body.getReader();
  push.enqueue(new TextEncoder().encode("data: first\n\n"));
  assert.equal(new TextDecoder().decode((await reader.read()).value), "data: first\n\n");
  push.close();
  assert.equal((await reader.read()).done, true);
});

for (const path of ["/read-work", "/read%2Dwork", "/read-work/"]) {
  test(`the server's own read route is refused at the proxy and never reaches the server (${path})`, async () => {
    const seen = origin();
    const response = await worker.fetch(new Request(`https://mcp.sheetmusicanalysis.com${path}`, { method: "POST", body: "%PDF-" }), env());
    assert.equal(response.status, 404);
    assert.equal(seen.length, 0);
  });
}

const LIMIT = 10 * 1024 * 1024;
const upload = (body, headers = {}) =>
  new Request("https://mcp.sheetmusicanalysis.com/upload?id=abc", { method: "POST", body, headers, duplex: "half" });

test("a body announced over the server's 10 MB limit is refused with the server's own answer before it is read", async () => {
  const seen = origin();
  const response = await worker.fetch(upload("x", { "content-length": String(LIMIT + 1) }), env());
  assert.equal(response.status, 413);
  assert.deepEqual(await response.json(), { error: "This file is larger than 10 MB. Choose a smaller one." });
  assert.equal(seen.length, 0);
});

test("a body that grows past the limit without announcing its length is refused and never sent on", async () => {
  const seen = origin();
  const chunk = new Uint8Array(1024 * 1024);
  let sent = 0;
  const stream = new ReadableStream({ pull(controller) { sent += 1; sent > 11 ? controller.close() : controller.enqueue(chunk); } });
  const response = await worker.fetch(upload(stream), env());
  assert.equal(response.status, 413);
  assert.equal(seen.length, 0);
});

test("a body of exactly the limit is sent on whole", async () => {
  const seen = origin(() => new Response("{}", { status: 200, headers: OURS }));
  assert.equal((await worker.fetch(upload("x".repeat(LIMIT)), env())).status, 200);
  assert.deepEqual(seen.map((s) => s.body.length), [LIMIT]);
});

test("the proxy's own answers allow the card's device header, as the server's do", async () => {
  origin();
  const settings = env();
  settings.UPLOADS.get = async () => "30";
  const response = await worker.fetch(upload("x"), settings);
  assert.equal(response.status, 429);
  assert.equal(response.headers.get("access-control-allow-headers"), "content-type, x-device");
});

for (const path of ["/%75pload", "/upload/", "/up%6Coad//"]) {
  test(`an upload sent to the same route written another way is counted against the connection (${path})`, async () => {
    origin(() => new Response("{}", { status: 200, headers: OURS }));
    const settings = env();
    settings.UPLOADS.get = async () => "30";
    const response = await worker.fetch(new Request(`https://mcp.sheetmusicanalysis.com${path}?id=abc`, { method: "POST", body: "x" }), settings);
    assert.equal(response.status, 429);
  });
}

const SECRET = "0123456789abcdef0123456789abcdef";
const CLOUD_RUN = "https://sheet-music-analysis-cx6osvvmya-uc.a.run.app";
const answered = () => new Response("answer", { status: 200, headers: OURS });
const ownCall = (path, headers = {}) =>
  new Request(`https://mcp.sheetmusicanalysis.com${path}`, { method: "POST", body: "{}", headers });

test("a call by our private address reaches Cloud Run at the public path, marked, with the card domain of that address", async () => {
  const seen = origin(answered);
  await worker.fetch(ownCall(`/own/${SECRET}/mcp`), { ...env(), OWN_TEST_PATH: SECRET });
  const digest = createHash("sha256").update(`https://mcp.sheetmusicanalysis.com/own/${SECRET}/mcp`).digest("hex");
  assert.deepEqual(seen.map((s) => [s.url, s.ownTest, s.ownUiDomain]), [[`${CLOUD_RUN}/mcp`, "1", digest.slice(0, 32)]]);
});

for (const path of [`/.well-known/oauth-protected-resource/own/${SECRET}/mcp`, `/.well-known/oauth-authorization-server/own/${SECRET}`,
                    `/own/${SECRET}`, `//own/${SECRET}/mcp`, `/%6Fwn/${SECRET}/mcp`, `/own%2F${SECRET}/mcp`, `/own/${SECRET.slice(1)}/mcp`,
                    `/OWN/${SECRET}/mcp`, `/own%252F${SECRET}/mcp`, `/mcp?next=${SECRET}`, `/own/${SECRET}/mcp?resource=%2Fown%2F${SECRET}`,
                    `/.well-known/oauth-protected-resource?resource=https%3A%2F%2Fmcp.sheetmusicanalysis.com%2Fown%2F${SECRET}%2Fmcp`]) {
  test(`a path that could carry the secret is never sent on to the server (${path.replace(SECRET, "<secret>")})`, async () => {
    const seen = origin(answered);
    const response = await worker.fetch(ownCall(path), { ...env(), OWN_TEST_PATH: SECRET });
    assert.equal(response.status, 404);
    assert.equal(seen.length, 0);
  });
}

test("marks sent from outside are removed", async () => {
  const seen = origin(answered);
  const forged = { "x-own-test": "1", "x-own-ui-domain": "f".repeat(32) };
  await worker.fetch(ownCall("/mcp", forged), { ...env(), OWN_TEST_PATH: SECRET });
  assert.deepEqual(seen.map((s) => [s.url, s.ownTest, s.ownUiDomain]), [[`${CLOUD_RUN}/mcp`, null, null]]);
});

test("with the secret unset no address is private", async () => {
  const seen = origin();
  for (const [path, secret] of [["/own/undefined/mcp", undefined], ["/own//mcp", ""]]) {
    const response = await worker.fetch(ownCall(path), { ...env(), OWN_TEST_PATH: secret });
    assert.equal(response.status, 404);
  }
  assert.equal(seen.length, 0);
});

test("a refused call by our private address is logged with the public path only", async () => {
  origin(CLOUD_RUN_REFUSAL, answered);
  const lines = logged();
  await worker.fetch(ownCall(`/own/${SECRET}/mcp`), { ...env(), OWN_TEST_PATH: SECRET });
  assert.equal(lines[0].path, "/mcp");
  assert.ok(!JSON.stringify(lines).includes(SECRET));
});
