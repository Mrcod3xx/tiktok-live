/**
 * Shared pure studio state, safety profiles, auto-game detection, intensity scaling,
 * Chaos Meter / Goal Bomb state machine, Chaos Wheel defaults, and Web Audio soundboard.
 * Plain ES module — zero build step, importable in both browsers and Node/Vitest.
 */

export const STUDIO_KEYS = Object.freeze({
  profile: "tiklive.studio.profile",
  customProfiles: "tiklive.studio.customProfiles",
  autoDetect: "tiklive.studio.autoDetect",
  gameWatchRules: "tiklive.studio.gameWatchRules",
  intensity: "tiklive.studio.intensity",
  selectedScreen: "tiklive.studio.selectedScreen",
  deckCollapsed: "tiklive.studio.deckCollapsed",
  meterConfig: "tiklive.studio.meterConfig",
  meterState: "tiklive.studio.meterState",
  soundVolume: "tiklive.studio.soundVolume",
  look: "tiklive.look",
  density: "tiklive.density",
  theme: "tiklive.theme",
});

export const GAME_PROFILES = Object.freeze({
  "safe-anticheat": Object.freeze({
    id: "safe-anticheat",
    label: "Safe Anti-Cheat",
    shortLabel: "SAFE ANTI-CHEAT",
    icon: "shield",
    desc: "Visual overlays & OBS alerts only. Blocks keyboard, mouse, freeze, and taskkill hooks.",
    allowedTiers: Object.freeze(["chill", "safe-visual"]),
  }),
  "full-chaos": Object.freeze({
    id: "full-chaos",
    label: "Full Chaos",
    shortLabel: "FULL CHAOS",
    icon: "flame",
    desc: "All actions armed, including keyboard/mouse hooks, freeze, invert, and taskkill.",
    allowedTiers: Object.freeze(["chill", "safe-visual", "injected-input"]),
  }),
  chill: Object.freeze({
    id: "chill",
    label: "Chill Stream",
    shortLabel: "CHILL",
    icon: "coffee",
    desc: "OBS sounds, images, and TTS only. All PC bridge effects are disarmed.",
    allowedTiers: Object.freeze(["chill"]),
  }),
});

export const DEFAULT_GAME_WATCH_RULES = Object.freeze([
  { id: "gw-valorant", exe: "VALORANT-Win64-Shipping.exe", label: "VALORANT", profileId: "safe-anticheat" },
  { id: "gw-fortnite", exe: "FortniteClient-Win64-Shipping.exe", label: "Fortnite", profileId: "safe-anticheat" },
  { id: "gw-bloodstrike", exe: "BloodStrike.exe", label: "Blood Strike", profileId: "safe-anticheat" },
  { id: "gw-cs2", exe: "cs2.exe", label: "Counter-Strike 2", profileId: "safe-anticheat" },
  { id: "gw-apex", exe: "r5apex.exe", label: "Apex Legends", profileId: "safe-anticheat" },
  { id: "gw-cod", exe: "cod.exe", label: "Call of Duty", profileId: "safe-anticheat" },
  { id: "gw-lol", exe: "League of Legends.exe", label: "League of Legends", profileId: "safe-anticheat" },
  { id: "gw-genshin", exe: "GenshinImpact.exe", label: "Genshin Impact", profileId: "safe-anticheat" },
  { id: "gw-rust", exe: "RustClient.exe", label: "Rust", profileId: "safe-anticheat" },
  { id: "gw-roblox", exe: "RobloxPlayerBeta.exe", label: "Roblox", profileId: "safe-anticheat" },
]);

export const INTENSITY_PRESETS = Object.freeze([
  { value: 0.5, label: "50% Mild", shortLabel: "50%" },
  { value: 1.0, label: "100% Normal", shortLabel: "100%" },
  { value: 1.5, label: "150% Intense", shortLabel: "150%" },
  { value: 2.0, label: "200% Mayhem", shortLabel: "200%" },
]);

export const METER_METRICS = Object.freeze([
  { id: "roses", label: "Roses", unit: "ROSES" },
  { id: "coins", label: "Coins", unit: "COINS" },
  { id: "likes", label: "Likes", unit: "LIKES" },
  { id: "gifts", label: "Any Gifts", unit: "GIFTS" },
]);

