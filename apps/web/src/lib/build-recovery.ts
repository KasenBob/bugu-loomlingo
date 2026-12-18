/**
 * 构建版本失配的检测与“只自动刷新一次”的状态工具
 *
 * 位置：被 app/error.tsx（Next.js 根级错误边界）使用。
 * 输入：任意 thrown value（Error、DOMException、DOMException 的 cause、字符串等）。
 * 输出：是否属于部署后旧客户端与新服务端资源不匹配的错误；以及本次是否应该自动刷新。
 * 依赖：无（纯函数；只读写传入的 Storage 接口，不直接碰 window）。
 * 阅读顺序：先看 BUILD_MISMATCH_PATTERNS 和 collectErrorText，再看 shouldAutoReloadForStaleBuild。
 *
 * 为什么单独拆出来：error.tsx 是客户端组件，出错路径很难在浏览器里稳定触发；
 * 把“怎么识别错误、怎么防止无限刷新”做成纯函数后，可以用 node 脚本直接回归测试
 * （scripts/check-build-recovery.mjs）。
 *
 * 学生容易踩的坑：
 * 1) 不要只看 error.message：ChunkLoadError 常把线索放在 error.name 或 error.cause；
 *    React/Next 也可能把错误包装成普通对象，所以要递归收集 name/message/cause。
 * 2) 不要在识别到失配后每次渲染都 reload()：刷新后如果页面仍是旧的，浏览器会反复刷新。
 *    用 sessionStorage 记下本次刷新时间，在一个短时间窗口内只允许自动刷新一次。
 * 3) sessionStorage 在隐私模式/被禁用时会抛异常。此时宁可显示“请刷新”按钮，
 *    也不能“读不到标记→自动刷新→又读不到标记”造成死循环。
 */

export const STALE_BUILD_RELOAD_KEY = "bugu:stale-build-reload-at";

/** 自动刷新保护窗口：服务端部署后旧页面只自动刷新一次，窗口内再次出错就交给用户手动刷新。 */
export const STALE_BUILD_RELOAD_TTL_MS = 30_000;

/**
 * 已知的构建失配特征（不区分大小写）。
 * 注意：`server action` 这一条覆盖了 Next 的
 * “Failed to find Server Action … older or newer deployment” 与
 * React Server Components 的 “Server Reference ID did not match” 等报错；
 * 单独的 “Loading chunk … failed” 和 `ChunkLoadError` 也在这里统一处理。
 */
const BUILD_MISMATCH_PATTERNS: readonly RegExp[] = [
  /chunkloaderror/i,
  /loading chunk/i,
  /loading css chunk/i,
  /failed to load chunk/i,
  /failed to find server action/i,
  /server reference id did not match/i,
  /older or newer deployment/i,
  /server action/i,
  /failed to fetch dynamically imported module/i,
  /error loading dynamically imported module/i,
  /importing a module script failed/i,
  /unable to preload css/i,
];

type StorageLike = Pick<Storage, "getItem" | "setItem">;

/**
 * 递归收集错误对象里的可读文本。
 *
 * 为什么限制深度并做 seen 去重：某些浏览器错误对象的 cause 可能形成循环引用，
 * 不设防会让错误处理本身抛出栈溢出，反而把用户卡死在报错页。
 */
function collectErrorText(error: unknown, depth = 0, seen = new Set<unknown>()): string {
  if (depth > 5 || error == null) return "";
  if (typeof error === "string") return error;
  if (typeof error !== "object") return String(error);
  if (seen.has(error)) return "";
  seen.add(error);

  const record = error as Record<string, unknown>;
  const parts: string[] = [];
  for (const key of ["name", "message", "digest", "reason"] as const) {
    const value = record[key];
    if (typeof value === "string" && value) parts.push(value);
  }
  if ("cause" in record) parts.push(collectErrorText(record.cause, depth + 1, seen));
  return parts.filter(Boolean).join("\n");
}

/** 判断错误是否由“部署后旧页面资源/Server Action 引用与当前服务端不一致”引起。 */
export function isBuildMismatchError(error: unknown): boolean {
  const text = collectErrorText(error);
  return text.length > 0 && BUILD_MISMATCH_PATTERNS.some((pattern) => pattern.test(text));
}

/**
 * 浏览器环境里安全获取 sessionStorage。
 * 隐私模式或安全策略禁用存储时会抛异常，这里返回 null 让调用方降级为手动刷新。
 */
export function getSafeSessionStorage(): StorageLike | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/**
 * 本次构建失配是否允许自动刷新；允许时写入当前时间戳作为“已尝试”标记。
 *
 * 返回 false 的情况有两种：
 * - 存储不可用：无法持久化标记，自动刷新可能死循环，交给页面上的刷新按钮；
 * - 30 秒内已经自动刷新过一次：说明刷新后依然失配，显示“页面已更新，请刷新”按钮。
 */
export function shouldAutoReloadForStaleBuild(
  storage: StorageLike | null,
  now = Date.now(),
): boolean {
  if (!storage) return false;
  try {
    const raw = storage.getItem(STALE_BUILD_RELOAD_KEY);
    const lastAttempt = raw ? Number(raw) : 0;
    // 时钟回拨时 elapsed 为负数，不能当作“刚刚刷过”，否则会一直挡住自动恢复。
    const elapsed = now - lastAttempt;
    if (Number.isFinite(lastAttempt) && lastAttempt > 0 && elapsed >= 0 && elapsed < STALE_BUILD_RELOAD_TTL_MS) {
      return false;
    }
    storage.setItem(STALE_BUILD_RELOAD_KEY, String(now));
    return true;
  } catch {
    // 写入失败同样不能返回 true，否则刷新后还会重新进入“第一次刷新”的分支。
    return false;
  }
}
