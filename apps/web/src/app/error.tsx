"use client";

/**
 * 根级路由错误边界（Next.js App Router 的 error.tsx）
 *
 * 位置：app/error.tsx 会包住根 layout 下的所有路由（/kg-data、/label、/products 等），
 *       任一页面在渲染/加载时抛出的错误会落到这里；它不包住 app/layout.tsx 本身。
 * 输入：error（Next 传入的被抛值，可能是 Error、带 cause 的包装错误或 Client 端主动 throw 的值）、
 *       retry（Next 16.3+ 的稳定 API，用于在不整页刷新的情况下重新请求并渲染当前路由）。
 * 输出：两种界面：
 *       1) 构建版本失配（部署后旧页面点击新路由，Server Action/chunk 引用对不上）：
 *          自动刷新一次，之后给出“页面已更新，请刷新”按钮，避免无限刷新；
 *       2) 其他运行时错误：友好错误页，可重试/刷新/返回工作台，页面上不渲染堆栈或原始 error 对象。
 * 依赖：lib/build-recovery.ts 的纯函数检测与 sessionStorage 保护逻辑。
 * 阅读顺序：先看 isBuildMismatchError 判定，再看 useEffect 的自动刷新保护，最后看两套 JSX。
 *
 * 为什么这样写：
 * - 用户打开旧页面后部署，旧 bundle 里引用的 Server Action ID / chunk 文件在新服务端不存在；
 *   这不是业务错误，重新加载最新 HTML + JS 就能恢复，所以优先自动刷新。
 * - 但刷新后若仍失败（比如 CDN/部署本身异常），不能每次报错都刷新；sessionStorage 里的时间戳
 *   在 30 秒内只允许自动刷新一次，第二次留按钮让用户控制。
 * - 用户容易踩的坑：不要在这里展示 error.stack/error.message 到 UI（可能含内部信息），
 *   也不要用 <a href> 以外的客户端路由在原 bundle 已失配时继续导航；返回工作台用普通锚点整页加载。
 */

import { useEffect, useRef } from "react";

import {
  getSafeSessionStorage,
  isBuildMismatchError,
  shouldAutoReloadForStaleBuild,
} from "@/lib/build-recovery";

/** 刷新按钮的统一处理。用 location.reload 重新拿当前 URL 的最新构建资源。 */
function reloadPage() {
  window.location.reload();
}

/**
 * 返回工作台统一走整页导航。
 * 构建版本失配时旧 bundle 的客户端路由表也可能失效，所以这里不用 next/link。
 */
function goHome() {
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- 旧构建失配时客户端路由可能仍不可用，必须整页导航
  window.location.assign("/");
}