export const GOAL_BOMB_PAYLOADS = Object.freeze([
  {
    id: "flashbang",
    label: "PC Flashbang",
    tier: "safe-visual",
    endpoint: "/flashbang",
    buildBody: (screen) => ({
      screen: screen || "primary",
      color: "#ffffff",
      hold: 1.1,
      fade: 2.5,
      sound: true,
      volume: 0.75,
      text: "GOAL BOMB DETONATED!",
    }),
  },
  {
    id: "spin",
    label: "Helicopter Spin",
    tier: "injected-input",
    endpoint: "/key",
    buildBody: () => ({
      keys: ["spin"],
      spinDuration: 3.0,
      spinSpeed: 90,
      viewer: "Goal Bomb",
    }),
  },
  {
    id: "bsod",
    label: "Fake BSOD (5s)",
    tier: "safe-visual",
    endpoint: "/chaos",
    buildBody: (screen) => ({
      effect: "bsod",
      screen: screen || "primary",
      duration: 5,
      sound: true,
      viewer: "Goal Bomb",
    }),
  },
  {
    id: "glitch",
    label: "Screen Glitch (4s)",
    tier: "safe-visual",
    endpoint: "/chaos",
    buildBody: (screen) => ({
      effect: "glitch",
      screen: screen || "primary",
      duration: 4,
      sound: true,
      viewer: "Goal Bomb",
    }),
  },
  {
    id: "freeze-both",
    label: "Freeze Controls (4s)",
    tier: "injected-input",
    endpoint: "/freeze",
    buildBody: () => ({
      mode: "both",
      duration: 4,
      banner: true,
      viewer: "Goal Bomb",
    }),
  },
  {
    id: "invert",
    label: "Mouse Invert (6s)",
    tier: "injected-input",
    endpoint: "/chaos",
    buildBody: () => ({
      effect: "invert",
      duration: 6,
      banner: true,
      viewer: "Goal Bomb",
    }),
  },
]);

export const DEFAULT_METER_CONFIG = Object.freeze({
  metric: "roses",
  target: 20,
  payloadId: "flashbang",
  screen: "primary",
  cooldownSec: 5,
});

export const DEFAULT_WHEEL_SEGMENTS = Object.freeze([
  { id: "flashbang", label: "FLASHBANG", short: "FLASH", color: "#ff7a18", tier: "safe-visual", endpoint: "/flashbang", body: { screen: "primary", color: "#ffffff", hold: 0.9, fade: 2.2, sound: true, volume: 0.7, text: "WHEEL: FLASHBANG!" } },
  { id: "spin", label: "HELI SPIN", short: "SPIN", color: "#f43f5e", tier: "injected-input", endpoint: "/key", body: { keys: ["spin"], spinDuration: 2.5, spinSpeed: 85, viewer: "Chaos Wheel" } },
  { id: "bsod", label: "FAKE BSOD", short: "BSOD", color: "#2563eb", tier: "safe-visual", endpoint: "/chaos", body: { effect: "bsod", screen: "primary", duration: 4, sound: true, viewer: "Chaos Wheel" } },
  { id: "lucky", label: "LUCKY ESCAPE", short: "SAFE!", color: "#10b981", tier: "chill", endpoint: null, body: null },
  { id: "glitch", label: "GLITCH", short: "GLITCH", color: "#8b5cf6", tier: "safe-visual", endpoint: "/chaos", body: { effect: "glitch", screen: "primary", duration: 3.5, sound: true, viewer: "Chaos Wheel" } },
  { id: "freeze", label: "FREEZE 3S", short: "FREEZE", color: "#06b6d4", tier: "injected-input", endpoint: "/freeze", body: { mode: "mouse", duration: 3, banner: true, viewer: "Chaos Wheel" } },
  { id: "invert", label: "INVERT", short: "INVERT", color: "#ec4899", tier: "injected-input", endpoint: "/chaos", body: { effect: "invert", duration: 5, banner: true, viewer: "Chaos Wheel" } },
  { id: "drift", label: "DRUNK MOUSE", short: "DRIFT", color: "#f59e0b", tier: "injected-input", endpoint: "/chaos", body: { effect: "drift", duration: 5, intensity: 28, banner: true, viewer: "Chaos Wheel" } },
]);

export const SOUNDBOARD_STINGERS = Object.freeze([
  { id: "airhorn", label: "Airhorn", shortDesc: "Triple blast", icon: "speaker", color: "#ff7a18" },
  { id: "vine-boom", label: "Vine Boom", shortDesc: "Sub bass drop", icon: "zap", color: "#f43f5e" },
  { id: "sad-trombone", label: "Fail Horn", shortDesc: "Wah-wah-wah", icon: "music", color: "#60a5fa" },
  { id: "victory", label: "Fanfare", shortDesc: "Clutch chime", icon: "award", color: "#4ade80" },
  { id: "glitch-zap", label: "Glitch Zap", shortDesc: "Static burst", icon: "glitch", color: "#a78bfa" },
  { id: "alarm", label: "Alert Klaxon", shortDesc: "Hype siren", icon: "alertTriangle", color: "#fbbf24" },
]);

