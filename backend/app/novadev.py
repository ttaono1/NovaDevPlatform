"""NovaDev 后端专属 ASGI 启动入口（`gunicorn app.novadev:app --name novadev-api`）"""

from app.main import app, create_app

__all__ = ["app", "create_app"]
