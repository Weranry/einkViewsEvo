"""邮件能力：SMTP 设置、发件队列、验证码与业务通知。

这里只放邮件域自己的逻辑，HTTP 入口在 `routes.py`，后台发送线程在 `worker.py`。
建表语句仍登记在 `modules/database/core.py` 与 `migrations.py`，避免结构定义分叉。
"""
