/**
 * t14 五步向导验收脚本
 * 运行：node docs/交付文档/evidence/t14/verify-wizard.mjs
 * 依赖：本机 Chrome + playwright-core（DSH 桌面端自带）
 * 环境变量：BUGU_WEB / BUGU_API / BUGU_USER / BUGU_PASS
 */
import { createRequire } from "node:module";
const require = createRequire("/Users/kasenbob/.dsh/profiles/desktop/node_modules/");
const { chromium } = require("playwright-core");

const BASE = process.env.BUGU_WEB ?? "http://127.0.0.1:3000";
const API = process.env.BUGU_API ?? "http://127.0.0.1:8000";
const USER = process.env.BUGU_USER ?? "frontend_qa";
const PASS = process.env.BUGU_PASS ?? "Frontend-2026";
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
// 测试数据：已确认、有 7 张套图；最新版 73 分，旧版 da539241 为 100 分。
const HAPPY = "993b3706-0397-4705-ae94-0da3a6375b72";
const HAPPY_GEN_100 = "da539241-2453-4620-a810-cd26cfcdaec0";
const HAPPY_GEN_73 = "2ba54ca1-300a-4342-b374-4d13c4f8de6b";
const PARTIAL = "cea46c60-eab4-4702-9de3-ed5a23fdc13e";
const RECOGNIZED = "49a25ea2-cdbd-4991-a97a-7d76954e490f";
const OUT = new URL(".", import.meta.url).pathname;

const { access_token: token } = await fetch(`${API}/api/v1/auth/login`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username: USER, password: PASS }),
}).then((r) => r.json());

const results = [];
const check = (name, ok, detail = "") => results.push({ name, ok, detail });
const browser = await chromium.launch({ executablePath: CHROME, headless: true });

