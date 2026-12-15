"use client";

/**
 * 样衣列表/向导的准入提示（客户端组件）
 *
 * 位置：`/products` 与 `/products/[id]` 在“未登录”或“角色不允许”（复核员）时渲染。
 * 输入：mode（login=未登录 / reviewer=复核员）、nextPath（登录后要回到的站内路径）、message 可选。
 * 输出：只展示说明与入口，不发起任何业务请求。
 * 依赖：next/link。
 *
 * 为什么单独做组件：
 * - 两个页面必须给出一致的提示与跳转，避免一个页面能进、另一个页面只显示空白；
 * - 提示文案里保留 next（含 ?step= 等查询参数），登录成功后能回到原来的步骤；
 * - 不在这里自动 router.replace，是为了让用户看清“为什么看不到”并主动去登录/复核台，
 *   也避免未登录用户在 /products 与 /login 之间来回替换。
 */
import Link from "next/link";

type Props = {
  mode: "login" | "reviewer";
  nextPath: string;
  message?: string;
};

export function ProductAccessNotice({ mode, nextPath, message }: Props) {
  const loginHref = `/login?next=${encodeURIComponent(nextPath)}`;
  const loginMessage = message ?? "请先登录后使用样衣向导。";
  return (
    <section className="mx-auto flex max-w-6xl justify-center px-6 py-16">
      <div className="w-full max-w-md rounded-xl border border-[#e1e9e6] bg-white px-6 py-10 text-center">
        <h1 className="text-xl font-semibold tracking-tight">样衣任务</h1>
        {mode === "login" ? (
          <>
            <p className="mt-2 text-sm text-[#5b6b6b]">{loginMessage}</p>
            <div className="mt-6 flex justify-center gap-3">
              <Link
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                href={loginHref}
              >
                去登录
              </Link>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                href="/register"
              >
                注册
              </Link>
            </div>
          </>
        ) : (
          <>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              复核员负责标注复核与评测，不使用样衣上传/六步向导。
            </p>
            <div className="mt-6 flex justify-center gap-3">
              <Link
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                href="/label"
              >
                去标注复核
              </Link>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                href="/eval"
              >
                去评测
              </Link>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
