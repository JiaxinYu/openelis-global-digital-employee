// oe-full 對外入口（127.0.0.1:18082）：tunnelmole → 本程式 → https://127.0.0.1:18443（OE proxy，自簽憑證）
// tunnelmole 對 chunked 回應會 502 → 一般回應緩衝後改以 Content-Length 送出；SSE（text/event-stream）維持串流（公開網址可能不通）。
import http from "http";
import https from "https";
const LISTEN = Number(process.env.FULL_FRONT_PORT || 18082);
const UP_PORT = Number(process.env.FULL_OE_HTTPS_PORT || 18443);
const agent = new https.Agent({ rejectUnauthorized: false, keepAlive: true });
http.createServer((req, res) => {
  const headers = { ...req.headers };
  delete headers["connection"]; delete headers["keep-alive"];
  headers["x-forwarded-proto"] = "https";
  if (headers.host) headers["x-forwarded-host"] = headers.host;
  const preq = https.request({ hostname: "127.0.0.1", port: UP_PORT, path: req.url, method: req.method, headers, agent, servername: "localhost" }, (pres) => {
    const ct = String(pres.headers["content-type"] || "");
    if (ct.includes("text/event-stream")) { res.writeHead(pres.statusCode || 200, pres.headers); pres.pipe(res); return; }
    const chunks = [];
    pres.on("data", (c) => chunks.push(c));
    pres.on("end", () => {
      const body = Buffer.concat(chunks);
      const h = { ...pres.headers };
      delete h["transfer-encoding"]; delete h["connection"]; delete h["keep-alive"];
      h["content-length"] = String(body.length);
      res.writeHead(pres.statusCode || 200, h);
      res.end(body);
    });
  });
  preq.on("error", () => { if (!res.headersSent) res.writeHead(502, { "content-type": "application/json" }); res.end('{"error":{"code":"FULL_FRONT_UPSTREAM_ERROR"}}'); });
  req.pipe(preq);
}).listen(LISTEN, "127.0.0.1", () => console.log(`oe-full front proxy on 127.0.0.1:${LISTEN} -> https://127.0.0.1:${UP_PORT}`));
