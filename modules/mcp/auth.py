"""MCP 鉴权：`Authorization: Bearer <evkey>` → 账号身份。

复用账号体系的 evkey（可吊销、受账号启用状态约束），不另造令牌表；与全站 evkey
鉴权同口径：数据库有账号时只认库里的 evkey（无效即拒，不回落环境变量），没有账号
的极简部署才回落到环境变量 EVKEY（无账号身份，等价于「无用户组限制」）。
"""
import asyncio
import hmac
import os

from modules.database.core import is_db_available
from modules.errors.errors import AuthError


def _unauthorized(message):
    return AuthError(message)


async def resolve_mcp_identity(request):
    """解析调用方身份，失败抛 `AuthError`（文案为成品中文）。

    返回 `{'account_id': int|None, 'group_id': int|None, 'name': str, 'source': str}`。
    """
    header = (request.headers.get('authorization') or '').strip()
    if not header.lower().startswith('bearer '):
        raise _unauthorized('缺少 Authorization: Bearer <evkey> 请求头')
    token = header[7:].strip()
    if not token:
        raise _unauthorized('Bearer 令牌为空')

    if is_db_available():
        from modules.database.accounts import get_account_by_evkey, has_accounts
        # has_accounts 与查账号都走同步 SQLite，放线程池，不能卡事件循环
        if await asyncio.to_thread(has_accounts):
            user = await asyncio.to_thread(get_account_by_evkey, token)
            if not user:
                from modules.database.accounts import is_evkey_locked
                if await asyncio.to_thread(is_evkey_locked, token):
                    raise _unauthorized('evkey 已被锁定：当前用户组配额不足')
                raise _unauthorized('evkey 无效，或所属账号/密钥已被禁用')
            return {
                'account_id': user['id'],
                'group_id': user.get('group_id'),
                'name': str(user.get('name') or ''),
                'source': 'evkey',
                'user': user,
                'token': token,
            }

    env_key = os.environ.get('EVKEY') or ''
    if not env_key:
        raise _unauthorized('服务端未配置可用的访问密钥')
    # 定长比较：避免逐字节泄露密钥前缀（同 auth.check_auth 口径）
    if not hmac.compare_digest(token.encode('utf-8'), env_key.encode('utf-8')):
        raise _unauthorized('evkey 无效')
    return {'account_id': None, 'group_id': None, 'name': 'env', 'source': 'env',
            'user': None, 'token': token}