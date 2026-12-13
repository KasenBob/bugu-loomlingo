"""中文导读
--------
健康检查最小契约，供部署脚本与前端服务状态卡片判断后端存活。
"""

from fastapi.testclient import TestClient

from app.main import app


# 保护健康检查契约：200 且 app 名为“布谷织译”、status 是 ok/degraded。
# 部署脚本与前端服务状态卡片都靠它判断后端是否活着。
def test_health() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["app"] == "布谷织译"
    assert body["status"] in {"ok", "degraded"}
