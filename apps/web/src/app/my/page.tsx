"use client";

/**
 * 普通用户“我的样衣记录”（/my）
 *
 * 位置：role=user 的登录后落地页；卡片列表展示自己上传过的样衣。
 * 输入：无路由参数；useAuth 提供当前用户。
 * 输出：记录卡片，点击进入 /products/[id] 或 /my/[id] 查看识别详情。
 * 依赖：useAuth、SiteHeader、listProducts。
 * 阅读顺序：先看 effect 里的三层门禁（loading / 未登录 / 非普通用户），
 *           再看 cancelled 取消标记，最后看空态与卡片渲染。
 *
 * 坑：普通用户被引导到 /my，但数据隔离必须由后端按 token 过滤；
 *     前端只负责展示，不能假设 listProducts 一定只返回自己的记录。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  getProductWorkflow,
  listProducts,
  type Product,
  type ProductWorkflow,
} from "@/lib/api";

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * “我的记录”列表页：展示当前用户创建的样衣与流程进度。
 * 普通用户只能看到自己的数据；管理员/内部角色由后端决定可见范围。
 */
export default function MyRecordsPage() {
  const router = useRouter();
  const { user, loading } = useAuth();
  const [products, setProducts] = useState<Product[]>([]);
  const [workflows, setWorkflows] = useState<Record<string, ProductWorkflow>>({});
  // 单条 workflow 拉取失败的商品：卡片仍保留，但角标改为浅黄错误提示，
  // 不能把“没取到进度”静默显示成“已保存”。
  const [workflowErrors, setWorkflowErrors] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);

  // 三层门禁，顺序不能反：
  // 1) loading 时先什么都不做（会话未知）；
  // 2) 未登录 -> 去登录并带 next 回跳；
  // 3) 非普通用户（标注员/管理员）不该看“我的记录”，送回任务列表。
  // 用 router.replace 避免在历史记录里留下一个立刻被替换的页面。
  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace("/login?next=/my");
      return;
    }
    if (user.role !== "user") {
      router.replace("/products");
      return;
    }
    // 组件卸载或 effect 重跑时置 cancelled，避免旧请求回来后覆盖新状态
    // （React 18 StrictMode 开发环境会故意执行两次 effect，这个标记很重要）。
    // 注意：不能把 async 函数直接传给 useEffect —— 它返回 Promise，React 不会当清理函数。
    let cancelled = false;
    listProducts()
      .then(async (items) => {
        if (cancelled) return;
        setProducts(items);
        setError(null);
        // 卡片要显示“第几步”，但列表接口只带 status，不带 workflow。
        // 普通用户记录量很小，这里按 id 并发拉一次；单条失败不阻断列表。
        const entries = await Promise.all(
          items.map(async (item) => {
            try {
              return { id: item.id, workflow: await getProductWorkflow(item.id) };
            } catch {
              // 单条失败不影响其他记录；只标记该卡片，列表照常展示。
              return { id: item.id, workflow: null };
            }
          }),
        );
        if (cancelled) return;
        const next: Record<string, ProductWorkflow> = {};
        const failed: Record<string, boolean> = {};
        for (const entry of entries) {
          if (entry.workflow) next[entry.id] = entry.workflow;
          else failed[entry.id] = true;
        }
        setWorkflows(next);
        setWorkflowErrors(failed);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "记录加载失败");
      })
      .finally(() => {
        if (!cancelled) setBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [loading, user, router]);

  return (
    <>
      <SiteHeader />
      <main className="mx-auto max-w-7xl px-6 py-10">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="text-[11px] font-semibold tracking-[0.16em] text-[#8a9a9a]">
            MY SAMPLES
          </div>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-[#1f2a2a]">我的样衣记录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            每次上传都会保存一张识别记录；从记录进入六步流程，可生成文案、检查合规并导出素材。标注与复核不在普通用户范围内。
          </p>
        </div>
        <Link
          className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
          href="/start"
        >
          上传样衣
        </Link>
      </div>

      {error ? (
        <div className="mt-6 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-4 py-3 text-sm text-[#9a4a24]">
          {error}
        </div>
      ) : null}

      {busy ? (
        <div className="mt-10 text-sm text-[#8a9a9a]">正在加载记录…</div>
      ) : products.length === 0 ? (
        <div className="mt-10 rounded-2xl border border-dashed border-[#cfdeda] bg-white/60 px-6 py-16 text-center">
          <div className="text-base font-medium text-[#1f2a2a]">还没有上传记录</div>
          <p className="mt-2 text-sm text-[#5b6b6b]">上传第一张样衣图，系统会自动识别 8 个属性。</p>
          <Link
            className="mt-5 inline-flex rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href="/start"
          >
            上传第一张
          </Link>
        </div>
      ) : (
        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {products.map((product) => (
            <Link
              className="group overflow-hidden rounded-2xl border border-[#d9e2e0] bg-white transition hover:border-[#a9c8be] hover:shadow-sm"
              href={`/products/${product.id}`}
              key={product.id}
            >
              <div className="aspect-[4/3] bg-[#eef3f1]">
                {product.image_url ? (
                  // 注意这里无条件拼了 API_BASE；若后端改为返回绝对 URL，
                  // 会得到 http://apihttp://... 的错误地址。首页的写法（判断 startsWith("http")）更稳。
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    alt={product.title}
                    className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.02]"
                    src={`${API_BASE}${product.image_url}`}
                  />
                ) : null}
              </div>
              <div className="p-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="truncate text-sm font-semibold text-[#1f2a2a]">
                    {product.title}
                  </div>
                  {workflows[product.id] ? (
                    <span className="shrink-0 rounded-full bg-[#eaf4f0] px-2 py-0.5 text-[10px] text-[#0f6b5c]">
                      第 {workflows[product.id].current_step} 步 / 6
                    </span>
                  ) : workflowErrors[product.id] ? (
                    <span
                      className="shrink-0 rounded-full bg-[#fdf6e3] px-2 py-0.5 text-right text-[10px] text-[#9a6512]"
                      title="流程状态加载失败，刷新重试"
                    >
                      流程状态加载失败，刷新重试
                    </span>
                  ) : (
                    <span className="shrink-0 rounded-full bg-[#eaf4f0] px-2 py-0.5 text-[10px] text-[#0f6b5c]">
                      已保存
                    </span>
                  )}
                </div>
                <div className="mt-2 flex items-center justify-between text-[11px] text-[#8a9a9a]">
                  <span>{product.sku}</span>
                  <span>{formatDate(product.created_at)}</span>
                </div>
                {workflows[product.id] ? (
                  <div className="mt-2 text-[11px] text-[#5b6b6b]">
                    当前：
                    {workflows[product.id].steps.find(
                      (item) => item.step === workflows[product.id].current_step,
                    )?.title ?? "流程进行中"}
                    {workflows[product.id].blocking_reason ? (
                      <span className="text-[#9a6512]">
                        {" "}
                        · {workflows[product.id].blocking_reason}
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </Link>
          ))}
        </div>
      )}
      </main>
    </>
  );
}
