const COOKIE = "__Host-paper-signal";
const SESSION_SECONDS = 60 * 60 * 24 * 30;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

function base64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}

function fromBase64url(value) {
  const normalized = value.replaceAll("-", "+").replaceAll("_", "/");
  return Uint8Array.from(atob(normalized + "=".repeat((4 - normalized.length % 4) % 4)), c => c.charCodeAt(0));
}

function cookieValue(request) {
  const all = request.headers.get("Cookie") || "";
  const match = all.split(";").map(x => x.trim()).find(x => x.startsWith(COOKIE + "="));
  return match ? match.slice(COOKIE.length + 1) : "";
}

async function hmacKey(secret) {
  return crypto.subtle.importKey("raw", encoder.encode(secret), {name: "HMAC", hash: "SHA-256"}, false, ["sign", "verify"]);
}

async function validSession(request, env) {
  if (!env.PRIVATE_READER_SESSION_KEY) return false;
  const [expires, signature, extra] = cookieValue(request).split(".");
  if (!expires || !signature || extra || !/^\d+$/.test(expires) || Number(expires) < Math.floor(Date.now() / 1000)) return false;
  try {
    return await crypto.subtle.verify("HMAC", await hmacKey(env.PRIVATE_READER_SESSION_KEY),
      fromBase64url(signature), encoder.encode(expires));
  } catch (_) {
    return false;
  }
}

async function sameSecret(provided, expected) {
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(provided)),
    crypto.subtle.digest("SHA-256", encoder.encode(expected)),
  ]);
  const left = new Uint8Array(a), right = new Uint8Array(b);
  let difference = 0;
  for (let i = 0; i < left.length; i++) difference |= left[i] ^ right[i];
  return difference === 0;
}

function noStore(headers = {}) {
  const result = new Headers(headers);
  result.set("Cache-Control", "private, no-store");
  result.set("X-Content-Type-Options", "nosniff");
  result.set("Referrer-Policy", "no-referrer");
  return result;
}

