// Next 的 output: "standalone" 只生成 server.js，不会自动把浏览器要用的
// .next/static 和 public 放进 standalone 目录。
// 如果直接用 `next start` 或只启动 standalone/server.js，
// HTML 能出来但 CSS/JS 404，页面就会变成无样式白页。
// 这个脚本在每次 build 后补齐静态资源，让 `pnpm start` 可以直接用 standalone 服。
import { cpSync, existsSync } from "node:fs";
import { join } from "node:path";

const root = process.cwd();
const standalone = join(root, ".next", "standalone");

if (!existsSync(standalone)) {
  console.log("[standalone] 未生成 .next/standalone，跳过静态资源复制");
  process.exit(0);
}

for (const [from, to] of [
  [join(root, ".next", "static"), join(standalone, ".next", "static")],
  [join(root, "public"), join(standalone, "public")],
]) {
  if (!existsSync(from)) continue;
  cpSync(from, to, { recursive: true, force: true });
  console.log(`[standalone] ${from} -> ${to}`);
}