// ---------- Storage Helpers ----------

const memStore = new Map();

export function readStudioStorage(key, fallback = null) {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(key) : memStore.get(key) ?? null;
    if (raw === null || raw === undefined) return fallback;
    try {
      return JSON.parse(raw);
    } catch {
      return raw;
    }
  } catch {
    const v = memStore.get(key);
    return v === undefined ? fallback : v;
  }
}

export function writeStudioStorage(key, value) {
  const serialized = typeof value === "string" ? value : JSON.stringify(value);
  memStore.set(key, serialized);
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(key, serialized);
    }
  } catch {
    // ignore quota / private mode
  }
}

// ---------- Rule Tier Classification & Safety Profiles ----------

export function classifyStep(step) {
  if (!step || step.kind !== "webhook") return "chill";
  const urlStr = String(step.url || "");
  let parsed = null;
  try {
    parsed = new URL(urlStr, "http://127.0.0.1:8787");
  } catch {
    return "chill";
  }
  const host = parsed.hostname.toLowerCase();
  const isBridge = (host === "127.0.0.1" || host === "localhost") && String(parsed.port || "") === "8787";
  if (!isBridge) return "chill";
  const pathname = parsed.pathname.toLowerCase();
  if (pathname === "/flashbang") return "safe-visual";
  if (pathname === "/chaos") {
    let effect = (parsed.searchParams.get("effect") || "").toLowerCase();
    if (!effect && typeof step.body === "string" && step.body.trim()) {
      try {
        const obj = JSON.parse(step.body);
        if (obj && typeof obj.effect === "string") effect = obj.effect.toLowerCase();
      } catch {
        // ignore
      }
    }
    if (effect === "bsod" || effect === "glitch") return "safe-visual";
    return "injected-input";
  }
  if (pathname === "/key" || pathname === "/freeze" || pathname === "/kill") {
    return "injected-input";
  }
  return "chill";
}

export function classifyRule(rule) {
  const steps = Array.isArray(rule?.steps) ? rule.steps : [];
  let rank = 0; // 0 = chill, 1 = safe-visual, 2 = injected-input
  for (const step of steps) {
    const tier = classifyStep(step);
    if (tier === "injected-input") return "injected-input";
    if (tier === "safe-visual") rank = Math.max(rank, 1);
  }
  return rank === 1 ? "safe-visual" : "chill";
}

export function isTierAllowedInProfile(tier, profileId) {
  const profile = GAME_PROFILES[profileId] || GAME_PROFILES["safe-anticheat"];
  return profile.allowedTiers.includes(tier);
}

export function applyProfileToRules(rules, profileId, customProfile = null) {
  const list = Array.isArray(rules) ? rules : [];
  let enabledCount = 0;
  let disabledCount = 0;
  const customSet =
    customProfile && Array.isArray(customProfile.enabledRuleIds)
      ? new Set(customProfile.enabledRuleIds)
      : null;

  const nextRules = list.map((rule) => {
    let enabled;
    if (customSet) {
      enabled = customSet.has(rule.id);
    } else {
      const tier = classifyRule(rule);
      enabled = isTierAllowedInProfile(tier, profileId);
    }
    if (enabled) enabledCount += 1;
    else disabledCount += 1;
    return { ...rule, enabled };
  });

  return { rules: nextRules, enabledCount, disabledCount };
}

// ---------- Game Auto-Detection ----------

export function normalizeExeName(raw) {
  const s = String(raw || "").trim().toLowerCase().replace(/^.*[/\\]/, "");
  if (!s) return "";
  return s.endsWith(".exe") ? s : `${s}.exe`;
}

export function detectProfileForExe(exe, watchRules = DEFAULT_GAME_WATCH_RULES) {
  const target = normalizeExeName(exe);
  if (!target) return null;
  const list = Array.isArray(watchRules) ? watchRules : DEFAULT_GAME_WATCH_RULES;
  for (const rule of list) {
    if (!rule || !rule.exe) continue;
    if (normalizeExeName(rule.exe) === target) {
      return {
        ...rule,
        profileId: rule.profileId || rule.profile || "safe-anticheat",
      };
    }
  }
  return null;
}