function loginPage(next = "/") {
  const safeNext = next.startsWith("/") && !next.startsWith("//") ? next : "/";
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Paper Signal 私人阅读</title><style>
    *{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f6f4ee;color:#171715;font:16px/1.6 system-ui,"Microsoft YaHei",sans-serif}main{width:min(420px,calc(100% - 32px));padding:32px;background:#fff;border:1px solid #e2ddd3;border-top:4px solid #b83b2a}h1{margin:0 0 8px;font:32px Georgia,serif}p{color:#6b675e}label{display:block;margin:22px 0 8px}input,button{width:100%;height:48px;padding:0 14px;font:inherit}input{border:1px solid #c9c4b9}button{margin-top:12px;border:0;background:#171715;color:#fff;cursor:pointer}#error{min-height:24px;color:#a33127;font-size:14px}</style><main><p>PAPER SIGNAL / PRIVATE LIBRARY</p><h1>私人卡片流</h1><p>输入阅读口令以打开你的私人论文和全文。</p><form id="login"><label for="password">阅读口令</label><input id="password" type="password" autocomplete="current-password" required minlength="32"><button>进入阅读</button><p id="error" role="status"></p></form></main><script>
      const form=document.querySelector('#login'), error=document.querySelector('#error');
      form.addEventListener('submit',async event=>{event.preventDefault();error.textContent='正在验证…';
        try{const response=await fetch('/api/login',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({password:document.querySelector('#password').value})});
          if(!response.ok)throw new Error(response.status===401?'口令不正确':'暂时无法验证');
          location.replace(${JSON.stringify(safeNext)});
        }catch(e){error.textContent=e.message;document.querySelector('#password').select();}});
    </script></html>`;
}

function privateResponse(body, status = 200, headers = {}) {
  return new Response(body, {status, headers: noStore(headers)});
}

async function serveR2(request, env, key, range = false) {
  let object;
  const rangeHeader = range ? request.headers.get("Range") : null;
  if (rangeHeader) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(rangeHeader.trim());
    if (!match) return privateResponse("Range not supported", 416, {"Accept-Ranges": "bytes"});
    const head = await env.LIBRARY.head(key);
    if (!head) return privateResponse("Not found", 404);
    const total = head.size;
    let start = match[1] ? Number(match[1]) : Math.max(0, total - Number(match[2] || 0));
    let end = match[2] && match[1] ? Math.min(Number(match[2]), total - 1) : total - 1;
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || start >= total || end < start) {
      return privateResponse("Range not satisfiable", 416, {"Content-Range": `bytes */${total}`, "Accept-Ranges": "bytes"});
    }
    object = await env.LIBRARY.get(key, {range: {offset: start, length: end - start + 1}});
    if (!object) return privateResponse("Not found", 404);
    const headers = new Headers();
    object.writeHttpMetadata(headers);
    headers.set("Accept-Ranges", "bytes");
    headers.set("Content-Range", `bytes ${start}-${end}/${total}`);
    headers.set("Content-Length", String(end - start + 1));
    return privateResponse(request.method === "HEAD" ? null : object.body, 206, headers);
  }
  object = await env.LIBRARY.get(key);
  if (!object) return privateResponse("Not found", 404);
  const headers = new Headers();
  object.writeHttpMetadata(headers);
  headers.set("Content-Length", String(object.size));
  if (range) headers.set("Accept-Ranges", "bytes");
  return privateResponse(request.method === "HEAD" ? null : object.body, 200, headers);
}

async function pdfKey(env, digest) {
  const object = await env.LIBRARY.get("paper-signal/pdf-index.json");
  if (!object) return "";
  try {
    const index = JSON.parse(await object.text());
    const key = index.pdfs?.[digest];
    if (typeof key === "string" && /^papers\/[A-Za-z0-9._-]+\/[a-f0-9]{64}\.pdf$/.test(key)) {
      return `paper-signal/private-library/${key}`;
    }
  } catch (_) {}
  return "";
}

async function handle(request, env) {
  const url = new URL(request.url);
  const path = decodeURIComponent(url.pathname);

  if (path === "/replay") {
    return privateResponse(null, 308, {Location: new URL("/replay/", url).href});
  }

  if (path === "/api/login" && request.method === "POST") {
    if (request.headers.get("Origin") !== url.origin) return privateResponse("Forbidden", 403);
    if (!env.PRIVATE_READER_PASSWORD || env.PRIVATE_READER_PASSWORD.length < 32 || !env.PRIVATE_READER_SESSION_KEY) {
      return privateResponse("Private reader is not configured", 503);
    }
    const length = Number(request.headers.get("Content-Length") || 0);
    if (length > 4096) return privateResponse("Request too large", 413);
    let body;
    try { body = await request.json(); } catch (_) { return privateResponse("Invalid request", 400); }
    if (typeof body.password !== "string" || body.password.length > 512 ||
        !await sameSecret(body.password, env.PRIVATE_READER_PASSWORD)) {
      return privateResponse(JSON.stringify({error: "invalid credentials"}), 401, {"Content-Type": "application/json"});
    }
    const expires = String(Math.floor(Date.now() / 1000) + SESSION_SECONDS);
    const signature = await crypto.subtle.sign("HMAC", await hmacKey(env.PRIVATE_READER_SESSION_KEY), encoder.encode(expires));
    const headers = noStore({"Content-Type": "application/json"});
    headers.append("Set-Cookie", `${COOKIE}=${expires}.${base64url(new Uint8Array(signature))}; Path=/; Max-Age=${SESSION_SECONDS}; Secure; HttpOnly; SameSite=Strict`);
    return new Response("{}", {status: 200, headers});
  }

  if (path === "/api/logout" && request.method === "POST") {
    const headers = noStore({"Content-Type": "application/json"});
    headers.append("Set-Cookie", `${COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict`);
    return new Response("{}", {status: 200, headers});
  }

  if (path === "/" || path === "/index.html" || path === "/replay/" || path === "/replay/index.html") {
    const next = path.startsWith("/replay/") ? "/replay/" : url.searchParams.get("next") || "/";
    if (!await validSession(request, env)) return privateResponse(loginPage(next), 200, {"Content-Type": "text/html; charset=utf-8"});
    if ((path === "/" || path === "/index.html") &&
        !await env.LIBRARY.head("paper-signal/private-library/daily/site/data/index.json") &&
        await env.LIBRARY.head("paper-signal/private-library/replay/site/data/index.json")) {
      return privateResponse(null, 302, {Location: new URL("/replay/", url).href});
    }
    const assetURL = new URL(url);
    if (path.startsWith("/replay/")) assetURL.pathname = "/";
    return env.ASSETS.fetch(new Request(assetURL, request));
  }

  const replay = path.startsWith("/replay/");
  const feedPath = replay ? path.slice("/replay".length) : path;
  const privateData = feedPath === "/data/latest.json" || feedPath === "/data/index.json" ||
    /^\/data\/archive\/\d{4}-\d{2}-\d{2}\.json$/.test(feedPath);
  const privateImage = /^\/assets\/papers\/[A-Za-z0-9._-]+\.jpe?g$/i.test(feedPath);
  const pdfMatch = /^\/pdf\/([a-f0-9]{64})\.pdf$/.exec(feedPath);
  if (privateData || privateImage || pdfMatch) {
    if (!await validSession(request, env)) return privateResponse("Unauthorized", 401);
    if (request.method !== "GET" && request.method !== "HEAD") return privateResponse("Method not allowed", 405);
    const edition = replay ? "replay" : "daily";
    if (privateData) return serveR2(request, env, `paper-signal/private-library/${edition}/site${feedPath}`);
    if (privateImage) return serveR2(request, env, `paper-signal/private-library/${edition}/site${feedPath}`);
    const key = await pdfKey(env, pdfMatch[1]);
    return key ? serveR2(request, env, key, true) : privateResponse("Not found", 404);
  }

  if (path.startsWith("/api/")) return privateResponse("Not found", 404);
  if (replay) {
    const assetURL = new URL(url);
    assetURL.pathname = feedPath || "/";
    return env.ASSETS.fetch(new Request(assetURL, request));
  }
  return env.ASSETS.fetch(request);
}

export default {
  async fetch(request, env) {
    try { return await handle(request, env); }
    catch (_) { return privateResponse("Private library service unavailable", 503); }
  },
};
