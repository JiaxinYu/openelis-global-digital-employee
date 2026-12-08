// oe-full 對外入口（127.0.0.1:18082）：tunnelmole → 本程式 → https://127.0.0.1:18443（OE proxy，自簽憑證）
// tunnelmole 對 chunked 回應會 502 → 一般回應緩衝後改以 Content-Length 送出。
// SSE：tunnelmole 不支援長連線串流（約 60 秒後對瀏覽器回 504，但本機這端的連線不會被關閉，會一路累積到 de-bridge）。
// 所以預設（FULL_FRONT_SSE=off）對 /notifications/stream 直接回 204：EventSource 收到 204 依規格不再自動重連，
// Widget 改用 30 秒輪詢；聊天本來就是一般 POST（非串流），不受影響。本機直連 https://127.0.0.1:18443 仍可用 SSE。
import http from "http";
import https from "https";
import fs from "fs";
const LISTEN = Number(process.env.FULL_FRONT_PORT || 18082);
const UP_PORT = Number(process.env.FULL_OE_HTTPS_PORT || 18443);
// 公開主機名：FULL_PUBLIC_HOST 優先；否則讀 logs/current_url.txt（通道重連換網址時會更新）。FULL_PUBLIC_HOST=off 可停用。
const PUBLIC_HOST_ENV = String(process.env.FULL_PUBLIC_HOST || "").trim();
const URL_FILE = process.env.FULL_URL_FILE || new URL("./logs/current_url.txt", import.meta.url).pathname;
function publicHost() {
  if (PUBLIC_HOST_ENV.toLowerCase() === "off") return "";
  if (PUBLIC_HOST_ENV) return PUBLIC_HOST_ENV;
  try { return new URL(fs.readFileSync(URL_FILE, "utf8").trim()).host; } catch { return ""; }
}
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
  headers["x-forwarded-proto"] = "https";
  // etunnel（tunnelmole 備援）用 fetch 轉送，fetch 會忽略 Host 標頭 → 上游看到的是 127.0.0.1:18082，
  // OE 未登入時的 302 會指向 https://127.0.0.1:18082/...（瀏覽器連不到）。有設定 FULL_PUBLIC_HOST（公開網址的主機名）時改用它，
  // 讓 OE 產生的重新導向與連結都指向公開網址。tunnelmole 本來就會轉送原始 Host，所以預設不設。
  const PUBLIC_HOST = publicHost();
  if (PUBLIC_HOST) { headers["host"] = PUBLIC_HOST; headers["x-forwarded-host"] = PUBLIC_HOST; }
  else if (headers.host) headers["x-forwarded-host"] = headers.host;
  const preq = https.request({ hostname: "127.0.0.1", port: UP_PORT, path: req.url, method: req.method, headers, agent, servername: "localhost" }, (pres) => {
    const ct = String(pres.headers["content-type"] || "");
    if (ct.includes("text/event-stream")) { res.writeHead(pres.statusCode || 200, pres.headers); pres.pipe(res); return; }
    const chunks = [];
    pres.on("data", (c) => chunks.push(c));
    pres.on("end", () => {
      const body = Buffer.concat(chunks);
      const h = { ...pres.headers };
      const PUBLIC_HOST = publicHost();
      if (PUBLIC_HOST && h["location"]) h["location"] = String(h["location"]).replace(/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?/i, "https://" + PUBLIC_HOST);
      delete h["transfer-encoding"]; delete h["connection"]; delete h["keep-alive"];
      h["content-length"] = String(body.length);
      res.writeHead(pres.statusCode || 200, h);
      res.end(body);
    });
  });
  preq.on("error", () => { if (!res.headersSent) res.writeHead(502, { "content-type": "application/json" }); res.end('{"error":{"code":"FULL_FRONT_UPSTREAM_ERROR"}}'); });
  req.pipe(preq);
}).listen(LISTEN, "127.0.0.1", () => console.log(`oe-full front proxy on 127.0.0.1:${LISTEN} -> https://127.0.0.1:${UP_PORT} (SSE ${SSE_ON ? "on" : "off"})`));
