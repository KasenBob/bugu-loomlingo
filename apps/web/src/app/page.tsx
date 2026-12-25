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

import { useAuth } from "@/components/auth-provider";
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
 * 未登录只显示登录提示（不请求/不渲染样衣列表），复核员只显示标注/评测入口。
 */
export default function Home() {
  const { user, loading: authLoading } = useAuth();
  // 权限白名单：只有 admin / labeler / user 能新建样衣。
  // 不要写 `user?.role !== "reviewer"`：user 为 null 时结果也是 true，
  // 未登录访客就会看到“新建样衣”（t65 P1-1 的根因）。
  const canCreate =
    user?.role === "admin" || user?.role === "labeler" || user?.role === "user";
  // 复核员只做标注/评测，首页也不展示样衣统计与最近样衣列表。
  const isReviewer = user?.role === "reviewer";
  // 标注员/复核员/管理员可见“标注/评测”快捷入口；普通用户只有“我的记录”。
  const isInternal = Boolean(user && user.role !== "user");
  const [products, setProducts] = useState<Product[] | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    // 未登录不请求样衣列表：否则统计/最近样衣属于把内部数据渲染给访客，
    // 而且未登录状态下接口可能直接 401，页面会误显示“服务不可用”。
    // 未登录时不发请求；渲染分支会直接给出登录提示，不需要在这里 setState，
    // 否则会在 effect 内同步 setState 触发额外渲染（eslint react-hooks/set-state-in-effect）。
    if (authLoading || !user) return;

    let active = true;
    const healthPromise = getHealth();
    if (isReviewer) {
      // 复核员首页不需要样衣列表，只探测服务状态。
      healthPromise
        .then((status) => {
          if (!active) return;
          setHealth(status);
          setOffline(false);
        })
        .catch(() => {
          if (active) setOffline(true);
        });
      return () => {
        active = false;
      };
    }

    // 首页只需要“首屏一次性数据”，所以把两个请求合并成 Promise.all：
    // 任一失败就整体进入 offline 态，避免出现“有列表但服务状态未知”的半坏页面。
    // active 标记用于卸载或切换用户后丢弃过期响应，防止旧请求覆盖新状态。
    Promise.all([listProducts(), healthPromise])
      .then(([list, status]) => {
        if (!active) return;
        setProducts(list);
        setHealth(status);
        setOffline(false);
      })
      .catch(() => {
        if (!active) return;
        setOffline(true);
        setProducts([]);
      });
    return () => {
      active = false;
    };
  }, [authLoading, user, isReviewer]);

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

  // 首帧还在校验 localStorage 里的 token：只显示加载骨架，
  // 不能立刻当成“未登录”渲染登录提示，否则刷新时会闪一下。
  if (authLoading) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <section className="mx-auto max-w-7xl px-5 py-7">
          <div className="h-8 w-32 animate-pulse rounded bg-[#e8efec]" />
          <div className="mt-5 h-28 animate-pulse rounded-xl border border-[#e1e9e6] bg-white" />
        </section>
      </main>
    );
  }

  // 未登录访客：不显示新建样衣、查看全部、统计数字和任何样衣列表/详情链接，
  // 只保留登录提示（入口都收敛到 /login 与 /register）。
  if (!user) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <section className="mx-auto max-w-7xl px-5 py-16">
          <div className="mx-auto max-w-md rounded-xl border border-[#e1e9e6] bg-white px-6 py-12 text-center">
            <h1 className="text-xl font-semibold tracking-tight">工作台</h1>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              请先登录后查看样衣任务、识别与内容生成记录。
            </p>
            <div className="mt-6 flex justify-center gap-3">
              <Link
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                href="/login"
              >
                登录
              </Link>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                href="/register"
              >
                注册
              </Link>
            </div>
          </div>
        </section>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-7xl px-5 py-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">工作台</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">样衣识别、内容生成和合规检查的统一入口。</p>
          </div>
          {canCreate ? (
            <Link
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
              href="/start"
            >
              新建样衣
            </Link>
          ) : null}
        </div>

        {isReviewer ? (
          <div className="mt-5 rounded-xl border border-[#e1e9e6] bg-white px-6 py-10 text-center">
            <h2 className="text-base font-semibold">复核员工作台</h2>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              复核员只处理标注复核与评测查看，不进入样衣任务。
            </p>
            <div className="mt-5 flex flex-wrap justify-center gap-3">
              <Link
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                href="/label"
              >
                标注队列
              </Link>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                href="/eval"
              >
                评测看板
              </Link>
            </div>
          </div>
        ) : (
          <>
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
            ) : offline ? (
              <div className="px-4 py-14 text-center">
                <p className="text-sm text-[#5b6b6b]">服务暂不可用，暂时读不到样衣列表</p>
                <p className="mt-2 text-xs text-[#9aa8a5]">请确认 API 已启动后刷新页面重试。</p>
              </div>
            ) : recent.length === 0 ? (
              <div className="px-4 py-14 text-center">
                <p className="text-sm text-[#5b6b6b]">还没有样衣</p>
                {canCreate ? (
                  <p className="mt-2 text-xs text-[#9aa8a5]">
                    点击右上角“新建样衣”上传第一件。
                  </p>
                ) : null}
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
                {/* 快捷入口按角色收敛：普通用户只有“我的记录”，
                    标注员/复核员/管理员才有标注与评测。
                    “新建样衣”只保留页面顶部唯一主按钮，这里不再重复。 */}
                {!user ? (
                  <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/login">
                    登录 <span>→</span>
                  </Link>
                ) : null}
                {/* 顶部已有唯一的“新建样衣”主按钮，快捷入口不再重复放同一个 /start 链接。 */}
                {user?.role === "user" ? (
                  <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/my">
                    我的记录 <span>→</span>
                  </Link>
                ) : null}
                {isInternal ? (
                  <>
                    <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/label">
                      标注队列 <span>→</span>
                    </Link>
                    <Link className="flex items-center justify-between rounded-lg px-2 py-2 text-xs text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#0f6b5c]" href="/eval">
                      评测看板 <span>→</span>
                    </Link>
                  </>
                ) : null}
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
                    <a className="text-[#0f6b5c] hover:underline" href={`${API_BASE}/api/docs`} rel="noreferrer" target="_blank">
                      打开
                    </a>
                  </dd>
                </div>
              </dl>
            </section>
          </aside>
        </div>
          </>
        )}
      </section>
    </main>
  );
}
