#!/usr/bin/env node
/**
 * t15 顺序向导验收：六步流程
 * 1 上传并识别 → 2 确认属性 → 3 生成内容 → 4 合规检查 → 5 文案确认 → 6 套图与导出
 *
 * 运行：node docs/交付文档/evidence/t15/acceptance.mjs
 * 前置：API 8000、Web 3000 已启动；DB 有 993b3706 测试产品。
 * 输出：PASS/FAIL 清单 + docs/交付文档/screenshots/t15/*.png；有 FAIL 时退出码 1。
 */
import { readFileSync, mkdirSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire("/Users/kasenbob/.dsh/profiles/desktop/node_modules/");
const { chromium } = require("playwright-core");

const ROOT = "/Users/kasenbob/Documents/DSH/Workplace/布谷织译";
const API = "http://127.0.0.1:8000";
const WEB = "http://127.0.0.1:3000";
const SHOTS = `${ROOT}/docs/交付文档/screenshots/t15`;
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

const HAPPY = "993b3706-0397-4705-ae94-0da3a6375b72"; // 多版本老产品
const GEN_100 = "da539241-2453-4620-a810-cd26cfcdaec0"; // 100 分，用于正常链路
const GEN_64 = "2ba54ca1-300a-4342-b374-4d13c4f8de6b"; // 64 分，用于越级门禁

mkdirSync(SHOTS, { recursive: true });

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 600) });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` | ${String(detail).slice(0, 300)}` : ""}`);
}

const login = await fetch(`${API}/api/v1/auth/login`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username: "frontend_qa", password: "Frontend-2026" }),
}).then((r) => r.json());
const TOKEN = login.access_token;

async function api(method, path, body, raw = false) {
  const headers = {};
  if (TOKEN) headers.Authorization = `Bearer ${TOKEN}`;
  let payload = body;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch(`${API}${path}`, { method, headers, body: payload });
  if (raw) {
    const buf = Buffer.from(await res.arrayBuffer());
    return { status: res.status, buf, text: buf.toString("utf8").slice(0, 500) };
  }
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch {}
  return { status: res.status, json, text: text.slice(0, 500) };
}

async function go(page, path, wait = 3000) {
  await page.goto(`${WEB}${path}`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(wait);
}
async function waitText(page, text, timeout = 60000) {
  try {
    await page.waitForFunction((t) => document.body.innerText.includes(t), text, { timeout });
    return true;
  } catch { return false; }
}
async function waitStep(page, step, timeout = 60000) {
  try {
    await page.waitForFunction((s) => location.search.includes(`step=${s}`), step, { timeout });
  } catch {}
  return (await page.evaluate(() => location.search)).includes(`step=${step}`);
}
async function bodyText(page) { return page.evaluate(() => document.body.innerText); }
async function urlOf(page) { return page.evaluate(() => location.pathname + location.search); }
async function shot(page, name) { await page.screenshot({ path: `${SHOTS}/${name}.png` }); }
function norm(s) { return String(s || "").replace(/\s+/g, " ").trim(); }
function scoreOf(text) {
  const m = text.match(/(\d{1,3})\s*\n\s*合规分/);
  return m ? Number(m[1]) : null;
}
function cjkCount(s) { return (String(s).match(/[\u4e00-\u9fff]/g) || []).length; }

async function newLoggedContext(browser, { pid, gen } = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  if (pid && gen) {
    await ctx.addInitScript(({ pid, gen }) => {
      sessionStorage.setItem(`bugu:selected-generation:${pid}`, gen);
      sessionStorage.setItem(`bugu:studio:${pid}`, gen);
    }, { pid, gen });
  }
  return ctx;
}

async function waitLoaded(page, timeout = 60000) {
  await page.waitForFunction(() => !document.body.innerText.includes("正在加载样衣流程"), null, { timeout }).catch(() => {});
  await page.waitForTimeout(1200);
}

async function createEmptyProduct() {
  const fd = new FormData();
  const img = readFileSync(`${ROOT}/assets/test_picture/IMG_4651.jpeg`);
  fd.append("file", new Blob([img], { type: "image/jpeg" }), "t15-empty.jpeg");
  const up = await api("POST", "/api/v1/uploads", fd);
  if (up.status !== 200) throw new Error("上传失败 " + up.status);
  const created = await api("POST", "/api/v1/products", {
    sku: `PN-T15E-${Date.now().toString().slice(-6)}`,
    title: "T15 六步空产品验收",
    image_url: up.json.url,
  });
  if (created.status !== 201) throw new Error("建产品失败 " + created.status);
  return created.json.id;
}

async function createRecognizedProduct() {
  const fd = new FormData();
  const img = readFileSync(`${ROOT}/assets/test_picture/IMG_4651.jpeg`);
  fd.append("file", new Blob([img], { type: "image/jpeg" }), "t15-recognized.jpeg");
  const up = await api("POST", "/api/v1/uploads", fd);
  if (up.status !== 200) throw new Error("上传失败 " + up.status);
  const created = await api("POST", "/api/v1/products", {
    sku: `PN-T15R-${Date.now().toString().slice(-6)}`,
    title: "T15 六步已识别未确认验收",
    image_url: up.json.url,
  });
  if (created.status !== 201) throw new Error("建产品失败 " + created.status);
  const rec = await api("POST", `/api/v1/products/${created.json.id}/recognize`);
  if (rec.status !== 200) throw new Error("识别失败 " + rec.status);
  return created.json.id;
}

// 读取“中文参考”块的实际文本（排除标题后统计汉字）
async function translationBlocks(page) {
  return page.evaluate(() => {
    function collect(title) {
      const hit = Array.from(document.querySelectorAll("p")).find((el) => el.textContent.trim() === title);
      return hit && hit.parentElement ? hit.parentElement.innerText : "";
    }
    return {
      original: collect("中文参考 · 原始文案"),
      current: collect("中文参考 · 修改后文案"),
    };
  });
}

// ---------- 正向六步（老产品 + 100 分已存在版本） ----------
async function positiveWalk(browser) {
  const ctx = await newLoggedContext(browser, { pid: HAPPY, gen: GEN_100 });
  const page = await ctx.newPage();

  await go(page, `/products/${HAPPY}?step=1`, 2500);
  await waitLoaded(page);
  let txt = await bodyText(page);
  check("正向 六步步骤条（含文案确认）", txt.includes("第 1 步 / 共 6 步") && txt.includes("文案确认") && txt.includes("套图与导出"));
  check("header 无旧二级菜单", !(await page.$$eval("header a", (as) => as.some((a) => /studio|compliance|gallery|detail/.test(a.getAttribute("href") || "")))));
  await shot(page, "01-positive-step1");

  await page.getByRole("button", { name: /下一步/ }).click();
  check("正向进入 step2", await waitStep(page, 2));
  await waitText(page, "确认属性", 30000);
  await page.waitForTimeout(1200);
  txt = await bodyText(page);
  check("step2 显示属性已确认", txt.includes("已确认") || txt.includes("属性已确认"));
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  check("step2 刷新后属性确认状态仍在", (await waitStep(page, 2, 15000)) && (await bodyText(page)).includes("已确认"));
  await shot(page, "02-positive-step2");

  await go(page, `/products/${HAPPY}?step=3`, 2500);
  await waitLoaded(page);
  await page.waitForTimeout(2500);
  const gens = (await api("GET", `/api/v1/products/${HAPPY}/generations`)).json;
  const gen = gens.find((g) => g.id === GEN_100) ?? null;
  txt = await bodyText(page);
  check("step3 使用所选 generation 文案", gen ? norm(txt).includes(norm(gen.content.title)) : false, gen?.content?.title);
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitLoaded(page);
  check("step3 刷新后 generation 仍在", gen ? norm(await bodyText(page)).includes(norm(gen.content.title)) : false);
  await shot(page, "03-positive-step3");

  await page.getByRole("button", { name: /下一步/ }).click();
  check("正向进入 step4", await waitStep(page, 4));
  await waitText(page, "合规分", 60000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 90000 }).catch(() => {});
  await page.waitForTimeout(1800);
  txt = await bodyText(page);
  let score = scoreOf(txt);
  for (let i = 0; i < 4 && score !== 100; i++) {
    await page.getByRole("button", { name: /重新检查/ }).click().catch(() => {});
    await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 90000 }).catch(() => {});
    await page.waitForTimeout(2500);
    txt = await bodyText(page);
    score = scoreOf(txt);
  }
  check("step4 合规复检通过（100 分）", score === 100, `score=${score}`);
  check("step4 合规页文案 = 所选 generation", gen ? norm(txt).includes(norm(gen.content.title)) : false);
  check("step4 合规通过后下一步解锁", await page.getByRole("button", { name: /下一步：文案确认/ }).isEnabled().catch(() => false));
  await shot(page, "04-positive-step4");

  const nextBtnP = page.getByRole("button", { name: /下一步：文案确认/ }).first();
  await nextBtnP.waitFor({ state: "visible", timeout: 60000 });
  await nextBtnP.click({ timeout: 60000 });
  check("正向进入 step5（文案确认独立页）", await waitStep(page, 5));
  await waitText(page, "确认对外文案", 30000);
  await page.waitForTimeout(1500);
  txt = await bodyText(page);
  check("step5 左原始/右合规修改后", txt.includes("原始文案") && txt.includes("合规修改后（将用于套图）"));
  check("step5 两侧都有中文参考标题", txt.includes("中文参考 · 原始文案") && txt.includes("中文参考 · 修改后文案"));
  // 等翻译异步完成
  await page.waitForFunction(() => !document.body.innerText.includes("正在翻译成中文"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(800);
  const tr = await translationBlocks(page);
  check("step5 原始文案中文参考为中文", cjkCount(tr.original) >= 20, `zh=${cjkCount(tr.original)}`);
  check("step5 修改后文案中文参考为中文", cjkCount(tr.current) >= 20, `zh=${cjkCount(tr.current)}`);
  check("step5 翻译无失败提示", !txt.includes("中文翻译暂不可用"));
  await shot(page, "05-positive-step5-confirm");

  await page.getByRole("button", { name: /下一步：套图与导出/ }).click();
  check("确认后进入 step6", await waitStep(page, 6, 60000));
  check("step6 渲染套图页", await waitText(page, "套图生成与编辑", 60000));
  await page.waitForTimeout(2500);
  txt = await bodyText(page);
  check("step6 无确认按钮/确认页", !txt.includes("确认对外文案") && !txt.includes("确认文案，"));
  const selects = await page.$$eval("select", (ss) => ss.filter((s) => /版本|platform|variant/i.test(s.innerText + " " + (s.closest("label")?.innerText || ""))).length);
  check("step6 无版本下拉", selects === 0, `select=${selects}`);
  check("step6 显示套图操作区", txt.includes("5 张标准套图") && txt.includes("重新生成套图"));
  const btns = await page.$$eval("button", (bs) => bs.filter((b) => /导出套图 ZIP|生成长图|下载素材包/.test(b.textContent)).map((b) => ({ t: b.textContent.trim(), disabled: b.disabled })));
  check("step6 导出/长图按钮可用", btns.length >= 3 && btns.every((b) => !b.disabled), JSON.stringify(btns));
  await shot(page, "06-positive-step6");

  // 刷新 3 次一致
  let consistent = true;
  const snaps = [];
  for (let i = 1; i <= 3; i++) {
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForTimeout(3500);
    const u = await urlOf(page);
    const t = await bodyText(page);
    const ok = u.includes("step=6") && t.includes("套图生成与编辑") && !t.includes("确认对外文案") && t.includes("当前版本已合规");
    snaps.push({ i, url: u, ok });
    consistent = consistent && ok;
  }
  check("step6 刷新 3 次步骤/套图一致", consistent, JSON.stringify(snaps));

  // 重新生成套图：已确认 100 分版本必须 200
  const regen = page.waitForResponse((r) => r.url().includes("/image-set/generate") && r.request().method() === "POST", { timeout: 30000 }).catch(() => null);
  await page.getByRole("button", { name: /重新生成套图/ }).click().catch(() => {});
  const rr = await regen;
  check("重新生成套图接口 200", rr ? rr.status() === 200 : false, rr ? String(rr.status()) : "no response");
  check("重新生成套图完成提示", await waitText(page, "已根据当前合规文案生成", 180000));
  await page.waitForTimeout(1500);
  await shot(page, "07-positive-step6-regenerated");

  if (gen) {
    const exp = await api("POST", `/api/v1/generations/${gen.id}/export`, undefined, true);
    check("导出 ZIP 200（已确认 100 分）", exp.status === 200 && exp.buf.length > 100000, `${exp.status} ${exp.buf.length}B`);
    const long = await api("GET", `/api/v1/products/${HAPPY}/long-image.png`, undefined, true);
    check("长图导出 200", long.status === 200 && long.buf.length > 50000, `${long.status} ${long.buf.length}B`);
  }

  // 步骤钳制 & 旧路由
  await go(page, `/products/${HAPPY}?step=9`, 3000);
  check("未来步骤 step=9 钳制到 step6", (await bodyText(page)).includes("第 6 步 / 共 6 步"), await urlOf(page));
  await go(page, `/products/${HAPPY}?step=0`, 3000);
  check("非法步骤 step=0 回落 step6", (await bodyText(page)).includes("第 6 步 / 共 6 步"), await urlOf(page));
  for (const [sub, expect] of [["studio", "step=3"], ["compliance", "step=4"], ["gallery", "step=6"], ["detail", "step=6"]]) {
    await go(page, `/products/${HAPPY}/${sub}`, 3500);
    const u = await urlOf(page);
    check(`旧 /${sub} 重定向到 ${expect}`, u.includes(expect), u);
  }

  // 新标签：无 sessionStorage 选择 → 合法步骤，不越级
  const tabCtx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await tabCtx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  const tab = await tabCtx.newPage();
  await go(tab, `/products/${HAPPY}?step=6`, 5000);
  await tab.waitForTimeout(2500);
  const tabUrl = await urlOf(tab);
  const tabStep = Number((tabUrl.match(/step=(\d+)/) || [])[1] || 0);
  check("换新标签无会话选择落入合法步骤", tabStep >= 1 && tabStep <= 6, tabUrl);
  await shot(tab, "08-new-tab");
  await tabCtx.close();

  await ctx.close();
  return page;
}

// ---------- 越级门禁 ----------
async function gates(browser) {
  const ctx = await newLoggedContext(browser);
  const page = await ctx.newPage();

  const fresh = await createRecognizedProduct();
  await go(page, `/products/${fresh}?step=3`, 4000);
  await waitLoaded(page);
  check("G1 未确认属性越级 step3 被拦到 step2", (await urlOf(page)).includes("step=2&blocked=1"), await urlOf(page));
  let txt = await bodyText(page);
  check("G1 提示待确认属性", txt.includes("待确认") || txt.includes("先确认属性"));
  await shot(page, "10-gate-recognized-step3");

  const prod = (await api("GET", `/api/v1/products/${fresh}`)).json;
  for (const [key, item] of Object.entries(prod.attributes.items)) {
    if (Number(item.confidence) < 0.8) await api("PATCH", `/api/v1/products/${fresh}/attributes`, { key, confirm: true });
  }
  const confirmed = await api("POST", `/api/v1/products/${fresh}/confirm`);
  check("G1 前置：已识别产品可确认属性", confirmed.status === 200, String(confirmed.status));

  await go(page, `/products/${fresh}?step=4`, 4000);
  await waitLoaded(page);
  check("G2 未生成越级 step4 被拦到 step3", (await urlOf(page)).includes("step=3&blocked=1"), await urlOf(page));
  txt = await bodyText(page);
  check("G2 提示先生成文案", txt.includes("生成") || txt.includes("第 3 步"));
  await shot(page, "11-gate-confirmed-nogen-step4");

  // G3 未合规：显式选择 64 分版本 → 第 5 步被拦回第 4 步
  const g3ctx = await newLoggedContext(browser, { pid: HAPPY, gen: GEN_64 });
  const g3 = await g3ctx.newPage();
  await go(g3, `/products/${HAPPY}?step=5`, 4500);
  await waitLoaded(g3);
  const g3url = await urlOf(g3);
  await waitText(g3, "第 4 步", 15000);
  await g3.waitForTimeout(1200);
  const g3txt = await bodyText(g3);
  check("G3 未合规越级 step5 被拦到 step4", g3url.includes("step=4&blocked=1"), g3url);
  check("G3 提示当前版本未合规", g3txt.includes("未通过合规检查") || g3txt.includes("未合规"));
  await shot(g3, "12-gate-noncompliant-step5");
  await g3ctx.close();

  // c5eac25 起 confirm 接口不再复检合规（防 LLM 抖动），入口闸门由页面路由保证；
  // 这里只记录服务端行为，不作为通过条件。
  const cf = await api("POST", `/api/v1/generations/${GEN_64}/confirm`);
  console.log(`INFO G3 confirm API status=${cf.status}（c5eac25 起不复检合规）`);

  // 96 分已确认旧数据：仍应在第 4 步被拦（f872317 语义）
  const dctx = await browser.newContext();
  await dctx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  const dpid = "dc1e498f-583b-4247-b82d-47f5c245f100";
  const dgens = (await api("GET", `/api/v1/products/${dpid}/generations`)).json ?? [];
  const dgen = (dgens.find((g) => g.id.startsWith("32d5340f")) ?? {}).id ?? dgens[0]?.id;
  await dctx.addInitScript(({ pid, gen }) => {
    sessionStorage.setItem(`bugu:selected-generation:${pid}`, gen);
    sessionStorage.setItem(`bugu:studio:${pid}`, gen);
  }, { pid: dpid, gen: dgen });
  const dp = await dctx.newPage();
  await go(dp, `/products/${dpid}?step=6`);
  await dp.waitForTimeout(1500);
  const durl = await urlOf(dp);
  check("G5 96分已确认旧数据 step6 锁回 step4", durl.includes("step=4"), durl);
  await dctx.close();

  await ctx.close();
}

// ---------- 空产品：六步全链路 ----------
async function emptyWalk(browser) {
  const pid = await createEmptyProduct();
  const ctx = await newLoggedContext(browser);
  const page = await ctx.newPage();

  await go(page, `/products/${pid}?step=1`, 3000);
  await waitText(page, "上传并识别", 60000);
  let txt = await bodyText(page);
  check("空产品 step1 显示未识别", txt.includes("还没有识别结果") && txt.includes("开始识别"));
  await shot(page, "20-empty-step1");

  await page.getByRole("button", { name: "开始识别" }).click();
  check("空产品识别完成", await waitText(page, "识别完成", 120000));
  await page.waitForTimeout(1500);
  await shot(page, "21-empty-recognized");

  await page.getByRole("button", { name: /下一步/ }).click();
  check("空产品进入 step2", await waitStep(page, 2));
  await page.waitForTimeout(2000);
  const confirmBtns = page.getByRole("button", { name: "确认无误" });
  const n = await confirmBtns.count();
  for (let i = 0; i < n; i++) { await confirmBtns.nth(i).click().catch(() => {}); await page.waitForTimeout(500); }
  await page.getByRole("button", { name: /下一步：生成内容/ }).click();
  check("空产品确认属性后进入 step3", await waitStep(page, 3, 30000));
  await shot(page, "22-empty-step2-confirmed");

  await page.getByRole("button", { name: /^(生成文案|生成这一版文案)$/ }).first().click().catch(async () => {
    await page.getByRole("button", { name: /生成/ }).first().click();
  });
  check("空产品生成文案成功", await waitText(page, "重新生成", 180000));
  await page.waitForTimeout(2000);
  let gens = (await api("GET", `/api/v1/products/${pid}/generations`)).json;
  const gen = gens.sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0];
  check("空产品生成记录落库", Boolean(gen?.id), gen?.id ?? "");
  txt = await bodyText(page);
  check("step3 显示生成文案标题", gen ? norm(txt).includes(norm(gen.content.title)) : false);
  await shot(page, "23-empty-step3-generated");

  if (gen) {
    const content = { ...gen.content };
    const head = "产地 Origin：中国广东普宁（Made in Puning, Guangdong, China）。成分 Fabric：82% 锦纶 nylon，18% 氨纶 spandex。洗护 Care：冷水手洗，禁止漂白，悬挂晾干。尺码 Size：S=US XS/EU 70，M=US S/EU 75，L=US M/EU 80，XL=US L/EU 85；上下胸围单位 cm，已换算目标市场尺码。\n";
    content.description = head + (content.description ?? "");
    const patch = await api("PATCH", `/api/v1/generations/${gen.id}/content`, { content });
    check("空产品补齐合规章实（API 模拟用户编辑）", patch.status === 200, String(patch.status));
  }

  await go(page, `/products/${pid}?step=4`, 3000);
  await waitText(page, "合规分", 60000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 90000 }).catch(() => {});
  await page.waitForTimeout(1800);
  txt = await bodyText(page);
  let score = scoreOf(txt);
  for (let i = 0; i < 4 && score !== 100; i++) {
    await page.getByRole("button", { name: /重新检查/ }).click().catch(() => {});
    await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 90000 }).catch(() => {});
    await page.waitForTimeout(2500);
    txt = await bodyText(page);
    score = scoreOf(txt);
  }
  check("空产品 step4 合规达到 100", score === 100, `score=${score}`);
  await shot(page, "24-empty-step4-compliant");

  // 等“下一步”解锁后进第 5 步（合规结果落库有异步刷新）
  await page.waitForFunction(() => Array.from(document.querySelectorAll("button")).some((b) => /下一步/.test(b.textContent || "") && !b.disabled), null, { timeout: 90000 }).catch(() => {});
  const nextBtn = page.getByRole("button", { name: /下一步：文案确认/ }).first();
  await nextBtn.waitFor({ state: "visible", timeout: 60000 });
  await nextBtn.click({ timeout: 60000 });
  check("空产品进入 step5 文案确认", await waitStep(page, 5));
  await waitText(page, "确认对外文案", 30000);
  await page.waitForTimeout(1500);
  txt = await bodyText(page);
  check("空产品 step5 双栏对比", txt.includes("原始文案") && txt.includes("合规修改后（将用于套图）"));
  await page.waitForFunction(() => !document.body.innerText.includes("正在翻译成中文"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(800);
  const tr = await translationBlocks(page);
  check("空产品 step5 原始中文参考为中文", cjkCount(tr.original) >= 20, `zh=${cjkCount(tr.original)}`);
  check("空产品 step5 修改后中文参考为中文", cjkCount(tr.current) >= 20, `zh=${cjkCount(tr.current)}`);
  await shot(page, "25-empty-step5-confirm");

  // G4 未确认不能进第 6 步 / 不能生成套图
  if (gen) {
    await go(page, `/products/${pid}?step=6`, 3000);
    await waitLoaded(page);
    check("G4 未确认文案越级 step6 被拦到 step5", (await urlOf(page)).includes("step=5&blocked=1"), await urlOf(page));
    const blockedGen = await api("POST", `/api/v1/products/${pid}/image-set/generate`, { generation_id: gen.id });
    check("G4 image-set/generate 未确认返回 409", blockedGen.status === 409, `${blockedGen.status} ${blockedGen.text}`);
    await go(page, `/products/${pid}?step=5`, 3000);
    await waitText(page, "确认对外文案", 30000);
  }

  await page.getByRole("button", { name: /下一步：套图与导出/ }).click();
  check("空产品确认后进入 step6", await waitStep(page, 6, 60000));
  check("空产品 step6 渲染套图页", await waitText(page, "套图生成与编辑", 60000));
  await page.waitForTimeout(2000);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3500);
  const reloadTxt = await bodyText(page);
  check("空产品确认后刷新仍直达 step6", reloadTxt.includes("套图生成与编辑") && !reloadTxt.includes("确认对外文案"));

  const imgsBefore = (await api("GET", `/api/v1/products/${pid}/images`)).json;
  if (!Array.isArray(imgsBefore) || imgsBefore.length < 5) {
    await page.getByRole("button", { name: /^生成套图$/ }).click().catch(() => {});
    await page.waitForTimeout(1800);
    await shot(page, "26-empty-step6-progress");
    check("空产品套图生成完成", await waitText(page, "已根据当前合规文案生成", 180000));
  }
  const imgsAfter = (await api("GET", `/api/v1/products/${pid}/images`)).json;
  check("空产品 step6 套图 >=5 张", Array.isArray(imgsAfter) && imgsAfter.length >= 5, `images=${imgsAfter?.length}`);
  const btns = await page.$$eval("button", (bs) => bs.filter((b) => /导出套图 ZIP|生成长图|下载素材包/.test(b.textContent)).map((b) => ({ t: b.textContent.trim(), disabled: b.disabled })));
  check("空产品 step6 导出按钮可用", btns.length >= 3 && btns.every((b) => !b.disabled), JSON.stringify(btns));
  await shot(page, "27-empty-step6");

  if (gen) {
    const exp = await api("POST", `/api/v1/generations/${gen.id}/export`, undefined, true);
    check("空产品导出 ZIP 200", exp.status === 200 && exp.buf.length > 100000, `${exp.status} ${exp.buf.length}B`);
    const long = await api("GET", `/api/v1/products/${pid}/long-image.png`, undefined, true);
    check("空产品长图导出 200", long.status === 200 && long.buf.length > 50000, `${long.status} ${long.buf.length}B`);
  }
  await ctx.close();
  return pid;
}

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
try {
  if (!process.env.ONLY || process.env.ONLY === "positive") await positiveWalk(browser);
  if (!process.env.ONLY || process.env.ONLY === "gates") await gates(browser);
  const emptyId = !process.env.ONLY || process.env.ONLY === "empty" ? await emptyWalk(browser) : null;
  console.log(JSON.stringify({ emptyId, total: results.length, failed: results.filter((r) => !r.ok).length }, null, 2));
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok);
console.log(JSON.stringify({ total: results.length, failed: failed.length, results }, null, 2));
process.exit(failed.length ? 1 : 0);
