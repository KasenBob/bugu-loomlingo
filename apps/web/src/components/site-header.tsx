import Link from "next/link";

import { API_BASE } from "@/lib/api";

export function SiteHeader() {
  return (
    <header className="border-b border-[#d9e2e0] bg-white/80 backdrop-blur">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
        <Link className="flex items-baseline gap-3" href="/">
          <span className="text-xl font-bold tracking-tight text-[#0f6b5c]">
            布谷织译
          </span>
          <span className="text-[10px] font-semibold tracking-[0.22em] text-[#5b6b6b]">
            LOOMLINGO · PUNING
          </span>
        </Link>
        <nav className="flex items-center gap-5 text-sm text-[#5b6b6b]">
          <Link className="hover:text-[#0f6b5c]" href="/upload">
            上传样衣
          </Link>
          <Link className="hover:text-[#0f6b5c]" href="/label">
            标注
          </Link>
          <Link className="hover:text-[#0f6b5c]" href="/eval">
            评测
          </Link>
          <a
            className="hover:text-[#0f6b5c]"
            href={`${API_BASE}/docs`}
            target="_blank"
            rel="noreferrer"
          >
            API
          </a>
          <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-xs text-[#0f6b5c]">
            MVP v0.1
          </span>
        </nav>
      </div>
    </header>
  );
}
