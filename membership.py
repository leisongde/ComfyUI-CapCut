import asyncio
import base64
import binascii
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import math
import os
import re
import time
from urllib.parse import urljoin, urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData
from PIL import Image

from .api import save_json


BASE_URL = os.environ.get("CAPCUT_SUB2API_BASE_URL", "https://api.lumuyi.online").rstrip("/")
GROUP_NAME = "Plus"
AVATAR_LIMIT = 5 * 1024 * 1024
AVATAR_FORMATS = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP", "gif": "GIF"}
PAYMENT_TYPES = {"alipay", "alipay_direct", "wxpay", "wxpay_direct"}
SESSION_FILE = "member-session.json"
member_locks = {}


class MemberError(ValueError):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


async def management(method, endpoint, token=None, body=None, headers=None, *, avatar=None):
    request_headers = {"Accept": "application/json", "Accept-Language": "zh-CN"}
    if token:
        request_headers["Authorization"] = f"Bearer {token}"
    request_headers.update(headers or {})
    form = None
    if avatar:
        raw, kind = avatar
        form = FormData()
        form.add_field("avatar", raw, filename="avatar.jpg" if kind == "jpeg" else f"avatar.{kind}", content_type=f"image/{kind}")
    try:
        async with ClientSession(timeout=ClientTimeout(total=30)) as client:
            async with client.request(method, f"{BASE_URL}/api/v1/{endpoint}", json=body,
                                      data=form, headers=request_headers, allow_redirects=False) as response:
                try:
                    result = json.loads(await response.text())
                except ValueError as error:
                    raise MemberError("会员服务返回了无效响应", response.status if response.status >= 400 else 502) from error
                if not isinstance(result, dict):
                    raise MemberError("会员服务返回格式无效")
                if response.status >= 300 or result.get("code") not in (0, "0"):
                    message = str(result.get("message") or result.get("reason") or "会员服务请求失败")[:300]
                    for secret in (token, *(body or {}).values()):
                        if isinstance(secret, str) and len(secret) >= 6:
                            message = message.replace(secret, "[已隐藏]")
                    raise MemberError(message, response.status if response.status >= 400 else 502)
                return result.get("data")
    except (ClientError, asyncio.TimeoutError) as error:
        raise MemberError("无法连接会员服务，请稍后重试") from error


def read_session(directory):
    path = directory / SESSION_FILE
    session = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return session if session.get("service_url") == BASE_URL else {}


def save_session(directory, session):
    session["service_url"] = BASE_URL
    save_json(directory / SESSION_FILE, session)
    (directory / SESSION_FILE).chmod(0o600)


def clear_legacy_keys(directory):
    for filename in ("minimax-key.json", "motion-transfer-key.json"):
        (directory / filename).unlink(missing_ok=True)


def view(session):
    return {
        "site_url": BASE_URL,
        "logged_in": bool(session.get("access_token")),
        "requires_2fa": bool(session.get("temp_token")),
        "user": session.get("user"),
        "key_status": "bound" if session.get("key_bound") else (session.get("key_status") if session.get("key_status") in {"error", "no_group"} else "none"),
        "key_masked": "",
        "key_error": session.get("key_error", ""),
        "subscriptions": [item for item in session.get("subscriptions", []) if plus_subscription(item, session.get("plus_group_id"))],
    }


def save_tokens(session, data):
    if not isinstance(data, dict) or not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise MemberError("会员服务未返回登录凭据")
    session["access_token"] = data["access_token"]
    if data.get("refresh_token"):
        session["refresh_token"] = data["refresh_token"]
    session["expires_at"] = time.time() + float(data.get("expires_in") or 86400)
    session.pop("temp_token", None)


def payment_url(value):
    if not isinstance(value, str) or not value.startswith(("https://", "http://")):
        return ""
    try:
        parsed = urlsplit(value)
        return value if parsed.hostname and parsed.username is None and parsed.password is None else ""
    except ValueError:
        return ""


