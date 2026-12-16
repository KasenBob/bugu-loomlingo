import Link from "next/link";

import { SiteHeader } from "@/components/site-header";

/**
 * 知识图谱标注示例页（/eval/kg-annotation）
 *
 * 位置：评测看板（/eval）新增的“可视化”入口，面向教师/学生讲解数据标注。
 * 实现：内嵌 public/kg-annotation.html 的独立可视化示例，避免把展示逻辑
 *       和训练/业务代码耦合；独立页仍可直接访问 /kg-annotation.html。
 * 注意：这里只是教学示例，不代表生产标注页面。
 */
export default function KgAnnotationPage() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-7xl px-5 py-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-[11px] font-semibold tracking-[0.16em] text-[#0f6b5c]">
              KNOWLEDGE GRAPH · ANNOTATION
            </p>
            <h1 className="mt-1 text-xl font-semibold tracking-tight">
              一条训练数据长什么样
            </h1>
            <p className="mt-1 text-xs text-[#5b6b6b]">
              示例：一句话 + 实体 + 关系；点击实体可高亮相关关系。生产标注仍走“8 属性标注”页，本页只做教学。
            </p>
          </div>
          <div className="flex gap-2">
            <Link
              className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-2 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
              href="/eval"
            >
              ← 返回评测看板
            </Link>
            <a
              className="rounded-lg bg-[#0f6b5c] px-3 py-2 text-xs font-medium text-white hover:bg-[#0c5a4d]"
              href="/kg-annotation.html"
              target="_blank"
              rel="noreferrer"
            >
              打开独立页面 ↗
            </a>
          </div>
        </div>

        <div className="mt-4 overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white shadow-sm">
          <iframe
            className="h-[calc(100vh-150px)] min-h-[900px] w-full"
            src="/kg-annotation.html"
            title="知识图谱训练数据标注示意"
          />
        </div>
      </div>
    </main>
  );
}
