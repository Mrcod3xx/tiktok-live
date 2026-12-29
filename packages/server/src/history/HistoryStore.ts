/**
 * Per-stream Chat & Gift History store.
 *
 * Automatically groups live events into stream sessions (keyed by TikTok roomId when live,
 * or a rolling session window when offline/simulated) and persists each stream to
 * `<dataDir>/history/<username>/<sessionId>.json`.
 *
 * Skips synthetic "demo" sessions so preview traffic never pollutes real stream history.
 */
import { type LiveEvent, Username } from "@tiklive/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import { mkdir, readdir, readFile, rename, unlink, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";

export const MAX_HISTORY_CHATS = 5_000;
export const MAX_HISTORY_GIFTS = 5_000;
const OFFLINE_SESSION_GAP_MS = 30 * 60 * 1000; // 30 minutes
const FLUSH_INTERVAL_MS = 1_500;
const SAFE_SESSION_ID = /^[a-zA-Z0-9._-]{1,120}$/;

export interface HistoryChatEntry {
  readonly id: string;
  readonly timestamp: number;
  readonly userId: string;
  readonly uniqueId: string;
  readonly nickname: string;
  readonly profilePictureUrl: string;
  readonly isModerator?: boolean;
  readonly isSubscriber?: boolean;
  readonly comment: string;
}

export interface HistoryGiftEntry {
  readonly id: string;
  readonly timestamp: number;
  readonly userId: string;
  readonly uniqueId: string;
  readonly nickname: string;
  readonly profilePictureUrl: string;
  readonly giftId: number;
  readonly giftName: string;
  readonly giftImageUrl: string;
  readonly diamondCount: number;
  readonly repeatCount: number;
  readonly totalDiamonds: number;
}

export interface HistoryTopGifter {
  readonly userId: string;
  readonly uniqueId: string;
  readonly nickname: string;
  readonly profilePictureUrl: string;
  readonly coins: number;
  readonly gifts: number;
}

export interface HistoryStats {
  chats: number;
  gifts: number;
  giftUnits: number;
  coins: number;
  likes: number;
  follows: number;
  shares: number;
  subscribes: number;
  peakViewers: number;
}

export interface StreamHistorySummary {
  readonly id: string;
  readonly username: string;
  readonly roomId?: string;
  readonly startedAt: number;
  readonly lastEventAt: number;
  readonly stats: HistoryStats;
  readonly chatCount: number;
  readonly giftCount: number;
  readonly topGifters: ReadonlyArray<HistoryTopGifter>;
}

export interface StreamHistoryRecord extends StreamHistorySummary {
  readonly chats: ReadonlyArray<HistoryChatEntry>;
  readonly gifts: ReadonlyArray<HistoryGiftEntry>;
}

interface MutableStreamRecord {
  id: string;
  username: string;
  roomId?: string;
  startedAt: number;
  lastEventAt: number;
  stats: HistoryStats;
  gifterMap: Map<string, { userId: string; uniqueId: string; nickname: string; profilePictureUrl: string; coins: number; gifts: number }>;
  chats: Array<HistoryChatEntry>;
  gifts: Array<HistoryGiftEntry>;
  dirty: boolean;
}

export class HistoryStore extends Context.Service<
  HistoryStore,
  {
    /** Records an incoming event into the streamer's active stream history. Never fails. */
    readonly record: (username: string, event: LiveEvent, roomId?: string) => Effect.Effect<void>;
    /** Lists saved stream summaries for a streamer, newest first. */
    readonly list: (username: string) => Effect.Effect<ReadonlyArray<StreamHistorySummary>>;
    /** Loads one full stream record (chats + gifts + topGifters). */
    readonly get: (username: string, sessionId: string) => Effect.Effect<Option.Option<StreamHistoryRecord>>;
    /** Deletes a single saved stream session. Returns true if deleted. */
    readonly remove: (username: string, sessionId: string) => Effect.Effect<boolean>;
    /** Clears all saved stream history for a streamer. Returns count removed. */
    readonly clear: (username: string) => Effect.Effect<number>;
    /** Flushes any pending dirty records to disk immediately. */
    readonly flush: Effect.Effect<void>;
  }
>()("@tiklive/server/HistoryStore") {}

