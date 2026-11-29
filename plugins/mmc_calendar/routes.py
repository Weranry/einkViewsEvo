from fastapi import APIRouter
import os
from modules.register.auto_view_routes import register_view_routes

PLUGIN_NAME = "mmc_calendar"
PLUGIN_DESCRIPTION = "秒秒测日历"

router = APIRouter()
plugin_dir = os.path.dirname(os.path.abspath(__file__))

register_view_routes(router, PLUGIN_NAME, os.path.join(plugin_dir, "view"))
