const SELECTED_PREFIX = "bugu:selected-generation:";
const STUDIO_PREFIX = "bugu:studio:";

/**
 * 向导内“当前选中的文案版本”只存 sessionStorage，跨步骤共享，
 * 避免刷新后合规/套图悄悄回退到最新版本。
 */
export function getSelectedGenerationId(productId: string): string | null {
  if (typeof window === "undefined") return null;
  return (
    window.sessionStorage.getItem(`${SELECTED_PREFIX}${productId}`) ??
    window.sessionStorage.getItem(`${STUDIO_PREFIX}${productId}`)
  );
}

export function setSelectedGenerationId(productId: string, generationId: string) {
  if (typeof window === "undefined") return;
  window.sessionStorage.setItem(`${SELECTED_PREFIX}${productId}`, generationId);
  window.sessionStorage.setItem(`${STUDIO_PREFIX}${productId}`, generationId);
}
