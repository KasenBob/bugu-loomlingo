"use client";

import { useEffect, useMemo, useState } from "react";

import {
  confirmGeneration,
  translateBatch,
  type Generation,
  type GenerationContent,
} from "@/lib/api";

type Props = {
  generation: Generation;
  onConfirmed: () => void;
  onBlocked: (message: string) => void;
};

type FieldKey = "title" | "bullets" | "description" | "keywords" | "size" | "fabric" | "care";
type TranslatableKey = Exclude<FieldKey, "size">;
type TranslationMap = Partial<Record<TranslatableKey, string>>;

const FIELD_LABELS: Record<FieldKey, string> = {
  title: "标题",
  bullets: "卖点",
  description: "描述",
  keywords: "关键词",
  size: "尺码表",
  fabric: "面料成分",
  care: "洗护",
};

function textOf(content: GenerationContent) {
  return {
    title: content.title ?? "",
    bullets: Array.isArray(content.bullets) ? content.bullets : [],
    description: content.description ?? "",
    keywords: Array.isArray(content.keywords) ? content.keywords.join("、") : "",
    size: (content.size_chart ?? [])
      .map((row) => `${row.size} ${row.underbust} / ${row.bust}`)
      .join("\n"),
    fabric: content.fabric ?? "",
    care: content.care ?? "",
  };
}

const TRANSLATABLE_KEYS: TranslatableKey[] = [
  "title",
  "bullets",
  "description",
  "keywords",
  "fabric",
  "care",
];

function translationSource(fields: ReturnType<typeof textOf>): Record<TranslatableKey, string> {
  return {
    title: fields.title,
    bullets: fields.bullets.join("\n"),
    description: fields.description,
    keywords: fields.keywords,
    fabric: fields.fabric,
    care: fields.care,
  };
}

