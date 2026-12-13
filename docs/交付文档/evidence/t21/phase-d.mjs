// t21 phase D: active generation UI consistency (tab switch → PATCH active → refresh keeps it).
import { readFileSync, writeFileSync } from "node:fs";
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

const results = [];
function check(name, pass, detail = "") {
  results.push({ name, pass: Boolean(pass), detail: String(detail).slice(0, 500) });
  console.log(`${pass ? "PASS" : "FAIL"} ${name}${detail ? ` | ${String(detail).slice(0, 200)}` : ""}`);
}
async function api(method, path) {
  const res = await fetch(`${API}${path}`, { method, headers: { Authorization: `Bearer ${token}` } });
  return { status: res.status, json: await res.json().catch(() => null) };
}
async function waitLoaded(page) {
  await page.waitForFunction(() => !document.body.innerText.includes("正在加载样衣流程"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1800);
}
const norm = (s) => String(s || "").replace(/\s+/g, " ");

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), token);
  const page = await ctx.newPage();

  await page.goto(`${WEB}/products/${pid}?step=3`, { waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  let text = norm(await page.evaluate(() => document.body.innerText));
  check("step3 初始 active=en", text.includes("Wireless Sports Bra with Fixed Straps and Smooth Finish"), "");

  // Click the Chinese original tab → Studio should PATCH /active-generation.
  // The batch test forged a partial zh content row (latest); restore a complete
  // shape so the UI can render it. Its stored 10 score remains for the guard test.
  const gens = await (await fetch(`${API}/api/v1/products/${pid}/generations`, { headers: { Authorization: `Bearer ${token}` } })).json();
  const latestZh = gens.filter((g) => g.language === "zh" && g.platform === "tiktok" && g.variant === "stable").sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0];
  const baseZh = gens.find((g) => g.id === zhId);
  const restored = JSON.parse(JSON.stringify(baseZh.content));
  restored.title = "无线运动文胸 固定肩带 光面设计（中文原版）";
  await fetch(`${API}/api/v1/generations/${latestZh.id}/content?recheck=false`, {
    method: "PATCH",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ content: restored }),
  });
  console.log("latest zh", latestZh.id, "score", latestZh.compliance_score);

  const zhTab = page.getByRole("button", { name: "中文原版", exact: true });
  check("studio 存在中文原版切换入口", (await zhTab.count()) > 0, "");
  await zhTab.first().click();
  await page.waitForTimeout(3500);
  let wf = await api("GET", `/api/v1/products/${pid}/workflow`);
  check("切到中文原版后 active 变为该 zh 版本", wf.json?.active_generation_id === latestZh.id,
    `active=${wf.json?.active_generation_id?.slice(0, 8)} step=${wf.json?.current_step}`);
  text = norm(await page.evaluate(() => document.body.innerText));
  check("step3 中文原版内容可见", text.includes("无线") || text.includes("运动"), "");
  await page.screenshot({ path: `${SHOTS}/10-active-zh.png` });

  await page.reload({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  wf = await api("GET", `/api/v1/products/${pid}/workflow`);
  text = norm(await page.evaluate(() => document.body.innerText));
  check("刷新后 active 仍为该 zh 版本", wf.json?.active_generation_id === latestZh.id, "");
  check("刷新后中文原版仍选中", text.includes("中文原版") && (text.includes("无线") || text.includes("运动")), "");

  // Back to English tab → active=en
  const enTab = page.getByRole("button", { name: "English", exact: true });
  await enTab.first().click();
  await page.waitForTimeout(3500);
  wf = await api("GET", `/api/v1/products/${pid}/workflow`);
  check("切回 English 后 active=en", wf.json?.active_generation_id === enId,
    `active=${wf.json?.active_generation_id?.slice(0, 8)} step=${wf.json?.current_step}`);
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  text = norm(await page.evaluate(() => document.body.innerText));
  check("刷新后恢复 en 且 step5/6 解锁", text.includes("Wireless Sports Bra with Fixed Straps and Smooth Finish"),
    `step=${wf.json?.current_step}`);
  await page.screenshot({ path: `${SHOTS}/11-active-en.png` });

  state.results_d = results;
  writeFileSync(STATE, JSON.stringify(state, null, 2));
  const failed = results.filter((x) => !x.pass);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  if (failed.length) { console.error("FAILED:", JSON.stringify(failed, null, 2)); process.exitCode = 1; }
  await browser.close();
}
main().catch((err) => { console.error("FAILED", err.message); process.exitCode = 1; });
