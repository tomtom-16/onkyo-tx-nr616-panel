const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function openPanel(page, responses) {
  const elements = new Map();
  function element() {
    return {
      dataset: {},
      classList: { toggle() {} },
      addEventListener() {},
      appendChild() {},
      replaceChildren() {},
    };
  }
  const document = {
    hidden: true,
    documentElement: { lang: "fr" },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    },
    querySelectorAll: () => [],
    createElement: element,
    addEventListener() {},
  };
  const requests = [];
  const context = vm.createContext({
    document,
    location: new URL("http://panel.local/"),
    history: { replaceState() {} },
    localStorage: { getItem() {}, setItem() {} },
    window: { addEventListener() {} },
    URL,
    AbortController,
    setTimeout() {},
    clearTimeout() {},
    async fetch(input, options) {
      const url = new URL(input, "http://panel.local/");
      requests.push({
        path: url.pathname,
        method: options.method,
        type: options.headers?.["Content-Type"],
        data: JSON.parse(options.body),
      });
      return { ok: true, json: async () => responses[url.pathname] };
    },
  });
  const script = page.match(/<script>([\s\S]*?)<\/script>/)[1];
  vm.runInContext(script, context);
  return { document, requests, context };
}

async function main() {
  const { web, cast } = JSON.parse(fs.readFileSync(0, "utf8"));
  const panel = openPanel(web, {
    "/api/discover": { ok: true, devices: [] },
    "/api/cast/stop": { ok: true },
  });
  await panel.document.getElementById("btnDiscover").onclick();
  await panel.document.getElementById("btnCastStop").onclick();
  assert.deepEqual(panel.requests, [
    { path: "/api/discover", method: "POST", type: "application/json", data: {} },
    { path: "/api/cast/stop", method: "POST", type: "application/json", data: {} },
  ]);

  const secondary = openPanel(cast, { "/api/stop": { transport: "STOPPED" } });
  const inlineAction = cast.match(/onclick="(control\('\/api\/stop'\))"/)[1];
  await vm.runInContext(inlineAction, secondary.context);
  assert.deepEqual(secondary.requests, [
    { path: "/api/stop", method: "POST", type: "application/json", data: {} },
  ]);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