async function context(width, selected) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 } });
  await ctx.addInitScript((t) => localStorage.setItem("bugu_token", t), token);
  if (selected) {
    await ctx.addInitScript(({ pid, gen }) => {
      sessionStorage.setItem(`bugu:selected-generation:${pid}`, gen);
      sessionStorage.setItem(`bugu:studio:${pid}`, gen);
    }, { pid: HAPPY, gen: selected });
  }
  return ctx;
}
const go = async (page, path) => {
  await page.goto(BASE + path, { waitUntil: "domcontentloaded", timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(3000);
};
const url = (page) => page.evaluate(() => location.pathname + location.search);
const text = (page) => page.evaluate(() => document.body.innerText);

// 1. 已合规版本：第 5 步直链、生成长图内联、刷新恢复
{
  const ctx = await context(1280, HAPPY_GEN_100);
  const page = await ctx.newPage();
  await go(page, `/products/${HAPPY}?step=5`);
  check("step5 直链可用（所选版本 100 分，workflow 仍为 4）", (await url(page)).includes("step=5"), await url(page));
  const body = await text(page);
  check("step5 渲染套图与导出", body.includes("5 张标准套图") && body.includes("导出套图 ZIP"));
  const buttons = await page.$$eval("button", (bs) =>
    bs.filter((b) => /生成长图|导出套图 ZIP|下载素材包/.test(b.textContent)).map((b) => ({ t: b.textContent.trim(), disabled: b.disabled })),
  );
  check("导出/长图按钮可点击", buttons.length >= 3 && buttons.every((b) => !b.disabled), JSON.stringify(buttons));
  await page.getByRole("button", { name: "生成长图" }).click();
  await page.waitForTimeout(5000);
  check("生成长图不跳页且内联预览", (await url(page)).includes("step=5") && (await page.$('img[alt="详情长图预览"]')) !== null);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1500);
  check("刷新后仍在第 5 步", (await url(page)).includes("step=5"), await url(page));
  await page.screenshot({ path: OUT + "step5-1280.png" });
  await ctx.close();
}

// 2. 旧版本 73 分：越级被拦 + 导出锁定
{
  const ctx = await context(1280, HAPPY_GEN_73);
  const page = await ctx.newPage();
  await go(page, `/products/${HAPPY}?step=5`);
  const body = await text(page);
  check("所选旧版本 73 分时第 5 步被拦", (await url(page)).includes("step=4&blocked=1"), await url(page));
  check("拦截提示含“73 分/第 5 步已锁定”", body.includes("73 分") && body.includes("第 5 步已锁定"));
  check("未合规第 5 步显示待解锁", body.includes("待解锁"));
  check("未合规不显示可点击导出（导出已锁定）", body.includes("导出已锁定"));
  await page.screenshot({ path: OUT + "blocked-old-generation-1280.png" });
  await ctx.close();
}

// 3. 94 分产品：step4 可访问、step5 锁定、越级拦截
{
  const ctx = await context(1280);
  const page = await ctx.newPage();
  await go(page, `/products/${PARTIAL}?step=4`);
  const body = await text(page);
  check("未通过合规的产品可进第 4 步", (await url(page)).includes("step=4"), await url(page));
  check("第 4 步显示导出已锁定/第 5 步待解锁", body.includes("导出已锁定") && body.includes("待解锁"));
  await go(page, `/products/${PARTIAL}?step=5`);
  check("94 分产品越级第 5 步被拦", (await url(page)).includes("blocked=1"), await url(page));
  await ctx.close();
}

// 4. 识别态产品越级被钳制 + 旧路由重定向
{
  const ctx = await context(1280);
  const page = await ctx.newPage();
  await go(page, `/products/${RECOGNIZED}?step=4`);
  check("识别态产品越级被钳制到第 2 步", (await url(page)).includes("step=2&blocked=1"), await url(page));
  for (const [sub, step] of [["studio", "step=3"], ["compliance", "step=4"], ["gallery", "step=5"], ["detail", "step=5"]]) {
    await go(page, `/products/${HAPPY}/${sub}`);
    check(`旧 /${sub} 路由重定向`, (await url(page)).includes(step), await url(page));
  }
  await ctx.close();
}

// 5. 1280/1440 横向溢出
for (const width of [1280, 1440]) {
  const ctx = await context(width);
  const page = await ctx.newPage();
  const pages = [
    ["列表", "/products"],
    ["上传", "/upload"],
    ["第1步", `/products/${HAPPY}?step=1`],
    ["第2步", `/products/${HAPPY}?step=2`],
    ["第3步", `/products/${HAPPY}?step=3`],
    ["第4步", `/products/${PARTIAL}?step=4`],
    ["第5步", `/products/${HAPPY}?step=5`],
  ];
  for (const [name, path] of pages) {
    await go(page, path);
    const m = await page.evaluate(() => ({
      iw: innerWidth,
      sw: document.documentElement.scrollWidth,
      offenders: [...document.querySelectorAll("body *")].filter((el) => el.getBoundingClientRect().right > innerWidth + 1).length,
    }));
    check(`${width}px 无横向溢出：${name}`, m.sw <= m.iw && m.offenders === 0, `scrollWidth=${m.sw} innerWidth=${m.iw} offenders=${m.offenders}`);
  }
  await ctx.close();
}

// 6. 1440 截图（复用上下文，确保第 5 步用 100 分版本）
{
  const ctx = await context(1440, HAPPY_GEN_100);
  const page = await ctx.newPage();
  for (const [name, path] of [["step5", `/products/${HAPPY}?step=5`], ["step1", `/products/${HAPPY}?step=1`], ["step2", `/products/${HAPPY}?step=2`], ["step4", `/products/${PARTIAL}?step=4`]]) {
    await go(page, path);
    await page.screenshot({ path: OUT + `${name}-1440.png` });
  }
  await ctx.close();
}

await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(JSON.stringify({ total: results.length, failed: failed.length, results }, null, 2));
process.exit(failed.length ? 1 : 0);