const safeIdPart = (raw: string) => raw.replace(/[^a-zA-Z0-9._-]/g, "_").slice(0, 80);

const formatSessionStamp = (ms: number) => {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}_${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}`;
};

const computeTopGifters = (
  map: MutableStreamRecord["gifterMap"],
): ReadonlyArray<HistoryTopGifter> =>
  [...map.values()]
    .sort((a, b) => b.coins - a.coins || b.gifts - a.gifts)
    .slice(0, 20)
    .map((g) => ({ ...g }));

const toSummary = (rec: MutableStreamRecord): StreamHistorySummary => ({
  id: rec.id,
  username: rec.username,
  ...(rec.roomId ? { roomId: rec.roomId } : {}),
  startedAt: rec.startedAt,
  lastEventAt: rec.lastEventAt,
  stats: { ...rec.stats },
  chatCount: rec.chats.length,
  giftCount: rec.gifts.length,
  topGifters: computeTopGifters(rec.gifterMap).slice(0, 5),
});

const toFullRecord = (rec: MutableStreamRecord): StreamHistoryRecord => ({
  id: rec.id,
  username: rec.username,
  ...(rec.roomId ? { roomId: rec.roomId } : {}),
  startedAt: rec.startedAt,
  lastEventAt: rec.lastEventAt,
  stats: { ...rec.stats },
  chatCount: rec.chats.length,
  giftCount: rec.gifts.length,
  topGifters: computeTopGifters(rec.gifterMap),
  chats: [...rec.chats],
  gifts: [...rec.gifts],
});

const fromSerialized = (raw: unknown): MutableStreamRecord | null => {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const id = typeof obj.id === "string" ? obj.id : "";
  const username = typeof obj.username === "string" ? obj.username : "";
  if (!id || !SAFE_SESSION_ID.test(id) || !username) return null;
  const startedAt = Number(obj.startedAt) || Date.now();
  const lastEventAt = Number(obj.lastEventAt) || startedAt;
  const rawStats = (obj.stats && typeof obj.stats === "object" ? obj.stats : {}) as Record<string, unknown>;
  const stats: HistoryStats = {
    chats: Number(rawStats.chats) || 0,
    gifts: Number(rawStats.gifts) || 0,
    giftUnits: Number(rawStats.giftUnits) || 0,
    coins: Number(rawStats.coins) || 0,
    likes: Number(rawStats.likes) || 0,
    follows: Number(rawStats.follows) || 0,
    shares: Number(rawStats.shares) || 0,
    subscribes: Number(rawStats.subscribes) || 0,
    peakViewers: Number(rawStats.peakViewers) || 0,
  };
  const chats = Array.isArray(obj.chats) ? (obj.chats as Array<HistoryChatEntry>) : [];
  const gifts = Array.isArray(obj.gifts) ? (obj.gifts as Array<HistoryGiftEntry>) : [];
  const gifterMap: MutableStreamRecord["gifterMap"] = new Map();
  if (Array.isArray(obj.topGifters)) {
    for (const g of obj.topGifters as Array<HistoryTopGifter>) {
      if (!g || !g.uniqueId && !g.userId) continue;
      const key = g.userId && g.userId !== "0" ? g.userId : g.uniqueId.toLowerCase();
      gifterMap.set(key, {
        userId: String(g.userId || "0"),
        uniqueId: String(g.uniqueId || ""),
        nickname: String(g.nickname || g.uniqueId || "Viewer"),
        profilePictureUrl: String(g.profilePictureUrl || ""),
        coins: Number(g.coins) || 0,
        gifts: Number(g.gifts) || 0,
      });
    }
  } else {
    for (const g of gifts) {
      const key = g.userId && g.userId !== "0" ? g.userId : g.uniqueId.toLowerCase();
      const prev = gifterMap.get(key);
      if (prev) {
        prev.coins += Number(g.totalDiamonds) || 0;
        prev.gifts += Number(g.repeatCount) || 1;
      } else {
        gifterMap.set(key, {
          userId: g.userId,
          uniqueId: g.uniqueId,
          nickname: g.nickname,
          profilePictureUrl: g.profilePictureUrl,
          coins: Number(g.totalDiamonds) || 0,
          gifts: Number(g.repeatCount) || 1,
        });
      }
    }
  }
  return {
    id,
    username,
    ...(typeof obj.roomId === "string" && obj.roomId ? { roomId: obj.roomId } : {}),
    startedAt,
    lastEventAt,
    stats,
    gifterMap,
    chats,
    gifts,
    dirty: false,
  };
};

async function writeFileAtomic(file: string, contents: string): Promise<void> {
  await mkdir(dirname(file), { recursive: true });
  const tmp = `${file}.tmp-${process.pid}-${Math.random().toString(36).slice(2, 8)}`;
  await writeFile(tmp, contents, "utf8");
  await rename(tmp, file);
}

const makeHistoryStore = (dataDir?: string) =>
  Effect.gen(function* () {
    // username -> Map<sessionId, MutableStreamRecord>
    const byUser = new Map<string, Map<string, MutableStreamRecord>>();
    const loadedUsers = new Set<string>();
    const activeOfflineId = new Map<string, string>();
    let seq = 0;

    const dirForUser = (username: string) => (dataDir ? join(dataDir, "history", username) : undefined);
    const fileFor = (username: string, sessionId: string) =>
      dataDir ? join(dataDir, "history", username, `${sessionId}.json`) : undefined;

    const ensureLoaded = (username: string): Effect.Effect<Map<string, MutableStreamRecord>> =>
      Effect.gen(function* () {
        let map = byUser.get(username);
        if (!map) {
          map = new Map();
          byUser.set(username, map);
        }
        if (loadedUsers.has(username) || !dataDir || !Schema.is(Username)(username)) {
          loadedUsers.add(username);
          return map;
        }
        loadedUsers.add(username);
        const dir = dirForUser(username)!;
        const files = yield* Effect.tryPromise({
          try: () => readdir(dir),
          catch: () => [] as string[],
        }).pipe(Effect.catch(() => Effect.succeed([] as string[])));

        for (const name of files) {
          if (!name.endsWith(".json")) continue;
          const file = join(dir, name);
          const raw = yield* Effect.tryPromise({
            try: async () => JSON.parse(await readFile(file, "utf8")) as unknown,
            catch: () => null,
          }).pipe(Effect.catch(() => Effect.succeed(null)));
          const parsed = fromSerialized(raw);
          if (parsed && !map.has(parsed.id)) {
            map.set(parsed.id, parsed);
          }
        }
        return map;
      });

    const saveRecord = (rec: MutableStreamRecord): Effect.Effect<void> => {
      if (!dataDir || !Schema.is(Username)(rec.username)) {
        rec.dirty = false;
        return Effect.void;
      }
      const file = fileFor(rec.username, rec.id)!;
      const payload = JSON.stringify(toFullRecord(rec));
      rec.dirty = false;
      return Effect.tryPromise({
        try: () => writeFileAtomic(file, payload),
        catch: (cause) => cause,
      }).pipe(
        Effect.catch((cause) => {
          rec.dirty = true;
          return Effect.logWarning(`Could not save stream history ${file}`, cause);
        }),
      );
    };

    const flush = Effect.gen(function* () {
      for (const map of byUser.values()) {
        for (const rec of map.values()) {
          if (rec.dirty) yield* saveRecord(rec);
        }
      }
    });

    // Periodic flush for busy live streams + final flush on server shutdown
    if (dataDir) {
      yield* flush.pipe(Effect.delay(`${FLUSH_INTERVAL_MS} millis`), Effect.forever, Effect.forkScoped);
      yield* Effect.addFinalizer(() => flush);
    }

    const resolveSession = (
      map: Map<string, MutableStreamRecord>,
      username: string,
      now: number,
      roomId?: string,
    ): MutableStreamRecord => {
      const cleanRoom = roomId ? safeIdPart(roomId) : "";
      if (cleanRoom) {
        const id = `room-${cleanRoom}`;
        let rec = map.get(id);
        if (!rec) {
          rec = {
            id,
            username,
            roomId: cleanRoom,
            startedAt: now,
            lastEventAt: now,
            stats: { chats: 0, gifts: 0, giftUnits: 0, coins: 0, likes: 0, follows: 0, shares: 0, subscribes: 0, peakViewers: 0 },
            gifterMap: new Map(),
            chats: [],
            gifts: [],
            dirty: true,
          };
          map.set(id, rec);
        }
        return rec;
      }

      // Offline / simulated events: reuse recent non-room session if within gap window
      const prevId = activeOfflineId.get(username);
      if (prevId) {
        const existing = map.get(prevId);
        if (existing && now - existing.lastEventAt <= OFFLINE_SESSION_GAP_MS) {
          return existing;
        }
      }
      // Also check if the newest saved non-room session on disk is within the gap window
      let latestOffline: MutableStreamRecord | undefined;
      for (const rec of map.values()) {
        if (!rec.roomId && now - rec.lastEventAt <= OFFLINE_SESSION_GAP_MS) {
          if (!latestOffline || rec.lastEventAt > latestOffline.lastEventAt) latestOffline = rec;
        }
      }
      if (latestOffline) {
        activeOfflineId.set(username, latestOffline.id);
        return latestOffline;
      }

      let id = `session-${formatSessionStamp(now)}`;
      while (map.has(id)) id = `session-${formatSessionStamp(now)}-${++seq}`;
      const created: MutableStreamRecord = {
        id,
        username,
        startedAt: now,
        lastEventAt: now,
        stats: { chats: 0, gifts: 0, giftUnits: 0, coins: 0, likes: 0, follows: 0, shares: 0, subscribes: 0, peakViewers: 0 },
        gifterMap: new Map(),
        chats: [],
        gifts: [],
        dirty: true,
      };
      map.set(id, created);
      activeOfflineId.set(username, id);
      return created;
    };

    const record = (username: string, event: LiveEvent, roomId?: string): Effect.Effect<void> =>
      Effect.gen(function* () {
        const normUser = username.toLowerCase();
        if (!normUser || normUser === "demo") return;
        // Ignore streaming gift intermediates and delete/goal noise that don't start a stream
        if (event.type === "gift" && event.streaking) return;
        const interesting =
          event.type === "chat" ||
          event.type === "gift" ||
          event.type === "like" ||
          event.type === "follow" ||
          event.type === "share" ||
          event.type === "subscribe" ||
          event.type === "viewers";
        if (!interesting) return;

        const map = yield* ensureLoaded(normUser);
        // Don't create a brand-new empty session solely from a viewer-count tick
        if (event.type === "viewers" && !roomId && !activeOfflineId.has(normUser)) return;

        const ts = Number(event.timestamp) || Date.now();
        const rec = resolveSession(map, normUser, ts, roomId);
        rec.lastEventAt = Math.max(rec.lastEventAt, ts);

        switch (event.type) {
          case "chat": {
            rec.stats.chats += 1;
            rec.chats.push({
              id: event.msgId || `c-${ts}-${++seq}`,
              timestamp: ts,
              userId: event.user.userId,
              uniqueId: event.user.uniqueId,
              nickname: event.user.nickname || event.user.uniqueId,
              profilePictureUrl: event.user.profilePictureUrl || "",
              ...(event.user.isModerator ? { isModerator: true } : {}),
              ...(event.user.isSubscriber ? { isSubscriber: true } : {}),
              comment: event.comment,
            });
            if (rec.chats.length > MAX_HISTORY_CHATS) {
              rec.chats.splice(0, rec.chats.length - MAX_HISTORY_CHATS);
            }
            rec.dirty = true;
            break;
          }
          case "gift": {
            const units = Math.max(1, Number(event.repeatCount) || 1);
            const total = Math.max(0, Number(event.totalDiamonds) || (Number(event.diamondCount) || 0) * units);
            rec.stats.gifts += 1;
            rec.stats.giftUnits += units;
            rec.stats.coins += total;
            rec.gifts.push({
              id: event.msgId || `g-${ts}-${++seq}`,
              timestamp: ts,
              userId: event.user.userId,
              uniqueId: event.user.uniqueId,
              nickname: event.user.nickname || event.user.uniqueId,
              profilePictureUrl: event.user.profilePictureUrl || "",
              giftId: event.giftId,
              giftName: event.giftName,
              giftImageUrl: event.giftImageUrl || "",
              diamondCount: event.diamondCount,
              repeatCount: units,
              totalDiamonds: total,
            });
            if (rec.gifts.length > MAX_HISTORY_GIFTS) {
              rec.gifts.splice(0, rec.gifts.length - MAX_HISTORY_GIFTS);
            }
            const gKey =
              event.user.userId && event.user.userId !== "0"
                ? event.user.userId
                : event.user.uniqueId.toLowerCase();
            const prev = rec.gifterMap.get(gKey);
            if (prev) {
              prev.coins += total;
              prev.gifts += units;
              if (event.user.nickname) prev.nickname = event.user.nickname;
              if (event.user.profilePictureUrl) prev.profilePictureUrl = event.user.profilePictureUrl;
            } else {
              rec.gifterMap.set(gKey, {
                userId: event.user.userId,
                uniqueId: event.user.uniqueId,
                nickname: event.user.nickname || event.user.uniqueId,
                profilePictureUrl: event.user.profilePictureUrl || "",
                coins: total,
                gifts: units,
              });
            }
            rec.dirty = true;
            break;
          }
          case "like":
            rec.stats.likes += Math.max(1, Number(event.likeCount) || 1);
            rec.dirty = true;
            break;
          case "follow":
            rec.stats.follows += 1;
            rec.dirty = true;
            break;
          case "share":
            rec.stats.shares += 1;
            rec.dirty = true;
            break;
          case "subscribe":
            rec.stats.subscribes += 1;
            rec.dirty = true;
            break;
          case "viewers": {
            const count = Number(event.viewerCount) || 0;
            if (count > rec.stats.peakViewers) {
              rec.stats.peakViewers = count;
              rec.dirty = true;
            }
            break;
          }
        }
      });

    const list = (username: string): Effect.Effect<ReadonlyArray<StreamHistorySummary>> =>
      Effect.gen(function* () {
        const normUser = username.toLowerCase();
        const map = yield* ensureLoaded(normUser);
        return [...map.values()]
          .sort((a, b) => b.startedAt - a.startedAt || b.lastEventAt - a.lastEventAt)
          .map(toSummary);
      });

    const get = (username: string, sessionId: string): Effect.Effect<Option.Option<StreamHistoryRecord>> =>
      Effect.gen(function* () {
        if (!SAFE_SESSION_ID.test(sessionId)) return Option.none();
        const normUser = username.toLowerCase();
        const map = yield* ensureLoaded(normUser);
        const rec = map.get(sessionId);
        return rec ? Option.some(toFullRecord(rec)) : Option.none();
      });

    const remove = (username: string, sessionId: string): Effect.Effect<boolean> =>
      Effect.gen(function* () {
        if (!SAFE_SESSION_ID.test(sessionId)) return false;
        const normUser = username.toLowerCase();
        const map = yield* ensureLoaded(normUser);
        const existed = map.delete(sessionId);
        if (activeOfflineId.get(normUser) === sessionId) activeOfflineId.delete(normUser);
        if (dataDir && Schema.is(Username)(normUser)) {
          const file = fileFor(normUser, sessionId)!;
          yield* Effect.tryPromise({ try: () => unlink(file), catch: () => undefined }).pipe(
            Effect.catch(() => Effect.void),
          );
        }
        return existed;
      });

    const clear = (username: string): Effect.Effect<number> =>
      Effect.gen(function* () {
        const normUser = username.toLowerCase();
        const map = yield* ensureLoaded(normUser);
        const ids = [...map.keys()];
        map.clear();
        activeOfflineId.delete(normUser);
        if (dataDir && Schema.is(Username)(normUser)) {
          for (const id of ids) {
            const file = fileFor(normUser, id)!;
            yield* Effect.tryPromise({ try: () => unlink(file), catch: () => undefined }).pipe(
              Effect.catch(() => Effect.void),
            );
          }
        }
        return ids.length;
      });

    return HistoryStore.of({ record, list, get, remove, clear, flush });
  });

export const layerMemory: Layer.Layer<HistoryStore> = Layer.effect(HistoryStore, makeHistoryStore());
export const layerFile = (dir: string): Layer.Layer<HistoryStore> =>
  Layer.effect(HistoryStore, makeHistoryStore(dir));
