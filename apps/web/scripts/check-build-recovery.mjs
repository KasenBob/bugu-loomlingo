/**
 * 最小可执行检查：验证构建失配识别与“只自动刷新一次”的保护逻辑。
 *
 * 运行：在 apps/web 下执行
 *   node --experimental-strip-types --no-warnings scripts/check-build-recovery.mjs
 *
 * 为什么用 node 而不是浏览器测试框架：这两个函数是纯逻辑，直接导入 src/lib/build-recovery.ts
 * 就能覆盖 ChunkLoadError/Server Action 文本识别、StrictMode 重复调用、TTL 窗口、隐私模式存储异常
 * 等边界，不需要启动 Next 服务，也不引入新依赖。
 */

import assert from "node:assert/strict";

import {
  STALE_BUILD_RELOAD_KEY,
  STALE_BUILD_RELOAD_TTL_MS,
  getSafeSessionStorage,
  isBuildMismatchError,
  shouldAutoReloadForStaleBuild,
} from "../src/lib/build-recovery.ts";

function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => {
      map.set(key, String(value));
    },
    dump: () => Object.fromEntries(map),
  };
}

// 1) 构建失配识别：常见 Next/browser 报错形态
assert.equal(
  isBuildMismatchError(Object.assign(new Error("Loading chunk 123 failed."), { name: "ChunkLoadError" })),
  true,
  "ChunkLoadError + Loading chunk 应识别",
);
assert.equal(
  isBuildMismatchError(
    new Error("Failed to find Server Action \"abc\". This request might be from an older or newer deployment."),
  ),
  true,
  "Failed to find Server Action / older or newer deployment 应识别",
);
assert.equal(
  isBuildMismatchError(new Error("Server Reference ID did not match")),
  true,
  "Server Reference ID did not match 应识别",
);
assert.equal(
  isBuildMismatchError({
    message: "load error",
    cause: { message: "Failed to fetch dynamically imported module: /_next/static/chunks/app.js" },
  }),
  true,
  "嵌套 cause 里的动态 chunk 加载失败应识别",
);
assert.equal(
  isBuildMismatchError(new TypeError("Cannot read properties of undefined (reading 'map')")),
  false,
  "普通运行时错误不应误判为构建失配",
);
assert.equal(isBuildMismatchError(null), false, "null 不应按构建失配处理");

// 2) 自动刷新保护：存储不可用/异常时不能自动刷新，避免死循环
assert.equal(shouldAutoReloadForStaleBuild(null, 1_000), false, "没有 sessionStorage 时应退化为手动刷新");
assert.equal(
  shouldAutoReloadForStaleBuild(
    {
      getItem: () => {
        throw new Error("SecurityError");
      },
      setItem: () => {},
    },
    1_000,
  ),
  false,
  "读取 sessionStorage 抛异常时不应自动刷新",
);
assert.equal(
  shouldAutoReloadForStaleBuild(
    {
      getItem: () => null,
      setItem: () => {
        throw new Error("QuotaExceededError");
      },
    },
    1_000,
  ),
  false,
  "写入标记失败时不应自动刷新",
);

// 3) 只自动刷新一次；TTL 过后允许再给一次机会
const storage = memoryStorage();
assert.equal(shouldAutoReloadForStaleBuild(storage, 1_000), true, "第一次失配应自动刷新");
assert.equal(storage.getItem(STALE_BUILD_RELOAD_KEY), "1000", "应记录刷新时间");
assert.equal(
  shouldAutoReloadForStaleBuild(storage, 1_000 + STALE_BUILD_RELOAD_TTL_MS - 1),
  false,
  "TTL 窗口内再次失配不应自动刷新",
);
assert.equal(
  shouldAutoReloadForStaleBuild(storage, 1_000 + STALE_BUILD_RELOAD_TTL_MS),
  true,
  "TTL 到期后可再次自动刷新一次",
);

// 4) 时钟回拨不应把旧的“刚刚刷过”误当成仍在保护窗口内
const rollback = memoryStorage({ [STALE_BUILD_RELOAD_KEY]: "100000" });
assert.equal(shouldAutoReloadForStaleBuild(rollback, 5_000), true, "时钟回拨时应允许自动恢复");
assert.equal(rollback.getItem(STALE_BUILD_RELOAD_KEY), "5000", "时钟回拨后应写入新的刷新时间");

// 5) 损坏的存储值应被覆盖为新时间戳
const corrupted = memoryStorage({ [STALE_BUILD_RELOAD_KEY]: "not-a-number" });
assert.equal(shouldAutoReloadForStaleBuild(corrupted, 2_000), true, "损坏标记不应阻塞首次刷新");
assert.equal(corrupted.getItem(STALE_BUILD_RELOAD_KEY), "2000");

// 6) Node/SSR 环境没有 window，安全读取应返回 null
assert.equal(getSafeSessionStorage(), null, "无 window 时 getSafeSessionStorage 应返回 null");

console.log("check-build-recovery: all assertions passed");