export default function CopyConfirmStep({ generation, onConfirmed, onBlocked }: Props) {
  const [busy, setBusy] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [translationError, setTranslationError] = useState("");
  const [translations, setTranslations] = useState<{
    original: TranslationMap;
    current: TranslationMap;
  }>({ original: {}, current: {} });
  const hasOriginal = Boolean(generation.original_content);
  const original = useMemo(
    () => textOf(generation.original_content ?? generation.content),
    [generation],
  );
  const current = useMemo(() => textOf(generation.content), [generation]);
  const changed = useMemo(() => {
    const keys: FieldKey[] = ["title", "bullets", "description", "keywords", "size", "fabric", "care"];
    const result: Record<string, boolean> = {};
    for (const key of keys) {
      result[key] = JSON.stringify(original[key]) !== JSON.stringify(current[key]);
    }
    return result;
  }, [original, current]);
  const changedLabels = (Object.keys(changed) as FieldKey[])
    .filter((key) => changed[key])
    .map((key) => FIELD_LABELS[key]);

  useEffect(() => {
    let active = true;
    const originalSource = translationSource(original);
    const currentSource = translationSource(current);
    const values = TRANSLATABLE_KEYS.flatMap((key) => [
      originalSource[key],
      currentSource[key],
    ])
      .map((value) => value.trim())
      .filter(Boolean);
    const unique = Array.from(new Set(values));

    if (generation.language === "zh" || unique.length === 0) {
      return;
    }

    Promise.resolve()
      .then(() => {
        if (!active) return null;
        setTranslating(true);
        setTranslationError("");
        return translateBatch(unique, "zh");
      })
      .then((result) => {
        if (!result) return;
        if (!active) return;
        const bySource = new Map(
          unique.map((text, index) => [text, result.translations[index] ?? ""]),
        );
        const mapOf = (source: Record<TranslatableKey, string>): TranslationMap =>
          Object.fromEntries(
            TRANSLATABLE_KEYS.map((key) => [key, bySource.get(source[key].trim()) ?? ""]),
          );
        setTranslations({
          original: mapOf(originalSource),
          current: mapOf(currentSource),
        });
      })
      .catch((err: unknown) => {
        if (active) {
          setTranslationError(err instanceof Error ? err.message : "中文翻译暂不可用");
        }
      })
      .finally(() => {
        if (active) setTranslating(false);
      });

    return () => {
      active = false;
    };
  }, [generation.id, generation.language, original, current]);

  const effectiveTranslations =
    generation.language === "zh"
      ? { original: translationSource(original), current: translationSource(current) }
      : translations;
  const showTranslating = generation.language !== "zh" && translating;

  function translationBlock(title: string, map: TranslationMap) {
    return (
      <div className="mt-4 rounded-lg border border-dashed border-[#d9c39a] bg-[#fffaf0] p-3">
        <p className="text-[11px] font-semibold tracking-[0.12em] text-[#8a5a16]">
          {title}
        </p>
        {showTranslating ? (
          <p className="mt-1 text-xs text-[#8a9a9a]">正在翻译成中文…</p>
        ) : translationError ? (
          <p className="mt-1 text-xs text-[#b42318]">{translationError}</p>
        ) : (
          <div className="mt-2 space-y-2 text-xs leading-5 text-[#4f5f5f]">
            <p><span className="text-[#8a9a9a]">标题：</span>{map.title || "—"}</p>
            <p className="whitespace-pre-wrap"><span className="text-[#8a9a9a]">卖点：</span>{map.bullets || "—"}</p>
            <p className="whitespace-pre-wrap"><span className="text-[#8a9a9a]">描述：</span>{map.description || "—"}</p>
            <p><span className="text-[#8a9a9a]">关键词：</span>{map.keywords || "—"}</p>
            <p><span className="text-[#8a9a9a]">面料/洗护：</span>{map.fabric || "—"} · {map.care || "—"}</p>
          </div>
        )}
      </div>
    );
  }

  async function handleConfirm() {
    setBusy(true);
    try {
      await confirmGeneration(generation.id);
      onConfirmed();
    } catch (err: unknown) {
      onBlocked(err instanceof Error ? err.message : "确认文案失败");
    } finally {
      setBusy(false);
    }
  }

  const field = (key: FieldKey, value: string | string[], isList = false) => (
    <div
      className={`rounded-lg border px-3 py-2 text-sm leading-6 ${
        changed[key]
          ? "border-[#efd3a3] bg-[#fdf6e8]"
          : "border-[#e8efed] bg-[#f7faf9]"
      }`}
    >
      {isList ? (
        <ul className="space-y-1">
          {(value as string[]).map((item, index) => (
            <li key={`${key}-${index}`} className="flex gap-2">
              <span className="text-[#8a9a9a]">{index + 1}.</span>
              <span>{item}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="whitespace-pre-wrap">{value as string}</p>
      )}
    </div>
  );

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
        <p className="text-xs font-medium tracking-[0.18em] text-[#c8912f]">STEP 05 · 文案确认</p>
        <h2 className="mt-2 text-xl font-semibold text-[#1f2a2a]">确认对外文案</h2>
        <p className="mt-1 text-sm leading-6 text-[#5b6b6b]">
          左边是生成时的原始文案，右边是合规修改后的文案。确认后，套图只使用这一份文案，不再选择版本，也不再做合规检查。
        </p>
        {changedLabels.length > 0 ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
            <span className="text-[#8a9a9a]">共修改 {changedLabels.length} 处：</span>
            {changedLabels.map((label) => (
              <span key={label} className="rounded-full border border-[#efd3a3] bg-[#fdf6e8] px-2 py-0.5 text-[#8a5a16]">
                {label}
              </span>
            ))}
          </div>
        ) : (
          <p className="mt-3 text-xs text-[#8a9a9a]">
            {hasOriginal
              ? "原始文案与当前文案一致，没有合规改动。"
              : "该版本生成于旧版，原始文案未留存；确认后以当前合规文案为准。"}
          </p>
        )}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
          <h3 className="text-sm font-semibold text-[#1f2a2a]">原始文案</h3>
          <p className="mt-1 text-xs text-[#8a9a9a]">
            {hasOriginal ? "生成时的版本，仅用于对照" : "旧版未留存原始文案，仅显示当前内容"}
          </p>
          <div className="mt-4 space-y-3">
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">标题</p>
              {field("title", original.title)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">卖点</p>
              {field("bullets", original.bullets, true)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">描述</p>
              {field("description", original.description)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">关键词</p>
              {field("keywords", original.keywords)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">尺码表</p>
              {field("size", original.size)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">面料成分</p>
              {field("fabric", original.fabric)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">洗护</p>
              {field("care", original.care)}
            </div>
          </div>
          {translationBlock("中文参考 · 原始文案", effectiveTranslations.original)}
        </section>

        <section className="rounded-2xl border border-[#b9d9cf] bg-white p-5">
          <h3 className="text-sm font-semibold text-[#0f6b5c]">合规修改后（将用于套图）</h3>
          <p className="mt-1 text-xs text-[#8a9a9a]">黄色底为发生变化的字段</p>
          <div className="mt-4 space-y-3">
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">标题</p>
              {field("title", current.title)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">卖点</p>
              {field("bullets", current.bullets, true)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">描述</p>
              {field("description", current.description)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">关键词</p>
              {field("keywords", current.keywords)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">尺码表</p>
              {field("size", current.size)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">面料成分</p>
              {field("fabric", current.fabric)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">洗护</p>
              {field("care", current.care)}
            </div>
          </div>
          {translationBlock("中文参考 · 修改后文案", effectiveTranslations.current)}
        </section>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#e1e9e6] bg-white px-5 py-4">
        <p className="text-xs leading-5 text-[#8a9a9a]">
          确认后本版文案锁定；如需改字，请返回合规页修改并重新确认。套图只使用确认后的内容。
        </p>
        <button
          className="rounded-lg bg-[#0f6b5c] px-5 py-2.5 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-40"
          disabled={busy}
          onClick={handleConfirm}
          type="button"
        >
          {busy ? "正在确认…" : "确认文案，进入套图"}
        </button>
      </div>
    </div>
  );
}