export function createAutoDetectState(activeProfile = "full-chaos", enabled = true) {
  return {
    enabled: Boolean(enabled),
    activeProfile: activeProfile || "full-chaos",
    lastMatchedExe: "",
    manualOverrideExe: "",
  };
}

export function recordManualProfileOverride(state, profileId, currentExe = "") {
  const norm = normalizeExeName(currentExe);
  return {
    ...(state || createAutoDetectState(profileId, true)),
    activeProfile: profileId,
    manualOverrideExe: norm,
  };
}

export function resolveAutoSwitch(state, currentExe, watchRules = DEFAULT_GAME_WATCH_RULES) {
  const base = state || createAutoDetectState();
  const norm = normalizeExeName(currentExe);
  if (!base.enabled || !norm) {
    return { switched: false, matchedRule: null, state: base };
  }
  const matched = detectProfileForExe(norm, watchRules);
  if (!matched) {
    return {
      switched: false,
      matchedRule: null,
      state: { ...base, lastMatchedExe: "" },
    };
  }
  if (base.manualOverrideExe && base.manualOverrideExe === norm) {
    return { switched: false, matchedRule: matched, state: { ...base, lastMatchedExe: norm } };
  }
  const targetProfile = matched.profileId || "safe-anticheat";
  if (base.activeProfile === targetProfile) {
    return { switched: false, matchedRule: matched, state: { ...base, lastMatchedExe: norm } };
  }
  return {
    switched: true,
    matchedRule: matched,
    state: {
      ...base,
      activeProfile: targetProfile,
      lastMatchedExe: norm,
      manualOverrideExe: "",
    },
  };
}

// ---------- Intensity Scaling ----------

export function clampIntensity(raw) {
  const n = Number(raw);
  if (!Number.isFinite(n)) return 1.0;
  return Math.round(Math.min(2.0, Math.max(0.5, n)) * 100) / 100;
}

export function scaleDuration(seconds, intensity = 1.0, minSec = 0.2, maxSec = 30.0) {
  const base = Number(seconds);
  if (!Number.isFinite(base)) return minSec;
  const scaled = base * clampIntensity(intensity);
  return Math.round(Math.min(maxSec, Math.max(minSec, scaled)) * 100) / 100;
}

// ---------- Chaos Meter / Goal Bomb State Machine ----------

export function normalizeMeterConfig(raw = {}) {
  const cfg = raw && typeof raw === "object" ? raw : {};
  const metricIds = new Set(METER_METRICS.map((m) => m.id));
  const payloadIds = new Set(GOAL_BOMB_PAYLOADS.map((p) => p.id));
  const metric = metricIds.has(cfg.metric) ? cfg.metric : DEFAULT_METER_CONFIG.metric;
  const rawTarget = Math.floor(Number(cfg.target));
  const target = Number.isFinite(rawTarget) && rawTarget >= 1 ? Math.min(100000, rawTarget) : DEFAULT_METER_CONFIG.target;
  const payloadId = payloadIds.has(cfg.payloadId) ? cfg.payloadId : DEFAULT_METER_CONFIG.payloadId;
  const screenRaw = String(cfg.screen || "primary").trim().toLowerCase();
  const screen = screenRaw === "all" || screenRaw === "primary" || /^\d+$/.test(screenRaw) ? screenRaw : "primary";
  const cooldownSec = Math.max(1, Math.min(60, Math.floor(Number(cfg.cooldownSec) || DEFAULT_METER_CONFIG.cooldownSec)));
  return { metric, target, payloadId, screen, cooldownSec };
}

export function createMeterState(rawConfig = DEFAULT_METER_CONFIG) {
  const cfg = normalizeMeterConfig(rawConfig);
  return {
    current: 0,
    target: cfg.target,
    status: "filling", // filling | armed | blasting | cooldown
    bombsFired: 0,
    lastContributor: "",
    lastDelta: 0,
  };
}

export function advanceMeter(state, delta, contributor = "", rawConfig = DEFAULT_METER_CONFIG) {
  const cfg = normalizeMeterConfig(rawConfig);
  const prev = state || createMeterState(cfg);
  const add = Math.max(0, Math.floor(Number(delta) || 0));
  if (add === 0 || prev.status === "blasting" || prev.status === "cooldown") {
    return { state: prev, triggered: false, armedJustNow: false };
  }
  const target = Math.max(1, cfg.target);
  const nextCurrent = prev.current + add;
  const pct = nextCurrent / target;
  if (nextCurrent >= target) {
    return {
      state: {
        ...prev,
        current: target,
        target,
        status: "blasting",
        bombsFired: (prev.bombsFired || 0) + 1,
        lastContributor: contributor || prev.lastContributor || "Chat",
        lastDelta: add,
      },
      triggered: true,
      armedJustNow: false,
    };
  }
  const nextStatus = pct >= 0.85 ? "armed" : "filling";
  return {
    state: {
      ...prev,
      current: nextCurrent,
      target,
      status: nextStatus,
      lastContributor: contributor || prev.lastContributor || "",
      lastDelta: add,
    },
    triggered: false,
    armedJustNow: prev.status !== "armed" && nextStatus === "armed",
  };
}

