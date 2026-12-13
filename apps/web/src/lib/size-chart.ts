/**
 * 尺码表渲染工具（文胸 / 女裤共用）。
 *
 * 后端的 size_chart 行结构随 garment_type 变化：
 * - 文胸：{ size, underbust, bust }
 * - 女裤：{ size, waist, hip }
 * 前端如果写死 Underbust/Bust，女裤就会显示 “S undefined / undefined”。
 * 这里按行里实际存在的字段决定列名，缺值统一显示 “—”，避免把 undefined 直接渲染给用户。
 */
export type SizeChartRow = {
  size?: string;
  underbust?: string | number;
  bust?: string | number;
  waist?: string | number;
  hip?: string | number;
};

export type SizeChartColumn = {
  key: "underbust" | "bust" | "waist" | "hip";
  label: string;
};

/** 根据首行判断是文胸还是裤装尺码表；空表按文胸列头兜底。 */
export function sizeChartColumns(rows: SizeChartRow[] | undefined): SizeChartColumn[] {
  const hasWaist = (rows ?? []).some((row) => row.waist !== undefined || row.hip !== undefined);
  return hasWaist
    ? [
        { key: "waist", label: "Waist" },
        { key: "hip", label: "Hip" },
      ]
    : [
        { key: "underbust", label: "Underbust" },
        { key: "bust", label: "Bust" },
      ];
}

/** 单行文本（复制 Listing / 预览用），缺失尺寸显示 “—”。 */
export function sizeChartRowText(row: SizeChartRow, columns: SizeChartColumn[]): string {
  const values = columns.map((column) => `${column.label} ${row[column.key] ?? "—"}`);
  return `${row.size ?? "—"} ${values.join(" / ")}`;
}

/** 尺码卡/内容区标题：按实际列显示“腰围 / 臀围”或“下胸围 / 上胸围”，避免品类串线。 */
export function sizeChartTitle(rows: SizeChartRow[] | undefined): string {
  const zh: Record<SizeChartColumn["key"], string> = {
    waist: "腰围",
    hip: "臀围",
    underbust: "下胸围",
    bust: "上胸围",
  };
  const labels = sizeChartColumns(rows).map((column) => zh[column.key]);
  return `尺码表（${labels.join(" / ")}，cm）`;
}

/** 整表多行文本。 */
export function sizeChartText(rows: SizeChartRow[] | undefined): string {
  const columns = sizeChartColumns(rows);
  return (rows ?? []).map((row) => sizeChartRowText(row, columns)).join("\n");
}
