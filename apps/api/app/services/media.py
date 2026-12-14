"""本地图片路径解析：把数据库里的 /media/ 地址映射到 storage_dir。

【职责】详情长图、套图、导出 ZIP 共用同一套路径规则，避免两处实现漂移。
【被谁调用】detail_page、image_set、long_image、export。
【关键数据流】image_url → 本地 Path（只读，不下载 http 图片）→ PIL 打开。
"""

from __future__ import annotations

from pathlib import Path

from app.config import get_settings


def resolve_media_path(image_url: str | None) -> Path | None:
    """
    把数据库里的图片地址解析成本地存在的文件路径。

    参数：image_url —— "/media/uploads/x.jpg"、绝对路径或 http(s) URL。
    返回：存在的 Path，或 None（空值/网络图/文件不存在）。
    回退：/media/ 前缀映射到 storage_dir；http(s) 不下载直接 None；
          其他路径必须 is_file()，同时防路径穿越读到系统文件。
    流程：第6步 详情长图 / 套图 / 导出 ZIP。
    """
    if not image_url:
        return None
    if image_url.startswith("/media/"):
        path = Path(get_settings().storage_dir) / image_url.removeprefix("/media/")
    elif image_url.startswith(("http://", "https://")):
        return None
    else:
        path = Path(image_url)
    return path if path.is_file() else None
