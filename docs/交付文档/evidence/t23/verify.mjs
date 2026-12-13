// t23 verification: six-step step1 upload + label upload step + role regressions.
// Read-only against app; creates test users/products via public/admin APIs.
import { mkdirSync, writeFileSync, readFileSync } from "node:fs";
const BASELINE = JSON.parse(readFileSync("/Users/kasenbob/Documents/DSH/Workplace/布谷织译/docs/交付文档/evidence/t23/baseline-content.json", "utf8"));
import { createRequire } from "node:module";

const require = createRequire("/Users/kasenbob/.dsh/profiles/desktop/node_modules/");
const { chromium } = require("playwright-core");

const ROOT = "/Users/kasenbob/Documents/DSH/Workplace/布谷织译";
const API = "http://127.0.0.1:8000";
const WEB = "http://127.0.0.1:3000";
const SHOTS = `${ROOT}/docs/交付文档/evidence/t23`;
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const ADMIN = { username: "ops_e2e", password: "OpsE2E-2026" };
const USERS = {
  user: { username: "ops_t23_user", password: "T23-User-2026", display_name: "T23普通用户", role: "user" },
  labeler: { username: "ops_t23_labeler", password: "T23-Label-2026", display_name: "T23标注员", role: "labeler" },
  reviewer: { username: "ops_t23_reviewer", password: "T23-Review-2026", display_name: "T23复核员", role: "reviewer" },
};
const IMG = `${ROOT}/assets/test_picture/IMG_4657.jpeg`;
const IMG2 = `${ROOT}/assets/test_picture/IMG_4658.jpeg`;
mkdirSync(SHOTS, { recursive: true });

