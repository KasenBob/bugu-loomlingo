// t117 P1 前端修复的最小可执行检查（不依赖浏览器/后端）。
// 运行：node --experimental-strip-types --no-warnings --test scripts/check-p1-frontend.test.mjs
// 说明：
// - safeNextPath / canUseProductWizard 是纯函数，直接 import TypeScript 源文件验证；
// - 页面/Provider 行为用源码契约断言防回退（Node 无法直接渲染 Next client component）。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { safeNextPath } from "../src/lib/navigation.ts";
import { canUseProductWizard } from "../src/lib/product-access.ts";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const read = (path) => readFileSync(resolve(root, path), "utf8");

test("safeNextPath 保留合法站内路径（含查询、hash、origin 校验）", () => {
  assert.equal(safeNextPath("/products", "http://localhost:3000"), "/products");
  assert.equal(
    safeNextPath("/products/p1?step=2&blocked=1", "http://localhost:3000"),
    "/products/p1?step=2&blocked=1",
  );
  assert.equal(safeNextPath("/my?tab=1#top", "https://app.example.com:8443"), "/my?tab=1#top");
  assert.equal(safeNextPath("/products/p1?x=1", "http://localhost:3000"), "/products/p1?x=1");
});

test("safeNextPath 拒绝外站/协议相对/反斜杠/控制字符/点段/登录回环", () => {
  const bad = [
    null,
    undefined,
    "",
    "products",
    "http://evil.com",
    "https://evil.com/products",
    // 浏览器把它们当协议相对或反斜杠路径，跳出本站。
    "//evil.com",
    "/\\evil.com",
    "/%5Cevil.com",
    "/%5cevil.com",
    "/products\\evil.com",
    "/products/%5c..%5cadmin",
    // 控制字符（原始与编码形式）。
    "/products\n",
    "/products\t",
    "/products%0a",
    "/products%00",
    // 规范化后跳出 /products 前缀。
    "/..",
    "/../admin",
    "/products/../admin",
    "/products/%2e%2e/admin",
    "/products%2f..%2fadmin",
    "/./products",
    // 指回登录/注册页会造成已登录自动跳转死循环。
    "/login",
    "/login?next=/products",
    "/login/foo",
    "/register",
    "/register/abc",
  ];
  for (const raw of bad) {
    assert.equal(safeNextPath(raw, "http://localhost:3000"), "/", `应拒绝: ${JSON.stringify(raw)}`);
  }
});

test("safeNextPath origin 校验兜底：解析结果 origin 必须与传入 origin 一致", () => {
  // 反斜杠/控制字符被规范化后，new URL 可能解析成外站 origin。
  assert.equal(safeNextPath("/\\evil.com", "http://localhost:3000"), "/");
  assert.equal(safeNextPath("/products", "http://localhost:3000"), "/products");
});

test("商品向导角色白名单：admin/labeler/user 允许，reviewer/null 拒绝", () => {
  assert.equal(canUseProductWizard("admin"), true);
  assert.equal(canUseProductWizard("labeler"), true);
  assert.equal(canUseProductWizard("user"), true);
  assert.equal(canUseProductWizard("reviewer"), false);
  assert.equal(canUseProductWizard(null), false);
  assert.equal(canUseProductWizard(undefined), false);
});

test("AuthProvider 监听 bugu:unauthorized 并清 token/user", () => {
  const source = read("src/components/auth-provider.tsx");
  const addAt = source.indexOf('addEventListener("bugu:unauthorized"');
  assert.ok(addAt >= 0, "缺少 addEventListener 监听");
  assert.match(source, /removeEventListener\("bugu:unauthorized"/);
  // 监听注册之前约 400 字符应能覆盖 handleUnauthorized 的清理逻辑。
  const handler = source.slice(Math.max(0, addAt - 400), addAt + 400);
  assert.match(handler, /setToken\(null\)/);
  assert.match(handler, /setUser\(null\)/);
});

test("登录页使用共享 safeNextPath，且已登录自动跳转要求 token 存在", () => {
  const source = read("src/app/login/page.tsx");
  assert.match(source, /import \{ safeNextPath \} from "@\/lib\/navigation"/);
  assert.match(source, /user && getToken\(\)/);
});

test("商品列表与六步向导接入角色守卫，避免未登录/reviewer 预拉数据", () => {
  for (const path of [
    "src/app/products/page.tsx",
    "src/app/products/[id]/page.tsx",
  ]) {
    const source = read(path);
    assert.match(source, /canUseProductWizard/);
    assert.match(source, /authLoading/);
  }
  const list = read("src/app/products/page.tsx");
  assert.match(list, /authLoading \|\| !user \|\| !canUseWizard/);
  const wizard = read("src/app/products/[id]/page.tsx");
  assert.match(wizard, /authLoading \|\| !user \|\| !canUseWizard/);
});

test("识别失败不再整页替换：保留编辑区并提供重试按钮", () => {
  const source = read("src/components/product-steps/recognize-attributes-step.tsx");
  assert.doesNotMatch(source, /if \(error \|\| !product\)/);
  assert.match(source, /if \(!product\)/);
  assert.match(source, /重试识别/);
  assert.match(source, /onClick=\{onRecognize\}/);
});
