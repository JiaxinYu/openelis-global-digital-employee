// oe-full 對外入口（127.0.0.1:18082）：tunnelmole → 本程式 → https://127.0.0.1:18443（OE proxy，自簽憑證）
// tunnelmole 對 chunked 回應會 502 → 一般回應緩衝後改以 Content-Length 送出。
// SSE：tunnelmole 不支援長連線串流（約 60 秒後對瀏覽器回 504，但本機這端的連線不會被關閉，會一路累積到 de-bridge）。
// 所以預設（FULL_FRONT_SSE=off）對 /notifications/stream 直接回 204：EventSource 收到 204 依規格不再自動重連，
// Widget 改用 30 秒輪詢；聊天本來就是一般 POST（非串流），不受影響。本機直連 https://127.0.0.1:18443 仍可用 SSE。
import http from "http";
import https from "https";
import zlib from "zlib";
const LISTEN = Number(process.env.FULL_FRONT_PORT || 18082);
const UP_PORT = Number(process.env.FULL_OE_HTTPS_PORT || 18443);
const FRONT_GZIP = String(process.env.FULL_FRONT_ALLOW_GZIP || "off").toLowerCase() === "on";
const UP_HOST = process.env.FULL_OE_HOST || "127.0.0.1";
const LISTEN_HOST = process.env.FULL_FRONT_HOST || "127.0.0.1";
const SSE_ON = String(process.env.FULL_FRONT_SSE || "off").toLowerCase() === "on";
const agent = new https.Agent({ rejectUnauthorized: false, keepAlive: true });
http.createServer((req, res) => {
  if (!SSE_ON && String(req.url || "").includes("/notifications/stream")) {
    req.resume();
    res.writeHead(204, { "cache-control": "no-store", "x-de-sse": "disabled-on-public-url" });
    res.end();
    return;
  }
  const headers = { ...req.headers };
  delete headers["connection"]; delete headers["keep-alive"];
  // etunnel（tunnelmole 的 443 備援）用戶端的 fetch 會把 gzip 回應解壓後再重新壓縮，但保留原本的 Content-Length
  // → 瀏覽器 ERR_CONTENT_LENGTH_MISMATCH。所以對上游一律要求 identity（不壓縮），回應不會有 Content-Encoding。
  if (!FRONT_GZIP) headers["accept-encoding"] = "identity";
  headers["x-forwarded-proto"] = "https";
  if (headers.host) headers["x-forwarded-host"] = headers.host;
  const preq = https.request({ hostname: UP_HOST, port: UP_PORT, path: req.url, method: req.method, headers, agent, servername: "localhost" }, (pres) => {
    const ct = String(pres.headers["content-type"] || "");
    if (ct.includes("text/event-stream")) { res.writeHead(pres.statusCode || 200, pres.headers); pres.pipe(res); return; }
    const chunks = [];
    pres.on("data", (c) => chunks.push(c));
    pres.on("end", () => {
      let body = Buffer.concat(chunks);
      const h = { ...pres.headers };
      delete h["transfer-encoding"]; delete h["connection"]; delete h["keep-alive"];
      // 上游若不理會 identity 仍回 gzip/deflate/br → 在這裡解壓並移除 Content-Encoding
      const enc = String(h["content-encoding"] || "").toLowerCase();
      if (!FRONT_GZIP && enc && body.length) {
        try {
          if (enc === "gzip" || enc === "x-gzip") body = zlib.gunzipSync(body);
          else if (enc === "deflate") body = zlib.inflateSync(body);
          else if (enc === "br") body = zlib.brotliDecompressSync(body);
          delete h["content-encoding"];
        } catch { /* 解不開就原樣送出 */ }
      }
      h["content-length"] = String(body.length);
      res.writeHead(pres.statusCode || 200, h);
      res.end(body);
    });
  });
  preq.on("error", () => { if (!res.headersSent) res.writeHead(502, { "content-type": "application/json" }); res.end('{"error":{"code":"FULL_FRONT_UPSTREAM_ERROR"}}'); });
  req.pipe(preq);
}).listen(LISTEN, LISTEN_HOST, () => console.log(`oe-full front proxy on 127.0.0.1:${LISTEN} -> https://127.0.0.1:${UP_PORT} (SSE ${SSE_ON ? "on" : "off"})`));