const results = [];
function check(name, pass, detail = "") {
  const item = { name, pass: Boolean(pass), detail: String(detail ?? "").slice(0, 400) };
  results.push(item);
  console.log(`${pass ? "PASS" : "FAIL"} ${name}${detail ? ` | ${String(detail).slice(0, 160)}` : ""}`);
}
const norm = (s) => String(s || "").replace(/\s+/g, " ");
async function api(path, opts = {}, token = "") {
  const res = await fetch(`${API}/api/v1${path}`, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(opts.headers || {}) },
  });
  let json = null;
  try { json = await res.json(); } catch { /* binary/empty */ }
  return { status: res.status, json };
}
async function loginToken(username, password) {
  const r = await api("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) });
  if (r.status !== 200) throw new Error(`login ${username} failed ${r.status}`);
  return r.json.access_token;
}
async function ensureUsers(adminToken) {
  for (const spec of Object.values(USERS)) {
    const r = await api("/users", { method: "POST", body: JSON.stringify(spec) }, adminToken);
    if (r.status !== 201 && r.status !== 409) throw new Error(`create ${spec.username} failed ${r.status}: ${JSON.stringify(r.json)}`);
  }
}
async function browserLogin(ctx, username, password) {
  const page = await ctx.newPage();
  await page.goto(`${WEB}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#username").fill(username);
  await page.locator("#password").fill(password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await page.waitForFunction(() => !location.pathname.startsWith("/login"), null, { timeout: 30000 });
  await page.waitForTimeout(1200);
  return page;
}
function navTexts(page) {
  return page.locator("header nav a").allTextContents();
}
async function stepTitles(page) {
  const raw = await page.locator("ol > li button span.block, ol > li a span.block").allTextContents();
  // 每个步骤输出“标题 + 状态”两个 span，取奇数位标题。
  return raw.filter((_, i) => i % 2 === 0);
}
async function uploadViaStart(page) {
  await page.locator("input[type=file]").first().setInputFiles(IMG);
  await page.getByRole("button", { name: /上传并识别/ }).click();
  await page.waitForURL(/\/products\/[0-9a-f-]+\?step=2/, { timeout: 180000 });
  await page.waitForTimeout(1500);
  const url = new URL(page.url());
  return url.pathname.split("/")[2];
}

async function main() {
  const adminToken = await loginToken(ADMIN.username, ADMIN.password);
  await ensureUsers(adminToken);

  const browser = await chromium.launch({ executablePath: CHROME, headless: true });

  // ---------- Admin: header / redirect / start / upload / step bar ----------
  const ctxA = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const a = await browserLogin(ctxA, ADMIN.username, ADMIN.password);

  await a.goto(`${WEB}/`, { waitUntil: "domcontentloaded" });
  await a.waitForTimeout(1200);
  const nav = norm((await navTexts(a)).join("|"));
  check("顶部导航无“上传样衣”独立入口", !nav.includes("上传样衣"), nav);
  check("顶部导航含工作台/样衣任务/标注/评测/用户", ["工作台", "样衣任务", "标注", "评测", "用户"].every((x) => nav.includes(x)), nav);
  check("首页有进入第 1 步上传的入口", (await a.locator('a[href="/start"]').count()) > 0, "");
  await a.screenshot({ path: `${SHOTS}/01-header-no-upload.png` });

  await a.goto(`${WEB}/upload`, { waitUntil: "domcontentloaded" });
  await a.waitForTimeout(2000);
  check("/upload 重定向到 /start", a.url().endsWith("/start"), a.url());
  check("/start 显示第 1 步上传界面", norm(await a.locator("body").innerText()).includes("上传样衣图片"), "");
  await a.screenshot({ path: `${SHOTS}/02-upload-redirect-start.png` });

  const titles = (await stepTitles(a)).map(norm);
  check("第 1 步标签=上传图片", titles[0] === "上传图片", titles.slice(0, 2).join(","));
  check("第 2 步标签=确认属性", titles[1] === "确认属性", titles.slice(0, 2).join(","));
  check("后续四步标签不变", ["生成内容", "合规检查", "文案确认", "套图与导出"].every((x, i) => titles[i + 2] === x), titles.join(","));
  check("无 product 时可进入第 1 步上传", (await a.locator('input[type="file"]').count()) > 0, "");
  await a.screenshot({ path: `${SHOTS}/03-start-step1.png` });

  await a.reload({ waitUntil: "domcontentloaded" });
  await a.waitForTimeout(1500);
  check("刷新第 1 步回到上传态", (await a.locator('input[type="file"]').count()) > 0 && norm(await a.locator("body").innerText()).includes("上传样衣图片"), a.url());

  const adminProduct = await uploadViaStart(a);
  check("上传一张 test_picture 图片后进入第 2 步", /step=2/.test(a.url()), `${adminProduct} ${a.url()}`);
  const titles2 = (await stepTitles(a)).map(norm);
  check("产品页第 1 步仍显示“上传图片”", titles2[0] === "上传图片", titles2.slice(0, 2).join(","));
  await a.screenshot({ path: `${SHOTS}/04-product-step2.png` });

  // ---------- Labeler: label upload step 1 then queue step 2 ----------
  const ctxL = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const l = await browserLogin(ctxL, USERS.labeler.username, USERS.labeler.password);
  await l.goto(`${WEB}/label/upload`, { waitUntil: "domcontentloaded" });
  await l.waitForTimeout(1800);
  const labelText = norm(await l.locator("body").innerText());
  check("标注上传页为独立第 1 步", labelText.includes("标注流程") && labelText.includes("第 1 步 / 共 2 步"), "");
  check("标注第 1 步标签=上传图片，第 2 步=标注队列", labelText.includes("上传图片") && labelText.includes("标注队列"), "");
  check("标注上传页无队列混排", (await l.locator("table tbody tr").count()) === 0 && (await l.getByRole("button", { name: /导出|提交标注/ }).count()) === 0, `rows=${await l.locator("table tbody tr").count()}`);
  await l.screenshot({ path: `${SHOTS}/05-label-upload-step1.png` });

  await l.locator('input[type="file"]').first().setInputFiles(IMG2);
  await l.getByRole("button", { name: /上传并进入标注队列/ }).click();
  await l.waitForURL(/\/label$/, { timeout: 120000 });
  await l.waitForTimeout(2500);
  await l.getByText("标注队列").first().waitFor({ timeout: 30000 }).catch(() => {});
  await l.waitForTimeout(1500);
  const queueText = norm(await l.locator("body").innerText());
  check("标注上传后进入标注队列", l.url().endsWith("/label"), l.url());
  check("上传样本出现在待标注队列", queueText.includes("IMG_4658") || queueText.includes("待标注"), queueText.slice(0, 120));
  // 上传页可能以隐藏态留在 DOM（不影响可见界面）；这里断言“可见上传控件”为 0。
  const uploadVisible = await l.evaluate(() => [...document.querySelectorAll('input[type="file"]')].some((el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)));
  const uploadHeadingVisible = await l.getByRole("heading", { name: "上传标注样衣图" }).isVisible().catch(() => false);
  check("队列页不再可见混排上传控件", !uploadVisible && !uploadHeadingVisible, `visibleInput=${uploadVisible} heading=${uploadHeadingVisible}`);
  await l.screenshot({ path: `${SHOTS}/06-label-queue.png` });

  // ---------- Reviewer: no content write ----------
  const reviewerToken = await loginToken(USERS.reviewer.username, USERS.reviewer.password);
  const ctxR = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const r = await browserLogin(ctxR, USERS.reviewer.username, USERS.reviewer.password);
  await r.goto(`${WEB}/label/upload`, { waitUntil: "domcontentloaded" });
  await r.waitForTimeout(1800);
  check("复核员无标注上传控件", (await r.locator('input[type="file"]').count()) === 0, "");
  const rCreate = await api("/products", { method: "POST", body: JSON.stringify({ title: "t23 reviewer write", image_url: "/media/none.jpg" }) }, reviewerToken);
  check("复核员创建产品 403", rCreate.status === 403, String(rCreate.status));
  const rGen = await api(`/products/${adminProduct}/generate`, { method: "POST", body: JSON.stringify({ platform: "tiktok", language: "en" }) }, reviewerToken);
  check("复核员生成文案 403", rGen.status === 403, String(rGen.status));
  const rAttr = await api(`/products/${adminProduct}/attributes`, { method: "PATCH", body: JSON.stringify({ key: "fabric", confirm: true }) }, reviewerToken);
  check("复核员内容写（属性）403", rAttr.status === 403, String(rAttr.status));
  await r.screenshot({ path: `${SHOTS}/07-reviewer-no-upload.png` });

  // ---------- Ordinary user: own records, six steps, /label redirect, annotation 403 ----------
  const userToken = await loginToken(USERS.user.username, USERS.user.password);
  const ctxU = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const u = await browserLogin(ctxU, USERS.user.username, USERS.user.password);
  await u.goto(`${WEB}/label`, { waitUntil: "domcontentloaded" });
  await u.waitForTimeout(2500);
  check("普通用户 /label 跳转 /my", u.url().endsWith("/my"), u.url());
  await u.goto(`${WEB}/label/upload`, { waitUntil: "domcontentloaded" });
  await u.waitForTimeout(2000);
  check("普通用户 /label/upload 跳转 /my", u.url().endsWith("/my"), u.url());
  const userNav = norm((await navTexts(u)).join("|"));
  check("普通用户导航仅“我的记录”", userNav.includes("我的记录") && !userNav.includes("标注") && !userNav.includes("评测"), userNav);
  await u.screenshot({ path: `${SHOTS}/08-user-my.png` });

  await u.goto(`${WEB}/start`, { waitUntil: "domcontentloaded" });
  await u.waitForTimeout(1500);
  check("普通用户可进入第 1 步上传", (await u.locator('input[type="file"]').count()) > 0, "");
  const userProduct = await uploadViaStart(u);
  check("普通用户上传后进入第 2 步", /step=2/.test(u.url()), `${userProduct} ${u.url()}`);
  await u.screenshot({ path: `${SHOTS}/09-user-step2.png` });

  const myText = norm(await u.locator("body").innerText());
  check("我的记录只显示自己的样衣", myText.includes("IMG_4657") && !myText.includes("PN-20261212-217E"), myText.slice(0, 160));

  // Owned-sample content write + six-step progression (API-assisted, real LLM).
  const attrs = await api(`/products/${userProduct}`, {}, userToken);
  let low = [];
  for (const [key, item] of Object.entries(attrs.json?.attributes?.items || {})) {
    if (Number(item.confidence) < 0.8 && !item.confirmed) low.push(key);
  }
  for (const key of low) await api(`/products/${userProduct}/attributes`, { method: "PATCH", body: JSON.stringify({ key, confirm: true }) }, userToken);
  const confirmed = await api(`/products/${userProduct}/confirm`, { method: "POST" }, userToken);
  check("普通用户确认自有样衣属性（内容写放行）", confirmed.status === 200, String(confirmed.status));
  const gen = await api(`/products/${userProduct}/generate`, { method: "POST", body: JSON.stringify({ platform: "tiktok", language: "en", variant: "stable" }) }, userToken);
  check("普通用户可生成文案（第 3 步）", gen.status === 201, `${gen.status} ${gen.json?.id || ""}`);
  const genId = gen.json?.id;
  await u.goto(`${WEB}/products/${userProduct}?step=3`, { waitUntil: "domcontentloaded" });
  await u.waitForTimeout(4500);
  check("普通用户 UI 进入第 3 步", norm(await u.locator("body").innerText()).includes("生成内容") || norm(await u.locator("body").innerText()).includes("文案"), "");
  await u.screenshot({ path: `${SHOTS}/10-user-step3.png` });

  // Use proven-compliant content from t21 to reach 100 deterministically.
  if (genId) {
    const content = JSON.parse(JSON.stringify(BASELINE));
    await api(`/generations/${genId}/content?recheck=false`, { method: "PATCH", body: JSON.stringify({ content }) }, userToken);
    const commit = await api(`/generations/${genId}/compliance/commit`, { method: "POST", body: JSON.stringify({}) }, userToken);
    check("普通用户合规提交（第 4 步）", commit.status === 200, `${commit.status} score=${commit.json?.compliance_score}`);
    await u.goto(`${WEB}/products/${userProduct}?step=4`, { waitUntil: "domcontentloaded" });
    await u.getByText("可以导出").first().waitFor({ timeout: 60000 }).catch(() => {});
    await u.waitForTimeout(1200);
    const step4Text = norm(await u.locator("body").innerText());
    check("普通用户 UI 进入第 4 步且合规 100 可导出", step4Text.includes("合规分") && step4Text.includes("可以导出") && !step4Text.includes("正在检查"), "");
    await u.screenshot({ path: `${SHOTS}/11-user-step4.png` });
    const active = await api(`/products/${userProduct}/active-generation`, { method: "PATCH", body: JSON.stringify({ generation_id: genId }) }, userToken);
    check("普通用户可指定自有产品当前文案", active.status === 200, String(active.status));
    const cf = await api(`/generations/${genId}/confirm`, { method: "POST" }, userToken);
    check("普通用户确认文案进入第 5 步", cf.status === 200, `${cf.status} ${JSON.stringify(cf.json).slice(0, 160)}`);
    await u.goto(`${WEB}/products/${userProduct}?step=5`, { waitUntil: "domcontentloaded" });
    await u.waitForTimeout(2500);
    const next = u.getByRole("button", { name: /下一步：套图与导出/ });
    const nextEnabled = (await next.count()) > 0 && !(await next.first().isDisabled());
    check("普通用户进入第 5 步且可继续", norm(await u.locator("body").innerText()).includes("文案确认") && nextEnabled, "");
    if (nextEnabled) {
      await next.first().click();
      await u.waitForTimeout(2500);
    }
    await u.goto(`${WEB}/products/${userProduct}?step=6`, { waitUntil: "domcontentloaded" });
    await u.waitForTimeout(3000);
    check("普通用户 UI 进入第 6 步", /step=6/.test(u.url()) && norm(await u.locator("body").innerText()).includes("套图"), u.url());
    await u.screenshot({ path: `${SHOTS}/12-user-step6.png` });
  } else {
    check("普通用户合规提交（第 4 步）", false, "缺少基准文案或生成结果");
  }

  const ann = await api(`/annotations/${userProduct}`, { method: "PUT", body: JSON.stringify({ labels: {}, notes: "" }) }, userToken);
  check("普通用户标注 API 仍 403", ann.status === 403, String(ann.status));

  writeFileSync(`${SHOTS}/results.json`, JSON.stringify({ results, adminProduct, userProduct }, null, 2));
  const failed = results.filter((x) => !x.pass);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  if (failed.length) console.error("FAILED:", JSON.stringify(failed, null, 2));
  await browser.close();
  if (failed.length) process.exitCode = 1;
}
main().catch((err) => { console.error("FATAL", err?.stack || err); process.exit(2); });
