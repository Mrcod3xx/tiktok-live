/**
 * TikLive Broadcast Studio v4 App Shell
 * Plain ES module, zero build step. Default look: Hardware Synth ("synth"), Dark theme.
 */
import { TikLive } from "/tiklive.js";

export const USERNAME = /^[a-z0-9._]{1,32}$/;
export const INVALID_USERNAME =
  "That doesn't look like a TikTok username. Use letters, numbers, dots and underscores.";

export const NAV = Object.freeze([
  { id: "dashboard", label: "Dashboard", href: "/", icon: "dashboard" },
  { id: "actions", label: "Actions", href: "/actions.html", icon: "actions" },
  { id: "control", label: "PC Control", href: "/control.html", icon: "control" },
  { id: "media", label: "Media", href: "/media.html", icon: "media" },
  { id: "viewers", label: "Viewers", href: "/viewers.html", icon: "viewers" },
  { id: "history", label: "History", href: "/history.html", icon: "history" },
  { id: "overlays", label: "Overlays", href: "/overlays.html", icon: "overlays" },
  { id: "settings", label: "Settings", href: "/settings.html", icon: "settings" },
]);

export const LOOKS = Object.freeze(["synth", "broadcast", "instrument"]);
export const DENSITIES = Object.freeze(["comfortable", "compact"]);
export const THEMES = Object.freeze(["dark", "light", "system"]);

export const THEME_SNIPPET =
  '<script>try{var t=localStorage.getItem("tiklive.theme");var l=localStorage.getItem("tiklive.look");var d=localStorage.getItem("tiklive.density");document.documentElement.dataset.theme=t==="light"||t==="dark"||t==="system"?t:"dark";document.documentElement.dataset.look=l==="broadcast"||l==="synth"||l==="instrument"?l:"synth";if(d==="compact")document.documentElement.dataset.density="compact";}catch{}</script>';

const USERNAME_KEY = "tiklive.username";
const THEME_KEY = "tiklive.theme";
const LOOK_KEY = "tiklive.look";
const DENSITY_KEY = "tiklive.density";
const SVG_NS = "http://www.w3.org/2000/svg";

export const token = new URLSearchParams(location.search).get("token") ?? "";

// ---------- Storage ----------

const memory = new Map();
function readStore(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return memory.get(key) ?? null;
  }
}
function writeStore(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    memory.set(key, value);
  }
}

// ---------- Small Helpers ----------

