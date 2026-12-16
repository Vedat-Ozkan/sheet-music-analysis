const ORIGIN = "sheet-music-analysis-cx6osvvmya-uc.a.run.app";
const UPLOADS_PER_ADDRESS = 30;
const MAX_BODY_BYTES = 25 * 1024 * 1024;
const TOO_LARGE = "This file is larger than 25 MB. Choose a smaller one.";
const SERVER_ONLY = "/read-work";
const UPLOAD_HEADERS = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
                         "Access-Control-Allow-Headers": "content-type, x-device", "Content-Type": "application/json" };
const ANSWERED_HERE = "x-answered-by";
const REFUSALS = [429, 500];
const OWN_TEST = "x-own-test";
const OWN_UI_DOMAIN = "x-own-ui-domain";
const PRIVATE_PATH = /\/own(\/|$)/;

async function claudeUiDomainName(connectorUrl) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(connectorUrl)));
  return Array.from(digest.slice(0, 16), (b) => b.toString(16).padStart(2, "0")).join("");
}

async function ownTestMarks(url, env) {
  const prefix = env.OWN_TEST_PATH ? `/own/${env.OWN_TEST_PATH}/` : null;
  if (!prefix || !url.pathname.startsWith(prefix)) {
    return null;
  }
  const domain = await claudeUiDomainName(`${url.origin}${prefix}mcp`);
  url.pathname = url.pathname.slice(prefix.length - 1);
  return { [OWN_TEST]: "1", [OWN_UI_DOMAIN]: domain };
}

async function addressKey(request, env) {
  const day = new Date().toISOString().slice(0, 10);
  const bytes = new TextEncoder().encode(env.ADDRESS_SALT + day + (request.headers.get("cf-connecting-ip") || ""));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return day + ":" + Array.from(digest.slice(0, 12), (b) => b.toString(16).padStart(2, "0")).join("");
}

async function bodyWithinLimit(request) {
  const announced = Number(request.headers.get("content-length"));
  if (announced > MAX_BODY_BYTES) return null;
  let body = new Uint8Array(announced || 0);
  let size = 0;
  for await (const chunk of request.body ?? []) {
    const needed = size + chunk.byteLength;
    if (needed > MAX_BODY_BYTES) return null;
    if (needed > body.byteLength) {
      const larger = new Uint8Array(Math.min(MAX_BODY_BYTES, 2 * needed));
      larger.set(body.subarray(0, size));
      body = larger;
    }
    body.set(chunk, size);
    size = needed;
  }
  return body.subarray(0, size);
}

function route(url) {
  try {
    return decodeURIComponent(url.pathname).replace(/\/+$/, "");
  } catch {
    return null;
  }
}

function holdsSecret(url, env) {
  if (!env.OWN_TEST_PATH) return false;
  const address = url.pathname + url.search;
  let decoded = address;
  try {
    decoded = decodeURIComponent(address);
  } catch {}
  return address.includes(env.OWN_TEST_PATH) || decoded.includes(env.OWN_TEST_PATH);
}

function refusedByCloudRun(response) {
  return REFUSALS.includes(response.status) && !response.headers.has(ANSWERED_HERE);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const marks = await ownTestMarks(url, env);
    const path = route(url);
    if (path === null || path === SERVER_ONLY || PRIVATE_PATH.test(path) || holdsSecret(url, env)) {
      return new Response(null, { status: 404 });
    }
    const upload = request.method === "POST" && path === "/upload";
    const key = upload ? await addressKey(request, env) : null;
    const sent = key ? await env.UPLOADS.get(key).catch(() => null) : null;
    if (Number(sent) >= UPLOADS_PER_ADDRESS) {
      return new Response(JSON.stringify({ error: "Too many files have been sent from this internet connection today. Please try again tomorrow." }),
                          { status: 429, headers: UPLOAD_HEADERS });
    }
    url.protocol = "https:";
    url.host = env.ORIGIN || ORIGIN;
    const bodied = !["GET", "HEAD"].includes(request.method);
    const body = bodied ? await bodyWithinLimit(request) : null;
    if (bodied && body === null) {
      return new Response(JSON.stringify({ error: TOO_LARGE }), { status: 413, headers: UPLOAD_HEADERS });
    }
    const forward = () => {
      const forwarded = new Request(url, { method: request.method, headers: request.headers, body, redirect: "manual" });
      forwarded.headers.set("x-proxy-key", env.PROXY_KEY);
      forwarded.headers.delete(OWN_TEST);
      forwarded.headers.delete(OWN_UI_DOMAIN);
      for (const [name, value] of Object.entries(marks || {})) {
        forwarded.headers.set(name, value);
      }
      return fetch(forwarded, { cache: "no-store" });
    };
    const started = Date.now();
    let response = await forward();
    if (refusedByCloudRun(response)) {
      const refused = response.status;
      const waited = Date.now() - started;
      await response.body?.cancel();
      response = await forward();
      console.log(JSON.stringify({ event: "cloud_run_refused", method: request.method, path: url.pathname, status: refused,
                                   waited_ms: waited, retry_status: response.status, rescued: !refusedByCloudRun(response) }));
    }
    if (key && response.ok) {
      await env.UPLOADS.put(key, String(Number(sent) + 1), { expirationTtl: 172800 }).catch(() => null);
    }
    return response;
  },
};