export default function Error({
  error,
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  const staleBuild = isBuildMismatchError(error);
  // ref 防止 React 开发模式 StrictMode 重复执行 effect，或在同一次报错中触发多次刷新。
  const recoveryAttemptedRef = useRef(false);

  useEffect(() => {
    if (!staleBuild || recoveryAttemptedRef.current) return;
    recoveryAttemptedRef.current = true;

    // 存储不可用或 30 秒内已经自动刷新过：不再 reload，页面会显示手动刷新按钮。
    const storage = getSafeSessionStorage();
    if (!shouldAutoReloadForStaleBuild(storage)) return;

    // 只尝试一次自动刷新：刷新后新 bundle 正常则页面恢复；仍失配则由上面的标记兜底。
    window.location.reload();
  }, [staleBuild]);

  return (
    <div className="min-h-screen bg-[#f5f8f7] text-[#1f2d2c]">
      <header className="border-b border-[#e2eae7] bg-white">
        <div className="mx-auto flex w-full max-w-5xl items-center justify-between gap-4 px-6 py-4">
          <button
            type="button"
            onClick={goHome}
            className="flex cursor-pointer items-center gap-3 border-0 bg-transparent p-0 text-left"
          >
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#0f6b5c] text-xl font-semibold text-white">
              布
            </span>
            <span className="leading-tight">
              <span className="block text-base font-semibold tracking-wide text-[#1f2d2c]">
                布谷织译
              </span>
              <span className="block text-[10px] tracking-[0.22em] text-[#6b7b78]">
                LOOMLINGO
              </span>
            </span>
          </button>
          <span className="rounded-full border border-[#e2eae7] bg-[#f8faf9] px-3 py-1 text-xs text-[#6b7b78]">
            页面恢复
          </span>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-3xl items-start px-6 py-14 sm:py-20">
        <section
          role="alert"
          aria-live="assertive"
          className="w-full rounded-3xl border border-[#dfe8e5] bg-white p-8 shadow-[0_24px_70px_rgba(26,64,55,0.08)] sm:p-12"
        >
          <p className="mb-4 text-xs font-semibold uppercase tracking-[0.22em] text-[#0f6b5c]">
            页面恢复
          </p>

          {staleBuild ? (
            <>
              <h1 className="text-2xl font-semibold tracking-tight text-[#1f2d2c] sm:text-3xl">
                页面已更新，请刷新
              </h1>
              <p className="mt-4 text-sm leading-7 text-[#5e6f6d] sm:text-base">
                系统检测到当前页面使用的资源版本与服务器不一致（常见于部署后仍打开着旧页面）。
                页面会自动刷新一次以加载最新版本；如果自动刷新后仍未恢复，请点击下方按钮手动刷新。
              </p>

              <div className="mt-6 rounded-2xl border border-[#f0dfb9] bg-[#fdf8ee] px-4 py-3 text-sm leading-6 text-[#7a5b1e]">
                为避免反复刷新，自动刷新在一次失败后不会继续尝试。刷新页面即可重新加载最新版本。
              </div>

              <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:items-center">
                <button
                  type="button"
                  onClick={reloadPage}
                  className="inline-flex min-h-11 items-center justify-center rounded-xl bg-[#0f6b5c] px-5 text-sm font-semibold text-white transition hover:bg-[#0b574b] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0f6b5c]/40"
                >
                  页面已更新，请刷新
                </button>
                <button
                  type="button"
                  onClick={goHome}
                  className="inline-flex min-h-11 cursor-pointer items-center justify-center rounded-xl border border-[#dfe8e5] bg-white px-5 text-sm font-medium text-[#36514c] transition hover:bg-[#f5f8f7]"
                >
                  返回工作台
                </button>
              </div>
            </>
          ) : (
            <>
              <h1 className="text-2xl font-semibold tracking-tight text-[#1f2d2c] sm:text-3xl">
                页面暂时出了点问题
              </h1>
              <p className="mt-4 text-sm leading-7 text-[#5e6f6d] sm:text-base">
                这个页面遇到了意外的运行时错误。你可以先重试当前页面，或刷新页面重新加载；如果仍然不行，可以返回工作台。
              </p>

              <div className="mt-6 rounded-2xl border border-[#e3ece9] bg-[#f8faf9] px-4 py-3 text-sm leading-6 text-[#5e6f6d]">
                错误详情不会显示在页面上，以避免泄露内部信息。若问题反复出现，请联系管理员并提供出现时间与当前页面地址。
              </div>

              <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
                <button
                  type="button"
                  onClick={() => retry()}
                  className="inline-flex min-h-11 items-center justify-center rounded-xl bg-[#0f6b5c] px-5 text-sm font-semibold text-white transition hover:bg-[#0b574b] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0f6b5c]/40"
                >
                  重试当前页面
                </button>
                <button
                  type="button"
                  onClick={reloadPage}
                  className="inline-flex min-h-11 items-center justify-center rounded-xl border border-[#dfe8e5] bg-white px-5 text-sm font-medium text-[#36514c] transition hover:bg-[#f5f8f7]"
                >
                  刷新页面
                </button>
                <button
                  type="button"
                  onClick={goHome}
                  className="inline-flex min-h-11 cursor-pointer items-center justify-center rounded-xl border border-[#dfe8e5] bg-white px-5 text-sm font-medium text-[#36514c] transition hover:bg-[#f5f8f7]"
                >
                  返回工作台
                </button>
              </div>
            </>
          )}

          <p className="mt-8 text-xs leading-6 text-[#8b9b98]">
            布谷织译 · 样衣工作台
          </p>
        </section>
      </main>
    </div>
  );
}
