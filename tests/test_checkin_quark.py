import io
import unittest
from contextlib import redirect_stdout

from checkIn_Quark import (
    ConfigError,
    Quark,
    QuarkAPIError,
    extract_params,
    main,
    parse_account,
    split_account_entries,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise QuarkAPIError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class ParsingTests(unittest.TestCase):
    def test_split_accounts_supports_newlines_crlf_and_double_ampersand(self):
        entries = split_account_entries(" one \r\n\r\n two && three ")
        self.assertEqual(entries, ["one", "two", "three"])

    def test_extract_params_from_captured_url(self):
        params = extract_params(
            "https://drive-m.quark.cn/path?foo=1&kps=a%2Bb&sign=s&vcode=v"
        )
        self.assertEqual(params, {"kps": "a+b", "sign": "s", "vcode": "v"})


    def test_extract_params_preserves_literal_plus_in_new_captured_url(self):
        params = extract_params(
            "https://drive-m.quark.cn/1/clouddrive/act/growth/reward"
            "?mt=token+part&kps=AASx+abc%2Bencoded%3D"
            "&sign=AAQH+sig%2Bencoded%3D&vcode=1790667254217&app=clouddrive"
        )
        self.assertEqual(params["kps"], "AASx+abc+encoded=")
        self.assertEqual(params["sign"], "AAQH+sig+encoded=")
        self.assertEqual(params["vcode"], "1790667254217")

    def test_parse_account_supports_legacy_format(self):
        account = parse_account("user=张三; kps=k; sign=s; vcode=v;", 1)
        self.assertEqual(account["user"], "张三")
        self.assertEqual(account["kps"], "k")

    def test_parse_account_supports_captured_url_format(self):
        account = parse_account(
            "user=李四; url=https://example.test/reward?kps=k&sign=s&vcode=v;",
            1,
        )
        self.assertEqual(account["sign"], "s")

    def test_parse_account_reports_missing_parameters(self):
        with self.assertRaisesRegex(ConfigError, "sign, vcode"):
            parse_account("user=张三; kps=k;", 1)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.account = {"user": "测试", "kps": "k", "sign": "s", "vcode": "v"}

    def test_already_signed_is_successful(self):
        session = FakeSession(
            [
                FakeResponse(
                    {
                        "data": {
                            "88VIP": False,
                            "total_capacity": 1024,
                            "cap_composition": {"sign_reward": 512},
                            "cap_sign": {
                                "sign_daily": True,
                                "sign_daily_reward": 256,
                                "sign_progress": 2,
                                "sign_target": 7,
                            },
                        }
                    }
                )
            ]
        )
        result = Quark(self.account, session=session).do_sign()
        self.assertIn("今日已签到", result)
        self.assertEqual(len(session.calls), 1)

    def test_unsigned_account_posts_sign_request(self):
        session = FakeSession(
            [
                FakeResponse(
                    {
                        "data": {
                            "88VIP": True,
                            "total_capacity": 2048,
                            "cap_composition": {},
                            "cap_sign": {
                                "sign_daily": False,
                                "sign_progress": 2,
                                "sign_target": 7,
                            },
                        }
                    }
                ),
                FakeResponse({"data": {"sign_daily_reward": 1024}}),
            ]
        )
        result = Quark(self.account, session=session).do_sign()
        self.assertIn("签到成功", result)
        self.assertEqual([call[0] for call in session.calls], ["GET", "POST"])

    def test_api_error_is_not_treated_as_success(self):
        session = FakeSession([FakeResponse({"code": 401, "message": "凭证失效"})])
        with self.assertRaisesRegex(QuarkAPIError, "凭证失效"):
            Quark(self.account, session=session).do_sign()


class MainTests(unittest.TestCase):
    def test_multi_account_continues_after_one_failure_and_returns_nonzero(self):
        seen = []

        class StubQuark:
            def __init__(self, account):
                self.account = account

            def do_sign(self):
                seen.append(self.account["user"])
                if self.account["user"] == "坏账号":
                    raise QuarkAPIError("凭证失效")
                return "✅ 签到成功"

        raw = (
            "user=坏账号;kps=1;sign=1;vcode=1;\n"
            "user=好账号;kps=2;sign=2;vcode=2;"
        )
        with redirect_stdout(io.StringIO()):
            exit_code = main(raw, quark_factory=StubQuark)

        self.assertEqual(exit_code, 1)
        self.assertEqual(seen, ["坏账号", "好账号"])

    def test_all_accounts_success_returns_zero(self):
        class StubQuark:
            def __init__(self, account):
                self.account = account

            def do_sign(self):
                return "✅ 签到成功"

        with redirect_stdout(io.StringIO()):
            exit_code = main(
                "user=账号;kps=1;sign=1;vcode=1;", quark_factory=StubQuark
            )
        self.assertEqual(exit_code, 0)

    def test_missing_environment_returns_configuration_error(self):
        with redirect_stdout(io.StringIO()):
            exit_code = main("")
        self.assertEqual(exit_code, 2)



class ExtraOptimizationTests(unittest.TestCase):
    def test_parse_account_supports_bare_captured_url(self):
        account = parse_account(
            "https://drive-m.quark.cn/1/clouddrive/act/growth/reward?kps=a+b&sign=c+d&vcode=123",
            1,
        )
        self.assertEqual(account["kps"], "a+b")
        self.assertEqual(account["sign"], "c+d")
        self.assertEqual(account["vcode"], "123")
        self.assertEqual(account["user"], "账号1")

    def test_parse_account_supports_bare_url_with_user_suffix(self):
        account = parse_account(
            "https://drive-m.quark.cn/reward?kps=k1&sign=s1&vcode=v1;user=主号",
            1,
        )
        self.assertEqual(account["user"], "主号")
        self.assertEqual(account["kps"], "k1")

    def test_parse_account_fills_empty_fields_from_url(self):
        account = parse_account(
            "kps=; url=https://drive-m.quark.cn/reward?kps=fromurl&sign=s&vcode=v",
            1,
        )
        self.assertEqual(account["kps"], "fromurl")

    def test_parse_account_does_not_leak_secret_on_invalid_field(self):
        with self.assertRaises(ConfigError) as ctx:
            parse_account("TOP_SECRET_TOKEN_WITHOUT_EQUALS", 1)
        self.assertNotIn("TOP_SECRET_TOKEN_WITHOUT_EQUALS", str(ctx.exception))

    def test_http_error_extracts_json_api_message(self):
        session = FakeSession([FakeResponse({"code": 40100, "message": "登录状态已失效"}, status_code=401)])
        with self.assertRaisesRegex(QuarkAPIError, "登录状态已失效"):
            Quark({"user": "u", "kps": "k", "sign": "s", "vcode": "v"}, session=session).get_growth_info()

    def test_post_timeout_recheck_reports_reward_and_progress(self):
        import requests as _req

        class TimeoutOnPostSession:
            def __init__(self):
                self.calls = 0

            def request(self, method, url, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return FakeResponse(
                        {
                            "data": {
                                "88VIP": False,
                                "total_capacity": 1024,
                                "cap_composition": {"sign_reward": 512},
                                "cap_sign": {
                                    "sign_daily": False,
                                    "sign_progress": 3,
                                    "sign_target": 7,
                                },
                            }
                        }
                    )
                if self.calls == 2:
                    raise _req.Timeout("read timed out")
                return FakeResponse(
                    {
                        "data": {
                            "88VIP": False,
                            "total_capacity": 2048,
                            "cap_composition": {"sign_reward": 1536},
                            "cap_sign": {
                                "sign_daily": True,
                                "sign_daily_reward": 1024,
                                "sign_progress": 4,
                                "sign_target": 7,
                            },
                        }
                    }
                )

        with redirect_stdout(io.StringIO()):
            result = Quark(
                {"user": "测试", "kps": "k", "sign": "s", "vcode": "v"},
                session=TimeoutOnPostSession(),
            ).do_sign()
        self.assertIn("复查确认今日已签到", result)
        self.assertIn("1.00 KB", result)
        self.assertIn("4/7", result)

if __name__ == "__main__":
    unittest.main()