def avatar_url(value):
    if not isinstance(value, str):
        return ""
    if len(value) <= AVATAR_LIMIT * 4 // 3 + 64 and re.fullmatch(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+", value):
        return value
    return payment_url(urljoin(BASE_URL + "/", value)) if value.startswith("/") and not value.startswith("//") else payment_url(value)


def set_user(session, data):
    user = data.get("user", data) if isinstance(data, dict) else None
    if not isinstance(user, dict) or not str(user.get("id", "")).isdigit():
        raise MemberError("会员服务未返回账号信息")
    if user.get("status", "active") != "active":
        raise MemberError("当前账号已停用", 403)
    session["user"] = {name: user.get(name) for name in
                       ("id", "email", "username", "balance", "role", "concurrency", "total_recharged")}
    session["user"]["created_at"] = user.get("created_at") or user.get("createdAt")
    session["user"]["avatar_url"] = avatar_url(user.get("avatarUrl") or user.get("avatar_url"))


async def authenticated(directory, session, method, endpoint, body=None, headers=None, *, avatar=None):
    if not session.get("access_token"):
        raise MemberError("请先登录", 401)
    if session.get("expires_at", 0) <= time.time() + 30 and session.get("refresh_token"):
        await refresh_tokens(directory, session)
    try:
        return await management(method, endpoint, session["access_token"], body, headers, avatar=avatar)
    except MemberError as error:
        if error.status != 401 or not session.get("refresh_token"):
            raise
    await refresh_tokens(directory, session)
    return await management(method, endpoint, session["access_token"], body, headers, avatar=avatar)


async def refresh_tokens(directory, session):
    data = await management("POST", "auth/refresh", body={"refresh_token": session["refresh_token"]})
    save_tokens(session, data)
    save_session(directory, session)