export function normalizeUsername(input) {
  const trimmed = String(input ?? "").trim();
  const fromUrl = trimmed.match(/tiktok\.com\/@([^/?#]+)/i);
  return (fromUrl?.[1] ?? trimmed).replace(/^@/, "").toLowerCase();
}

export function safeUrl(u) {
  try {
    const url = new URL(String(u ?? ""), location.href);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
  } catch {
    return "";
  }
}

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = String(value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  node.append(...children.filter((c) => c !== undefined && c !== null && c !== false));
  return node;
}

export function img(src, props = {}) {
  const url = safeUrl(src);
  if (!url) return null;
  const node = el("img", { ...props, src: url, referrerpolicy: "no-referrer" });
  node.addEventListener("error", () => {
    node.style.visibility = "hidden";
  });
  return node;
}

export function profileUrl(uniqueId) {
  const handle = String(uniqueId ?? "").trim();
  return handle ? `https://www.tiktok.com/@${encodeURIComponent(handle)}` : "";
}

export function profileLink(uniqueId, props = {}, ...children) {
  const href = profileUrl(uniqueId);
  if (!href) return el("span", props, ...children);
  const cls = ["profile-link", props.class].filter(Boolean).join(" ");
  return el(
    "a",
    {
      title: `Open @${uniqueId} on TikTok`,
      ...props,
      class: cls,
      href,
      target: "_blank",
      rel: "noopener noreferrer",
    },
    ...children,
  );
}

export function avatar(url, name, size = "") {
  const letter = (name || "?").charAt(0).toUpperCase();
  return el("span", { class: `avatar ${size}`.trim(), "aria-hidden": "true" }, letter, img(url, { alt: "" }));
}

const PILL_LABELS = {
  live: "Live",
  waiting: "Offline",
  connecting: "Connecting",
  error: "Error",
  idle: "Idle",
};
export function pill(state) {
  const key = PILL_LABELS[state] ? state : "idle";
  return el("span", { class: `pill ${key}` }, PILL_LABELS[key]);
}

const SVG_ICONS = {
  dashboard: [
    ["rect", { x: 3, y: 3, width: 7, height: 7, rx: 1.5 }],
    ["rect", { x: 14, y: 3, width: 7, height: 7, rx: 1.5 }],
    ["rect", { x: 3, y: 14, width: 7, height: 7, rx: 1.5 }],
    ["rect", { x: 14, y: 14, width: 7, height: 7, rx: 1.5 }],
  ],
  actions: [["path", { d: "M13 2 4 14h7l-1 8 9-12h-7l1-8z" }]],
  zap: [["path", { d: "M13 2 4 14h7l-1 8 9-12h-7l1-8z" }]],
  control: [
    ["rect", { x: 2, y: 6, width: 20, height: 12, rx: 3 }],
    ["path", { d: "M6 12h4M8 10v4M15 11h.01M18 13h.01" }],
  ],
  overlays: [
    ["rect", { x: 2, y: 3, width: 20, height: 14, rx: 2 }],
    ["path", { d: "M8 21h8M12 17v4" }],
  ],
  monitor: [
    ["rect", { x: 2, y: 3, width: 20, height: 14, rx: 2 }],
    ["path", { d: "M8 21h8M12 17v4" }],
  ],
  settings: [
    ["path", { d: "M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1" }],
    ["circle", { cx: 15, cy: 6, r: 2 }],
    ["circle", { cx: 9, cy: 12, r: 2 }],
    ["circle", { cx: 17, cy: 18, r: 2 }],
  ],
  sliders: [
    ["path", { d: "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6" }],
  ],
  speaker: [
    ["path", { d: "M11 5 6 9H3v6h3l5 4z" }],
    ["path", { d: "M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13" }],
  ],
  speakerOff: [
    ["path", { d: "M11 5 6 9H3v6h3l5 4z" }],
    ["path", { d: "m16 9 6 6m0-6-6 6" }],
  ],
  menu: [["path", { d: "M4 6h16M4 12h16M4 18h16" }]],
  external: [["path", { d: "M14 4h6v6M20 4 10 14M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" }]],
  filters: [
    ["path", { d: "M10 5H3M12 19H3M14 3v4M16 17v4M21 12h-9M21 19h-5M21 5h-7M8 10v4M8 12H3" }],
  ],
  silence: [
    ["path", { d: "M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" }],
    ["path", { d: "M14.084 14.158a3 3 0 0 1-4.242-4.242" }],
    ["path", { d: "M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" }],
    ["path", { d: "m2 2 20 20" }],
  ],
  mod: [
    ["path", { d: "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z" }],
  ],
  shield: [
    ["path", { d: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" }],
    ["path", { d: "m9 12 2 2 4-4" }],
  ],
  flame: [
    ["path", { d: "M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z" }],
  ],
  coffee: [
    ["path", { d: "M17 8h1a4 4 0 1 1 0 8h-1M3 8h14v9a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z" }],
    ["path", { d: "M6 2v2M10 2v2M14 2v2" }],
  ],
  cpu: [
    ["rect", { x: 4, y: 4, width: 16, height: 16, rx: 2 }],
    ["rect", { x: 9, y: 9, width: 6, height: 6 }],
    ["path", { d: "M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3" }],
  ],
  gauge: [
    ["path", { d: "m12 14 4-4" }],
    ["path", { d: "M3.34 19a10 10 0 1 1 17.32 0" }],
  ],
  flashbang: [
    ["circle", { cx: 12, cy: 12, r: 4 }],
    ["path", { d: "M12 2v2M12 20v2m-7.07-17.07 1.41 1.41m11.32 11.32 1.41 1.41M2 12h2M20 12h2m-15.66 5.66-1.41 1.41m12.73-12.73 1.41-1.41" }],
  ],
  spin: [
    ["path", { d: "M21 12a9 9 0 1 1-2.64-6.36" }],
    ["path", { d: "M21 3v6h-6" }],
  ],
  snowflake: [
    ["path", { d: "M12 2v20M2 12h20m-17.07-7.07 14.14 14.14m0-14.14L4.93 19.07" }],
  ],
  glitch: [
    ["rect", { x: 3, y: 4, width: 18, height: 16, rx: 2 }],
    ["path", { d: "M7 9h6M11 15h6M9 12h8" }],
  ],
  invert: [
    ["path", { d: "M8 3 4 7l4 4M4 7h16M16 21l4-4-4-4M20 17H4" }],
  ],
  drift: [
    ["path", { d: "M3 12c2-4 5-4 7 0s5 4 7 0 4-4 4-4" }],
  ],
  keyboard: [
    ["rect", { x: 2, y: 6, width: 20, height: 12, rx: 2 }],
    ["path", { d: "M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8" }],
  ],
  power: [
    ["path", { d: "M12 2v10M18.4 6.6a9 9 0 1 1-12.77.04" }],
  ],
  music: [
    ["path", { d: "M9 18V5l12-2v13" }],
    ["circle", { cx: 6, cy: 18, r: 3 }],
    ["circle", { cx: 18, cy: 16, r: 3 }],
  ],
  radio: [
    ["circle", { cx: 12, cy: 12, r: 2 }],
    ["path", { d: "M16.24 7.76a6 6 0 0 1 0 8.49m-8.48-.01a6 6 0 0 1 0-8.49m11.31-2.82a10 10 0 0 1 0 14.14m-14.14 0a10 10 0 0 1 0-14.14" }],
  ],
  eye: [
    ["path", { d: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z" }],
    ["circle", { cx: 12, cy: 12, r: 3 }],
  ],
  check: [["path", { d: "M20 6 9 17l-5-5" }]],
  copy: [
    ["rect", { x: 9, y: 9, width: 13, height: 13, rx: 2 }],
    ["path", { d: "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" }],
  ],
  alertTriangle: [
    ["path", { d: "m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" }],
    ["path", { d: "M12 9v4M12 17h.01" }],
  ],
  award: [
    ["circle", { cx: 12, cy: 8, r: 6 }],
    ["path", { d: "M15.477 12.89 17 22l-5-3-5 3 1.523-9.11" }],
  ],
  bomb: [
    ["circle", { cx: 11, cy: 13, r: 8 }],
    ["path", { d: "M14.35 4.65 16.3 2.7a2.41 2.41 0 0 1 3.4 0l1.6 1.6a2.4 2.4 0 0 1 0 3.4l-1.95 1.95" }],
  ],
  sparkles: [
    ["path", { d: "m12 3 1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3Z" }],
  ],
  chevronDown: [["path", { d: "m6 9 6 6 6-6" }]],
  chevronUp: [["path", { d: "m18 15-6-6-6 6" }]],
  skip: [
    ["polygon", { points: "5 4 15 12 5 20 5 4" }],
    ["line", { x1: 19, y1: 5, x2: 19, y2: 19 }],
  ],
  help: [
    ["circle", { cx: 12, cy: 12, r: 10 }],
    ["path", { d: "M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3M12 17h.01" }],
  ],
  friend: [
    ["path", { d: "M19.414 14.414C21 12.828 22 11.5 22 9.5a5.5 5.5 0 0 0-9.591-3.676.6.6 0 0 1-.818.001A5.5 5.5 0 0 0 2 9.5c0 2.3 1.5 4 3 5.5l5.535 5.362a2 2 0 0 0 2.879.052 2.12 2.12 0 0 0-.004-3 2.124 2.124 0 1 0 3-3 2.124 2.124 0 0 0 3.004 0 2 2 0 0 0 0-2.828l-1.881-1.882a2.41 2.41 0 0 0-3.409 0l-1.71 1.71a2 2 0 0 1-2.828 0 2 2 0 0 1 0-2.828l2.823-2.762" }],
  ],
  gift: [
    ["rect", { x: 3, y: 8, width: 18, height: 4, rx: 1 }],
    ["path", { d: "M12 8v13M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7M7.5 8a2.5 2.5 0 0 1 0-5A4.8 8 0 0 1 12 8a4.8 8 0 0 1 4.5-5 2.5 2.5 0 0 1 0 5" }],
  ],
  arrowDown: [
    ["path", { d: "M12 5v14m7-7-7 7-7-7" }],
  ],
  close: [["path", { d: "M18 6 6 18M6 6l12 12" }]],
  retry: [
    ["path", { d: "M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8M21 3v5h-5M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16M8 16H3v5" }],
  ],
  media: [
    ["rect", { width: 8, height: 18, x: 3, y: 3, rx: 1 }],
    ["path", { d: "M7 3v18M20.4 18.9c.2.5-.1 1.1-.6 1.3l-1.9.7c-.5.2-1.1-.1-1.3-.6L11.1 5.1c-.2-.5.1-1.1.6-1.3l1.9-.7c.5-.2 1.1.1 1.3.6Z" }],
  ],
  mic: [
    ["path", { d: "M12 19v3M19 10v2a7 7 0 0 1-14 0v-2" }],
    ["rect", { x: 9, y: 2, width: 6, height: 13, rx: 3 }],
  ],
  stop: [["rect", { x: 3, y: 3, width: 18, height: 18, rx: 2 }]],
  play: [["path", { d: "M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z" }]],
  pause: [
    ["rect", { x: 14, y: 3, width: 5, height: 18, rx: 1 }],
    ["rect", { x: 5, y: 3, width: 5, height: 18, rx: 1 }],
  ],
  upload: [["path", { d: "M12 3v12m5-7-5-5-5 5M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }]],
  pencil: [
    ["path", { d: "M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z" }],
    ["path", { d: "m15 5 4 4" }],
  ],
  viewers: [
    ["path", { d: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M16 3.128a4 4 0 0 1 0 7.744M22 21v-2a4 4 0 0 0-3-3.87" }],
    ["circle", { cx: 9, cy: 7, r: 4 }],
  ],
  history: [
    ["path", { d: "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }],
    ["path", { d: "M3 3v5h5" }],
    ["path", { d: "M12 7v5l4 2" }],
  ],
  download: [
    ["path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3" }],
  ],
  plus: [["path", { d: "M5 12h14M12 5v14" }]],
  minus: [["path", { d: "M5 12h14" }]],
  trash: [
    ["path", { d: "M10 11v6M14 11v6M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" }],
  ],
};

export function icon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, "svg");
  const attrs = {
    viewBox: "0 0 24 24",
    width: size,
    height: size,
    fill: "none",
    stroke: "currentColor",
    "stroke-width": 2,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
    focusable: "false",
  };
  for (const [key, value] of Object.entries(attrs)) svg.setAttribute(key, String(value));
  for (const [tag, shape] of SVG_ICONS[name] ?? []) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(shape)) node.setAttribute(key, String(value));
    svg.append(node);
  }
  return svg;
}

export function debounce(fn, ms) {
  let timer;
  const wrapped = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
  wrapped.cancel = () => clearTimeout(timer);
  return wrapped;
}

let toastNode;
let toastTimer;
export function toast(message, { error = false } = {}) {
  if (!toastNode) {
    toastNode = el("div", { role: "status", "aria-live": "polite", hidden: true });
    document.body.append(toastNode);
  }
  toastNode.textContent = message;
  toastNode.className = error ? "toast error" : "toast";
  toastNode.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastNode.hidden = true;
  }, 3200);
}

// ---------- Network ----------

export function withToken(path) {
  if (!token) return path;
  return `${path}${path.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
}

export async function errorMessage(res) {
  const text = await res.text().catch(() => "");
  try {
    const body = JSON.parse(text);
    return body?.error ?? body?.message ?? (text || `HTTP ${res.status}`);
  } catch {
    return text || `HTTP ${res.status}`;
  }
}

export async function api(path, { method = "GET", json, body, headers = {} } = {}) {
  const init = { method, headers: { ...headers } };
  if (token) init.headers.Authorization = `Bearer ${token}`;
  if (json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(json);
  } else if (body !== undefined) {
    init.body = body;
  }
  const res = await fetch(path, init);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) {
    const message = data?.error ?? data?.message ?? (text || `HTTP ${res.status}`);
    throw Object.assign(new Error(String(message)), { status: res.status, data });
  }
  return data;
}

// ---------- Username ----------

export function getUsername() {
  const fromUrl = normalizeUsername(new URLSearchParams(location.search).get("username") ?? "");
  if (USERNAME.test(fromUrl)) return fromUrl;
  const saved = readStore(USERNAME_KEY) ?? "";
  return USERNAME.test(saved) ? saved : "";
}

export function saveUsername(input) {
  const name = normalizeUsername(input);
  if (!USERNAME.test(name)) throw new Error(INVALID_USERNAME);
  writeStore(USERNAME_KEY, name);
  const url = new URL(location.href);
  if (url.searchParams.has("username")) {
    url.searchParams.delete("username");
    history.replaceState(history.state, "", url);
  }
  window.dispatchEvent(new CustomEvent("tiklive:username", { detail: name }));
  return name;
}

export function onUsernameChange(cb) {
  const onSame = () => cb(getUsername());
  const onStorage = (event) => {
    if (event.key === null || event.key === USERNAME_KEY) cb(getUsername());
  };
  window.addEventListener("tiklive:username", onSame);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener("tiklive:username", onSame);
    window.removeEventListener("storage", onStorage);
  };
}

// ---------- Connection Status ----------

const bus = new EventTarget();
function emit(type, detail) {
  bus.dispatchEvent(new CustomEvent(type, { detail }));
}
function subscribe(type, cb, current) {
  const handler = (event) => cb(event.detail);
  bus.addEventListener(type, handler);
  cb(current());
  return () => bus.removeEventListener(type, handler);
}

let currentName = "";
let client = null;
let lastStatus = null;
let lastHello = null;

function setStatus(status) {
  lastStatus = status;
  emit("status", status);
}

function connect(name) {
  client?.close();
  client = null;
  currentName = name;
  if (!name) {
    setStatus(null);
    return;
  }
  const own = new TikLive({ username: name, token, events: [] });
  client = own;
  const mine = (handler) => (value) => {
    if (own === client) handler(value);
  };
  own.on("status", mine((status) => setStatus(status)));
  own.on(
    "hello",
    mine((hello) => {
      lastHello = hello;
      emit("hello", hello);
    }),
  );
  setStatus({ username: name, state: "connecting", stats: {} });
}

function syncUsername() {
  const name = getUsername();
  if (name !== currentName) connect(name);
  renderAccount();
}

export function describeStatus(status) {
  if (!status) return "Not connected";
  switch (status.state) {
    case "live": {
      const viewers = Number(status.stats?.viewers) || 0;
      return viewers ? `Live · ${viewers.toLocaleString()} viewers` : "Live";
    }
    case "waiting":
      return "Offline — waiting";
    case "connecting":
      return "Connecting…";
    case "error":
      return "Error";
    default:
      return "Not connected";
  }
}

export function onStatus(cb) {
  return subscribe("status", cb, () => lastStatus);
}

export function onHello(cb) {
  const handler = (event) => cb(event.detail);
  bus.addEventListener("hello", handler);
  if (lastHello) cb(lastHello);
  return () => bus.removeEventListener("hello", handler);
}

// ---------- Theme, Look & Density ----------

export function getTheme() {
  const saved = readStore(THEME_KEY);
  return THEMES.includes(saved) ? saved : "dark";
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
}
export function setTheme(theme) {
  if (!THEMES.includes(theme)) throw new Error(`Unknown theme: ${theme}`);
  writeStore(THEME_KEY, theme);
  applyTheme(theme);
}

export function getLook() {
  const saved = readStore(LOOK_KEY);
  return LOOKS.includes(saved) ? saved : "synth";
}
function applyLook(look) {
  document.documentElement.dataset.look = look;
}
export function setLook(look) {
  if (!LOOKS.includes(look)) throw new Error(`Unknown look: ${look}`);
  writeStore(LOOK_KEY, look);
  applyLook(look);
}

export function getDensity() {
  const saved = readStore(DENSITY_KEY);
  return DENSITIES.includes(saved) ? saved : "comfortable";
}
function applyDensity(density) {
  if (density === "compact") document.documentElement.dataset.density = "compact";
  else delete document.documentElement.dataset.density;
}
export function setDensity(density) {
  if (!DENSITIES.includes(density)) throw new Error(`Unknown density: ${density}`);
  writeStore(DENSITY_KEY, density);
  applyDensity(density);
}

// ---------- Global Live Event Simulator (<dialog closedby="any">) ----------

const SIM_GIFTS = [
  { giftId: 5655, giftName: "Rose", diamondCount: 1 },
  { giftId: 5879, giftName: "Doughnut", diamondCount: 30 },
  { giftId: 6064, giftName: "Galaxy", diamondCount: 1000 },
  { giftId: 6369, giftName: "Lion", diamondCount: 29999 },
];

let simDialog = null;
let simCombo = 1;

async function emitSimulatedEvent(event) {
  const targetUser = getUsername();
  let deliveredViaServer = false;
  if (targetUser) {
    try {
      await api(`/api/sessions/${encodeURIComponent(targetUser)}/simulate`, {
        method: "POST",
        json: event,
      });
      deliveredViaServer = true;
    } catch {
      // If session isn't active yet, fall back to local studio dispatch below
    }
  }
  if (!deliveredViaServer) {
    if (typeof BroadcastChannel === "function") {
      try {
        const ch = new BroadcastChannel("tiklive-sim");
        ch.postMessage(event);
        ch.close();
        return deliveredViaServer;
      } catch {}
    }
    window.dispatchEvent(new CustomEvent("tiklive:simulated-event", { detail: event }));
  }
  return deliveredViaServer;
}

function ensureSimDialog() {
  if (simDialog) return simDialog;
  const closeBtn = el("button", { type: "button", class: "btn btn-ghost btn-small", "aria-label": "Close" }, icon("close", 15));
  closeBtn.addEventListener("click", () => simDialog.close());

  const comboButtons = [1, 5, 10].map((n) => {
    const b = el("button", { type: "button", class: "sim-combo-pill", "aria-pressed": String(n === simCombo) }, `×${n}`);
    b.addEventListener("click", () => {
      simCombo = n;
      for (const btn of comboButtons) btn.setAttribute("aria-pressed", String(btn === b));
    });
    return b;
  });

  const simUser = {
    userId: "0",
    uniqueId: "sim_viewer",
    nickname: "SimViewer",
    profilePictureUrl: "",
  };

  const giftBtns = SIM_GIFTS.map((g) => {
    const b = el(
      "button",
      { type: "button", class: "sim-gift-btn" },
      el("span", {}, g.giftName),
      el("span", { class: "badge" }, `${g.diamondCount}c`),
    );
    b.addEventListener("click", async () => {
      const evt = {
        type: "gift",
        timestamp: Date.now(),
        user: simUser,
        giftId: g.giftId,
        giftName: g.giftName,
        giftImageUrl: "",
        diamondCount: g.diamondCount,
        repeatCount: simCombo,
        totalDiamonds: g.diamondCount * simCombo,
        streaking: false,
        groupId: "0",
      };
      await emitSimulatedEvent(evt);
      toast(`Simulated ${g.giftName} ×${simCombo}`);
    });
    return b;
  });

  const followBtn = el("button", { type: "button", class: "btn btn-small" }, icon("friend", 13), "Follow");
  followBtn.addEventListener("click", async () => {
    await emitSimulatedEvent({
      type: "follow",
      timestamp: Date.now(),
      user: simUser,
    });
    toast("Simulated Follow");
  });

  const likeBtn = el("button", { type: "button", class: "btn btn-small" }, icon("sparkles", 13), "+50 Likes");
  likeBtn.addEventListener("click", async () => {
    await emitSimulatedEvent({
      type: "like",
      timestamp: Date.now(),
      user: simUser,
      likeCount: 50,
      totalLikeCount: 50,
    });
    toast("Simulated +50 Likes");
  });

  const chatInput = el("input", {
    type: "text",
    id: "tiklive-sim-chat",
    class: "input",
    placeholder: "Type simulated chat message…",
    autocomplete: "off",
  });
  const chatForm = el(
    "form",
    { class: "sim-chat-form" },
    chatInput,
    el("button", { type: "submit", class: "btn btn-primary btn-small" }, "Send"),
  );
  chatForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = chatInput.value.trim();
    if (!text) return;
    await emitSimulatedEvent({
      type: "chat",
      timestamp: Date.now(),
      user: simUser,
      comment: text,
      emotes: [],
    });
    chatInput.value = "";
    toast("Simulated chat sent");
  });

  simDialog = el(
    "dialog",
    { class: "sim-drawer", closedby: "any", "aria-label": "Live Event Simulator" },
    el(
      "div",
      { class: "dialog-head" },
      el("span", { class: "dialog-title" }, icon("radio", 15), "Live Event Simulator"),
      closeBtn,
    ),
    el(
      "div",
      { class: "dialog-body" },
      el(
        "div",
        { class: "sim-combo-row" },
        el("span", { class: "hint" }, "Combo multiplier for gifts"),
        el("div", { class: "sim-combo-pills" }, ...comboButtons),
      ),
      el("div", { class: "sim-gift-grid" }, ...giftBtns),
      el("div", { class: "sim-quick-row" }, followBtn, likeBtn),
      chatForm,
    ),
  );
  document.body.append(simDialog);
  return simDialog;
}

export function openSimulator() {
  const d = ensureSimDialog();
  if (!d.open) d.showModal();
}

// ---------- Quick Setup Guide (<dialog closedby="any">) ----------

let setupDialog = null;
export function openSetupGuide() {
  if (!setupDialog) {
    const closeBtn = el("button", { type: "button", class: "btn btn-ghost btn-small", "aria-label": "Close" }, icon("close", 15));
    closeBtn.addEventListener("click", () => setupDialog.close());
    setupDialog = el(
      "dialog",
      { class: "setup-dialog", closedby: "any", "aria-label": "PC Bridge Quick Setup" },
      el(
        "div",
        { class: "dialog-head" },
        el("span", { class: "dialog-title" }, icon("help", 15), "PC Bridge Setup"),
        closeBtn,
      ),
      el(
        "div",
        { class: "dialog-body" },
        el(
          "div",
          { class: "setup-step" },
          el("span", { class: "setup-num" }, "1"),
          el("div", {}, el("div", { class: "row-title" }, "Launch Start-TikLive.bat"), el("div", { class: "row-desc" }, "Right-click Start-TikLive.bat on your Desktop and run as Administrator so both the TikLive server (8080) and PC Bridge v3 (8787) start together.")),
        ),
        el(
          "div",
          { class: "setup-step" },
          el("span", { class: "setup-num" }, "2"),
          el("div", {}, el("div", { class: "row-title" }, "Verify Bridge Connected"), el("div", { class: "row-desc" }, "The Dashboard indicator turns green automatically within 2 seconds once 127.0.0.1:8787 is listening.")),
        ),
        el(
          "div",
          { class: "setup-step" },
          el("span", { class: "setup-num" }, "3"),
          el("div", {}, el("div", { class: "row-title" }, "Keep Anti-Cheat Games Safe"), el("div", { class: "row-desc" }, "Leave Auto-Detect ON so Valorant, Fortnite, and Blood Strike lock to Safe Anti-Cheat automatically while desktop tests stay in Full Chaos.")),
        ),
      ),
    );
    document.body.append(setupDialog);
  }
  if (!setupDialog.open) setupDialog.showModal();
}

// ---------- Sidebar and Shell ----------

let sidebarAccount = null;

function renderAccount() {
  if (!sidebarAccount) return;
  const { link, slot, name, dot, text } = sidebarAccount;
  if (!currentName) {
    link.href = withToken("/");
    link.removeAttribute("target");
    link.removeAttribute("rel");
    link.removeAttribute("title");
    slot.replaceChildren(avatar("", ""));
    name.textContent = "Set your TikTok username";
    dot.dataset.state = "idle";
    text.textContent = "Open Dashboard to start";
    return;
  }
  const owner = lastStatus?.owner;
  link.href = profileUrl(currentName);
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.title = `Open @${currentName} on TikTok`;
  slot.replaceChildren(avatar(owner?.profilePictureUrl, currentName));
  name.textContent = `@${currentName}`;
  dot.dataset.state = lastStatus?.state ?? "connecting";
  text.textContent = describeStatus(lastStatus);
}

function buildSidebar(sidebar, page) {
  const account = {
    link: el("a", { class: "account" }),
    slot: el("span"),
    name: el("span", { class: "account-name" }),
    dot: el("span", { class: "dot", "aria-hidden": "true" }),
    text: el("span"),
  };
  account.link.append(
    account.slot,
    el(
      "span",
      { class: "account-text" },
      account.name,
      el("span", { class: "account-status" }, account.dot, account.text),
    ),
  );
  sidebarAccount = account;

  const nav = el(
    "nav",
    { class: "nav", "aria-label": "Pages" },
    ...NAV.map((item) =>
      el(
        "a",
        {
          class: "nav-link",
          href: withToken(item.href),
          "aria-current": item.id === page ? "page" : false,
        },
        icon(item.icon, 17),
        el("span", {}, item.label),
      ),
    ),
  );

  sidebar.replaceChildren(
    el(
      "div",
      { class: "sb-top" },
      el("a", { class: "brand", href: withToken("/") }, "tik", el("span", {}, "live")),
      el("span", { class: "brand-tag" }, "STUDIO v4"),
    ),
    account.link,
    nav,
    el("div", { class: "sb-spacer" }),
  );
  renderAccount();
  onStatus(() => renderAccount());
}

export function mountShell({ page, crumbs = [], actions = [] } = {}) {
  const sidebar = document.getElementById("sidebar");
  const header = document.getElementById("page-header");
  const main = document.getElementById("main");
  if (!sidebar || !header || !main) {
    throw new Error("mountShell needs #sidebar, #main and #page-header.");
  }
  const app = sidebar.closest(".app") ?? document.body;

  buildSidebar(sidebar, page);

  const crumbList = el("ol", { class: "crumbs" });
  const actionBox = el("div", { class: "page-actions" });
  const scrim = el("div", { class: "scrim", hidden: true });
  const menu = el(
    "button",
    {
      type: "button",
      class: "btn btn-ghost btn-small menu-button",
      "aria-label": "Open menu",
      "aria-expanded": "false",
    },
    icon("menu", 18),
  );
  const simTrigger = el(
    "button",
    {
      type: "button",
      id: "tiklive-sim-trigger",
      class: "btn btn-small btn-sim",
      title: "Open Live Event Simulator",
    },
    icon("radio", 14),
    el("span", {}, "Simulate"),
  );
  simTrigger.addEventListener("click", () => openSimulator());

  const setDrawer = (open) => {
    app.classList.toggle("drawer-open", open);
    scrim.hidden = !open;
    menu.setAttribute("aria-expanded", String(open));
  };
  menu.addEventListener("click", () => setDrawer(!app.classList.contains("drawer-open")));
  scrim.addEventListener("click", () => setDrawer(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setDrawer(false);
  });
  sidebar.addEventListener("click", (event) => {
    if (event.target instanceof Element && event.target.closest("a")) setDrawer(false);
  });
  app.append(scrim);

  header.classList.add("page-header");
  header.replaceChildren(menu, el("nav", { "aria-label": "Breadcrumb" }, crumbList), actionBox);
  main.addEventListener("scroll", () => header.toggleAttribute("data-scrolled", main.scrollTop > 0), {
    passive: true,
  });

  const setCrumbs = (list) => {
    crumbList.replaceChildren(
      ...list.map((text, i) => el("li", i === list.length - 1 ? { "aria-current": "page" } : {}, text)),
    );
  };
  const setActions = (nodes) => actionBox.replaceChildren(...nodes, simTrigger);
  setCrumbs(crumbs);
  setActions(actions);
  return { setCrumbs, setActions };
}

// ---------- Init ----------

applyTheme(getTheme());
applyLook(getLook());
applyDensity(getDensity());
connect(getUsername());
window.addEventListener("tiklive:username", syncUsername);
window.addEventListener("storage", (event) => {
  if (event.key === null || event.key === USERNAME_KEY) syncUsername();
  if (event.key === null || event.key === THEME_KEY) applyTheme(getTheme());
  if (event.key === null || event.key === LOOK_KEY) applyLook(getLook());
  if (event.key === null || event.key === DENSITY_KEY) applyDensity(getDensity());
});
