// t21 phase C: browser walk-through, refresh/back/step-skip, downloads, console/network audit.
import { readFileSync, writeFileSync, mkdirSync, statSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire("/Users/kasenbob/.dsh/profiles/desktop/node_modules/");
const { chromium } = require("playwright-core");

const ROOT = "/Users/kasenbob/Documents/DSH/Workplace/布谷织译";
const API = "http://127.0.0.1:8000";
const WEB = "http://127.0.0.1:3000";
const SHOTS = `${ROOT}/docs/交付文档/evidence/t21/screenshots`;
const STATE = `${ROOT}/docs/交付文档/evidence/t21/state.json`;
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const state = JSON.parse(readFileSync(STATE, "utf8"));
const { token, product_id: pid, en_id: enId, zh_id: zhId } = state;
mkdirSync(SHOTS, { recursive: true });

const results = [];
const consoleErrors = [];
const httpErrors = [];
function check(name, pass, detail = "") {
  results.push({ name, pass: Boolean(pass), detail: String(detail).slice(0, 800) });
  console.log(`${pass ? "PASS" : "FAIL"} ${name}${detail ? ` | ${String(detail).slice(0, 300)}` : ""}`);
}
const norm = (s) => String(s || "").replace(/\s+/g, " ").trim();
async function waitText(page, text, timeout = 60000) {
  try { await page.waitForFunction((t) => document.body.innerText.includes(t), text, { timeout }); return true; } catch { return false; }
}
async function waitStep(page, step, timeout = 60000) {
  try { await page.waitForFunction((s) => location.search.includes(`step=${s}`), step, { timeout }); } catch {}
  return (await page.evaluate(() => location.search)).includes(`step=${step}`);
}
async function waitLoaded(page) {
  await page.waitForFunction(() => !document.body.innerText.includes("正在加载样衣流程"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1200);
}
async function bodyText(page) { return page.evaluate(() => document.body.innerText); }
async function urlOf(page) { return page.evaluate(() => location.pathname + location.search); }
async function shot(page, name) { await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false }); }
function scoreOf(text) {
  const m = text.match(/(\d{1,3})\s*\n\s*合规分/);
  return m ? Number(m[1]) : null;
}
async function apiCall(method, path, body) {
  const res = await fetch(`${API}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  return { status: res.status, json: await res.json().catch(() => null) };
}

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  ctx.on("response", (res) => {
    if (res.status() >= 400) httpErrors.push({ status: res.status(), url: res.url() });
  });
  const page = await ctx.newPage();
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push({ kind: "console", text: msg.text().slice(0, 500) });
  });
  page.on("pageerror", (err) => consoleErrors.push({ kind: "pageerror", text: String(err).slice(0, 500) }));

  // Real UI login
  await page.goto(`${WEB}/login`, { waitUntil: "domcontentloaded" });
  await page.fill("#username", "ops_e2e");
  await page.fill("#password", "OpsE2E-2026");
  await Promise.all([
    page.waitForURL((u) => !u.pathname.startsWith("/login"), { timeout: 30000 }).catch(() => {}),
    page.getByRole("button", { name: "登录", exact: true }).click(),
  ]);
  await page.waitForTimeout(1500);
  check("admin 账号 UI 登录成功", !(await page.evaluate(() => location.pathname)).startsWith("/login"),
    await urlOf(page));
  await shot(page, "00-login");

  const go = async (step, wait = 2000) => {
    await page.goto(`${WEB}/products/${pid}?step=${step}`, { waitUntil: "domcontentloaded" });
    await waitLoaded(page);
    await page.waitForTimeout(wait);
  };

  // step 1
  await go(1, 2500);
  let text = await bodyText(page);
  check("step1 展示识别结果", text.includes("识别完成") || text.includes("识别质量"), text.slice(0, 120));
  await shot(page, "01-step1");

  // step 2
  await go(2, 2000);
  text = await bodyText(page);
  check("step2 属性已确认", text.includes("属性已确认"), text.slice(0, 120));
  await shot(page, "02-step2");

  // step 3 active en, refresh persistence
  await go(3, 3000);
  text = await bodyText(page);
  const enTitle = "Wireless Sports Bra with Fixed Straps and Smooth Finish";
  const selected = norm(text).includes(norm(enTitle));
  check("step3 默认选中 active en（英文稳健版）", selected, `title=${enTitle}`);
  await shot(page, "03-step3");
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(1500);
  const text2 = await bodyText(page);
  check("step3 刷新 2 次后 active 选择不回退", norm(text2).includes(norm(enTitle)), `url=${await urlOf(page)}`);
  await go(3, 2000);
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(1500);
  check("step3 二次刷新仍保持 en", norm(await bodyText(page)).includes(norm(enTitle)), `url=${await urlOf(page)}`);

  // step 4 compliance
  await go(4, 2000);
  await waitText(page, "合规分", 30000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1500);
  text = await bodyText(page);
  let score = scoreOf(text);
  for (let i = 0; i < 2 && score !== 100; i += 1) {
    const retry = page.getByRole("button", { name: /重新检查/ });
    if (await retry.count()) {
      await retry.first().click();
      await waitText(page, "正在检查", 10000).catch(() => {});
      await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 60000 }).catch(() => {});
      await page.waitForTimeout(1200);
      score = scoreOf(await bodyText(page));
    }
  }
  check("step4 合规页显示 100 分", score === 100, `score=${score}`);
  await shot(page, "04-step4");

  // step 5 confirm (footer primary triggers confirm and jumps to step 6)
  await go(5, 1500);
  text = await bodyText(page);
  check("step5 显示文案确认", text.includes("文案确认"), text.slice(0, 80));
  await shot(page, "05-step5");
  const nextBtn = page.getByRole("button", { name: /下一步：套图与导出/ });
  check("step5 下一步按钮可用", (await nextBtn.count()) > 0 && (await nextBtn.first().isEnabled()), "");
  await nextBtn.first().click();
  const jumped = await waitStep(page, 6, 30000);
  check("step5 确认后进入 step6", jumped, await urlOf(page));
  await waitLoaded(page);

  // step 6
  text = await bodyText(page);
  check("step6 显示 5 张标准套图", text.includes("5 张标准套图"), text.slice(0, 120));
  check("step6 导出/长图/素材包按钮可用",
    /导出套图 ZIP/.test(text) && /生成长图/.test(text) && /下载素材包/.test(text), "");
  await shot(page, "06-step6");

  // long image via UI
  const longBtn = page.getByRole("button", { name: /生成长图/ });
  await longBtn.first().click();
  const longOk = await waitText(page, "已按当前顺序生成长图", 60000);
  check("step6 UI 生成长图成功", longOk, longOk ? "notice shown" : (await bodyText(page)).slice(-200));
  await page.waitForTimeout(1200);

  // ZIP download via UI
  const zipBtn = page.getByRole("button", { name: /导出套图 ZIP/ });
  const [zipDl] = await Promise.all([
    page.waitForEvent("download", { timeout: 90000 }).catch(() => null),
    zipBtn.first().click(),
  ]);
  let zipBytes = 0;
  if (zipDl) { const p = `${SHOTS}/ui-export.zip`; await zipDl.saveAs(p); zipBytes = statSync(p).size; }
  check("step6 UI 导出套图 ZIP 下载", Boolean(zipDl) && zipBytes > 100000, `${zipBytes}B`);

  // material package download via UI
  const packBtn = page.getByRole("button", { name: /下载素材包/ });
  const [packDl] = await Promise.all([
    page.waitForEvent("download", { timeout: 90000 }).catch(() => null),
    packBtn.first().click(),
  ]);
  let packBytes = 0;
  if (packDl) { const p = `${SHOTS}/ui-material.zip`; await packDl.saveAs(p); packBytes = statSync(p).size; }
  check("step6 UI 下载素材包", Boolean(packDl) && packBytes > 100000, `${packBytes}B`);

  // refresh 3x persistence
  let refreshOk = true;
  for (let i = 0; i < 3; i += 1) {
    await page.reload({ waitUntil: "domcontentloaded" });
    await waitLoaded(page);
    await page.waitForTimeout(2000);
    const url = await urlOf(page);
    const t = await bodyText(page);
    if (!url.includes("step=6") || !t.includes("5 张标准套图")) {
      refreshOk = false;
      check(`step6 第 ${i + 1} 次刷新保持在 step6`, false, `url=${url}`);
      break;
    }
  }
  check("step6 刷新 3 次保持步骤/套图", refreshOk, await urlOf(page));
  await shot(page, "07-step6-refresh");

  // browser back → step5, forward → step6
  await page.goBack({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(1500);
  const backUrl = await urlOf(page);
  check("浏览器后退回到 step5", backUrl.includes("step=5"), backUrl);
  await page.goForward({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(1500);
  check("浏览器前进回到 step6", (await urlOf(page)).includes("step=6"), await urlOf(page));

  // step-skip: switch active to low-score zh, ?step=6 must be blocked to step4
  let r = await apiCall("PATCH", `/api/v1/products/${pid}/active-generation`, { generation_id: zhId });
  check("API 切换 active 到 96 分 zh", r.status === 200, `status=${r.status}`);
  await page.goto(`${WEB}/products/${pid}?step=6`, { waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(2500);
  const blockedUrl = await urlOf(page);
  const blockedText = await bodyText(page);
  check("96 分 active 越级 step6 被拦回 step4&blocked", blockedUrl.includes("step=4") && blockedUrl.includes("blocked=1"),
    blockedUrl);
  check("越级拦截给出合规提示", blockedText.includes("请先完成合规检查") || blockedText.includes("合规"),
    blockedText.slice(0, 160));
  await shot(page, "08-blocked-step4");

  // restore active en and confirm step6 accessible again
  r = await apiCall("PATCH", `/api/v1/products/${pid}/active-generation`, { generation_id: enId });
  check("API 切回 active en", r.status === 200, `status=${r.status}`);
  await page.goto(`${WEB}/products/${pid}?step=6`, { waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(2500);
  check("切回 100 分 en 后 step6 恢复", (await urlOf(page)).includes("step=6"), await urlOf(page));
  await shot(page, "09-restored-step6");

  // step=9 clamps to current max (renders step6 even though URL keeps 9)
  await page.goto(`${WEB}/products/${pid}?step=9`, { waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  await page.waitForTimeout(2000);
  const nineText = await bodyText(page);
  check("非法 step=9 渲染当前可到步骤（第 6 步）", nineText.includes("第 6 步 / 共 6 步"), await urlOf(page));

  const unexpected5xx = httpErrors.filter((e) => e.status >= 500);
  check("无 5xx 响应", unexpected5xx.length === 0, JSON.stringify(unexpected5xx.slice(0, 5)));
  const happy4xx = httpErrors.filter((e) => e.status < 500);
  check("浏览器主链路无 4xx", happy4xx.length === 0, JSON.stringify(happy4xx.slice(0, 8)));

  state.results_c = results;
  state.ui = {
    http_errors: httpErrors,
    console_errors: consoleErrors,
    downloads: { zip: zipBytes, material: packBytes },
    screenshots: "docs/交付文档/evidence/t21/screenshots/",
  };
  writeFileSync(STATE, JSON.stringify(state, null, 2));

  const failed = results.filter((x) => !x.pass);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  console.log("console errors:", consoleErrors.length, "http errors:", httpErrors.length);
  if (failed.length) { console.error("FAILED:", JSON.stringify(failed, null, 2)); process.exitCode = 1; }
  await browser.close();
}

main().catch((err) => { console.error("FAILED", err.message); process.exitCode = 1; });