def usable_key(record, group_id, user_id):
    if (not isinstance(record, dict) or record.get("status") != "active"
            or str(record.get("group_id")) != group_id
            or ("user_id" in record and str(record["user_id"]) != user_id)):
        return False
    raw = record.get("key")
    if not isinstance(raw, str) or not re.fullmatch(r"[!-~]{1,512}", raw) or "*" in raw:
        return False
    try:
        if record.get("expires_at"):
            expiry = datetime.fromisoformat(record["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
                return False
        quota, used = float(record.get("quota") or 0), float(record.get("quota_used") or 0)
    except (ValueError, TypeError, OverflowError):
        return False
    return math.isfinite(quota) and math.isfinite(used) and (quota == 0 or 0 <= used < quota)


def plus_subscription(item, group_id):
    if not isinstance(item, dict):
        return False
    group = item.get("group")
    group = group if isinstance(group, dict) else {}
    name = item.get("group_name") or group.get("name")
    if name:
        return str(name).strip().casefold() == GROUP_NAME.casefold()
    return bool(group_id and str(item.get("group_id") or group.get("id")) == group_id)


async def sync_key(directory, session):
    for name in ("groups", "group_id", "key_id", "key_group", "plus_group_id"):
        session.pop(name, None)
    try:
        groups = await authenticated(directory, session, "GET", "groups/available")
        if not isinstance(groups, list):
            raise MemberError("无法读取账号可用分组")
        group = next((group for group in groups if isinstance(group, dict)
                      and group.get("status", "active") == "active"
                      and str(group.get("id", "")).isdigit()
                      and str(group.get("name", "")).strip().casefold() == GROUP_NAME.casefold()), None)
        if group is None:
            session.update(key_bound=False, key_status="no_group", key_error="")
            save_session(directory, session)
            return ""
        group_id, user_id = str(group["id"]), str(session["user"]["id"])
        session["plus_group_id"] = group_id
        record = None
        for page in range(1, 101):
            result = await authenticated(directory, session, "GET",
                f"keys?group_id={group_id}&status=active&page={page}&page_size=100&sort_by=id&sort_order=asc")
            items = result.get("items") if isinstance(result, dict) else result
            if not isinstance(items, list):
                raise MemberError("无法读取 API Key 列表")
            record = next((item for item in items if usable_key(item, group_id, user_id)), None)
            pages = result.get("pages") if isinstance(result, dict) else None
            if record or not items or (page >= pages if isinstance(pages, int) else len(items) < 100):
                break
        else:
            raise MemberError("API Key 列表过长，请在会员网站整理后重试")
        if record is None:
            name = f"大众剪辑-{user_id}"
            idempotency = hashlib.sha256(f"dazhong:{user_id}:{group_id}:{name}".encode()).hexdigest()
            created = await authenticated(directory, session, "POST", "keys",
                {"name": name, "group_id": int(group_id)}, {"Idempotency-Key": idempotency})
            record = None
            for page in range(1, 101):
                result = await authenticated(directory, session, "GET",
                    f"keys?group_id={group_id}&status=active&page={page}&page_size=100&sort_by=id&sort_order=asc")
                items = result.get("items") if isinstance(result, dict) else result
                if not isinstance(items, list):
                    raise MemberError("无法读取 API Key 列表")
                record = next((item for item in items if usable_key(item, group_id, user_id)), None)
                pages = result.get("pages") if isinstance(result, dict) else None
                if record or not items or (page >= pages if isinstance(pages, int) else len(items) < 100):
                    break
            if record is None and usable_key(created, group_id, user_id):
                record = created
            if record is None:
                raise MemberError("会员服务未返回可用的完整 API Key，请在会员网站检查")
        session.update(key_bound=True, key_group=GROUP_NAME, key_status="bound", key_error="")
        session.pop("api_key", None)
        save_session(directory, session)
        return record["key"]
    except MemberError as error:
        session.update(key_bound=False, key_status="error", key_error=str(error))
    save_session(directory, session)
    return ""


async def refresh_profile(directory, session):
    try:
        user = await authenticated(directory, session, "GET", "user/profile")
    except MemberError as error:
        if error.status not in (404, 405):
            raise
        user = await authenticated(directory, session, "GET", "auth/me")
    set_user(session, user)
    save_session(directory, session)


def decode_avatar(value):
    if not isinstance(value, str):
        raise MemberError("头像格式无效", 400)
    if len(value) > AVATAR_LIMIT * 4 // 3 + 64:
        raise MemberError("头像不能超过 5 MB", 413)
    match = re.fullmatch(r"data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)", value)
    if not match:
        raise MemberError("请选择 PNG、JPG、WebP 或 GIF 图片", 400)
    kind, encoded = match.groups()
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > AVATAR_LIMIT:
            raise MemberError("头像不能超过 5 MB", 413)
        with Image.open(BytesIO(raw), formats=[AVATAR_FORMATS[kind]]) as image:
            image.verify()
    except (binascii.Error, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise MemberError("头像图片无法读取", 400) from error
    return raw, kind


async def update_profile(directory, session, payload):
    if "username" in payload:
        username = payload["username"]
        if not isinstance(username, str) or not 1 <= len(username.strip()) <= 100:
            raise MemberError("昵称需要填写 1 至 100 个字符", 400)
        await authenticated(directory, session, "PUT", "user", {"username": username.strip()})
    elif "avatar_url" in payload:
        value = payload["avatar_url"]
        if value == "":
            await authenticated(directory, session, "DELETE", "user/avatar")
        else:
            avatar = await asyncio.to_thread(decode_avatar, value)
            await authenticated(directory, session, "POST", "user/avatar", avatar=avatar)
    else:
        raise MemberError("没有需要更新的资料", 400)
    await refresh_profile(directory, session)
    return view(session)


async def payment_checkout(directory, session):
    data = await authenticated(directory, session, "GET", "payment/checkout-info")
    if not isinstance(data, dict):
        raise MemberError("会员服务未返回充值设置")
    methods = data.get("methods") or {}
    plans = data.get("plans")
    plus_group_id = session.get("plus_group_id")
    return {
        "methods": {name: {key: method.get(key) for key in ("currency", "single_min", "single_max")}
                    for name, method in methods.items() if name in PAYMENT_TYPES
                    and isinstance(method, dict) and method.get("available") is not False}
                    if isinstance(methods, dict) else {},
        "balance_disabled": data.get("balance_disabled") is True,
        "plans": [{name: plan.get(name) for name in ("id", "name", "description", "price", "currency", "validity_days", "validity_unit")}
                  for plan in plans if plus_subscription(plan, plus_group_id) and plan.get("for_sale") is not False
                  and type(plan.get("id")) is int and plan["id"] > 0
                  and type(plan.get("price")) in (int, float) and 0 < plan["price"] <= 1_000_000]
                 if isinstance(plans, list) else [],
        "global_min": data.get("global_min"),
        "global_max": data.get("global_max"),
    }


def payment_order(data, expected_id=None):
    if not isinstance(data, dict):
        raise MemberError("会员服务未返回有效订单")
    order_id = str(data.get("order_id") or data.get("id") or "")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", order_id) or (expected_id is not None and order_id != expected_id):
        raise MemberError("会员服务返回的订单编号不一致")
    order = {name: data.get(name) for name in ("amount", "pay_amount", "currency", "out_trade_no", "expires_at", "order_type", "created_at", "payment_type")}
    order.update(order_id=order_id, status=str(data.get("status") or "pending").lower(), pay_url=payment_url(data.get("pay_url")))
    qr_code = data.get("qr_code")
    if isinstance(qr_code, str) and len(qr_code) <= 1_000_000:
        order["qr_code"] = qr_code
    return order


async def create_payment(directory, session, payload):
    method = payload.get("payment_type")
    kind = payload.get("order_type", "balance")
    if not isinstance(method, str) or method not in PAYMENT_TYPES:
        raise MemberError("请选择微信或支付宝", 400)
    checkout = await payment_checkout(directory, session)
    if method not in checkout["methods"]:
        raise MemberError("此支付方式当前不可用", 400)
    body = {"payment_type": method, "order_type": kind, "is_mobile": False, "payment_source": "hosted_redirect"}
    if kind == "subscription":
        plan_id = payload.get("plan_id")
        plan = next((plan for plan in checkout["plans"] if type(plan_id) is int and plan["id"] == plan_id), None)
        if plan is None:
            raise MemberError("请选择可购买的 Plus 套餐", 400)
        body.update(amount=plan["price"], plan_id=plan_id)
    elif kind == "balance":
        if checkout["balance_disabled"]:
            raise MemberError("当前未开放余额充值", 400)
        amount = payload.get("amount")
        if type(amount) not in (int, float) or not 0 < amount <= 1_000_000 or round(amount, 2) != amount:
            raise MemberError("请输入有效的充值金额（最多两位小数）", 400)
        limits = checkout["methods"][method]
        if any(type(value) in (int, float) and value > 0 and amount < value
               for value in (checkout["global_min"], limits["single_min"])):
            raise MemberError("充值金额低于最低限额", 400)
        if any(type(value) in (int, float) and value > 0 and amount > value
               for value in (checkout["global_max"], limits["single_max"])):
            raise MemberError("充值金额超过单笔限额", 400)
        body["amount"] = amount
    else:
        raise MemberError("请选择充值或购买套餐", 400)
    data = await authenticated(directory, session, "POST", "payment/orders", body)
    return payment_order(data)


async def activate(directory, data):
    session = {}
    save_tokens(session, data)
    if isinstance(data.get("user"), dict):
        set_user(session, data)
    else:
        set_user(session, await authenticated(directory, session, "GET", "auth/me"))
    save_session(directory, session)
    await sync_key(directory, session)
    return view(session)


async def perform_member_operation(directory, action, payload):
    async with member_locks.setdefault(str(directory), asyncio.Lock()):
        session = read_session(directory)
        clear_legacy_keys(directory)
        if session.pop("api_key", None) is not None:
            save_session(directory, session)
        if action == "status":
            return view(session)
        if action == "settings":
            settings = await management("GET", "settings/public")
            return {name: settings[name] for name in ("registration_enabled", "email_verify_enabled",
                "invitation_code_enabled", "promo_code_enabled", "turnstile_enabled", "turnstile_site_key") if name in settings}
        if action in {"login", "register", "send-code"}:
            fields = ["email", "turnstile_token"]
            if action != "send-code":
                fields.append("password")
            if action == "register":
                fields += ["verify_code", "invitation_code", "promo_code"]
            body = {name: payload[name] for name in fields if payload.get(name) is not None}
            body["email"] = str(body.get("email", "")).strip()
            if not body["email"] or (action != "send-code" and not body.get("password")):
                raise ValueError("请填写邮箱和密码" if action != "send-code" else "请填写邮箱")
            result = await management("POST", "auth/" + {"login": "login", "register": "register", "send-code": "send-verify-code"}[action], body=body)
            if action == "send-code":
                return {"countdown": result.get("countdown", 60)}
            if result.get("requires_2fa"):
                save_session(directory, {"temp_token": result["temp_token"]})
                return view({"temp_token": result["temp_token"]})
            return await activate(directory, result)
        if action == "2fa":
            if not session.get("temp_token"):
                raise ValueError("验证会话已失效，请重新登录")
            result = await management("POST", "auth/login/2fa", body={"temp_token": session["temp_token"], "totp_code": str(payload.get("code", "")).strip()})
            return await activate(directory, result)
        if action == "logout":
            await asyncio.to_thread((directory / SESSION_FILE).unlink, missing_ok=True)
            if session.get("refresh_token"):
                try:
                    await management("POST", "auth/logout", body={"refresh_token": session["refresh_token"]})
                except MemberError:
                    pass
            return view({})
        if action == "update-profile":
            return await update_profile(directory, session, payload)
        if action == "checkout":
            return await payment_checkout(directory, session)
        if action == "create-order":
            return await create_payment(directory, session, payload)
        if action == "payment-history":
            data = await authenticated(directory, session, "GET", "payment/orders/my?page=1&page_size=20")
            items = data.get("items") if isinstance(data, dict) else data
            fields = ("id", "out_trade_no", "order_type", "amount", "pay_amount", "currency", "status", "created_at")
            return [{name: item.get(name) for name in fields} for item in items[:20] if isinstance(item, dict)] if isinstance(items, list) else []
        if action == "payment-status":
            order_id = str(payload.get("order_id", ""))
            if not re.fullmatch(r"[1-9][0-9]{0,18}", order_id):
                raise MemberError("订单编号无效", 400)
            data = await authenticated(directory, session, "GET", f"payment/orders/{order_id}")
            order = payment_order(data, order_id)
            if order["status"] == "completed":
                await refresh_profile(directory, session)
                order["balance"] = session["user"].get("balance")
                order["total_recharged"] = session["user"].get("total_recharged")
            return order
        if action in {"refresh", "sync-key", "key"}:
            try:
                if action == "refresh":
                    await refresh_profile(directory, session)
                else:
                    user = await authenticated(directory, session, "GET", "auth/me")
                    if isinstance(user, dict) and not ("avatar_url" in user or "avatarUrl" in user):
                        previous = session.get("user") or {}
                        if str(user.get("id")) == str(previous.get("id")):
                            user = {**user, "avatar_url": previous.get("avatar_url")}
                    set_user(session, user)
            except MemberError as error:
                if error.status in (401, 403):
                    (directory / SESSION_FILE).unlink(missing_ok=True)
                    if action == "key":
                        raise MemberError("登录状态已失效，请重新登录", 401) from error
                    return view({})
                raise
            if action == "refresh":
                try:
                    subscriptions = await authenticated(directory, session, "GET", "subscriptions")
                except MemberError as error:
                    if error.status != 404:
                        raise
                    subscriptions = []
                items = subscriptions.get("items") if isinstance(subscriptions, dict) else subscriptions
                session["subscriptions"] = items if isinstance(items, list) else []
            key_value = await sync_key(directory, session)
            if action == "key":
                if not key_value:
                    raise MemberError(session.get("key_error") or "Plus 分组暂无可用 API Key")
                return {"key": key_value}
            return view(session)
        raise ValueError("未知的会员操作")
