import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "../../..");
const frontendRoot = path.resolve(repoRoot, "frontend");
const frontendNodeModules = path.resolve(frontendRoot, "node_modules");

const requireFromFrontend = createRequire(
  path.resolve(frontendRoot, "package.json"),
);
const react = requireFromFrontend("@vitejs/plugin-react");

export default {
  root: __dirname,
  plugins: [react()],
  server: {
    fs: {
      allow: [repoRoot],
    },
  },
  resolve: {
    extensions: [".mjs", ".js", ".ts", ".jsx", ".tsx", ".json"],
    dedupe: ["react", "react-dom", "react-router-dom", "react-intl"],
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
        find: "react-intl",
        replacement: path.resolve(frontendNodeModules, "react-intl"),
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
        find: "@testing-library/react",
        replacement: path.resolve(
          frontendNodeModules,
          "@testing-library/react",
        ),
      },
      {
        find: /.*config\.json$/,
        replacement: path.resolve(frontendRoot, "src/__mocks__/config.mock.js"),
      },
      {
        find: /.*\.scss$/,
        replacement: path.resolve(__dirname, "styleMock.js"),
      },
    ],
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: [path.resolve(__dirname, "setupTests.js")],
    include: ["**/*.test.{js,jsx}"],
    server: {
      deps: {
        inline: ["@carbon/react", "@carbon/icons-react"],
      },
    },
    coverage: {
      provider: "v8",
      reportsDirectory: path.resolve(__dirname, "coverage"),
      reporter: ["text", "json-summary"],
      allowExternal: true,
      include: ["**/frontend/src/components/digitalEmployee/**/*.{js,jsx}"],
      exclude: ["**/index.js"],
    },
  },
};
