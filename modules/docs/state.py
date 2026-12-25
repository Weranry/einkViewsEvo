"""文档站运行时脏标记。

权限 / 用户组变更不会推进 `plugin_generation()`，但会影响页面上「可用用户组」的标签；
`modules.shared.events` 在广播 ACCESS / GROUP 失效事件时顺手打上这个标记，
`modules.docs.routes` 下一次请求看到标记就做一次增量核对（没变就不落盘）。
"""
import threading

_dirty = threading.Event()


def mark_dirty():
    _dirty.set()


def take_dirty():
    """读并清空脏标记 → 本次是否需要强制核对。"""
    if not _dirty.is_set():
        return False
    _dirty.clear()
    return True