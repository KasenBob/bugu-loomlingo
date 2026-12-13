// t21 phase B: API-level guard verification (six fixes) + image set/exports.
import { readFileSync, writeFileSync } from "node:fs";

const API = "http://127.0.0.1:8000/api/v1";
const ROOT = "/Users/kasenbob/Documents/DSH/Workplace/布谷织译";
const STATE = `${ROOT}/docs/交付文档/evidence/t21/state.json`;
const state = JSON.parse(readFileSync(STATE, "utf8"));
const { token, product_id: pid, en_id: enId, zh_id: zhId } = state;
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const evidence = [];
const results = [];

async function api(method, path, { json, form, auth = true } = {}) {
  const headers = {};
  if (auth) headers.Authorization = `Bearer ${token}`;
  let body;
  if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  if (form) body = form;
  const res = await fetch(`${API}${path}`, { method, headers, body });
  const buf = Buffer.from(await res.arrayBuffer());
  let data = null;
  try { data = JSON.parse(buf.toString("utf8")); } catch { data = buf; }
  evidence.push({ method, path, status: res.status, at: new Date().toISOString() });
  log(method, path, "→", res.status, res.status >= 400 ? JSON.stringify(data)?.slice(0, 160) : "");
  return { status: res.status, data, buf, headers: res.headers };
}
async function ok(method, path, opts) {
  const r = await api(method, path, opts);
  if (r.status >= 400) throw new Error(`${method} ${path} → ${r.status} ${JSON.stringify(r.data)}`);
  return r.data;
}
function check(name, pass, detail) {
  results.push({ name, pass: Boolean(pass), detail });
  log(pass ? "PASS" : "FAIL", name, detail ?? "");
}

