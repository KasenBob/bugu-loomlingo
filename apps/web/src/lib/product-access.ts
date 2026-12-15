/**
 * 样衣任务/向导的角色准入规则（纯函数，便于单测与页面复用）
 *
 * 位置：`/products`、`/products/[id]`（含 legacy 子路由重定向后的落点）共用。
 * 输入：当前登录用户 role（未登录传 null）。
 * 输出：是否允许查看样衣列表/进入六步向导。
 * 依赖：lib/api.ts 的 Role 类型。
 *
 * 为什么 reviewer 不允许：
 * - 复核员的工作对象是标注任务（/label 复核、/eval 评测），不参与上传/识别/文案/套图；
 * - 让复核员进入样衣向导会暴露与职责无关的内部流程入口，且其提交属性确认/生成等操作
 *   与后端内容编辑角色白名单（admin/labeler/user）不一致。
 * 后端读接口仍会做登录与 owner 校验；这里的规则只决定前端是否发起请求与渲染向导。
 */
import type { Role } from "@/lib/api";

export const PRODUCT_ROLES: readonly Role[] = ["admin", "labeler", "user"];

export function canUseProductWizard(role: Role | null | undefined): boolean {
  return role === "admin" || role === "labeler" || role === "user";
}
