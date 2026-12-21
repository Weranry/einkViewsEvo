"""MCP（Model Context Protocol）服务端：给 AI Agent 直接查插件、预览、推设备的入口。

设计取舍见 `routes.py`：只实现 Streamable HTTP 的 JSON-RPC 最小子集（initialize /
tools/list / tools/call），不引第三方依赖；鉴权复用账号 evkey（Bearer），所有工具
都按该账号的用户组权限、设备归属与现有模块口径执行，不另起一套逻辑。
"""