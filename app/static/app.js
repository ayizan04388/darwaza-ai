const $ = (id) => document.getElementById(id);
let door = { set() {}, knock() {} };
let key = "", closing = 0;

// 3D na chale (purana phone, WebGL band) to bhi page poora kaam karta hai
import("./scene.js")
  .then(({ createScene }) => {
    door = createScene($("scene"), { still: matchMedia("(prefers-reduced-motion: reduce)").matches });
    door.set(document.body.dataset.door);
  })
  .catch(() => $("scene").remove());

function setDoor(state) {
  clearTimeout(closing);
  document.body.dataset.door = state;
  door.set(state);
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text; // hamesha textContent: AI ka likha HTML nahi ban sakta
  if (className) node.className = className;
  return node;
}

function problem(message) {
  $("problem").textContent = message;
  $("problem").hidden = !message;
  if (message) door.knock();
}

// ---------- server se baat ----------
class Refused extends Error {
  constructor(status, error) {
    super(error?.message ?? "The server did not answer. Try again in a minute.");
    this.status = status;
    this.code = error?.code;
  }
}

async function call(path, { method = "GET", body, as = key } = {}) {
  const headers = {};
  if (as) headers.Authorization = `Bearer ${as}`;
  if (body) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, { method, headers, body: body && JSON.stringify(body) });
  } catch {
    throw new Refused(0, { message: "Could not reach the server. Check your internet and try again." });
  }
  if (!response.ok) throw new Refused(response.status, (await response.json().catch(() => null))?.error);
  return response;
}

// ---------- key ----------
function remember(value) {
  try {
    value ? sessionStorage.setItem("darwaza-key", value) : sessionStorage.removeItem("darwaza-key");
  } catch { /* storage band ho to key sirf is page tak yaad rahegi */ }
}

// key chhupi rehti hai, taaki screenshot ya screen share mein na chali jaye
function showKey(open) {
  $("key").textContent = open ? key : `${key.slice(0, 7)}${"•".repeat(10)}`;
  $("show-key").textContent = open ? "Hide" : "Show";
  $("show-key").setAttribute("aria-pressed", open);
}

// model ka **mota** text, bina innerHTML ke
function write(node, text) {
  node.replaceChildren(...text.split(/\*\*(.+?)\*\*/).map((bit, i) => (i % 2 ? el("strong", bit) : bit)));
}

function useKey(value, expiresAt, fresh) {
  key = value;
  remember(value);
  problem("");
  $("get").hidden = true;
  $("inside").hidden = false;
  showKey(false);
  const until = new Date(expiresAt * 1000).toLocaleDateString(undefined, { day: "numeric", month: "long" });
  $("key-note").textContent = `Works until ${until}.${fresh ? " Copy it now, you cannot get it back after closing this tab." : ""}`;
  setDoor("unlocked");
  showCode();
}

function forgetKey() {
  key = "";
  remember("");
  $("get").hidden = false;
  for (const id of ["inside", "reply", "usage"]) $(id).hidden = true;
  $("no-usage").hidden = false;
  $("facts").textContent = "";
  setDoor("closed");
  showCode();
}

async function enter(value) {
  const usage = await (await call("/v1/usage", { as: value })).json();
  useKey(value, usage.expires_at, false);
  showUsage(usage);
}

async function busy(button, work) {
  button.disabled = true;
  problem("");
  try {
    await work();
  } catch (e) {
    if (!(e instanceof Refused)) console.error(e);
    if (e.status === 401 && key) forgetKey();
    problem(e instanceof Refused ? (e.status ? `${e.status}: ${e.message}` : e.message) : "Something went wrong. Try again.");
  } finally {
    button.disabled = false;
  }
}

$("make").onclick = (e) => busy(e.target, async () => {
  const made = await (await call("/keys", { method: "POST" })).json();
  useKey(made.key, made.expires_at, true);
  loadUsage();
});

$("sneak").onclick = (e) => busy(e.target, () => call("/v1/models", { as: "" }));

$("own").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter ?? $("own").querySelector("button"), async () => {
    await enter($("own-key").value.trim());
    $("own").reset();
  });
};

$("delete").onclick = (e) => {
  if (!confirm("Delete this key? Apps using it will stop working.")) return;
  busy(e.target, async () => {
    await call("/v1/key", { method: "DELETE" });
    forgetKey();
    scrollTo({ top: 0 });
  });
};

// ---------- chat ----------
async function* sse(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    text += value;
    const events = text.split("\n\n");
    text = events.pop(); // aakhri event abhi adhoora ho sakta hai
    for (const event of events) yield event.slice(6);
  }
}

class CutOff extends Refused {}

