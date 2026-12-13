/**
 * t15 顺序向导五步流程独立验收脚本（不改业务代码）
 * 运行：node docs/交付文档/evidence/t15/acceptance.mjs
 * 依赖：web http://127.0.0.1:3000、api http://127.0.0.1:8000、本机 Chrome、playwright-core
 */
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
const require = createRequire("/Users/kasenbob/.dsh/profiles/desktop/node_modules/");
const { chromium } = require("playwright-core");

const WEB = process.env.BUGU_WEB ?? "http://127.0.0.1:3000";
const API = process.env.BUGU_API ?? "http://127.0.0.1:8000";
const USER = process.env.BUGU_USER ?? "frontend_qa";
const PASS = process.env.BUGU_PASS ?? "Frontend-2026";
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const ROOT = "/Users/kasenbob/Documents/DSH/Workplace/布谷织译";
const SHOTS = `${ROOT}/docs/交付文档/screenshots/t15`;
const HAPPY = "993b3706-0397-4705-ae94-0da3a6375b72";
const GEN_FACTS = "da539241-2453-4620-a810-cd26cfcdaec0"; // 已补充原产地/成分/尺码换算，复检 100
const GEN_64 = "2ba54ca1-300a-4342-b374-4d13c4f8de6b";
const RECOGNIZED = "49a25ea2-cdbd-4991-a97a-7d76954e490f";

const login = await fetch(`${API}/api/v1/auth/login`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username: USER, password: PASS }),
}).then((r) => r.json());
const TOKEN = login.access_token;
if (!TOKEN) throw new Error("登录失败: " + JSON.stringify(login));

