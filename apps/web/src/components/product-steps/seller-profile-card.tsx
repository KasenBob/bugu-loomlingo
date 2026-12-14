"use client";

/**
 * 第 2 步「卖家资料 / 原产地 / 价格与活动」编辑卡（t90 前端新增）
 *
 * 位置：recognize-attributes-step.tsx 的第 2 步布局中，位于尺码表卡片之后。
 * 输入：product（父组件刚拉取的完整商品）；onSaved(updated) 把 PATCH 后的商品回写给父组件。
 * 输出：调用 updateProduct 局部更新商品；空输入显式传 null 表示“未提供/清空”，
 *       不伪造默认值（假数据会让 TikTok 平台规则误判为通过）。
 * 依赖：lib/api 的 updateProduct、Product 类型；lib/auth 的 useAuth 仅用于只读提示。
 * 阅读顺序：格式化工具 → 表单草稿状态 → save() 校验与 PATCH → 表单 JSX。
 *
 * 学生容易踩的坑：
 * - 这个组件用 `key={product.id}` 挂载：不要在 useEffect 里 setState 回填草稿，
 *   既会触发项目里的 react-hooks/set-state-in-effect 规则，也会覆盖用户正在输入的内容。
 * - 价格历史每行必须是 `YYYY-MM-DD,价格`，和后端 t88 契约一致；
 *   活动记录必须是 JSON 对象，数组/字符串都会被后端 422 拒绝。
 * - 只有 admin/labeler/user 可以修改；reviewer 是只读评审角色，仅展示字段。
 */

import { useState } from "react";

import { useAuth } from "@/components/auth-provider";
import {
  updateProduct,
  type Product,
  type ProductUpdateInput,
} from "@/lib/api";

const FIELD_CLASS =
  "mt-1 w-full rounded-md border border-[#d9e2e0] bg-white px-2 py-1.5 text-[11px] text-[#1f2a2a] outline-none placeholder:text-[#b5c1be] focus:border-[#0f6b5c] disabled:bg-[#f7faf9] disabled:text-[#8a9a9a]";

// 价格历史在界面上是“一行一条”的文本，提交前转成后端数组；格式错误返回 null。
function parsePriceHistory(raw: string): { date: string; price: number }[] | null {
  const rows: { date: string; price: number }[] = [];
  for (const line of raw.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)) {
    const parts = line.split(/[,，]/).map((item) => item.trim());
    if (parts.length !== 2) return null;
    const [date, priceRaw] = parts;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
    const price = Number(priceRaw);
    if (!Number.isFinite(price) || price < 0) return null;
    rows.push({ date, price });
  }
  return rows;
}

// 活动记录用 JSON 对象编辑；空文本代表清空（null），非法 JSON / 数组返回 null 表示校验失败。
function parseActivityRecord(raw: string): Record<string, unknown> | null {
  const trimmed = raw.trim();
  if (!trimmed) return {};
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
}

function formatPriceHistory(rows: Product["price_history"]): string {
  return (rows ?? []).map((row) => `${row.date},${row.price}`).join("\n");
}

function formatActivity(record: Product["activity_record"]): string {
  return record && Object.keys(record).length ? JSON.stringify(record) : "";
}

// 可选数字输入：空 => null（清空），非法 => NaN 由调用处拦截。
function parseOptionalNumber(raw: string): number | null | "invalid" {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const value = Number(trimmed);
  return Number.isFinite(value) && value >= 0 ? value : "invalid";
}

