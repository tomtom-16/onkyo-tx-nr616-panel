const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function openPanel(page, responses) {
  const elements = new Map();
  function element(tag = "") {
    return {
      tagName: tag.toUpperCase(),
      dataset: {},
      style: { setProperty() {} },
      min: "0",
      max: "100",
      children: [],
      handlers: {},
      value: "",
      get valueAsNumber() { return Number(this.value); },
      get lastElementChild() { return this.children.at(-1); },
      classList: { toggle() {} },
      addEventListener(name, handler) { this.handlers[name] = handler; },
      appendChild(child) { this.children.push(child); },
      append(...children) { this.children.push(...children); },
      add(child) { this.appendChild(child); },
      replaceChildren() { this.children = []; },
      setAttribute(name, value) { this[name] = value; },
      toggleAttribute(name, value) { this[name] = value; },
      focus() { this.focused = true; },
      scrollIntoView() {},
      querySelector() { return this.children.find((child) => child["aria-pressed"] === "true"); },
      showModal() { this.open = true; },
      close() { this.open = false; },
    };
  }
  const document = {
    hidden: true,
    documentElement: { lang: "fr", dataset: {} },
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
    Option: function(textContent, value) {
      return Object.assign(element("option"), { textContent, value });
    },
    URL,
    AbortController,
    setTimeout() {},
    clearTimeout() {},
    async fetch(input, options) {
      const url = new URL(input, "http://panel.local/");
      const data = JSON.parse(options.body);
      requests.push({
        path: url.pathname,
        method: options.method,
        type: options.headers?.["Content-Type"],
        data,
      });
      const response = responses[url.pathname];
      return { ok: true, json: async () => typeof response === "function" ? response(data) : response };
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
    "/api/command": ({ cmd }) => ({ ok: true, replies: [cmd] }),
  });
  await panel.document.getElementById("btnDiscover").onclick();
  await panel.document.getElementById("btnCastStop").onclick();
  assert.deepEqual(panel.requests, [
    { path: "/api/discover", method: "POST", type: "application/json", data: {} },
    { path: "/api/cast/stop", method: "POST", type: "application/json", data: {} },
  ]);

  const { getElementById: mobile } = panel.document;
  const listen = (snapshot) => vm.runInContext("render(" + JSON.stringify(snapshot) + ")", panel.context);
  const playing = {
    online: true, power: "01", model: "Onkyo TX-NR616", input: "23", mode: "00", volume: 34, mute: "00",
  };
  listen(playing);
  assert.equal(mobile("mobileModel").textContent, "TX-NR616");
  assert.equal(mobile("mobileStatus").textContent, "Allumé");
  assert.equal(mobile("mobileSourceValue").textContent, "TV/CD");
  assert.equal(mobile("mobileModeValue").textContent, "Stereo");
  assert.equal(mobile("mobileVolume").textContent, 34);
  assert.equal(mobile("mobileRange").disabled, false);

  mobile("mobileSource").onclick();
  const selectedSource = mobile("mobileOptions").querySelector();
  assert.equal(selectedSource.dataset.code, "23");
  assert(!selectedSource.focused);
  await mobile("mobileOptions").children.find((option) => option.dataset.code === "2B").onclick();
  assert.equal(mobile("mobilePicker").open, false);
  mobile("mobileMode").onclick();
  await mobile("mobileOptions").children.find((option) => option.dataset.code === "01").onclick();
  await mobile("mobileMute").onclick();
  assert.equal(mobile("mobileMuteLabel").textContent, "Rétablir le son");
  await mobile("mobileMute").onclick();
  assert.equal(mobile("mobileMuteLabel").textContent, "Couper le son");

  const range = mobile("mobileRange");
  range.value = "42";
  range.handlers.input();
  assert.equal(mobile("volBig").textContent, 42);
  await range.handlers.change();
  mobile("mobileDown").onclick();
  await range.handlers.change();
  assert.deepEqual(panel.requests.slice(2).map((request) => [request.path, request.data.cmd]), [
    ["/api/command", "SLI2B"],
    ["/api/command", "LMD01"],
    ["/api/command", "AMT01"],
    ["/api/command", "AMT00"],
    ["/api/command", "MVL2A"],
    ["/api/command", "MVL29"],
  ]);

  listen({ ...playing, model: "TX-NR686", mode: "80", audio: "TV/CD,PCM,48 kHz,2,Dolby Atmos" });
  assert.equal(mobile("mobileModeValue").textContent, "Dolby Atmos");
  mobile("mobileMode").onclick();
  assert.equal(mobile("mobileOptions").querySelector(), undefined);
  assert(mobile("mobileOptions").children.some((option) => option.dataset.code === "42"));
  listen({ ...playing, power: "00" });
  assert.equal(mobile("mobilePicker").open, false);
  assert.equal(mobile("mobileStatus").textContent, "Veille");
  assert.equal(mobile("mobileVolume").textContent, "");
  for (const id of ["mobileSource", "mobileMode", "mobileRange", "mobileUp", "mobileDown", "mobileMute"]) {
    assert.equal(mobile(id).disabled, true, id);
  }
  listen({ ...playing, online: false });
  assert.equal(mobile("mobileStatus").textContent, "Hors ligne");
  assert.equal(mobile("mobileVolume").textContent, "");
  listen({ ...playing, volume: 0 });
  assert.equal(mobile("mobileVolume").textContent, 0);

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
