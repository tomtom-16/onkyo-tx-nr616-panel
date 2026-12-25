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
      classList: {
        classes: new Set(),
        toggle(name, active) {
          if (active) this.classes.add(name);
          else this.classes.delete(name);
        },
        contains(name) { return this.classes.has(name); },
      },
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
  let commandGate;
  const audio = "HDMI 1,Dolby D +,48 kHz,5.1 ch,THX Cinema,7.1 ch,";
  const panel = openPanel(web, {
    "/api/discover": { ok: true, devices: [] },
    "/api/cast/stop": { ok: true },
    "/api/command": async ({ cmd }) => {
      await commandGate;
      return { ok: true, replies: [cmd === "IFAQSTN" ? "IFA" + audio : cmd] };
    },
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
  const streamBox = mobile("mobileOptions").children.find((option) => option.dataset.code === "11");
  assert.equal(streamBox.children[0].textContent, "STRM BOX");
  await streamBox.onclick();
  assert.equal(mobile("mobilePicker").open, false);
  listen({ ...playing, input: "11" });
  assert.equal(mobile("mobileSourceValue").textContent, "STRM BOX");
  assert.equal(mobile("inTxt").textContent, "STRM BOX");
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
    ["/api/command", "SLI11"],
    ["/api/command", "LMD01"],
    ["/api/command", "AMT01"],
    ["/api/command", "AMT00"],
    ["/api/command", "MVL2A"],
    ["/api/command", "MVL29"],
  ]);

  listen({ ...playing, audio });
  assert.equal(mobile("mobileAudioValue").textContent, "Dolby D + · 5.1 canaux · 48 kHz");
  const refresh = mobile("mobileAudio").onclick();
  assert.equal(mobile("mobileAudio").disabled, true);
  assert.equal(mobile("mobileAudioValue").textContent, "Vérification…");
  await refresh;
  assert.equal(panel.requests.at(-1).data.cmd, "IFAQSTN");
  assert.equal(mobile("mobileAudio").disabled, false);
  listen({ ...playing, audio: "HDMI 1,N/A,-,N/A" });
  assert.equal(mobile("mobileAudioValue").textContent, "aucun signal");

  const beforeBurst = panel.requests.length;
  let releaseCommand;
  commandGate = new Promise((resolve) => { releaseCommand = resolve; });
  const first = panel.document.getElementById("volUp").onclick();
  const second = panel.document.getElementById("volDown").onclick();
  await Promise.resolve();
  assert.deepEqual(panel.requests.slice(beforeBurst).map((request) => request.data.cmd), ["MVLUP"]);
  releaseCommand();
  await Promise.all([first, second]);
  assert.deepEqual(panel.requests.slice(beforeBurst).map((request) => request.data.cmd), ["MVLUP", "MVLDOWN"]);

  listen(playing);
  const beforeVolumeBurst = panel.requests.length;
  commandGate = new Promise((resolve) => { releaseCommand = resolve; });
  mobile("mobileUp").onclick();
  const sendingVolume = range.handlers.change();
  await Promise.resolve();
  mobile("mobileUp").onclick();
  mobile("mobileUp").onclick();
  await range.handlers.change();
  listen(playing);
  assert.equal(mobile("mobileVolume").textContent, 37);
  assert.deepEqual(panel.requests.slice(beforeVolumeBurst).map((request) => request.data.cmd), ["MVL23"]);
  releaseCommand();
  await sendingVolume;
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(panel.requests.slice(beforeVolumeBurst).map((request) => request.data.cmd), ["MVL23", "MVL25"]);

  const sourceLists = ["sources", "selInput", "z2Input", "z3Input"];
  function sourceOption(id, code) {
    return mobile(id).children.find((option) => (option.dataset.code ?? option.value) === code);
  }
  const playing686 = { ...playing, model: "Onkyo TX-NR686", input: "12", mode: "80", audio: "TV,PCM,48 kHz,2,Dolby Atmos" };
  mobile("mobileSource").onclick();
  for (const id of [...sourceLists, "mobileOptions"]) {
    assert(sourceOption(id, "00"), id);
    assert(!sourceOption(id, "12"), id);
    const cd = sourceOption(id, "23");
    assert.equal(cd.children[0]?.textContent ?? cd.textContent, "TV/CD", id);
  }
  listen(playing686);
  assert.equal(mobile("mobilePicker").open, false);
  assert.equal(mobile("inTxt").textContent, "TV");
  assert.equal(mobile("mobileSourceValue").textContent, "TV");
  assert(sourceOption("sources", "12").classList.contains("on"));
  assert(!sourceOption("sources", "23").classList.contains("on"));
  mobile("mobileSource").onclick();
  assert.equal(mobile("mobileOptions").querySelector().dataset.code, "12");
  for (const id of [...sourceLists, "mobileOptions"]) {
    assert(!sourceOption(id, "00"), id);
    assert(sourceOption(id, "01"), id);
    assert(sourceOption(id, "11"), id);
    const tv = sourceOption(id, "12");
    const cd = sourceOption(id, "23");
    assert.equal(tv.children[0]?.textContent ?? tv.textContent, "TV", id);
    assert.equal(cd.children[0]?.textContent ?? cd.textContent, "CD", id);
  }
  await sourceOption("mobileOptions", "23").onclick();
  assert.equal(panel.requests.at(-1).data.cmd, "SLI23");
  listen({ ...playing686, input: "23" });
  assert.equal(mobile("inTxt").textContent, "CD");
  assert.equal(mobile("mobileSourceValue").textContent, "CD");
  assert(sourceOption("sources", "23").classList.contains("on"));
  assert(!sourceOption("sources", "12").classList.contains("on"));
  await sourceOption("sources", "12").onclick();
  assert.equal(panel.requests.at(-1).data.cmd, "SLI12");
  assert.equal(mobile("mobileModeValue").textContent, "Dolby Atmos");
  mobile("mobileMode").onclick();
  assert.equal(mobile("mobileOptions").querySelector(), undefined);
  assert(mobile("mobileOptions").children.some((option) => option.dataset.code === "42"));
  listen({ ...playing, power: "00" });
  for (const id of sourceLists) assert(sourceOption(id, "00"), id);
  assert.equal(mobile("mobilePicker").open, false);
  assert.equal(mobile("mobileStatus").textContent, "Veille");
  assert.equal(mobile("mobilePower").dataset.status, "standby");
  assert.equal(mobile("mobilePower")["aria-label"], "Allumer");
  assert.equal(mobile("mobilePower").disabled, false);
  assert.equal(mobile("mobileVolume").textContent, "");
  for (const id of ["mobileSource", "mobileMode", "mobileAudio", "mobileRange", "mobileUp", "mobileDown", "mobileMute"]) {
    assert.equal(mobile(id).disabled, true, id);
  }

  let releasePower;
  commandGate = new Promise((resolve) => { releasePower = resolve; });
  const poweringOn = mobile("mobilePower").onclick();
  listen({ ...playing, power: "00" });
  assert.equal(mobile("mobilePower").disabled, true);
  assert.equal(mobile("mobileStatus").textContent, "Veille");
  const beforePowerOn = panel.requests.length;
  mobile("mobilePower").onclick();
  releasePower();
  await poweringOn;
  commandGate = undefined;
  assert.deepEqual(panel.requests.slice(beforePowerOn).map((request) => request.data.cmd), ["PWR01"]);
  assert.equal(mobile("mobileStatus").textContent, "Allumé");
  assert.equal(mobile("mobilePower").dataset.status, "on");
  assert.equal(mobile("mobilePower")["aria-label"], "Mettre en veille");
  await mobile("mobilePower").onclick();
  assert.equal(panel.requests.at(-1).data.cmd, "PWR00");
  assert.equal(mobile("mobileStatus").textContent, "Veille");
  assert.equal(mobile("mobilePower").disabled, false);

  listen({ ...playing, online: false });
  assert.equal(mobile("mobileStatus").textContent, "Hors ligne");
  assert.equal(mobile("mobilePower").dataset.status, "");
  assert.equal(mobile("mobilePower").disabled, true);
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