export function SellerProfileCard({
  product,
  onSaved,
}: {
  product: Product;
  onSaved: (updated: Product) => void;
}) {
  const { user } = useAuth();
  const canEdit =
    !!user && ["admin", "labeler", "user"].includes(user.role);

  const [contactName, setContactName] = useState(product.contact_name ?? "");
  const [contactPhone, setContactPhone] = useState(product.contact_phone ?? "");
  const [contactEmail, setContactEmail] = useState(product.contact_email ?? "");
  const [contactAddress, setContactAddress] = useState(product.contact_address ?? "");
  const [responseTime, setResponseTime] = useState(product.response_time ?? "");
  const [originCountry, setOriginCountry] = useState(product.origin_country ?? "");
  const [importedGoods, setImportedGoods] = useState<"unknown" | "Yes" | "No">(
    product.imported_goods === "Yes" || product.imported_goods === "No"
      ? product.imported_goods
      : "unknown",
  );
  const [priceHistoryText, setPriceHistoryText] = useState(
    formatPriceHistory(product.price_history),
  );
  const [marketReferencePrice, setMarketReferencePrice] = useState(
    product.market_reference_price == null ? "" : String(product.market_reference_price),
  );
  const [activityRecordText, setActivityRecordText] = useState(
    formatActivity(product.activity_record),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);

  async function save() {
    if (!canEdit || saving) return;
    const priceHistory = parsePriceHistory(priceHistoryText);
    const activityRecord = parseActivityRecord(activityRecordText);
    const marketReference = parseOptionalNumber(marketReferencePrice);
    if (priceHistory === null) {
      setError("价格历史请按每行“YYYY-MM-DD,价格”填写，例如 2026-01-01,39.9。");
      return;
    }
    if (activityRecord === null) {
      setError('活动记录需填 JSON 对象，例如 {"campaign":"开年促销"}。');
      return;
    }
    if (marketReference === "invalid") {
      setError("市场参考价需填非负数字；不想提供请留空。");
      return;
    }
    setSaving(true);
    setError(null);
    setSavedNotice(false);
    try {
      // 全部字段都显式 PATCH：空字符串→null 表示清空为“未提供”，
      // 这样用户删掉已填资料后，后端不会残留旧值导致平台规则继续按旧值判定。
      const input: ProductUpdateInput = {
        contact_name: contactName.trim() || null,
        contact_phone: contactPhone.trim() || null,
        contact_email: contactEmail.trim() || null,
        contact_address: contactAddress.trim() || null,
        response_time: responseTime.trim() || null,
        origin_country: originCountry.trim() || null,
        imported_goods: importedGoods === "unknown" ? null : importedGoods,
        price_history: priceHistory.length ? priceHistory : null,
        market_reference_price: marketReference,
        activity_record: activityRecord && Object.keys(activityRecord).length ? activityRecord : null,
      };
      const updated = await updateProduct(product.id, input);
      onSaved(updated);
      setSavedNotice(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败，请重试。");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="mt-5 rounded-2xl border border-[#e1e9e6] bg-white p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold">卖家资料与平台数据源（t88/t89）</h2>
          <p className="mt-1 text-[10px] leading-5 text-[#8a9a9a]">
            供 TikTok 地区规则使用：卖家联系信息对应 IP-003 人工复核字段；原产地/进口商品对应 ORIGIN；
            价格历史/市场参考价/活动记录对应促销规则。全部可选，留空=未提供，规则会显示为未判定而不是通过。
          </p>
        </div>
        <span className="shrink-0 rounded-full border border-[#cfe0da] bg-[#f7faf9] px-2.5 py-0.5 text-[9px] text-[#5b6b6b]">
          {canEdit ? "可编辑" : "当前角色只读"}
        </span>
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div>
          <div className="flex items-center justify-between gap-2 text-[10px] font-medium text-[#5b6b6b]">
            <span>卖家联系信息</span>
            <span className="font-normal text-[#8a9a9a]">人工录入</span>
          </div>
          <div className="mt-1 grid grid-cols-2 gap-2">
            <input
              aria-label="卖家联系人"
              className={FIELD_CLASS}
              disabled={!canEdit}
              maxLength={100}
              onChange={(event) => setContactName(event.target.value)}
              placeholder="联系人（未提供）"
              value={contactName}
            />
            <input
              aria-label="卖家联系电话"
              className={FIELD_CLASS}
              disabled={!canEdit}
              maxLength={60}
              onChange={(event) => setContactPhone(event.target.value)}
              placeholder="联系电话（未提供）"
              value={contactPhone}
            />
            <input
              aria-label="卖家联系邮箱"
              className={FIELD_CLASS}
              disabled={!canEdit}
              maxLength={200}
              onChange={(event) => setContactEmail(event.target.value)}
              placeholder="联系邮箱（未提供）"
              value={contactEmail}
            />
            <input
              aria-label="回复时效"
              className={FIELD_CLASS}
              disabled={!canEdit}
              maxLength={60}
              onChange={(event) => setResponseTime(event.target.value)}
              placeholder="回复时效（未提供）"
              value={responseTime}
            />
            <input
              aria-label="卖家联系地址"
              className={`${FIELD_CLASS} col-span-2`}
              disabled={!canEdit}
              maxLength={500}
              onChange={(event) => setContactAddress(event.target.value)}
              placeholder="联系地址（未提供）"
              value={contactAddress}
            />
          </div>
        </div>

        <div>
          <div className="flex items-center justify-between gap-2 text-[10px] font-medium text-[#5b6b6b]">
            <span>原产地 / 进口商品 / 价格与活动</span>
            <span className="font-normal text-[#8a9a9a]">人工录入</span>
          </div>
          <div className="mt-1 grid grid-cols-2 gap-2">
            <input
              aria-label="原产国"
              className={FIELD_CLASS}
              disabled={!canEdit}
              maxLength={200}
              onChange={(event) => setOriginCountry(event.target.value)}
              placeholder="原产国，如 China（未提供）"
              value={originCountry}
            />
            <select
              aria-label="是否进口商品"
              className={FIELD_CLASS}
              disabled={!canEdit}
              onChange={(event) =>
                setImportedGoods(event.target.value as "unknown" | "Yes" | "No")
              }
              value={importedGoods}
            >
              <option value="unknown">进口商品（未提供）</option>
              <option value="Yes">Yes · 是进口商品</option>
              <option value="No">No · 非进口商品</option>
            </select>
            <input
              aria-label="市场参考价"
              className={FIELD_CLASS}
              disabled={!canEdit}
              inputMode="decimal"
              onChange={(event) => setMarketReferencePrice(event.target.value)}
              placeholder="市场参考价（未提供）"
              value={marketReferencePrice}
            />
            <div className="col-span-2">
              <textarea
                aria-label="价格历史"
                className={FIELD_CLASS}
                disabled={!canEdit}
                onChange={(event) => setPriceHistoryText(event.target.value)}
                placeholder={"价格历史：每行 YYYY-MM-DD,价格，如 2026-01-01,39.9"}
                rows={2}
                value={priceHistoryText}
              />
            </div>
            <div className="col-span-2">
              <textarea
                aria-label="活动记录"
                className={FIELD_CLASS}
                disabled={!canEdit}
                onChange={(event) => setActivityRecordText(event.target.value)}
                placeholder={'活动记录 JSON，如 {"campaign":"开年促销"}'}
                rows={2}
                value={activityRecordText}
              />
            </div>
          </div>
        </div>
      </div>

      {error ? (
        <p className="mt-3 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">{error}</p>
      ) : null}
      {savedNotice ? (
        <p className="mt-3 rounded-lg bg-[#eaf4f0] px-3 py-2 text-xs text-[#0f6b5c]">
          已保存。请重新运行第 4 步合规检查，平台规则会按最新资料重算。
        </p>
      ) : null}

      {canEdit ? (
        <div className="mt-4 flex justify-end">
          <button
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-xs font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:bg-[#9fb8b1]"
            disabled={saving}
            onClick={save}
            type="button"
          >
            {saving ? "保存中…" : "保存卖家资料"}
          </button>
        </div>
      ) : null}
    </section>
  );
}