async function main() {
  // 1. workflow reflects active en (100, unconfirmed) → step 5
  let wf = await ok("GET", `/products/${pid}/workflow`);
  check("active=en 且 step5 待确认", wf.active_generation_id === enId && wf.current_step === 5,
    `active=${wf.active_generation_id?.slice(0, 8)} step=${wf.current_step} score=${wf.compliance_score}`);

  // 2. unconfirmed export → 409 (generation + product zip)
  let r = await api("POST", `/generations/${enId}/export`, { json: {} });
  check("未确认文案导出 409", r.status === 409, String(r.data?.detail));
  r = await api("GET", `/products/${pid}/images/export`);
  check("未确认产品素材包 409", r.status === 409, String(r.data?.detail));

  // 3. confirm must target active generation
  r = await api("POST", `/generations/${zhId}/confirm`);
  check("非 active 版本确认 409", r.status === 409, String(r.data?.detail));

  // 4. switch active to zh → workflow drops to step 4, refresh-consistent
  await ok("PATCH", `/products/${pid}/active-generation`, { json: { generation_id: zhId } });
  wf = await ok("GET", `/products/${pid}/workflow`);
  check("active 切换 zh 后 workflow step4", wf.active_generation_id === zhId && wf.current_step === 4 && wf.compliance_score === 96,
    `step=${wf.current_step} score=${wf.compliance_score}`);

  // 5. unconfirmed zh export still 409, then confirm (pure write, no score gate) and low-score image-set 409
  const zhBefore = (await ok("GET", `/products/${pid}/generations`)).find((g) => g.id === zhId);
  if (zhBefore?.content_confirmed_at === null) {
    r = await api("POST", `/generations/${zhId}/export`, { json: {} });
    check("zh 未确认导出 409", r.status === 409, String(r.data?.detail));
  } else {
    check("zh 未确认导出 409（zh 已确认，由 en 用例覆盖）", true, "already confirmed");
  }
  const zhConfirmed = await api("POST", `/generations/${zhId}/confirm`);
  check("低分文案确认成功（confirm 不卡分数）", zhConfirmed.status === 200,
    `score=${zhConfirmed.data?.compliance_score}`);
  r = await api("POST", `/products/${pid}/image-set/generate`, { json: { generation_id: zhId } });
  check("低分版本生成套图 409", r.status === 409, String(r.data?.detail));

  // 6. switch back to en, image set + long image + exports
  await ok("PATCH", `/products/${pid}/active-generation`, { json: { generation_id: enId } });
  const enConfirm = await api("POST", `/generations/${enId}/confirm`);
  check("100 分 active 文案确认 200", enConfirm.status === 200, `score=${enConfirm.data?.compliance_score}`);
  const set = await ok("POST", `/products/${pid}/image-set/generate`, { json: { generation_id: enId } });
  check("100 分 active 生成套图 5 张", Array.isArray(set) && set.length >= 5,
    `${set.length} images, kinds=${set.map((i) => i.kind).join(",")}`);

  const long = await api("GET", `/products/${pid}/long-image.png`);
  check("长图生成 200 且为 PNG", long.status === 200 && long.buf.length > 100_000,
    `${long.status} ${long.headers.get("content-type")} ${long.buf.length}B`);

  const zip = await api("GET", `/products/${pid}/images/export`);
  check("套图 ZIP 导出 200", zip.status === 200 && zip.buf.length > 100_000,
    `${zip.status} ${zip.headers.get("content-type")} ${zip.buf.length}B`);

  const genExport = await api("POST", `/generations/${zhId}/export`, { json: {} });
  check("已确认 zh 导出 200", genExport.status === 200, `${genExport.status} ${genExport.buf.length}B`);

  // 7. batch generation: 12 items, exactly 3 zh originals (one per platform)
  const t0 = Date.now();
  const batch = await ok("POST", `/products/${pid}/generations/batch`, { json: { force: false } });
  const items = batch.items || [];
  const zh = items.filter((g) => g.language === "zh");
  const foreign = items.filter((g) => g.language !== "zh");
  const zhPlatforms = new Set(zh.map((g) => g.platform));
  check("批量生成返回 12 条（3 zh + 9 外语）", items.length === 12 && zh.length === 3 && foreign.length === 9,
    `${items.length} total / zh ${zh.length} / foreign ${foreign.length} in ${Date.now() - t0}ms`);
  check("批量中文原版按平台各 1 条", zhPlatforms.size === 3, [...zhPlatforms].join(","));

  // 8. compliance commit ignores forged checks: force bad copy then submit all-pass checks
  const victim = zh[0]?.id;
  await ok("PATCH", `/generations/${victim}/content`, {
    json: {
      content: {
        title: "Best Seller 100% Push-Up Bra",
        description: "Last chance 30% off. 聚拢丰胸 no origin.",
        bullets: [],
        keywords: [],
        fabric: "",
        care: "",
      },
    },
  });
  const forged = Array.from({ length: 8 }, (_, i) => ({
    rule_id: ["COMPOSITION", "SIZE_CHART", "ORIGIN", "IMAGE", "CLAIM_EFFICACY", "ABSOLUTE", "PROMO", "IP"][i],
    category: "forged",
    level: "pass",
    message: "client says pass",
    suggestion: "",
    location: "x",
  }));
  const commit = await ok("POST", `/generations/${victim}/compliance/commit`, {
    json: { checks: forged },
  });
  check("伪造全 pass checks 无法提分", commit.score < 100,
    `server score=${commit.score} warns=${JSON.stringify(commit.counts)}`);
  const after = (await ok("GET", `/products/${pid}/generations`)).find((g) => g.id === victim);
  check("commit 分数落库一致", after && after.compliance_score === commit.score,
    `db=${after?.compliance_score} response=${commit.score}`);

  // 9. unauthenticated writes → 401
  let u = await api("POST", "/products", { json: { title: "unauth" }, auth: false });
  check("未登录创建产品 401", u.status === 401, String(u.data?.detail));
  u = await api("POST", `/products/${pid}/generate`, { auth: false, json: { platform: "tiktok", language: "en" } });
  check("未登录生成文案 401", u.status === 401, String(u.data?.detail));

  // restore active en for UI phase
  await ok("PATCH", `/products/${pid}/active-generation`, { json: { generation_id: enId } });

  state.results_b = results;
  state.api_evidence_b = evidence;
  state.batch = { total: items.length, zh: zh.map((g) => g.platform), foreign: foreign.length };
  state.assets = { images: set.length, long_bytes: long.buf.length, zip_bytes: zip.buf.length };
  writeFileSync(STATE, JSON.stringify(state, null, 2));
  const failed = results.filter((x) => !x.pass);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  if (failed.length) { console.error("FAILED:", JSON.stringify(failed, null, 2)); process.exitCode = 1; }
}

main().catch((err) => { console.error("FAILED", err.message); process.exitCode = 1; });
