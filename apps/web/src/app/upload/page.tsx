/**
 * /upload 旧地址的重定向页（服务端组件）
 *
 * 位置：历史入口，现已被 /start（上传）与 /label/upload（标注上传）取代。
 * 输入：无。
 * 输出：HTTP 重定向到 /start。
 * 依赖：next/navigation 的 redirect。
 * 阅读顺序：这是兼容层，读完即可跳到 app/start/page.tsx。
 *
 * 坑：redirect() 内部会抛出特殊异常来中断渲染，所以它后面不能再依赖“会执行”的代码。
 */

import { redirect } from "next/navigation";

/**
 * 旧上传入口的兼容页：线上/文档里仍有 /upload 链接，重定向到 /start，避免 404。
 * 页面本身没有 UI，直接 redirect。
 */
export default function UploadPage() {
  redirect("/start");
}