async function ask() {
  const reply = $("reply"), started = performance.now();
  reply.textContent = "";
  const response = await call("/v1/chat/completions", {
    method: "POST",
    body: { model: "darwaza-auto", stream: true, stream_options: { include_usage: true }, messages: [{ role: "user", content: $("message").value }] },
  });
  setDoor("open");
  reply.hidden = false;
  let text = "", model = "", usage = null, ended = false;
  for await (const data of sse(response)) {
    if (data === "[DONE]") { ended = true; break; }
    const event = JSON.parse(data);
    if (event.error) throw new CutOff(0, event.error);
    model = event.model;
    usage = event.usage ?? usage;
    text += event.choices[0]?.delta.content ?? "";
    write(reply, text);
  }
  if (!ended) throw new CutOff(0, { message: "The reply was cut off. Try again." });
  if (!text) reply.textContent = "(The model gave no text for this message.)";
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  const left = response.headers.get("X-RateLimit-Remaining-Today");
  $("facts").textContent = `${model} answered in ${seconds} s with ${usage?.total_tokens ?? 0} tokens. ${left} requests left today.`;
}

$("ask").onsubmit = (e) => {
  e.preventDefault();
  $("reply").hidden = true;
  $("facts").textContent = "Knocking...";
  busy($("send"), async () => {
    try {
      await ask().catch((error) => {
        if (!(error instanceof CutOff)) throw error;
        $("facts").textContent = "The reply stopped midway. Asking once more...";
        return ask();
      });
    } catch (error) {
      $("facts").textContent = "";
      $("reply").hidden = true;
      throw error;
    } finally {
      if (key) {
        closing = setTimeout(() => setDoor("unlocked"), 3500);
        loadUsage();
      }
    }
  });
};

// ---------- hisaab ----------
function meter(name, used, limit) {
  const bar = $(`m-${name}`);
  Object.assign(bar, { max: limit, low: limit * 0.7, high: limit * 0.9, optimum: 0, value: used });
  $(`t-${name}`).textContent = `${used.toLocaleString()} of ${limit.toLocaleString()}`;
}

function showUsage({ today, limits, recent }) {
  $("usage").hidden = false;
  $("no-usage").hidden = true;
  meter("requests", today.requests, limits.requests_per_day);
  meter("tokens", today.tokens, limits.tokens_per_day);
  $("recent").replaceChildren(...recent.slice(0, 8).map((r) => {
    const row = document.createElement("tr");
    row.append(
      el("td", new Date(r.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      el("td", r.model),
      el("td", r.status === 499 ? "stopped" : r.status, r.status === 200 ? "" : "bad"),
      el("td", r.prompt_tokens + r.completion_tokens),
      el("td", `${(r.ms / 1000).toFixed(1)} s`),
    );
    return row;
  }));
}

async function loadUsage() {
  try {
    showUsage(await (await call("/v1/usage")).json());
  } catch { /* hisaab na dikhe to bhi chat chalta hai */ }
}

// ---------- code ----------
let language = "python";
const CODE = {
  python: (url, k) => `from openai import OpenAI

client = OpenAI(
    base_url="${url}/v1",
    api_key="${k}",
)
reply = client.chat.completions.create(
    model="darwaza-auto",
    messages=[{"role": "user", "content": "Salam!"}],
)
print(reply.choices[0].message.content)`,
  js: (url, k) => `import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "${url}/v1",
  apiKey: "${k}",
});
const reply = await client.chat.completions.create({
  model: "darwaza-auto",
  messages: [{ role: "user", content: "Salam!" }],
});
console.log(reply.choices[0].message.content);`,
  curl: (url, k) => `curl ${url}/v1/chat/completions \\
  -H "Authorization: Bearer ${k}" \\
  -H "Content-Type: application/json" \\
  -d '{"messages": [{"role": "user", "content": "Salam!"}]}'`,
};
const code = (k) => CODE[language](location.origin, k);

function showCode() {
  $("code").textContent = code(key ? `${key.slice(0, 7)}...` : "dz_your_key");
  for (const b of document.querySelectorAll("[data-code]")) b.setAttribute("aria-pressed", b.dataset.code === language);
}
for (const b of document.querySelectorAll("[data-code]")) b.onclick = () => { language = b.dataset.code; showCode(); };

async function copy(button, text) {
  const label = button.dataset.label ??= button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Could not copy";
  }
  setTimeout(() => (button.textContent = label), 1600);
}
$("show-key").onclick = () => showKey($("show-key").textContent === "Show");
$("copy-key").onclick = (e) => copy(e.target, key);
$("copy-code").onclick = (e) => copy(e.target, code(key || "dz_your_key"));

showCode();
let saved = "";
try { saved = sessionStorage.getItem("darwaza-key") ?? ""; } catch { /* storage band hai */ }
if (saved) enter(saved).catch((e) => { if (e.status === 401) remember(""); });
