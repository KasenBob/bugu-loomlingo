/**
 * 站内跳转路径校验（纯函数，便于单测）
 *
 * 位置：登录页读取 ?next= 时调用，阻止开放重定向。
 * 输入：raw（URL 查询参数里的 next）、origin（当前站点 origin，默认本地占位值）。
 * 输出：安全的站内路径；任何可疑输入统一返回 "/"。
 * 依赖：无（只用标准 URL 解析）。
 *
 * 为什么不能只判断 startsWith("/")：
 * - "//evil.com" 会被浏览器当作协议相对 URL；
 * - "/\\evil.com"、"/%5Cevil.com" 可能被浏览器规整成 "//evil.com"；
 * - 控制字符（如换行）可用于截断/绕过字符串检查；
 * - "/.."、"/../admin" 或编码后的点段会穿越到非预期路径。
 * 因此这里同时做“原始串检查 + 解码后检查 + URL origin 校验”，任何一步失败都回落 "/"。
 */
const FALLBACK_PATH = "/";

function hasUnsafeChar(value: string): boolean {
  // 反斜杠与 ASCII 控制字符（含 \0、\t、\n、\r、DEL）。
  return /[\\\u0000-\u001f\u007f]/.test(value);
}

function hasDotSegment(pathname: string): boolean {
  return pathname.split("/").some((segment) => segment === "." || segment === "..");
}

/**
 * 从 URL 查询参数中提取并校验 next。
 * 只接受“以单个 / 开头”的相对路径；不接收 http(s) 绝对地址、协议相对地址或编码绕过。
 */
export function safeNextPath(
  raw: string | null | undefined,
  origin = "http://localhost",
): string {
  if (!raw || typeof raw !== "string") return FALLBACK_PATH;
  if (!raw.startsWith("/") || raw.startsWith("//")) return FALLBACK_PATH;
  if (hasUnsafeChar(raw)) return FALLBACK_PATH;

  let decodedRaw: string;
  let decodedPath: string;
  try {
    decodedRaw = decodeURIComponent(raw);
    decodedPath = decodeURIComponent(raw.split(/[?#]/, 1)[0]);
  } catch {
    // 非法百分号编码直接拒绝，避免不同浏览器/解析器对同一串给出不同解释。
    return FALLBACK_PATH;
  }
  if (hasUnsafeChar(decodedRaw)) return FALLBACK_PATH;
  if (decodedPath.startsWith("//") || hasDotSegment(decodedPath)) return FALLBACK_PATH;

  let url: URL;
  try {
    // 以站内 origin 为基准解析；若仍落到别的 origin 说明有协议相对/绝对地址混入。
    url = new URL(raw, origin);
  } catch {
    return FALLBACK_PATH;
  }
  if (url.origin !== origin) return FALLBACK_PATH;

  let normalizedPath: string;
  try {
    normalizedPath = decodeURIComponent(url.pathname);
  } catch {
    return FALLBACK_PATH;
  }
  if (
    hasUnsafeChar(normalizedPath) ||
    normalizedPath.startsWith("//") ||
    hasDotSegment(normalizedPath)
  ) {
    return FALLBACK_PATH;
  }
  // 不允许 next 指回登录/注册页：已登录时登录页 effect 会自动跳转，
  // 若 next 仍是 /login 或 /register 就会在两者之间来回 replace。
  if (
    normalizedPath === "/login" ||
    normalizedPath.startsWith("/login/") ||
    normalizedPath === "/register" ||
    normalizedPath.startsWith("/register/")
  ) {
    return FALLBACK_PATH;
  }
  return raw;
}
