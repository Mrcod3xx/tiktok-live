import { describe, expect, it } from "@effect/vitest";
import type { LiveEvent } from "@tiklive/contracts";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { HistoryStore, layerFile, layerMemory } from "./HistoryStore.ts";

const user = (id: string, name: string) => ({
  userId: id,
  uniqueId: name.toLowerCase(),
  nickname: name,
  profilePictureUrl: "",
});

const chat = (comment: string, ts = 1_700_000_000_000, u = user("1", "Alex")): LiveEvent => ({
  type: "chat",
  timestamp: ts,
  msgId: `m-${ts}`,
  user: u,
  comment,
  emotes: [],
});

const gift = (
  giftName: string,
  repeatCount: number,
  diamondCount: number,
  ts = 1_700_000_001_000,
  streaking = false,
  u = user("2", "Mochi"),
): LiveEvent => ({
  type: "gift",
  timestamp: ts,
  msgId: `g-${ts}`,
  user: u,
  giftId: 5655,
  giftName,
  giftImageUrl: "",
  diamondCount,
  repeatCount,
  totalDiamonds: diamondCount * repeatCount,
  streaking,
  groupId: "0",
});

describe("HistoryStore", () => {
  it.effect("groups chat and finished gifts per roomId, ignores streaking gifts & demo user", () =>
    Effect.gen(function* () {
      const store = yield* HistoryStore;
      // Demo user must never be recorded
      yield* store.record("demo", chat("fake demo chat"), "room-demo");
      expect(yield* store.list("demo")).toEqual([]);

      // Stream 1
      yield* store.record("g0riee", chat("hello stream 1", 1000), "111");
      yield* store.record("g0riee", gift("Rose", 3, 1, 2000, true), "111"); // streaking -> ignored
      yield* store.record("g0riee", gift("Rose", 5, 1, 3000, false), "111");
      yield* store.record("g0riee", gift("Doughnut", 2, 30, 4000, false, user("3", "Kai")), "111");

      // Stream 2 (newer)
      yield* store.record("g0riee", chat("welcome to stream 2", 9000), "222");

      const list = yield* store.list("g0riee");
      expect(list.map((s) => s.id)).toEqual(["room-222", "room-111"]);
      expect(list[1].stats.chats).toBe(1);
      expect(list[1].stats.gifts).toBe(2);
      expect(list[1].stats.giftUnits).toBe(7);
      expect(list[1].stats.coins).toBe(65);
      expect(list[1].topGifters[0].nickname).toBe("Kai");
      expect(list[1].topGifters[0].coins).toBe(60);

      const full = yield* store.get("g0riee", "room-111");
      expect(Option.isSome(full)).toBe(true);
      if (Option.isSome(full)) {
        expect(full.value.chats).toHaveLength(1);
        expect(full.value.chats[0].comment).toBe("hello stream 1");
        expect(full.value.gifts).toHaveLength(2);
      }

      const deleted = yield* store.remove("g0riee", "room-222");
      expect(deleted).toBe(true);
      expect((yield* store.list("g0riee")).map((s) => s.id)).toEqual(["room-111"]);
    }).pipe(Effect.provide(layerMemory)),
  );

  it.effect("persists streams to disk and reloads them cleanly across restarts", () =>
    Effect.gen(function* () {
      const dir = yield* Effect.promise(() => mkdtemp(join(tmpdir(), "tiklive-hist-")));
      try {
        yield* Effect.gen(function* () {
          const store = yield* HistoryStore;
          yield* store.record("g0riee", chat("saved to disk!", 5000), "999");
          yield* store.record("g0riee", gift("Galaxy", 1, 1000, 6000, false), "999");
          yield* store.flush;
        }).pipe(Effect.provide(layerFile(dir)));

        // Reload in a brand new store instance pointing to the same dataDir
        yield* Effect.gen(function* () {
          const store = yield* HistoryStore;
          const sessions = yield* store.list("g0riee");
          expect(sessions).toHaveLength(1);
          expect(sessions[0].id).toBe("room-999");
          expect(sessions[0].stats.coins).toBe(1000);
          const full = yield* store.get("g0riee", "room-999");
          expect(Option.isSome(full)).toBe(true);
          if (Option.isSome(full)) {
            expect(full.value.chats[0].comment).toBe("saved to disk!");
            expect(full.value.gifts[0].giftName).toBe("Galaxy");
          }
          const cleared = yield* store.clear("g0riee");
          expect(cleared).toBe(1);
          expect(yield* store.list("g0riee")).toEqual([]);
        }).pipe(Effect.provide(layerFile(dir)));
      } finally {
        yield* Effect.promise(() => rm(dir, { recursive: true, force: true }));
      }
    }),
  );
});
