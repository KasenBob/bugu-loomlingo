/**
 * “当前选中的文案版本”会话级存储工具
 *
 * 位置：被产品向导页 app/products/[id]/page.tsx 与各步骤组件共享。
 * 输入：productId、generationId。
 * 输出：读写 sessionStorage 中的 generation id。
 * 依赖：浏览器 sessionStorage（无第三方依赖）。
 * 阅读顺序：先看两个 key 前缀的兼容说明，再看 get/set 的 SSR 保护。
 *
 * 坑：sessionStorage 只在当前标签页有效，关闭标签页即丢失；
 *     它只是“服务端 active_generation_id 尚未写入”时的回退，不能当作持久数据源。
 */

// 两个前缀是历史兼容：早期只写 STUDIO_PREFIX，升级后如果只读新 key，
// 老会话里的选择会丢失。读取时先新后旧，写入时两个都写，保证平滑迁移。
const SELECTED_PREFIX = "bugu:selected-generation:";
const STUDIO_PREFIX = "bugu:studio:";

/**
 * 向导内“当前选中的文案版本”只存 sessionStorage，跨步骤共享，
 * 避免刷新后合规/套图悄悄回退到最新版本。优先新 key，回退旧 key。
 * typeof window 判断兼容服务端预渲染：sessionStorage 在 Node 环境不存在，
 * 直接访问会抛 ReferenceError（学生 SSR 报错的高频原因）。
 */
export function getSelectedGenerationId(productId: string): string | null {
  if (typeof window === "undefined") return null;
  return (
    window.sessionStorage.getItem(`${SELECTED_PREFIX}${productId}`) ??
    window.sessionStorage.getItem(`${STUDIO_PREFIX}${productId}`)
  );
}

/**
 * 写入当前选中的文案版本：新旧两个 key 同时写，保证老会话平滑迁移。
 * 仅在浏览器执行；调用方无需再判断 window。
 */
export function setSelectedGenerationId(productId: string, generationId: string) {
  if (typeof window === "undefined") return;
  window.sessionStorage.setItem(`${SELECTED_PREFIX}${productId}`, generationId);
  window.sessionStorage.setItem(`${STUDIO_PREFIX}${productId}`, generationId);
}
