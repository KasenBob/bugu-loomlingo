"use client";

/**
 * 单条样衣识别记录详情（/my/[id]）
 *
 * 位置：普通用户从 /my 卡片点进来的只读详情页，展示图片与 8 属性识别结果。
 * 输入：路由参数 id（useParams）。
 * 输出：识别结果卡片；按钮可进入完整六步流程。
 * 依赖：useParams、useRouter、useAuth、getProduct、ATTRIBUTE_LABELS。
 * 阅读顺序：先看 auth 门禁，再看数据加载 effect，最后看 attributes 的类型收窄与渲染。
 *
 * 坑：product.attributes 在“未识别”时是 {}，在“已识别”时是 Recognition；
 *     直接读 attributes.items 会 TS 报错，必须先判断 "items" in attributes。
 */

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  getProduct,
  type Product,
  type Recognition,
} from "@/lib/api";

// 属性值有两种形态：单值 string 或多值 string[]（如卖点），统一成可读文本。
function formatValue(value: string | string[]) {
  return Array.isArray(value) ? value.join(" · ") : value;
}

function MyProductContent() {
  // useParams 返回的是字符串字典；Next 16 支持泛型标注（这里 { id: string }）。
  // 不要假设它一定有值：首帧/预渲染阶段可能为空，所以下面所有读取都做了空值兜底。
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { user, loading } = useAuth();
  const [product, setProduct] = useState<Product | null>(null);
  const [error, setError] = useState<string | null>(null);

  // 先等会话确定，再决定“跳登录”还是“拉数据”。
  // 未登录时 next 参数要带上当前详情地址，登录后能回到原页面。
  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace(`/login?next=/my/${params.id}`);
      return;
    }
    // 与 /my 列表保持一致：/my/[id] 只属于普通用户，内部角色回任务列表。
    if (user.role !== "user") {
      router.replace("/products");
      return;
    }
    let cancelled = false;
    getProduct(params.id)
      .then((item) => {
        if (!cancelled) setProduct(item);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "记录加载失败");
      });
    return () => {
      cancelled = true;
    };
  }, [loading, user, params.id, router]);

  // 类型收窄：空对象 {} 没有 items 字段，说明还没识别；
  // 只有含 items 的 Recognition 才能安全遍历。这是 TS 联合类型的常见考点。
  const attributes =
    product && "items" in product.attributes
      ? (product.attributes as Recognition)
      : null;

  return (
    <>
      <SiteHeader />
      <main className="mx-auto max-w-7xl px-6 py-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link className="text-xs text-[#8a9a9a] hover:text-[#0f6b5c]" href="/my">
            ← 我的样衣记录
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-[#1f2a2a]">
            {product?.title ?? "样衣记录"}
          </h1>
          <p className="mt-1 text-xs text-[#8a9a9a]">
            {product ? `${product.sku} · ${new Date(product.created_at).toLocaleString("zh-CN")}` : ""}
          </p>
        </div>
        {/* 记录加载失败或不存在时不显示“进入样衣流程”：目标页同样会报错，
            留着按钮只会让用户反复点进错误页。 */}
        {product ? (
          <Link
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href={`/products/${params.id}`}
          >
            进入样衣流程
          </Link>
        ) : null}
      </div>

      {error ? (
        <div className="mt-6 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-4 py-3 text-sm text-[#9a4a24]">
          {error}
        </div>
      ) : null}

      {!product && !error ? (
        <div className="mt-10 text-sm text-[#8a9a9a]">正在加载…</div>
      ) : null}

      {product ? (
        <div className="mt-8 grid gap-6 lg:grid-cols-[360px_minmax(0,1fr)]">
          <div className="overflow-hidden rounded-2xl border border-[#d9e2e0] bg-white">
            <div className="aspect-square bg-[#eef3f1]">
              {product.image_url ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  alt={product.title}
                  className="h-full w-full object-contain"
                  src={
                    product.image_url.startsWith("http")
                      ? product.image_url
                      : `${API_BASE}${product.image_url}`
                  }
                />
              ) : null}
            </div>
            <div className="flex items-center justify-between px-4 py-3 text-[11px] text-[#8a9a9a]">
              <span>{attributes?.model ?? "识别记录"}</span>
              <span>
                {attributes ? `整体置信度 ${(attributes.overall_confidence * 100).toFixed(0)}%` : ""}
              </span>
            </div>
          </div>

          <div className="rounded-2xl border border-[#d9e2e0] bg-white p-5">
            <div className="text-sm font-semibold text-[#1f2a2a]">识别结果</div>
            <p className="mt-1 text-xs text-[#8a9a9a]">
              这张记录已保存；可以进入六步流程生成文案、检查合规并导出素材；标注与复核不在普通用户范围内。
            </p>
            {attributes ? (
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                {Object.entries(attributes.items).map(([key, item]) => (
                  <div className="rounded-xl border border-[#edf2f0] bg-[#fbfdfc] p-3" key={key}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] text-[#8a9a9a]">
                        {ATTRIBUTE_LABELS[key] ?? key}
                      </span>
                      <span className="text-[11px] font-medium text-[#0f6b5c]">
                        {(item.confidence * 100).toFixed(0)}%
                      </span>
                    </div>
                    <div className="mt-1.5 text-sm font-medium text-[#1f2a2a]">
                      {formatValue(item.value)}
                    </div>
                    {item.evidence ? (
                      <div className="mt-1 text-[10px] leading-4 text-[#8a9a9a]">{item.evidence}</div>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : (
              <div className="mt-6 text-sm text-[#8a9a9a]">这张记录还没有识别结果。</div>
            )}
          </div>
        </div>
      ) : null}
      </main>
    </>
  );
}


// 用 Suspense 包住内容组件：Next 16 预渲染动态参数页面时，
/**
 * 我的样衣详情页入口：只做 Suspense 包裹，真正逻辑在内部视图。
 * useParams 这类动态 API 需要 Suspense 兜底，否则生产 build 可能报
 * “missing suspense boundary”；开发模式经常不报，属于“上线才踩”的坑。
 * fallback 同时承担首屏加载态，避免白屏。
 */
export default function MyProductPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-7xl px-6 py-10 text-sm text-[#8a9a9a]">
          正在加载记录…
        </main>
      }
    >
      <MyProductContent />
    </Suspense>
  );
}
