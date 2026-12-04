"use client";

import { useEffect, useState } from "react";

type Health = {
  status: string;
  app: string;
  env: string;
  version: string;
  database: string;
};

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

const steps = [
  {
    no: "01",
    title: "上传样衣",
    desc: "拍一张图，或上传工厂现有的商品图。",
  },
  {
    no: "02",
    title: "结构化识别",
    desc: "品类、杯型、肩带、花边、面料、工艺，一次抽成 JSON。",
  },
  {
    no: "03",
    title: "出海内容包",
    desc: "TikTok Shop / Shopee 的英文、印尼语 listing、主图与短视频脚本。",
  },
];

export default function Home() {
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    fetch(`${API_BASE}/api/v1/health`)
      .then((res) => res.json())
      .then(setHealth)
      .catch(() => setOffline(true));
  }, []);

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <header className="border-b border-[#d9e2e0] bg-white/80 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-baseline gap-3">
            <span className="text-xl font-bold tracking-tight text-[#0f6b5c]">布谷织译</span>
            <span className="text-[10px] font-semibold tracking-[0.22em] text-[#5b6b6b]">
              LOOMLINGO · PUNING
            </span>
          </div>
          <nav className="flex items-center gap-5 text-sm text-[#5b6b6b]">
            <a className="hover:text-[#0f6b5c]" href="/">
              工作台
            </a>
            <a className="hover:text-[#0f6b5c]" href={`${API_BASE}/docs`} target="_blank" rel="noreferrer">
              API
            </a>
            <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-xs text-[#0f6b5c]">
              MVP v0.1
            </span>
          </nav>
        </div>
      </header>

      <section className="mx-auto max-w-6xl px-6 py-16">
        <p className="mb-4 text-xs font-semibold tracking-[0.22em] text-[#0f6b5c]">
          普宁内衣出海工作台
        </p>
        <h1 className="max-w-3xl text-4xl font-bold leading-tight tracking-tight md:text-6xl">
          把工厂的工艺，
          <br />
          翻译成海外消费者听得懂的商品页。
        </h1>
        <p className="mt-6 max-w-2xl text-base leading-8 text-[#5b6b6b]">
          一张样衣图，输出 8 个结构化属性、多平台多语言 listing、合规检查与主图脚本。
          不是“再写一段文案”，而是把普宁的工艺参数翻译成可验证的购买理由。
        </p>

        <div className="mt-8 flex flex-wrap gap-3">
          <a
            className="rounded-xl bg-[#0f6b5c] px-6 py-3 text-sm font-semibold text-white shadow-sm transition hover:bg-[#0b5549]"
            href={`${API_BASE}/docs`}
            target="_blank"
            rel="noreferrer"
          >
            打开 API 文档
          </a>
          <a
            className="rounded-xl border border-[#cfe0da] bg-white px-6 py-3 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c]"
            href="#status"
          >
            查看环境状态
          </a>
        </div>

        <div className="mt-14 grid gap-4 md:grid-cols-3">
          {steps.map((step) => (
            <article key={step.no} className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <div className="text-xs font-semibold tracking-[0.2em] text-[#c8912f]">{step.no}</div>
              <h2 className="mt-4 text-lg font-semibold">{step.title}</h2>
              <p className="mt-2 text-sm leading-7 text-[#5b6b6b]">{step.desc}</p>
            </article>
          ))}
        </div>

        <section
          id="status"
          className="mt-10 flex flex-col gap-4 rounded-2xl border border-[#e1e9e6] bg-white p-6 md:flex-row md:items-center md:justify-between"
        >
          <div>
            <h2 className="text-lg font-semibold">开发环境状态</h2>
            <p className="mt-1 text-sm text-[#5b6b6b]">
              前端 Next.js 已启动；后端 FastAPI 与 Postgres/pgvector 正在联调。
            </p>
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-[#0f6b5c]">
              Next.js 16
            </span>
            <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-[#0f6b5c]">
              FastAPI
            </span>
            <span
              className={`rounded-full border px-3 py-1 ${
                offline || health?.database !== "ok"
                  ? "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]"
                  : "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
              }`}
            >
              {offline
                ? "API 未连接"
                : health
                  ? `API ${health.status} · DB ${health.database}`
                  : "检测中…"}
            </span>
          </div>
        </section>
      </section>

      <footer className="border-t border-[#d9e2e0] py-8 text-center text-xs text-[#5b6b6b]">
        布谷织译 · 普宁内衣出海工作台 · 世校赛「三自主」赛道演示项目
      </footer>
    </main>
  );
}
