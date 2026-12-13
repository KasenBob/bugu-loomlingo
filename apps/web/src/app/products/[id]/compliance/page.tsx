/**
 * 旧子路由重定向页（服务端组件）
 *
 * 位置：历史地址 /products/[id]/*，现已统一收敛到单页向导。
 * 输入：params.id（Next 16 中 params 是 Promise，必须 await）。
 * 输出：重定向到 /products/{id}?step=4（合规检查）。
 * 依赖：next/navigation 的 redirect。
 * 阅读顺序：读完即可，不需要深入；实际界面在 app/products/[id]/page.tsx。
 *
 * 坑：Next 16 的 params 改成了 Promise，忘记 await 会把整个对象拼进 URL；
 *     export const instant = false 是项目显式关闭即时导航的开关，别随手删。
 */

export const instant = false;

import { redirect } from "next/navigation";

/**
 * 合规检查（第 4 步）的直达路由：服务端把 /products/[id]/compliance 重定向到 ?step=4。
 * server component：params 是 Promise，需 await 后再拼 URL；
 * 门禁仍由目标向导页按 workflow 判断，这里不重复校验。
 */
export default async function Page({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  redirect(`/products/${id}?step=4`);
}