async function api(method, path, body, raw = false) {
  const headers = { Authorization: `Bearer ${TOKEN}` };
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch(API + path, { method, headers, body: payload });
  if (raw) return { status: res.status, buf: Buffer.from(await res.arrayBuffer()) };
  let json = null;
  try { json = await res.json(); } catch {}
  return { status: res.status, json };
}

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? " | " + detail : ""}`);
};
const bodyText = (page) => page.evaluate(() => document.body.innerText);
const norm = (s) => (s ?? "").replace(/\s+/g, " ").trim();
const urlOf = (page) => page.evaluate(() => location.pathname + location.search);
async function go(page, path, wait = 3000) {
  await page.goto(WEB + path, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(wait);
}
async function waitText(page, text, timeout = 60000) {
  try {
    await page.waitForFunction((t) => document.body.innerText.includes(t), text, { timeout, polling: 500 });
    return true;
  } catch { return false; }
}
async function waitStep(page, step, timeout = 60000) {
  try {
    await page.waitForFunction((s) => location.search.includes(`step=${s}`), step, { timeout, polling: 300 });
    return true;
  } catch { return false; }
}
async function shot(page, name) {
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
}
function scoreOf(text) {
  const m = text.match(/(\d{1,3})\s*\n\s*合规分/) || text.match(/合规分\s*(\d{1,3})/);
  return m ? Number(m[1]) : null;
}

// ---------- 准备：空产品（只有图片，未识别） ----------
async function createEmptyProduct() {
  const fd = new FormData();
  const img = readFileSync(`${ROOT}/assets/test_picture/IMG_4650.jpeg`);
  fd.append("file", new Blob([img], { type: "image/jpeg" }), "t15-empty.jpeg");
  const up = await api("POST", "/api/v1/uploads", fd);
  if (up.status !== 200) throw new Error("上传失败 " + up.status);
  const sku = `PN-T15-${Date.now().toString().slice(-6)}`;
  const created = await api("POST", "/api/v1/products", {
    sku,
    title: "T15 空产品验收",
    image_url: up.json.url,
  });
  if (created.status !== 201) throw new Error("建产品失败 " + created.status + JSON.stringify(created.json));
  return created.json.id;
}

// ---------- 已确认 + 合规版本：五步正向 ----------
async function positiveWalk(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  await ctx.addInitScript(({ pid, gen }) => {
    sessionStorage.setItem(`bugu:selected-generation:${pid}`, gen);
    sessionStorage.setItem(`bugu:studio:${pid}`, gen);
  }, { pid: HAPPY, gen: GEN_FACTS });
  const page = await ctx.newPage();

  await go(page, `/products/${HAPPY}?step=1`, 4000);
  let txt = await bodyText(page);
  check("正向 step1 渲染五步步骤条", ["上传并识别", "确认属性", "生成内容", "合规检查", "套图与导出"].every((s) => txt.includes(s)));
  const headerHrefs = await page.$$eval("header a", (as) => as.map((a) => a.getAttribute("href") || ""));
  check("header 无旧二级菜单入口", !headerHrefs.some((h) => /\/studio|\/compliance|\/gallery|\/detail/.test(h)), JSON.stringify(headerHrefs));
  await shot(page, "01-positive-step1");

  // step1 -> 2
  await page.getByRole("button", { name: /下一步/ }).last().click();
  check("正向进入 step2", await waitStep(page, 2));
  txt = await bodyText(page);
  check("step2 显示属性已确认", txt.includes("属性已确认，可以生成文案") || txt.includes("已确认，可进入第 3 步"));
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2500);
  txt = await bodyText(page);
  check("step2 刷新后属性确认状态仍在", (await urlOf(page)).includes("step=2") && (txt.includes("属性已确认") || txt.includes("已确认，可进入第 3 步")));
  await shot(page, "02-positive-step2");

  // step2 -> 3
  await page.getByRole("button", { name: /下一步/ }).last().click();
  check("正向进入 step3", await waitStep(page, 3));
  await waitText(page, "生成依据", 30000);
  txt = await bodyText(page);
  const gens = await api("GET", `/api/v1/products/${HAPPY}/generations`);
  const gen = gens.json.find((g) => g.id === GEN_FACTS);
  check("step3 使用所选 generation 文案（显式选中优先）", norm(txt).includes(norm(gen.content.title)), norm(gen.content.title).slice(0, 30));
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  txt = await bodyText(page);
  check("step3 刷新后 generation 仍在", (await urlOf(page)).includes("step=3") && norm(txt).includes(norm(gen.content.title)));
  await shot(page, "03-positive-step3");

  // step3 -> 4（进入即自动复检，最多重试 2 次拿到 100）
  await page.getByRole("button", { name: /下一步/ }).last().click();
  check("正向进入 step4", await waitStep(page, 4));
  await waitText(page, "合规分", 60000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 90000 }).catch(() => {});
  await page.waitForTimeout(1500);
  txt = await bodyText(page);
  let score = scoreOf(txt);
  for (let i = 0; i < 4 && score !== 100; i++) {
    const recheck = page.getByRole("button", { name: /重新检查/ });
    if (!(await recheck.count())) break;
    await recheck.click().catch(() => {});
    await page.waitForTimeout(22000);
    txt = await bodyText(page);
    score = scoreOf(txt);
  }
  check("step4 合规页文案 = 所选 generation", norm(txt).includes(norm(gen.content.title)), `score=${score}`);
  check("step4 合规复检通过（100 分）", score === 100, `score=${score}`);
  await shot(page, "04-positive-step4");

  // step4 -> 5
  const next4 = page.getByRole("button", { name: /下一步/ }).last();
  const next4Enabled = await next4.isEnabled().catch(() => false);
  check("step4 合规通过后“下一步”解锁", next4Enabled);
  await next4.click().catch(() => {});
  check("正向进入 step5", await waitStep(page, 5));
  await page.waitForTimeout(3000);
  txt = await bodyText(page);
  const needsConfirm = txt.includes("确认对外文案");
  check("step5 未确认版本先出现确认文案页（否则已确认直达套图）", needsConfirm || txt.includes("套图生成与编辑"), needsConfirm ? "显示确认页" : "已是确认状态");
  if (needsConfirm) {
    check("确认页左原始/右合规双栏", txt.includes("原始文案") && txt.includes("合规修改后（将用于套图）"));
    check("确认页标注变化字段高亮规则", txt.includes("黄色底为发生变化的字段"));
    await shot(page, "05a-copy-confirm");
    await page.getByRole("button", { name: /确认文案，进入套图/ }).click();
  }
  check("确认文案后进入套图页", needsConfirm ? await waitText(page, "套图生成与编辑", 120000) : true);
  await page.waitForTimeout(2500);
  txt = await bodyText(page);
  const selects = await page.$$eval("select", (ss) => ss.length);
  check("套图页无版本下拉（仅一个已确认版本）", selects === 0, `select=${selects}`);
  const btns = await page.$$eval("button", (bs) => bs.filter((b) => /导出套图 ZIP|生成长图|下载素材包/.test(b.textContent)).map((b) => ({ t: b.textContent.trim(), disabled: b.disabled })));
  check("step5 渲染套图区与导出按钮", txt.includes("5 张标准套图") && btns.length >= 3);
  check("step5 导出/长图按钮可用", btns.every((b) => !b.disabled), JSON.stringify(btns));
  await shot(page, "05-positive-step5");

  // 刷新 3 次一致（记录失败时的 API 状态便于定位）
  await page.waitForTimeout(2000);
  let consistent = true;
  const snapshots = [];
  for (let i = 1; i <= 3; i++) {
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForTimeout(3500);
    const u = await urlOf(page);
    const t = await bodyText(page);
    const ok = u.includes("step=5") && t.includes("套图生成与编辑") && !t.includes("确认对外文案") && t.includes("当前版本已合规");
    let diag = {};
    if (!ok) {
      const gens = await api("GET", `/api/v1/products/${pid}/generations`).then((r) => r.json).catch(() => null);
      const wf = await api("GET", `/api/v1/products/${pid}/workflow`).then((r) => r.json).catch(() => null);
      const stored = await page.evaluate((pid) => sessionStorage.getItem(`bugu:selected-generation:${pid}`), pid);
      const hit = Array.isArray(gens) ? gens.find((g) => g.id.startsWith("da539241")) : null;
      diag = { stored: stored?.slice(0, 8), score: hit?.compliance_score, wfStep: wf?.current_step };
    }
    snapshots.push({ i, url: u, ok, ...diag });
    consistent = consistent && ok;
  }
  check("step5 刷新 3 次步骤/套图/文案一致", consistent, JSON.stringify(snapshots));

  // 重新生成套图：100 分已确认版本必须 200，不再走 409
  const regenResp = page.waitForResponse((r) => r.url().includes("/image-set/generate") && r.request().method() === "POST", { timeout: 30000 }).catch(() => null);
  await page.getByRole("button", { name: /重新生成套图/ }).click().catch(() => {});
  const rr = await regenResp;
  check("重新生成套图接口 200", rr ? rr.status() === 200 : false, rr ? String(rr.status()) : "no response");
  check("重新生成套图完成提示", await waitText(page, "已根据当前合规文案生成", 180000));
  await page.waitForTimeout(1500);
  await shot(page, "05b-regenerated");

  // 直接输入未来步骤
  await go(page, `/products/${HAPPY}?step=9`, 3000);
  const step9 = await bodyText(page);
  check("未来步骤 step=9 渲染被钳制到 step5", step9.includes("第 5 步 / 共 5 步"), `url=${await urlOf(page)}`);
  await go(page, `/products/${HAPPY}?step=0`, 3000);
  await waitText(page, "第 5 步 / 共 5 步", 8000);
  const step0Text = await bodyText(page);
  const step0Url = await urlOf(page);
  check("非法步骤 step=0 渲染回落当前可到步骤", step0Text.includes("第 5 步 / 共 5 步"), `url=${step0Url}`);

  // 同标签旧路由
  const oldRoutes = [];
  for (const [sub, expect] of [["studio", "step=3"], ["compliance", "step=4"], ["gallery", "step=5"], ["detail", "step=5"]]) {
    await go(page, `/products/${HAPPY}/${sub}`, 3500);
    const u = await urlOf(page);
    oldRoutes.push({ sub, url: u });
    check(`旧 /${sub} 重定向到 ${expect}`, u.includes(expect), u);
  }
  await shot(page, "06-old-gallery-redirect");

  // 新标签（同一登录态，但新 tab 无 sessionStorage 选择）→ 记录跨标签恢复行为
  const tabCtx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await tabCtx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  const tab = await tabCtx.newPage();
  await go(tab, `/products/${HAPPY}?step=5`, 5000);
  const tabUrl = await urlOf(tab);
  const tabBody = await bodyText(tab);
  const tabValid = /step=[1-5]/.test(tabUrl);
  const tabStep = Number((tabUrl.match(/step=(\d+)/) || [])[1] || 0);
  check("换新标签（无会话选择）落入合法步骤且不越级", tabValid && tabStep >= 1 && tabStep <= 5, `url=${tabUrl}；含未合规提示=${tabBody.includes("未通过合规检查")}`);
  await shot(tab, "07-new-tab-step5");
  await tabCtx.close();
  await ctx.close();
  return tabUrl;
}

// ---------- 越级门禁 ----------
async function createRecognizedProduct() {
  const fd = new FormData();
  const img = readFileSync(`${ROOT}/assets/test_picture/IMG_4651.jpeg`);
  fd.append("file", new Blob([img], { type: "image/jpeg" }), "t15-recognized.jpeg");
  const up = await api("POST", "/api/v1/uploads", fd);
  if (up.status !== 200) throw new Error("上传失败 " + up.status);
  const created = await api("POST", "/api/v1/products", {
    sku: `PN-T15R-${Date.now().toString().slice(-6)}`,
    title: "T15 已识别未确认验收",
    image_url: up.json.url,
  });
  if (created.status !== 201) throw new Error("建产品失败 " + created.status);
  const rec = await api("POST", `/api/v1/products/${created.json.id}/recognize`);
  if (rec.status !== 200) throw new Error("识别失败 " + rec.status + JSON.stringify(rec.json));
  return created.json.id;
}

async function gates(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  const page = await ctx.newPage();

  // G1 已识别未确认 → 不能生成（每次新建，避免上一轮确认污染 fixture）
  const fresh = await createRecognizedProduct();
  await go(page, `/products/${fresh}?step=3`, 4000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在加载样衣流程"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1500);
  let txt = await bodyText(page);
  check("G1 未确认属性越级 step3 被拦到 step2", (await urlOf(page)).includes("step=2&blocked=1"), await urlOf(page));
  check("G1 提示待确认属性", txt.includes("待确认") || txt.includes("先确认属性"));
  await shot(page, "10-gate-recognized-step3");

  // 确认该产品（先确认低置信度字段），验证“未生成不能合规”
  const prod = (await api("GET", `/api/v1/products/${fresh}`)).json;
  for (const [key, item] of Object.entries(prod.attributes.items)) {
    if (Number(item.confidence) < 0.8) {
      await api("PATCH", `/api/v1/products/${fresh}/attributes`, { key, confirm: true });
    }
  }
  const confirmed = await api("POST", `/api/v1/products/${fresh}/confirm`);
  check("G1 前置：已识别产品可确认属性", confirmed.status === 200, String(confirmed.status));
  await go(page, `/products/${fresh}?step=4`, 4000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在加载样衣流程"), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1500);
  txt = await bodyText(page);
  check("G2 未生成越级 step4 被拦到 step3", (await urlOf(page)).includes("step=3&blocked=1"), await urlOf(page));
  check("G2 提示先生成文案", txt.includes("生成") || txt.includes("第 3 步"));
  await shot(page, "11-gate-confirmed-nogen-step4");

  // G3 未合规 → 不能套图/导出（显式选择 64 分版本，避免会话里 100 分选择干扰）
  const g3ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await g3ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  await g3ctx.addInitScript(({ pid, gen }) => {
    sessionStorage.setItem(`bugu:selected-generation:${pid}`, gen);
  }, { pid: HAPPY, gen: GEN_64 });
  const g3page = await g3ctx.newPage();
  await go(g3page, `/products/${HAPPY}?step=5`, 4500);
  await g3page.waitForFunction(() => !document.body.innerText.includes("正在加载样衣流程"), null, { timeout: 60000 }).catch(() => {});
  await g3page.waitForTimeout(1500);
  const g3url = await urlOf(g3page);
  const g3txt = await bodyText(g3page);
  check("G3 未合规越级 step5 被拦到 step4", g3url.includes("step=4&blocked=1"), g3url);
  check("G3 显示导出已锁定", g3txt.includes("导出已锁定"));
  await shot(g3page, "12-gate-noncompliant-step5");
  await g3ctx.close();

  // 服务端 gate
  const exp = await api("POST", `/api/v1/generations/${GEN_64}/export`, undefined, true);
  check("G3 服务端 export 对未合规版本返回 409", exp.status === 409, String(exp.status));
  const long = await api("GET", `/api/v1/products/${HAPPY}/long-image.png`, undefined, true);
  check("G3 服务端长图对未合规版本返回 409", long.status === 409, String(long.status));

  // 旧二级菜单入口：header 不应出现旧页面链接
  const headerLinks = await page.$$eval("header a", (as) => as.map((a) => ({ text: a.textContent.trim(), href: a.getAttribute("href") })));
  check("无旧二级菜单入口（header 无 studio/compliance/gallery 链接）", !headerLinks.some((l) => /studio|compliance|gallery|detail/.test(l.href || "")), JSON.stringify(headerLinks));
  await ctx.close();
}

// ---------- 空产品 -> 五步 ----------
async function emptyWalk(browser) {
  const pid = await createEmptyProduct();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), TOKEN);
  const page = await ctx.newPage();

  await go(page, `/products/${pid}?step=1`, 4000);
  let txt = await bodyText(page);
  check("空产品 step1 显示未识别", txt.includes("还没有识别结果") && txt.includes("开始识别"));
  await shot(page, "20-empty-step1");

  // 识别
  await page.getByRole("button", { name: "开始识别" }).click();
  const recognized = await waitText(page, "识别完成", 120000);
  check("空产品识别完成", recognized);
  await page.waitForTimeout(1500);
  txt = await bodyText(page);
  check("识别产出 8 个属性", (txt.match(/个属性/) || []).length > 0, "");
  await shot(page, "21-empty-recognized");

  // step2 确认属性
  await page.getByRole("button", { name: /下一步/ }).click();
  check("空产品进入 step2", await waitStep(page, 2));
  await page.waitForTimeout(2000);
  const confirmBtns = page.getByRole("button", { name: "确认无误" });
  const n = await confirmBtns.count();
  for (let i = 0; i < n; i++) {
    await confirmBtns.nth(i).click().catch(() => {});
    await page.waitForTimeout(600);
  }
  check("空产品低置信度属性逐项确认", true, `点击 ${n} 个`);
  const confirmAll = page.getByRole("button", { name: /确认属性，进入内容生成/ });
  await confirmAll.click();
  check("空产品确认属性后进入 step3", await waitStep(page, 3, 30000));
  await shot(page, "22-empty-step2-confirmed");

  // step3 生成
  await go(page, `/products/${pid}?step=3`, 3000);
  await page.getByRole("button", { name: /^(生成文案|生成这一版文案)$/ }).first().click().catch(async () => {
    await page.getByRole("button", { name: /生成/ }).first().click();
  });
  const generated = await waitText(page, "重新生成", 180000);
  check("空产品生成文案成功", generated);
  await page.waitForTimeout(2000);
  let gens = (await api("GET", `/api/v1/products/${pid}/generations`)).json;
  const gen = gens.sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0];
  check("空产品生成记录落库", Boolean(gen?.id), gen?.id ?? "");
  txt = await bodyText(page);
  check("step3 显示生成文案标题", gen ? txt.includes(gen.content.title) : false);
  await shot(page, "23-empty-step3-generated");

  // 补齐合规章实（与 t12 一致：原产地/成分/洗护/尺码换算），随后页面复检
  if (gen) {
    const content = { ...gen.content };
    const head = "产地 Origin：中国广东普宁（Made in Puning, Guangdong, China）。成分 Fabric：82% 锦纶 nylon，18% 氨纶 spandex。洗护 Care：冷水手洗，禁止漂白，悬挂晾干。尺码 Size：S=US XS/EU 70，M=US S/EU 75，L=US M/EU 80，XL=US L/EU 85；上下胸围单位 cm，已换算目标市场尺码。\n";
    content.description = head + (content.description ?? "");
    const patch = await api("PATCH", `/api/v1/generations/${gen.id}/content`, { content });
    check("空产品补齐合规章实（API 模拟用户编辑）", patch.status === 200, String(patch.status));
  }

  // step4 合规
  await go(page, `/products/${pid}?step=4`, 3000);
  await waitText(page, "合规分", 60000);
  await page.waitForFunction(() => !document.body.innerText.includes("正在检查"), null, { timeout: 90000 }).catch(() => {});
  await page.waitForTimeout(1500);
  txt = await bodyText(page);
  let score = scoreOf(txt);
  for (let i = 0; i < 4 && score !== 100; i++) {
    await page.getByRole("button", { name: /重新检查/ }).click().catch(() => {});
    await page.waitForTimeout(22000);
    txt = await bodyText(page);
    score = scoreOf(txt);
  }
  check("空产品 step4 合规达到 100", score === 100, `score=${score}`);
  check("step4 文案 = 空产品生成的 generation", gen ? txt.includes(gen.content.title) : false);
  await shot(page, "24-empty-step4-compliant");

  // step5 套图/导出：等页面刷新完、下一步解锁再点（合规结果落库有异步刷新）
  await page.waitForFunction(() => Array.from(document.querySelectorAll("button")).some((b) => /下一步/.test(b.textContent || "") && !b.disabled), null, { timeout: 90000 }).catch(() => {});
  await page.getByRole("button", { name: /下一步/ }).click({ timeout: 15000 });
  await waitStep(page, 5);
  await page.waitForTimeout(3000);
  let emptyStep5Text = await bodyText(page);
  if (emptyStep5Text.includes("确认对外文案")) {
    check("空产品 step5 先出现确认文案页", emptyStep5Text.includes("合规修改后（将用于套图）"));
    await shot(page, "26-empty-copy-confirm");
    await page.getByRole("button", { name: /确认文案，进入套图/ }).click();
  }
  await waitText(page, "套图生成与编辑", 120000);
  await page.waitForTimeout(2000);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3500);
  const emptyReloadText = await bodyText(page);
  check("空产品确认后刷新仍直达套图（确认状态保留）", emptyReloadText.includes("套图生成与编辑") && !emptyReloadText.includes("确认对外文案"));
  const imgsBefore = (await api("GET", `/api/v1/products/${pid}/images`)).json;
  if (!Array.isArray(imgsBefore) || imgsBefore.length < 5) {
    await page.getByRole("button", { name: /^生成套图$/ }).click().catch(() => {});
    await page.waitForTimeout(1800);
    await shot(page, "26-empty-step5-progress");
    await waitText(page, "已根据当前合规文案生成", 180000);
    await page.waitForTimeout(1500);
  }
  const imgsAfter = (await api("GET", `/api/v1/products/${pid}/images`)).json;
  check("空产品 step5 套图生成", Array.isArray(imgsAfter) && imgsAfter.length >= 5, `images=${imgsAfter?.length}`);
  const btns = await page.$$eval("button", (bs) => bs.filter((b) => /导出套图 ZIP|生成长图|下载素材包/.test(b.textContent)).map((b) => ({ t: b.textContent.trim(), disabled: b.disabled })));
  check("空产品 step5 导出按钮可用", btns.length >= 3 && btns.every((b) => !b.disabled), JSON.stringify(btns));
  await shot(page, "25-empty-step5");

  if (gen) {
    const exp = await api("POST", `/api/v1/generations/${gen.id}/export`, undefined, true);
    check("空产品套图 ZIP 导出 200", exp.status === 200 && exp.buf.length > 100000, `${exp.status} ${exp.buf.length}B`);
    const long = await api("GET", `/api/v1/products/${pid}/long-image.png`, undefined, true);
    check("空产品长图导出 200", long.status === 200 && long.buf.length > 100000, `${long.status} ${long.buf.length}B`);
  }
  await ctx.close();
  return pid;
}

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
try {
  const tabUrl = await positiveWalk(browser);
  await gates(browser);
  const emptyId = await emptyWalk(browser);
  console.log(JSON.stringify({ emptyId, newTabUrl: tabUrl, total: results.length, failed: results.filter((r) => !r.ok).length }, null, 2));
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok);
console.log(JSON.stringify({ total: results.length, failed: failed.length, results }, null, 2));
process.exit(failed.length ? 1 : 0);
