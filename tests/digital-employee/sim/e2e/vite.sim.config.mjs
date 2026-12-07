import crypto from "crypto";
import http from "http";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";

// 開發者自測（sim E2E）：複製自 tests/digital-employee/e2e/vite.e2e.config.mjs（既有檔未改），新增依 x-qa-persona 簽章的人物誌
const __dirname = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../e2e");   // root＝既有 harness 目錄
const repoRoot = path.resolve(__dirname, "../../..");
const frontendRoot = path.resolve(repoRoot, "frontend");
const frontendNodeModules = path.resolve(frontendRoot, "node_modules");

const requireFromFrontend = createRequire(
  path.resolve(frontendRoot, "package.json"),
);
const react = requireFromFrontend("@vitejs/plugin-react");

const AGENT_PORT = Number(process.env.QA_AGENT_PORT || 18090);
const BRIDGE_SECRET =
  process.env.QA_BRIDGE_SECRET || "qa-test-bridge-shared-secret-2026";

const PERSONAS = {
  U1: { user_id: "3001", login_name: "sim_labtech", first_name: "SIM", last_name: "LabTech-Wang", roles: ["Results"], lab_units: ["Biochemistry", "Hematology"] },
  U2: { user_id: "3002", login_name: "sim_manager", first_name: "SIM", last_name: "Manager-Chen", roles: ["Validation", "Reports", "NonConformity"], lab_units: [] },
};

function signContextHeaders(locale = "en", persona = "U1") {
  const payload = {
    ...PERSONAS[persona] || PERSONAS.U1,
    locale,
    nonce: crypto.randomUUID(),
  };
  const b64 = Buffer.from(JSON.stringify(payload), "utf-8").toString("base64");
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = crypto
    .createHmac("sha256", BRIDGE_SECRET)
    .update(`${ts}.${b64}`)
    .digest("hex");
  return {
    "X-OE-Agent-Context": b64,
    "X-OE-Agent-Timestamp": ts,
    "X-OE-Agent-Signature": `sha256=${sig}`,
  };
}

function digitalEmployeeBridgePlugin() {
  return {
    name: "qa-digital-employee-bridge-proxy",
    configureServer(server) {
      // Dummy OpenELIS sample-submit endpoint for No-Auto-Submit network audit
      server.middlewares.use("/api/openelis/sample-submit", (req, res) => {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json");
        res.end(JSON.stringify({ saved: true }));
      });

      // Authenticated HMAC-SHA256 Auth Bridge Proxy (matches OpenELIS serverBaseUrl + /rest/digital-employee/**)
      const bridgeHandler = (req, res) => {
        if (req.headers["x-qa-unauth"] === "1") {
          res.statusCode = 401;
          res.setHeader("Content-Type", "application/json");
          res.end(
            JSON.stringify({
              error: {
                code: "UNAUTHORIZED",
                message: "Authentication required.",
              },
            }),
          );
          return;
        }

        const subPath = req.url || "/health";
        const locale = req.headers["x-oe-locale"] || "en";
        const signed = signContextHeaders(String(locale), String(req.headers["x-qa-persona"] || "U1"));
        const headers = {
          ...signed,
          Accept: req.headers.accept || "*/*",
          "X-Forwarded-For": "127.0.0.1",
        };
        if (req.headers["content-type"]) {
          headers["Content-Type"] = req.headers["content-type"];
        }

        const proxyReq = http.request(
          {
            hostname: "127.0.0.1",
            port: AGENT_PORT,
            path: `/internal/v1${subPath}`,
            method: req.method,
            headers,
          },
          (proxyRes) => {
            res.statusCode = proxyRes.statusCode || 502;
            const ct = proxyRes.headers["content-type"];
            if (ct) res.setHeader("Content-Type", ct);
            if (proxyRes.headers["content-disposition"]) {
              res.setHeader(
                "Content-Disposition",
                proxyRes.headers["content-disposition"],
              );
            }
            if (
              subPath.includes("/notifications/stream") ||
              (ct && ct.includes("text/event-stream"))
            ) {
              res.setHeader("Cache-Control", "no-cache");
              res.setHeader("X-Accel-Buffering", "no");
              res.flushHeaders?.();
            }
            proxyRes.pipe(res);
          },
        );

        proxyReq.on("error", () => {
          if (!res.headersSent) {
            res.statusCode = 503;
            res.setHeader("Content-Type", "application/json");
            res.end(
              JSON.stringify({
                error: {
                  code: "AGENT_UNAVAILABLE",
                  message:
                    "Digital Employee service is currently unavailable. OpenELIS core workflows remain unaffected.",
                  localized_message:
                    "數位員工服務目前無法連線，OpenELIS 主系統功能不受影響。",
                },
              }),
            );
          }
        });

        req.pipe(proxyReq);
      };
      server.middlewares.use("/api/OpenELIS-Global/rest/digital-employee", bridgeHandler);
      server.middlewares.use("/rest/digital-employee", bridgeHandler);
    },
  };
}

export default {
  root: __dirname,
  plugins: [react(), digitalEmployeeBridgePlugin()],
  server: {
    host: "127.0.0.1",
    port: Number(process.env.QA_VITE_PORT || 15173),
    strictPort: true,
    fs: {
      allow: [repoRoot, "/workspace/repos/openelis-global-digital-employee/frontend/node_modules"],
    },
  },
  resolve: {
    extensions: [".mjs", ".js", ".ts", ".jsx", ".tsx", ".json"],
    dedupe: ["react", "react-dom", "react-router-dom"],
    alias: [
      {
        find: "react-dom",
        replacement: path.resolve(frontendNodeModules, "react-dom"),
      },
      {
        find: "react-router-dom",
        replacement: path.resolve(frontendNodeModules, "react-router-dom"),
      },
      {
        find: "react",
        replacement: path.resolve(frontendNodeModules, "react"),
      },
      {
        find: "@carbon/react",
        replacement: path.resolve(frontendNodeModules, "@carbon/react"),
      },
      {
        find: "@carbon/icons-react",
        replacement: path.resolve(frontendNodeModules, "@carbon/icons-react"),
      },
      {
        find: "@carbon/styles",
        replacement: path.resolve(frontendNodeModules, "@carbon/styles"),
      },
      {
        find: /.*config\.json$/,
        replacement: path.resolve(frontendRoot, "src/__mocks__/config.mock.js"),
      },
    ],
  },
  css: {
    preprocessorOptions: {
      scss: {
        quietDeps: true,
      },
    },
  },
};
