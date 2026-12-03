import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Buffer} from "node:buffer";
import {test} from "node:test";
import {webcrypto} from "node:crypto";

const source = await readFile(new URL("./worker.js", import.meta.url), "utf8");
const {default: worker} = await import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);
const sessionKey = "test-session-key-with-enough-entropy-for-hmac";

async function sessionCookie() {
  const expires = String(Math.floor(Date.now() / 1000) + 3600);
  const key = await webcrypto.subtle.importKey("raw", new TextEncoder().encode(sessionKey),
    {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
  const signature = await webcrypto.subtle.sign("HMAC", key, new TextEncoder().encode(expires));
  return `__Host-paper-signal=${expires}.${Buffer.from(signature).toString("base64url")}`;
}

function r2Object(text, contentType = "application/json") {
  const body = new Response(text).body;
  return {
    body,
    size: Buffer.byteLength(text),
    text: async () => text,
    writeHttpMetadata(headers) { headers.set("Content-Type", contentType); },
  };
}

function baseEnv(library, assets = {fetch: async () => new Response("asset")}) {
  return {PRIVATE_READER_SESSION_KEY: sessionKey, LIBRARY: library, ASSETS: assets};
}

test("unauthenticated replay data stays private", async () => {
  let reads = 0;
  const env = baseEnv({get: async () => { reads += 1; return r2Object("{}"); }});
  const response = await worker.fetch(new Request("https://reader.example/replay/data/latest.json"), env);
  assert.equal(response.status, 401);
  assert.equal(reads, 0);
});

test("replay data is read from the separate replay site in R2", async () => {
  const keys = [];
  const env = baseEnv({get: async key => { keys.push(key); return r2Object('{"issues":[]}'); }});
  const response = await worker.fetch(new Request("https://reader.example/replay/data/index.json", {
    headers: {Cookie: await sessionCookie()},
  }), env);

  assert.equal(response.status, 200);
  assert.deepEqual(keys, ["paper-signal/private-library/replay/site/data/index.json"]);
  assert.equal(await response.text(), '{"issues":[]}');
});

test("replay assets are served from the shared static app root", async () => {
  let assetPath = "";
  const assets = {fetch: async request => {
    assetPath = new URL(request.url).pathname;
    return new Response("app");
  }};
  const env = baseEnv({}, assets);
  const response = await worker.fetch(new Request("https://reader.example/replay/app.js"), env);

  assert.equal(response.status, 200);
  assert.equal(assetPath, "/app.js");
});

test("reader falls back to replay while the daily site is empty", async () => {
  const seen = [];
  const library = {
    head: async key => {
      seen.push(key);
      return key.endsWith("/replay/site/data/index.json") ? {} : null;
    },
  };
  const env = baseEnv(library);
  const response = await worker.fetch(new Request("https://reader.example/", {
    headers: {Cookie: await sessionCookie()},
  }), env);

  assert.equal(response.status, 302);
  assert.equal(response.headers.get("Location"), "https://reader.example/replay/");
  assert.deepEqual(seen, [
    "paper-signal/private-library/daily/site/data/index.json",
    "paper-signal/private-library/replay/site/data/index.json",
  ]);
});

test("replay PDF links use the shared private PDF index", async () => {
  const digest = "a".repeat(64);
  const pdfKey = `papers/doi/${digest}.pdf`;
  const keys = [];
  const library = {
    get: async key => {
      keys.push(key);
      if (key === "paper-signal/pdf-index.json") return r2Object(JSON.stringify({pdfs: {[digest]: pdfKey}}));
      if (key === `paper-signal/private-library/${pdfKey}`) return r2Object("%PDF-1.7", "application/pdf");
      return null;
    },
  };
  const env = baseEnv(library);
  const response = await worker.fetch(new Request(`https://reader.example/replay/pdf/${digest}.pdf`, {
    headers: {Cookie: await sessionCookie()},
  }), env);

  assert.equal(response.status, 200);
  assert.deepEqual(keys, [
    "paper-signal/pdf-index.json",
    `paper-signal/private-library/${pdfKey}`,
  ]);
  assert.equal(await response.text(), "%PDF-1.7");
});
