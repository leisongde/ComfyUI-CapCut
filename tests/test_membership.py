import asyncio
import base64
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from test_studio import api, studio


package = types.ModuleType("capcut_member_test")
package.__path__ = [str(Path(__file__).parents[1])]
spec = importlib.util.spec_from_file_location("capcut_member_test.membership", Path(__file__).parents[1] / "membership.py")
membership = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"capcut_member_test": package, "capcut_member_test.api": api}):
    spec.loader.exec_module(membership)


class MembershipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.calls = []
        self.keys = []
        self.creations = 0
        self.refreshes = 0
        self.groups = [{"id": 7, "name": "Plus", "status": "active"}, {"id": 8, "name": "Basic"}]
        self.reject_access = False
        self.fail_sync = False
        self.revoked = False
        self.paginate = False
        self.profile = {"username": "测试会员", "avatar_url": ""}
        self.balance = 12.5
        self.orders = {}
        routes = web.RouteTableDef()
        routes.route("*", "/api/v1/{endpoint:.*}")(self.remote)
        app = web.Application()
        app.add_routes(routes)
        self.upstream = TestServer(app)
        await self.upstream.start_server()
        self.addAsyncCleanup(self.upstream.close)
        patcher = patch.object(membership, "BASE_URL", str(self.upstream.make_url("/")).rstrip("/"))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("perform_member_operation",):
            patcher = patch.object(studio, name, getattr(membership, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(studio, "studio_root", side_effect=lambda request: self.directory / request.headers.get("comfy-user", "default"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def key(self, **values):
        return {"id": 11, "user_id": 101, "group_id": 7, "status": "active", "key": "sk-member-fixture", **values}

    def auth(self):
        return {"access_token": "fixture-access", "refresh_token": "fixture-refresh", "expires_in": 3600,
                "user": {"id": 101, "email": "member@example.test", "status": "active", "balance": self.balance, "total_recharged": 2201, "role": "user", **self.profile}}

    async def remote(self, request):
        endpoint = request.match_info["endpoint"]
        body = {}
        if request.content_type == "multipart/form-data":
            upload = await (await request.multipart()).next()
            self.assertEqual(upload.name, "avatar")
            self.assertEqual(upload.filename, "avatar.png")
            body["avatar_url"] = f"data:{upload.headers['Content-Type']};base64,{base64.b64encode(await upload.read()).decode()}"
        elif request.can_read_body:
            body = await request.json()
        self.calls.append((request.method, endpoint, body))
        if endpoint == "settings/public":
            return web.json_response({"code": 0, "data": {"registration_enabled": True, "email_verify_enabled": True, "private_setting": "hidden"}})
        if endpoint == "auth/send-verify-code":
            return web.json_response({"code": 0, "data": {"countdown": 60}})
        if endpoint in {"auth/login", "auth/register"}:
            if body.get("password") == "bad-password":
                return web.json_response({"message": "邮箱或密码错误"}, status=401)
            if body.get("email") == "twofactor@example.test":
                return web.json_response({"code": 0, "data": {"requires_2fa": True, "temp_token": "fixture-temp"}})
            return web.json_response({"code": 0, "data": self.auth()})
        if endpoint == "auth/login/2fa":
            if body != {"temp_token": "fixture-temp", "totp_code": "123456"}:
                return web.json_response({"message": "验证码错误"}, status=400)
            return web.json_response({"code": 0, "data": self.auth()})
        if endpoint == "auth/refresh":
            self.refreshes += 1
            if self.revoked:
                return web.json_response({"message": "登录已过期"}, status=401)
            self.reject_access = False
            return web.json_response({"code": 0, "data": self.auth()})
        if endpoint == "auth/logout":
            return web.json_response({"code": 0, "data": {}})
        if self.reject_access or self.revoked or request.headers.get("Authorization") != "Bearer fixture-access":
            return web.json_response({"message": "登录已过期"}, status=401)
        if endpoint == "auth/me":
            data = self.auth()["user"]
        elif endpoint == "user/profile":
            data = self.auth()["user"]
        elif endpoint == "user" and request.method == "PUT":
            self.profile["username"] = body["username"]
            data = self.auth()["user"]
        elif endpoint == "user/avatar":
            self.profile["avatar_url"] = body["avatar_url"] if request.method == "POST" else ""
            data = self.auth()["user"]
        elif endpoint == "payment/checkout-info":
            data = {"global_min": 1, "global_max": 1000, "plans": [
                {"id": 77, "group_id": 7, "group_name": "Plus", "name": "Plus 月卡", "price": 19.9, "currency": "CNY", "validity_days": 30},
                {"id": 78, "group_name": "Basic", "name": "Basic 月卡", "price": 10},
            ], "methods": {
                "alipay": {"currency": "CNY", "single_min": 2},
                "wxpay": {"currency": "CNY", "single_max": 100, "available": True},
                "alipay_direct": {"available": False}, "stripe": {"available": True},
            }}
        elif endpoint == "payment/orders" and request.method == "POST":
            if body["order_type"] == "subscription":
                self.assertEqual((body["plan_id"], body["amount"]), (77, 19.9))
            else:
                self.assertEqual(body["order_type"], "balance")
            self.assertEqual(body["payment_source"], "hosted_redirect")
            self.assertFalse(body["is_mobile"])
            order_id = str(len(self.orders) + 1)
            qr = "weixin://wxpay/bizpayurl?pr=fixture" if body["payment_type"] == "wxpay" else "https://pay.example.test/alipay"
            data = {"order_id": order_id, "status": "PENDING", "amount": body["amount"],
                    "pay_amount": body["amount"], "currency": "CNY", "qr_code": qr,
                    "out_trade_no": f"fixture-{order_id}", "private": "hidden", "order_type": body["order_type"]}
            self.orders[order_id] = data
        elif endpoint == "payment/orders/my":
            self.assertEqual(request.query.get("page_size"), "20")
            data = {"items": list(self.orders.values())}
        elif endpoint.startswith("payment/orders/"):
            data = self.orders[endpoint.rsplit("/", 1)[-1]]
        elif endpoint == "groups/available":
            if self.fail_sync:
                return web.json_response({"message": "服务暂不可用"}, status=503)
            data = self.groups
        elif endpoint == "subscriptions":
            data = [{"id": 51, "group_name": "Plus", "status": "active", "expires_at": "2030-01-01T00:00:00Z"},
                    {"id": 52, "group_name": "Basic", "status": "active"}]
        elif endpoint == "keys" and request.method == "GET":
            if self.paginate and request.query.get("page") == "1":
                data = {"items": [self.key(user_id=102), self.key(expires_at="2000-01-01T00:00:00Z"), self.key(key="sk-***"), self.key(quota=1, quota_used=1)], "pages": 2}
            else:
                data = {"items": self.keys, "pages": 2 if self.paginate else 1}
        elif endpoint == "keys" and request.method == "POST":
            self.assertEqual(body["group_id"], 7)
            self.assertTrue(request.headers.get("Idempotency-Key"))
            self.creations += 1
            data = self.key(name=body["name"])
            self.keys.append(data)
        else:
            return web.json_response({"message": "未知请求"}, status=404)
        return web.json_response({"code": 0, "data": data})

    async def op(self, action, payload=None, user="default"):
        request = types.SimpleNamespace(headers={"comfy-user": user})
        operation = action if action.startswith("capcut:") else "capcut:member:" + action
        return await studio.perform_operation(request, operation, payload or {}, None)

    async def login(self, **values):
        return await self.op("login", {"email": "member@example.test", "password": "fixture-password", **values})

    async def test_login_creates_key_once_and_reuses_it_across_sessions(self):
        state = await self.login()
        self.assertTrue(state["logged_in"])
        self.assertEqual(state["key_status"], "bound")
        self.assertNotIn("groups", state)
        self.assertNotIn("group_id", state)
        self.assertNotIn("fixture-access", json.dumps(state))
        self.assertNotIn("sk-member-fixture", json.dumps(state))
        path = self.directory / "default" / membership.SESSION_FILE
        self.assertNotIn("fixture-password", path.read_text(encoding="utf-8"))
        self.assertEqual(await self.op("key"), {"key": "sk-member-fixture"})
        await self.login()
        await self.op("sync-key")
        self.assertEqual(self.creations, 1)

    async def test_existing_keys_are_checked_for_owner_expiry_quota_and_masking(self):
        self.paginate = True
        self.keys = [self.key()]
        self.assertEqual((await self.login())["key_status"], "bound")
        self.assertEqual(self.creations, 0)
        self.assertEqual(len([call for call in self.calls if call[1] == "keys"]), 2)

    async def test_register_send_code_and_private_settings(self):
        settings = await self.op("settings")
        self.assertNotIn("private_setting", settings)
        self.assertEqual(await self.op("send-code", {"email": "new@example.test"}), {"countdown": 60})
        state = await self.op("register", {"email": " new@example.test ", "password": "fixture-password", "verify_code": "123456", "promo_code": "promo"})
        self.assertTrue(state["logged_in"])
        body = next(body for _, endpoint, body in self.calls if endpoint == "auth/register")
        self.assertEqual(body["email"], "new@example.test")
        self.assertEqual(body["verify_code"], "123456")
        self.assertEqual(body["promo_code"], "promo")

    async def test_local_status_makes_no_remote_requests_and_users_are_isolated(self):
        self.assertFalse((await self.op("status"))["logged_in"])
        self.assertEqual(self.calls, [])
        await self.login()
        count = len(self.calls)
        self.assertTrue((await self.op("status"))["logged_in"])
        self.assertFalse((await self.op("status", user="other"))["logged_in"])
        with self.assertRaises(membership.MemberError):
            await self.op("key", user="other")
        self.assertEqual(len(self.calls), count)

    async def test_2fa_never_binds_a_key_until_the_code_is_verified(self):
        state = await self.login(email="twofactor@example.test")
        self.assertTrue(state["requires_2fa"])
        self.assertFalse(state["logged_in"])
        self.assertEqual(self.creations, 0)
        with self.assertRaises(membership.MemberError):
            await self.op("2fa", {"code": "bad"})
        self.assertTrue((await self.op("2fa", {"code": "123456"}))["logged_in"])
        self.assertEqual(self.creations, 1)

    async def test_refreshes_expired_tokens_and_retries_401(self):
        await self.login()
        directory = self.directory / "default"
        session = membership.read_session(directory)
        session["expires_at"] = time.time() - 1
        membership.save_session(directory, session)
        self.assertTrue((await self.op("refresh"))["logged_in"])
        self.reject_access = True
        self.assertTrue((await self.op("refresh"))["logged_in"])
        self.assertEqual(self.refreshes, 2)

    async def test_revocation_and_logout_remove_member_session(self):
        await self.login()
        self.revoked = True
        self.assertFalse((await self.op("refresh"))["logged_in"])
        with self.assertRaises(membership.MemberError):
            await self.op("key")
        self.revoked = False
        await self.login()
        self.assertFalse((await self.op("logout"))["logged_in"])
        self.assertFalse((self.directory / "default" / membership.SESSION_FILE).exists())
        with self.assertRaises(membership.MemberError):
            await self.op("key")

    async def test_no_available_groups_does_not_create_key_and_sync_failure_keeps_login(self):
        self.groups = [{"id": 8, "name": "Basic"}]
        state = await self.login()
        self.assertTrue(state["logged_in"])
        self.assertEqual(state["key_status"], "no_group")
        self.assertEqual(self.creations, 0)
        self.fail_sync = True
        state = await self.op("sync-key")
        self.assertTrue(state["logged_in"])
        self.assertEqual(state["key_status"], "error")
        self.assertEqual(state["key_error"], "服务暂不可用")

    async def test_legacy_key_is_ignored_and_sync_only_binds_plus(self):
        await self.login()
        directory = self.directory / "default"
        session = membership.read_session(directory)
        session.update(key_bound=False, key_status="none", api_key="old-basic-key", group_id="8", groups=self.groups)
        membership.save_session(directory, session)
        self.groups[0]["name"] = "pLuS"
        state = await self.op("sync-key")
        self.assertEqual(state["key_status"], "bound")
        self.assertEqual(await self.op("key"), {"key": "sk-member-fixture"})
        self.assertNotIn("api_key", membership.read_session(directory))
        state = await self.op("refresh")
        self.assertEqual([item["group_name"] for item in state["subscriptions"]], ["Plus"])
        self.assertEqual(self.creations, 1)
        self.keys.clear()
        await asyncio.gather(self.op("sync-key"), self.op("sync-key"))
        self.assertEqual(self.creations, 2)

    async def test_edit_profile_uses_avatar_multipart_and_persists_remote_values(self):
        await self.login()
        self.profile["avatar_url"] = "/uploads/fixture.png"
        state = await self.op("refresh")
        self.assertEqual(state["user"]["avatar_url"], membership.BASE_URL + "/uploads/fixture.png")
        state = await self.op("update-profile", {"username": " 新昵称 "})
        self.assertEqual(state["user"]["username"], "新昵称")
        with self.assertRaisesRegex(membership.MemberError, "头像图片无法读取"):
            await self.op("update-profile", {"avatar_url": "data:image/png;base64,AAAA"})
        with self.assertRaisesRegex(membership.MemberError, "头像图片无法读取"):
            await self.op("update-profile", {"avatar_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X7fkAAAAASUVORK5CYII="})
        avatar = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAO0lEQVR4nO3RsREAMAjDQJONsmKGps4IoqHTD2DuRN3X2XRW1+OBAX+ATIRMhEyETIRMhEyETIRMFPIBrmQB6TgCOdcAAAAASUVORK5CYII="
        state = await self.op("update-profile", {"avatar_url": avatar})
        self.assertEqual(state["user"]["avatar_url"], avatar)
        self.assertEqual((await self.op("status"))["user"]["username"], "新昵称")
        state = await self.op("update-profile", {"avatar_url": ""})
        self.assertEqual(state["user"]["avatar_url"], "")

    async def test_recharge_limits_payment_types_and_updates_balance_only_when_completed(self):
        with self.assertRaisesRegex(membership.MemberError, "请先登录"):
            await self.op("checkout")
        await self.login()
        self.assertEqual(set((await self.op("checkout"))["methods"]), {"alipay", "wxpay"})
        for method, amount in (("stripe", 15), ("alipay_direct", 15), ("alipay", 1), ("wxpay", 101), ("wxpay", 1.234)):
            with self.assertRaises(membership.MemberError):
                await self.op("create-order", {"payment_type": method, "amount": amount})
        self.assertEqual(self.orders, {})
        for method, prefix in (("alipay", "https://"), ("wxpay", "weixin://")):
            order = await self.op("create-order", {"payment_type": method, "amount": 20})
            self.assertTrue(order["qr_code"].startswith(prefix))
            self.assertNotIn("private", order)
            order_id = order["order_id"]
            self.assertNotIn("balance", await self.op("payment-status", {"order_id": order_id}))
            self.orders[order_id]["status"] = "COMPLETED"
            self.balance += 20
            updated = await self.op("payment-status", {"order_id": order_id})
            self.assertEqual(updated["status"], "completed")
            self.assertEqual(updated["balance"], self.balance)
            self.assertEqual((await self.op("status"))["user"]["balance"], self.balance)

    async def test_plus_subscription_checkout_uses_the_remote_price_and_lists_order(self):
        await self.login()
        config = await self.op("checkout")
        self.assertEqual([plan["id"] for plan in config["plans"]], [77])
        with self.assertRaisesRegex(membership.MemberError, "Plus 套餐"):
            await self.op("create-order", {"order_type": "subscription", "payment_type": "alipay", "plan_id": 78})
        order = await self.op("create-order", {"order_type": "subscription", "payment_type": "alipay", "plan_id": 77, "amount": 0.01})
        self.assertEqual(order["pay_amount"], 19.9)
        self.assertEqual(order["order_type"], "subscription")
        history = await self.op("payment-history")
        self.assertEqual([item["out_trade_no"] for item in history], [order["out_trade_no"]])
        self.assertNotIn("qr_code", history[0])

    async def test_switching_service_does_not_send_old_credentials(self):
        await self.login()
        with patch.object(membership, "BASE_URL", "https://another.example.test"):
            self.assertFalse((await self.op("status"))["logged_in"])
            with self.assertRaises(membership.MemberError):
                await self.op("key")

    async def test_revealing_key_requires_a_valid_login(self):
        await self.login()
        self.assertEqual(await self.op("key"), {"key": "sk-member-fixture"})
        self.revoked = True
        with self.assertRaisesRegex(membership.MemberError, "重新登录"):
            await self.op("key")
        self.assertFalse((await self.op("status"))["logged_in"])

    async def test_failed_login_preserves_existing_session(self):
        await self.login()
        with self.assertRaises(membership.MemberError):
            await self.login(password="bad-password")
        self.assertTrue((await self.op("status"))["logged_in"])


if __name__ == "__main__":
    unittest.main()
