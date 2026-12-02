"""业务路由汇总：工作流场景路由优先，通用资源路由兜底分派。"""
from app.routers import resource, workflow

ROUTERS = [workflow, resource]
