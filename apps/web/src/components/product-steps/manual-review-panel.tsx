"use client";

/**
 * 第 4 步「人工复核确认」面板（t89 接口 / t90 前端 / t93 撤销驳回）
 *
 * 位置：平台参考页（/products/[id]/platform-ref）；合规 2.0 起仅作人工复核留痕，不影响导出闸门。
 * 输入：generationId（当前文案版本 id）、compliance（最近一次合规检查结果）、
 *       onRefreshed(next)（确认成功并重新检查后回写父组件）。
 * 输出：调用 createManualReview 提交 rule_id/fields/note，或调用 revokeManualReview /
 *       rejectManualReview 撤销/驳回，然后重新 checkCompliance；父组件用新结果刷新
 *       export_allowed、待确认规则与人工确认/撤销记录。
 * 依赖：lib/api 的 createManualReview / revokeManualReview / rejectManualReview /
 *       checkCompliance / ManualReview 类型；
 *       components/auth-provider 的 useAuth 判断角色（仅 admin/labeler/reviewer 可确认）。
 * 阅读顺序：可确认规则推导 → 确认函数 → 每行规则 UI（勾选 + 备注 + 确认人/时间）。
 *
 * 为什么这样写：
 * - 后端规定只有 manual-only skipped 的规则可以确认；缺数据（blocking）提交会被 409，
 *   前端只列出 manual_review_rule_ids 中的规则，不要给用户“点一下就能绕过”的错觉。
 * - 人工确认不会把规则变成“通过”，也不改合规分；它只记录人工已核对，导出门禁只看通用高风险。
 * - 确认动作以**服务端返回**为准：POST 成功后必须重新跑 checkCompliance 拿最新
 *   manual_review_confirmed / pending_rule_ids，不能前端自己把 pending 清掉。
 * 学生容易踩的坑：
 * - 勾选框是用户“声明已人工核对”，不勾时确认按钮必须禁用；
 * - 重复确认是幂等 upsert，允许改备注后再次确认；
 * - 403 表示当前角色无权限，409 表示规则不是 manual-only / 缺少字段，要原样展示中文错误。
 * - t93 撤销/驳回后后端只认 status=confirmed；前端不能自己把行改成“已确认”，必须重新
 *   checkCompliance 后再渲染，避免刷新后与平台参考页显示的记录不一致。撤销人/时间和原因来自
 *   同一条记录的审计字段，再次确认后仍会保留，不要覆盖丢失。
 */

import { useState } from "react";

import { useAuth } from "@/components/auth-provider";
import {
  checkCompliance,
  createManualReview,
  dataFieldLabel,
  rejectManualReview,
  revokeManualReview,
  type ComplianceResult,
  type ManualReview,
} from "@/lib/api";

type SkippedDetail = NonNullable<
  ComplianceResult["rules_skipped_details"]
>[number];

// 后端 t89 只允许确认 rule_id 出现在 manual_review_rule_ids 且 reason=missing_data、
// 所有 missing_fields 都属于 manual_fields 的规则（即“仅人工复核类 skipped”）。
function isManualOnlyRule(
  detail: SkippedDetail,
  manualFieldSet: Set<string>,
): boolean {
  if (detail.reason !== "missing_data") return false;
  const fields = detail.missing_fields ?? [];
  return fields.length > 0 && fields.every((field) => manualFieldSet.has(field));
}

function latestReview(
  reviews: ManualReview[] | undefined,
  ruleId: string,
): ManualReview | null {
  const matched = (reviews ?? []).filter((item) => item.rule_id === ruleId);
  return matched.length > 0 ? matched[matched.length - 1] : null;
}

