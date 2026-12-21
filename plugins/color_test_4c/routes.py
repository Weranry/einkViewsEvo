from fastapi import APIRouter
import os
from modules.register.auto_view_routes import register_view_routes

PLUGIN_NAME = "color_test_4c"
PLUGIN_DESCRIPTION = "四色（黑白红黄）墨水屏信息屏：竖屏热榜 / 横屏天气"

router = APIRouter()
plugin_dir = os.path.dirname(os.path.abspath(__file__))

register_view_routes(router, PLUGIN_NAME, os.path.join(plugin_dir, "view"))