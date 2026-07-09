#!/usr/bin/env node

const fs = require("fs");
const http = require("http");
const https = require("https");
const path = require("path");
const tls = require("tls");
const crypto = require("crypto");

const LISTEN_HOST = "127.0.0.1";
const LISTEN_PORT = 18080;
const UPSTREAM_HOST = "127.0.0.1";
const UPSTREAM_PORT = 18443;
const UPSTREAM_SERVERNAME = "openclaw.chatapi.fun";
const CACHE_DIR = "/tmp/local-openclaw-ntfy-cache";

fs.mkdirSync(CACHE_DIR, { recursive: true });

const upstreamAgent = new https.Agent({
  keepAlive: true,
  maxSockets: 16,
  maxFreeSockets: 8,
});

const hopByHopHeaders = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

function sanitizeResponseHeaders(headers, bodyLength) {
  const next = {};
  for (const [key, value] of Object.entries(headers)) {
    if (!hopByHopHeaders.has(key.toLowerCase())) next[key] = value;
  }
  if (bodyLength !== undefined) next["content-length"] = String(bodyLength);
  next["x-openclaw-local-proxy"] = "1";
  return next;
}

function upstreamHeaders(req) {
  const headers = { ...req.headers };
  headers.host = UPSTREAM_SERVERNAME;
  headers.connection = "close";
  delete headers["proxy-connection"];
  return headers;
}

function encodingVariant(req) {
  const accept = String(req.headers["accept-encoding"] || "");
  return accept.includes("gzip") ? "gzip" : "identity";
}

function cacheable(req, upstreamRes) {
  if (req.method !== "GET" && req.method !== "HEAD") return false;
  if (upstreamRes.statusCode !== 200) return false;
  const url = new URL(req.url, "http://localhost");
  return (
    url.pathname.startsWith("/static/media/") ||
    url.pathname.startsWith("/static/css/") ||
    url.pathname.startsWith("/static/langs/") ||
    url.pathname === "/sw.js"
  );
}

function cachePaths(req) {
  const hash = crypto
    .createHash("sha256")
    .update(`${req.url}|${encodingVariant(req)}`)
    .digest("hex");
  return {
    body: path.join(CACHE_DIR, `${hash}.body`),
    meta: path.join(CACHE_DIR, `${hash}.json`),
  };
}

function serveCached(req, res) {
  const files = cachePaths(req);
  if (!fs.existsSync(files.body) || !fs.existsSync(files.meta)) return false;
  try {
    const meta = JSON.parse(fs.readFileSync(files.meta, "utf8"));
    const stat = fs.statSync(files.body);
    const headers = sanitizeResponseHeaders(meta.headers || {}, stat.size);
    headers["x-openclaw-local-cache"] = "HIT";
    res.writeHead(meta.statusCode || 200, headers);
    if (req.method === "HEAD") {
      res.end();
      return true;
    }
    fs.createReadStream(files.body).pipe(res);
    return true;
  } catch (error) {
    console.warn("[OpenClaw proxy] cache read skipped", error.message);
    return false;
  }
}

function saveCached(req, upstreamRes, chunks) {
  const files = cachePaths(req);
  const body = Buffer.concat(chunks);
  const meta = {
    statusCode: upstreamRes.statusCode,
    headers: sanitizeResponseHeaders(upstreamRes.headers, body.length),
  };
  const tmpBody = `${files.body}.${process.pid}.tmp`;
  const tmpMeta = `${files.meta}.${process.pid}.tmp`;
  fs.writeFileSync(tmpBody, body);
  fs.writeFileSync(tmpMeta, JSON.stringify(meta));
  fs.renameSync(tmpBody, files.body);
  fs.renameSync(tmpMeta, files.meta);
  return body;
}

function proxyRequest(req, res) {
  if ((req.method === "GET" || req.method === "HEAD") && serveCached(req, res)) {
    return;
  }

  const upstreamReq = https.request(
    {
      hostname: UPSTREAM_HOST,
      port: UPSTREAM_PORT,
      path: req.url,
      method: req.method,
      headers: upstreamHeaders(req),
      servername: UPSTREAM_SERVERNAME,
      rejectUnauthorized: false,
      agent: upstreamAgent,
    },
    (upstreamRes) => {
      if (!cacheable(req, upstreamRes)) {
        res.writeHead(upstreamRes.statusCode || 502, sanitizeResponseHeaders(upstreamRes.headers));
        upstreamRes.pipe(res);
        return;
      }

      const chunks = [];
      upstreamRes.on("data", (chunk) => chunks.push(chunk));
      upstreamRes.on("end", () => {
        const body = saveCached(req, upstreamRes, chunks);
        const headers = sanitizeResponseHeaders(upstreamRes.headers, body.length);
        headers["x-openclaw-local-cache"] = "MISS";
        res.writeHead(upstreamRes.statusCode || 200, headers);
        if (req.method === "HEAD") res.end();
        else res.end(body);
      });
    }
  );

  upstreamReq.on("error", (error) => {
    console.error("[OpenClaw proxy] upstream error", error.message);
    if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
    res.end(`OpenClaw local proxy upstream error: ${error.message}\n`);
  });

  req.pipe(upstreamReq);
}

function proxyUpgrade(req, socket, head) {
  const upstream = tls.connect(
    {
      host: UPSTREAM_HOST,
      port: UPSTREAM_PORT,
      servername: UPSTREAM_SERVERNAME,
      rejectUnauthorized: false,
    },
    () => {
      const headers = { ...req.headers, host: UPSTREAM_SERVERNAME };
      let requestHead = `${req.method} ${req.url} HTTP/${req.httpVersion}\r\n`;
      for (const [key, value] of Object.entries(headers)) {
        if (Array.isArray(value)) {
          for (const item of value) requestHead += `${key}: ${item}\r\n`;
        } else if (value !== undefined) {
          requestHead += `${key}: ${value}\r\n`;
        }
      }
      requestHead += "\r\n";
      upstream.write(requestHead);
      if (head.length) upstream.write(head);
      upstream.pipe(socket);
      socket.pipe(upstream);
    }
  );

  upstream.on("error", () => socket.destroy());
  socket.on("error", () => upstream.destroy());
}

const server = http.createServer(proxyRequest);
server.on("upgrade", proxyUpgrade);
server.listen(LISTEN_PORT, LISTEN_HOST, () => {
  console.log(
    `localOpenClawNtfyProxy listening http://${LISTEN_HOST}:${LISTEN_PORT}/ -> https://${UPSTREAM_SERVERNAME}/ via ${UPSTREAM_HOST}:${UPSTREAM_PORT}`
  );
});