export function ManualReviewPanel({
  generationId,
  compliance,
  onRefreshed,
}: {
  generationId: string;
  compliance: ComplianceResult;
  onRefreshed: (next: ComplianceResult) => void;
}) {
  const { user } = useAuth();
  const canConfirm =
    !!user && ["admin", "labeler", "reviewer"].includes(user.role);

  // 行内表单状态按 rule_id 保存；checkbox 只控制对应行按钮是否可点。
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [savingRule, setSavingRule] = useState<string | null>(null);
  const [savingAction, setSavingAction] = useState<
    "confirm" | "revoke" | "reject" | null
  >(null);
  // 撤销/驳回原因与“确认备注”分开保存，避免把确认时的备注误当成撤销原因提交。
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);

  const manualFieldSet = new Set(compliance.manual_fields ?? []);
  const manualRuleIds = compliance.manual_review_rule_ids ?? [];
  const pendingIds = compliance.manual_review_pending_rule_ids ?? [];
  const skippedDetails = compliance.rules_skipped_details ?? [];
  // flatMap 直接过滤掉“manual_rule_ids 有、但 rules_skipped_details 没给出明细”的规则，
  // 同时让 TypeScript 把 detail 收窄为非 undefined，避免渲染/提交处反复判空。
  const ruleDetails = manualRuleIds.flatMap((ruleId) => {
    const detail = skippedDetails.find((item) => item.rule_id === ruleId);
    if (!detail || !isManualOnlyRule(detail, manualFieldSet)) return [];
    return [{ ruleId, detail }];
  });
  const pendingSet = new Set(pendingIds);
  const allConfirmed =
    compliance.manual_review_confirmed === true && pendingIds.length === 0;

  async function confirmRule(ruleId: string, detail: SkippedDetail) {
    if (!canConfirm || savingRule) return;
    if (!checked[ruleId]) return;
    setSavingRule(ruleId);
    setSavingAction("confirm");
    setError(null);
    try {
      await createManualReview(generationId, {
        rule_id: ruleId,
        fields: detail.missing_fields ?? [],
        note: notes[ruleId]?.trim() || undefined,
      });
      // 以服务端重算结果为准：确认完成状态、剩余 pending 与留痕记录都可能变化。
      const fresh = await checkCompliance(generationId);
      onRefreshed(fresh);
    } catch (err) {
      const message =
        err instanceof Error && err.message
          ? err.message
          : "请稍后重试。";
      setError(`人工确认提交失败：${message}`);
    } finally {
      setSavingRule(null);
      setSavingAction(null);
    }
  }

  async function reviewDecision(ruleId: string, action: "revoke" | "reject") {
    if (!canConfirm || savingRule) return;
    setSavingRule(ruleId);
    setSavingAction(action);
    setError(null);
    try {
      const note = reviewNotes[ruleId]?.trim() || undefined;
      if (action === "revoke") {
        await revokeManualReview(generationId, ruleId, note);
      } else {
        await rejectManualReview(generationId, ruleId, note);
      }
      // 撤销/驳回会改变 pending_rule_ids 与留痕状态，必须重新跑合规检查，
      // 不能只在前端本地把该行改成“待确认”。
      const fresh = await checkCompliance(generationId);
      onRefreshed(fresh);
      setReviewNotes((current) => ({ ...current, [ruleId]: "" }));
    } catch (err) {
      const message =
        err instanceof Error && err.message
          ? err.message
          : "请稍后重试。";
      setError(
        action === "revoke"
          ? `撤销确认失败：${message}`
          : `驳回失败：${message}`,
      );
    } finally {
      setSavingRule(null);
      setSavingAction(null);
    }
  }

  if (manualRuleIds.length === 0) {
    return null;
  }

  return (
    <section className="mt-4 rounded-2xl border border-[#e1e9e6] bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">人工复核留痕（参考）</h2>
          <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
            仅“手动录入类”skipped 可逐条记录人工核对：确认只代表人工已核对，不代表规则自动通过，也不改变合规分；
            平台参考页不做导出拦截，导出门禁只看通用 8 条的高风险。缺数据/未实现类 skipped 不能在这里确认。
            已确认项可“撤销确认”或“驳回”（保留撤销/驳回人和时间）。
          </p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[9px] font-semibold ${
            allConfirmed
              ? "bg-[#0f6b5c] text-white"
              : "bg-[#c8912f] text-white"
          }`}
        >
          {allConfirmed
            ? "人工复核已全部确认"
            : `待确认 ${pendingIds.length || manualRuleIds.length} 项`}
        </span>
      </div>

      {allConfirmed ? (
        <p className="mt-3 rounded-lg border border-[#cfe0da] bg-[#f4faf7] px-3 py-2 text-[10px] leading-5 text-[#0f6b5c]">
          全部人工复核项已记录为已核对；确认人/时间见下表（不影响导出闸门）。
        </p>
      ) : (
        <p className="mt-3 rounded-lg border border-[#efd3a3] bg-[#fffaf1] px-3 py-2 text-[10px] leading-5 text-[#8a5a0a]">
          还有人工复核项未确认：仅影响平台参考留痕，不阻断导出；可逐条勾选“已人工核对”并保存记录。
          {pendingIds.length > 0 ? `（待确认：${pendingIds.join("、")}）` : ""}
        </p>
      )}

      {error ? (
        <p className="mt-3 rounded-lg border border-[#ecc5bd] bg-[#fbeae6] px-3 py-2 text-xs text-[#7a2a1e]">
          {error}
        </p>
      ) : null}

      <div className="mt-3 space-y-2">
        {ruleDetails.map(({ ruleId, detail }) => {
          const review = latestReview(compliance.manual_reviews, ruleId);
          const confirmed =
            review?.status === "confirmed" && !pendingSet.has(ruleId);
          const missingFields = detail.missing_fields ?? [];
          const disabled = !canConfirm || savingRule !== null;
          const statusLabel = confirmed
            ? "已确认"
            : review?.status === "revoked"
              ? "已撤销 · 待重新确认"
              : review?.status === "rejected"
                ? "已驳回 · 待重新确认"
                : "待确认";
          return (
            <div
              className={`rounded-xl border px-3 py-2.5 ${
                confirmed
                  ? "border-[#cfe0da] bg-[#f4faf7]"
                  : review?.status === "rejected"
                    ? "border-[#ecc5bd] bg-[#fbeae6]"
                    : "border-[#efd3a3] bg-[#fffaf1]"
              }`}
              key={ruleId}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] font-semibold">{ruleId}</span>
                  <span className="rounded-full border border-[#e6c27a] bg-white px-1.5 py-0.5 text-[9px] text-[#8a5a0a]">
                    manual-only skipped
                  </span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold ${
                      confirmed
                        ? "bg-[#0f6b5c] text-white"
                        : review?.status === "rejected"
                          ? "bg-[#b94a3a] text-white"
                          : "bg-[#c8912f] text-white"
                    }`}
                  >
                    {statusLabel}
                  </span>
                </div>
                {review?.confirmed_at ? (
                  <span className="text-[9px] text-[#5b6b6b]">
                    确认人：{review.confirmed_by} ·{" "}
                    {new Date(review.confirmed_at).toLocaleString("zh-CN")}
                  </span>
                ) : null}
              </div>

              <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                缺失字段（人工未提供）：
                {missingFields.length > 0
                  ? missingFields
                      .map(
                        (field) =>
                          `${detail.missing_field_labels?.[field] ?? dataFieldLabel(field)}（${field}）`,
                      )
                      .join("、")
                  : "未列出"}
              </p>
              {detail.detail ? (
                <p className="mt-0.5 text-[10px] leading-5 text-[#8a9a9a]">
                  {detail.detail}
                </p>
              ) : null}
              {review ? (
                <p className="mt-1 text-[10px] leading-5 text-[#0f6b5c]">
                  已确认字段：
                  {review.fields
                    .map((field) => `${dataFieldLabel(field)}（${field}）`)
                    .join("、") || "—"}
                  {review.note ? ` · 备注：${review.note}` : ""}
                </p>
              ) : null}
              {/* t93：再次确认后后端仍保留最近一次撤销/驳回审计字段，因此这里独立展示，
                  即使当前状态已恢复为 confirmed 也不丢历史。 */}
              {review?.revoked_at || review?.revoked_by || review?.review_note ? (
                <p className="mt-1 text-[10px] leading-5 text-[#7a2a1e]">
                  最近撤销/驳回记录：操作人 {review.revoked_by ?? "—"} · 时间{" "}
                  {review.revoked_at
                    ? new Date(review.revoked_at).toLocaleString("zh-CN")
                    : "—"}
                  {review.review_note ? ` · 原因：${review.review_note}` : ""}
                </p>
              ) : null}

              {confirmed ? (
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <input
                    aria-label={`${ruleId} 撤销或驳回原因`}
                    className="min-w-[180px] flex-1 rounded-md border border-[#d9e2e0] bg-white px-2 py-1 text-[10px] text-[#1f2a2a] outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9]"
                    disabled={disabled}
                    maxLength={500}
                    onChange={(event) =>
                      setReviewNotes((current) => ({
                        ...current,
                        [ruleId]: event.target.value,
                      }))
                    }
                    placeholder="撤销/驳回原因（可选），如“复核发现字段与实物不符”"
                    value={reviewNotes[ruleId] ?? ""}
                  />
                  <button
                    className="rounded-md border border-[#d9a396] bg-white px-2.5 py-1 text-[10px] font-medium text-[#8a3324] hover:bg-[#fbeae6] disabled:cursor-not-allowed disabled:opacity-50"
                    disabled={disabled || savingRule === ruleId}
                    onClick={() => void reviewDecision(ruleId, "revoke")}
                    type="button"
                  >
                    {savingRule === ruleId && savingAction === "revoke"
                      ? "撤销中…"
                      : "撤销确认"}
                  </button>
                  <button
                    className="rounded-md bg-[#b94a3a] px-2.5 py-1 text-[10px] font-medium text-white hover:bg-[#9d3e30] disabled:cursor-not-allowed disabled:bg-[#d7a59c]"
                    disabled={disabled || savingRule === ruleId}
                    onClick={() => void reviewDecision(ruleId, "reject")}
                    type="button"
                  >
                    {savingRule === ruleId && savingAction === "reject"
                      ? "驳回中…"
                      : "驳回"}
                  </button>
                </div>
              ) : (
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <label className="inline-flex items-center gap-1 text-[10px] text-[#5b6b6b]">
                    <input
                      checked={Boolean(checked[ruleId])}
                      disabled={disabled}
                      onChange={(event) =>
                        setChecked((current) => ({
                          ...current,
                          [ruleId]: event.target.checked,
                        }))
                      }
                      type="checkbox"
                    />
                    我已人工核对上述字段
                  </label>
                  <input
                    aria-label={`${ruleId} 人工确认备注`}
                    className="min-w-[180px] flex-1 rounded-md border border-[#d9e2e0] bg-white px-2 py-1 text-[10px] text-[#1f2a2a] outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9]"
                    disabled={disabled}
                    maxLength={500}
                    onChange={(event) =>
                      setNotes((current) => ({
                        ...current,
                        [ruleId]: event.target.value,
                      }))
                    }
                    placeholder="备注（可选），如“已核对卖家提供的联系方式”"
                    value={notes[ruleId] ?? ""}
                  />
                  <button
                    className="rounded-md bg-[#0f6b5c] px-2.5 py-1 text-[10px] font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:bg-[#9fb8b1]"
                    disabled={
                      disabled ||
                      !checked[ruleId] ||
                      savingRule === ruleId
                    }
                    onClick={() => void confirmRule(ruleId, detail)}
                    type="button"
                  >
                    {savingRule === ruleId && savingAction === "confirm"
                      ? "提交中…"
                      : "保存人工确认"}
                  </button>
                </div>
              )}
            </div>
          );
        })}
        {ruleDetails.length === 0 ? (
          <p className="text-[10px] text-[#8a9a9a]">
            当前没有可确认的 manual-only skipped 明细（可能被缺数据/阻断项覆盖）。
          </p>
        ) : null}
      </div>

      {!canConfirm ? (
        <p className="mt-2 text-[10px] text-[#8a9a9a]">
          当前账号角色只读，仅管理员/标注员/评审员可以保存人工确认、撤销或驳回。
        </p>
      ) : null}
    </section>
  );
}
