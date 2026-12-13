"use client";

/**
 * 工作台首页（/）
 *
 * 位置：登录后的默认落地页，由 SiteHeader + 统计卡片 + 最近样衣 + 服务状态组成。
 * 输入：无路由参数；从 /api/v1/products 与 /api/v1/health 拉数据。
 * 输出：页面本身；点击样衣进入 /products/[id] 六步向导。
 * 依赖：lib/api.ts、SiteHeader、Next Link。
 * 阅读顺序：先看 useEffect 的一次性加载，再看 stats/recent 两个 useMemo，
 *           最后看渲染三分支：products===null（骨架屏）→ 空态 → 列表。
 *
 * 坑：这是 client component，数据在浏览器里请求；API_BASE 与后端 CORS
 *     必须配置正确，否则首页会直接进入“未连接”态。
 */

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { API_BASE, getHealth, listProducts, type Product } from "@/lib/api";

type Health = { status: string; database: string };

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "待识别", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
  recognized: { label: "已识别", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  confirmed: { label: "已确认", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  annotated: { label: "已标注", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
};

function timeAgo(value: string) {
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return "—";
  const diff = Date.now() - time;
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}

/**
 * 工作台首页（客户端组件）。
 * 启动时请求健康检查，展示 API/数据库状态与六步流程入口；
 * 未登录也可浏览，但进入具体流程会由页面内的 AuthGate 引导登录。
 */
export default function Home() {
  const [products, setProducts] = useState<Product[] | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    // 首页只需要“首屏一次性数据”，所以把两个请求合并成 Promise.all：
    // 任一失败就整体进入 offline 态，避免出现“有列表但服务状态未知”的半坏页面。
    // 这里没有取消标记；卸载后 setState 在 React 18+ 不会报错，
    // 更严谨的写法可参考 products/page.tsx 的 cancelled 模式。
    Promise.all([listProducts(), getHealth()])
      .then(([list, status]) => {
        setProducts(list);
        setHealth(status);
      })
      .catch(() => {
        setOffline(true);
        setProducts([]);
      });
  }, []);

  // 统计数字由列表在客户端派生，而不是再请求一个统计接口：
  // 数据量小（演示/校内使用）时更简单，也不会出现列表与统计不一致。
  // 若以后分页，统计必须改由后端聚合，不能只统计当前页。
  const stats = useMemo(
    () => ({
      total: products?.length ?? 0,
      draft: products?.filter((item) => item.status === "draft").length ?? 0,
      recognized: products?.filter((item) => item.status === "recognized").length ?? 0,
      confirmed: products?.filter((item) => item.status === "confirmed").length ?? 0,
      annotated: products?.filter((item) => item.status === "annotated").length ?? 0,
    }),
    [products],
  );

  // 先复制再排序：直接 sort 会原地修改 products 数组，
  // 虽然这里 products 来自 state，但原地修改会破坏 React 的不可变约定。
  const recent = useMemo(
    () =>
      [...(products ?? [])]
        .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
        .slice(0, 5),
    [products],
  );

  // 只有“接口通 + 数据库 ok”才算健康；offline 时不再显示 health 的旧值。
  const healthy = !offline && health?.database === "ok";

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-7xl px-5 py-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">工作台</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">样衣识别、内容生成和合规检查的统一入口。</p>
          </div>
          <Link
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href="/start"
          >
            新建样衣
          </Link>
        </div>

        <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          <div className="rounded-xl border border-[#e1e9e6] bg-white px-4 py-3">
            <div className="text-[11px] text-[#8a9a9a]">全部样衣</div>
            <div className="mt-1 text-2xl font-semibold">{stats.total}</div>
          </div>
          <div className="rounded-xl border border-[#e1e9e6] bg-white px-4 py-3">
            <div className="text-[11px] text-[#8a9a9a]">待识别</div>
            <div className="mt-1 text-2xl font-semibold text-[#c8912f]">{stats.draft}</div>
          </div>
          <div className="rounded-xl border border-[#e1e9e6] bg-white px-4 py-3">
            <div className="text-[11px] text-[#8a9a9a]">已识别</div>
            <div className="mt-1 text-2xl font-semibold text-[#0f6b5c]">{stats.recognized}</div>
          </div>
          <div className="rounded-xl border border-[#e1e9e6] bg-white px-4 py-3">
            <div className="text-[11px] text-[#8a9a9a]">已确认</div>
            <div className="mt-1 text-2xl font-semibold text-[#0f6b5c]">{stats.confirmed}</div>
          </div>
          <div className="rounded-xl border border-[#e1e9e6] bg-white px-4 py-3">
            <div className="text-[11px] text-[#8a9a9a]">已标注</div>
            <div className="mt-1 text-2xl font-semibold text-[#1f2a2a]">{stats.annotated}</div>
          </div>
        </div>

        <div className="mt-5 grid gap-5 lg:grid-cols-[minmax(0,1fr)_280px]">
          <section className="overflow-hidden rounded-xl border border-[#e1e9e6] bg-white">
            <div className="flex items-center justify-between border-b border-[#eef2f0] px-4 py-3">
              <h2 className="text-sm font-semibold">最近样衣</h2>
              <Link className="text-xs text-[#0f6b5c] hover:underline" href="/products">
                查看全部
              </Link>
            </div>

            {products === null ? (
              <div className="space-y-3 p-4">
                {[0, 1, 2].map((item) => (
                  <div className="h-12 animate-pulse rounded-lg bg-[#f4f7f6]" key={item} />
                ))}
              </div>
            ) : recent.length === 0 ? (
              <div className="px-4 py-14 text-center">
                <p className="text-sm text-[#5b6b6b]">还没有样衣</p>
                <Link className="mt-3 inline-block text-xs font-medium text-[#0f6b5c]" href="/start">
                  上传第一件
                </Link>
              </div>
            ) : (
              <div className="divide-y divide-[#f0f4f2]">
                {recent.map((product) => {
                  // 后端可能返回前端尚未认识的状态；用 draft 兜底保证徽章不崩。
                  const status = STATUS[product.status] ?? STATUS.draft;
                  return (
                    <Link
                      className="flex items-center gap-3 px-4 py-3 hover:bg-[#fbfcfc]"
                      href={`/products/${product.id}`}
                      key={product.id}
                    >
                      <span className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]">
                        {product.image_url ? (
                          // 后端返回的是 /uploads/xxx 相对路径，浏览器直接访问会落到前端域名而 404；
                          // 必须拼上 API_BASE。若已是 http(s) 绝对地址（对象存储）则原样使用。
                          // eslint-disable-next-line @next/next/no-img-element
                          <img
                            alt={product.title}
                            className="h-full w-full object-cover"
                            src={
                              product.image_url.startsWith("http")
                                ? product.image_url
                                : `${API_BASE}${product.image_url}`
                            }
                          />
                        ) : (
                          <span className="text-[9px] text-[#9aa8a5]">无图</span>
                        )}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{product.title}</span>
                        <span className="mt-0.5 block text-[10px] text-[#8a9a9a]">
                          {product.sku} · {timeAgo(product.created_at)}
                        </span>
                      </span>
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] ${status.tone}`}>
                        {status.label}
                      </span>
                      <span className="hidden text-xs text-[#c8912f] sm:block">
                        {product.status === "draft"
                          ? "去识别 →"
                          : product.status === "recognized"
                            ? "去确认 →"
                            : product.status === "confirmed"
                              ? "进内容 →"
                              : "查看 →"}
                      </span>
                    </Link>
                  );
                })}
              </div>
            )}
          </section>

          <aside className="space-y-3">
            <section className="rounded-xl border border-[#e1e9e6] bg-white p-4">
              <h2 className="text-sm font-semibold">快捷入口</h2>
              <div className="mt-3 space-y-1">
                <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/start">
                  新建样衣 <span>→</span>
                </Link>
                <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/label">
                  标注队列 <span>→</span>
                </Link>
                <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/eval">
                  评测看板 <span>→</span>
                </Link>
              </div>
            </section>

            <section className="rounded-xl border border-[#e1e9e6] bg-white p-4">
              <h2 className="text-sm font-semibold">服务</h2>
              <dl className="mt-3 space-y-2 text-[11px]">
                <div className="flex items-center justify-between">
                  <dt className="text-[#8a9a9a]">API</dt>
                  <dd className={healthy ? "text-[#0f6b5c]" : "text-[#c8912f]"}>
                    {offline ? "未连接" : health?.status ?? "检测中"}
                  </dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-[#8a9a9a]">数据库</dt>
                  <dd className={healthy ? "text-[#0f6b5c]" : "text-[#c8912f]"}>
                    {offline ? "未连接" : health?.database ?? "检测中"}
                  </dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-[#8a9a9a]">接口文档</dt>
                  <dd>
                    <a className="text-[#0f6b5c] hover:underline" href={`${API_BASE}/docs`} rel="noreferrer" target="_blank">
                      打开
                    </a>
                  </dd>
                </div>
              </dl>
            </section>
          </aside>
        </div>
      </section>
    </main>
  );
}
