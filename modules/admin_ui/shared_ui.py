"""共享 UI 的注入点：设计令牌 / 共享样式与脚本 / 主题初始化 / 通知铃铛 / logo。

页面的那个 `<style>` 里写着 `{{SHARED_UI_CSS}}` 占位，这里一次填好，
六份 React 外壳与 docs 站骨架共用同一套令牌，不必各插一份。
"""

from modules.admin_ui import templates


def apply_shared_ui(html, virtual_on=True):
    """把共享件填进占位符。

    `virtual_on` 只保留签名兼容（个人中心的「无设备体验」开关由页面自身的
    `{{VIRTUAL_ON}}` 处理），这里不参与替换。
    """
    return (html
            .replace('{{SHARED_UI_CSS}}',
                     templates.THEME_TOKENS_CSS + templates.SHARED_UI_CSS)
            .replace('{{SHARED_UI_JS}}', templates.SHARED_UI_JS)
            .replace('{{THEME_INIT}}', templates.THEME_INIT_JS)
            .replace('{{NOTIF_BELL}}', templates.NOTIF_BELL)
            .replace('{{LOGO}}', templates.LOGO_SVG))