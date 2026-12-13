"""初始化数据库：建 pgvector 扩展、建表、确保首个管理员账号存在。

用途
----
部署或本地首次启动前的“建库”脚本。它做三件事：
1. ``init_db()``：``CREATE EXTENSION IF NOT EXISTS vector`` + ``Base.metadata.create_all``；
2. 建表（users/products/generations/product_images/knowledge_chunks/annotations）；
3. ``ensure_admin()``：不存在管理员时按 ``ADMIN_USERNAME`` / ``ADMIN_PASSWORD`` 建一个。

运行命令（必须在 apps/api 目录、用模块形式运行，``app`` 包才能被导入）
-----------------------------------------------------------------------
    cd apps/api
    uv run python -m scripts.init_db
    # 不用 uv 时：
    PYTHONPATH=. .venv/bin/python -m scripts.init_db

前置环境
--------
- 一个可连通的 PostgreSQL（需已安装 pgvector 扩展包），连接串取 ``DATABASE_URL``；
- 依赖已装好（``uv sync``）。

会写哪些文件
------------
不改工作区文件，只写数据库（建扩展、建表、插入 1 个管理员行）。

是否可重复执行
--------------
可以，幂等：已存在的表、数据、用户都不动，只补缺失的部分。
注意 ``create_all`` **不会**修改已存在的表结构；加列/改约束仍需显式迁移
（README 的“老库升级”SQL 就是干这个的）。

破坏性操作
----------
无。不删表、不清数据；唯一“副作用”是管理员不存在时新增一条 users 记录。

坑
--
``python scripts/init_db.py``（文件形式）会报 ``ModuleNotFoundError: No module
named 'app'``，因为只有 ``scripts/`` 进了 sys.path，项目根没进。
"""

from __future__ import annotations

from app.auth import ensure_admin
from app.db import SessionLocal, init_db


def main() -> None:
    init_db()
    with SessionLocal() as db:
        ensure_admin(db)
    print("init_db ok: vector extension + tables ensured; admin ensured if absent")


if __name__ == "__main__":
    main()