export function resetMeter(state, rawConfig = DEFAULT_METER_CONFIG, { keepBombs = true } = {}) {
  const cfg = normalizeMeterConfig(rawConfig);
  return {
    current: 0,
    target: cfg.target,
    status: "filling",
    bombsFired: keepBombs ? Math.max(0, Math.floor(Number(state?.bombsFired) || 0)) : 0,
    lastContributor: "",
    lastDelta: 0,
  };
}

export function getGoalBombPayload(payloadId) {
  return GOAL_BOMB_PAYLOADS.find((p) => p.id === payloadId) || GOAL_BOMB_PAYLOADS[0];
}

// ---------- Web Audio API Synth Soundboard (Zero external files needed) ----------

let audioCtx = null;
function getAudioCtx() {
  if (typeof window === "undefined") return null;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  if (!audioCtx) audioCtx = new Ctx();
  if (audioCtx.state === "suspended") {
    void audioCtx.resume().catch(() => {});
  }
  return audioCtx;
}

export function playStinger(id, volume = 0.65) {
  const ctx = getAudioCtx();
  if (!ctx) return false;
  const vol = Math.min(1, Math.max(0, Number(volume) || 0.65));
  if (vol <= 0) return true;
  const now = ctx.currentTime;
  const master = ctx.createGain();
  master.gain.setValueAtTime(vol * 0.45, now);
  master.connect(ctx.destination);

  const tone = (type, f0, f1, start, dur, gainPeak = 0.7) => {
    const osc = ctx.createOscillator();
    const g = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(f0, now + start);
    if (f1 !== f0) osc.frequency.exponentialRampToValueAtTime(Math.max(20, f1), now + start + dur);
    g.gain.setValueAtTime(0.0001, now + start);
    g.gain.linearRampToValueAtTime(gainPeak, now + start + 0.015);
    g.gain.exponentialRampToValueAtTime(0.0001, now + start + dur);
    osc.connect(g);
    g.connect(master);
    osc.start(now + start);
    osc.stop(now + start + dur + 0.03);
  };

  switch (id) {
    case "airhorn":
      for (const t of [0, 0.14, 0.28]) {
        tone("sawtooth", 440, 445, t, t === 0.28 ? 0.55 : 0.11, 0.42);
        tone("sawtooth", 554, 558, t, t === 0.28 ? 0.55 : 0.11, 0.36);
        tone("square", 659, 662, t, t === 0.28 ? 0.55 : 0.11, 0.22);
      }
      break;
    case "vine-boom":
      tone("sine", 145, 34, 0, 0.65, 1.0);
      tone("triangle", 95, 28, 0, 0.45, 0.7);
      break;
    case "sad-trombone":
      tone("sawtooth", 311, 305, 0, 0.26, 0.42);
      tone("sawtooth", 293, 287, 0.28, 0.26, 0.42);
      tone("sawtooth", 277, 271, 0.56, 0.26, 0.42);
      tone("sawtooth", 261, 225, 0.84, 0.65, 0.46);
      break;
    case "victory":
      tone("triangle", 523.25, 523.25, 0, 0.14, 0.5);
      tone("triangle", 659.25, 659.25, 0.13, 0.14, 0.5);
      tone("triangle", 783.99, 783.99, 0.26, 0.14, 0.55);
      tone("triangle", 1046.5, 1046.5, 0.39, 0.45, 0.65);
      break;
    case "glitch-zap":
      tone("sawtooth", 1400, 120, 0, 0.12, 0.5);
      tone("square", 260, 980, 0.1, 0.1, 0.45);
      tone("sawtooth", 1800, 90, 0.19, 0.18, 0.45);
      break;
    case "alarm":
      tone("sawtooth", 660, 980, 0, 0.22, 0.45);
      tone("sawtooth", 980, 660, 0.22, 0.22, 0.45);
      tone("sawtooth", 660, 980, 0.44, 0.24, 0.45);
      break;
    default:
      tone("sine", 660, 880, 0, 0.18, 0.5);
  }
  return true;
}
