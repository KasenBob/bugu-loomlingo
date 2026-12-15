"""本地图片路径解析：把数据库里的 /media/ 地址安全地映射到 storage_dir。

【职责】详情长图、套图、导出 ZIP、识别、视觉细节、模特编辑共用同一套路径规则，
    并统一做 containment 校验，避免任何调用方按 basename 猜路径或读到系统文件。
【被谁调用】detail_page、long_image、export、image_set、recognition、visual_detail、
    auto_evidence、model_edit、routes。
【关键数据流】image_url → 相对路径（拒绝绝对路径/`..`/NUL）→ resolve 后必须位于
    storage 根内 → 存在的 Path；远程 URL 由 is_remote_image_allowed 白名单显式放行。
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from app.config import get_settings


def _storage_root() -> Path:
    """返回 storage_dir 的真实绝对路径，供 containment 比较使用。"""
    return Path(get_settings().storage_dir).resolve()


def resolve_media_path(image_url: str | None) -> Path | None:
    """
    把数据库里的图片地址解析成本地存在的文件路径。

    参数：image_url —— "/media/..." 或相对 storage 根的本地路径；
          http(s) 远程地址不在这里下载，直接返回 None（由调用方按白名单判断）。
    返回：存在的 Path（一定位于 storage 根内），或 None（空值/远程图/非法路径/文件不存在）。
    回退：拒绝绝对路径、任何 `..` 段、NUL；拒绝 /media 之外的绝对路径；
          `resolve()` 后再次检查 relative_to(storage)，连符号链接逃逸也会被拦下。
    流程：第6步 详情长图 / 套图 / 导出 ZIP；识别/视觉/模特取证复用。
    """
    if not image_url or "\x00" in image_url:
        return None
    if image_url.startswith(("http://", "https://")):
        return None
    if image_url.startswith("/media/"):
        relative = image_url.removeprefix("/media/")
    elif image_url.startswith("/"):
        # 绝对路径（包括 /data/uploads/... 旧写法）一律拒绝，不做“看起来像文件就放行”。
        return None
    else:
        relative = image_url
    if not relative or "\x00" in relative:
        return None
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        return None

    root = _storage_root()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def is_remote_image_allowed(image_url: str | None) -> bool:
    """远程图片 URL 白名单：仅允许 http(s)，且 host 在 ALLOWED_IMAGE_HOSTS 中。

    默认白名单为空 = 禁用远程 URL（推荐；识别前先上传到本站）。显式配置时
    只按 host 精确匹配，防止任意 URL 把服务器当作 SSRF 跳板。
    """
    if not image_url:
        return False
    try:
        parsed = urlparse(image_url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    hosts = {
        item.strip().lower()
        for item in get_settings().allowed_image_hosts.split(",")
        if item.strip()
    }
    return parsed.hostname.lower() in hosts
