"""Проверка мелких помощников без сети: ссылки, паузы, разбор групп."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.accounts import _norm_phone
from panel.campaigns import _bot_link
from panel.chats import normalize_ref
from panel.settings import _parse_gap


class BotLinkTests(unittest.TestCase):
    def test_plain_username(self):
        self.assertEqual(_bot_link("@tiksavesbot"), "https://t.me/tiksavesbot")
        self.assertEqual(_bot_link("tiksavesbot"), "https://t.me/tiksavesbot")

    def test_url_variants(self):
        self.assertEqual(_bot_link("https://t.me/tiksavesbot"), "https://t.me/tiksavesbot")
        self.assertEqual(_bot_link("http://t.me/tiksavesbot/"), "https://t.me/tiksavesbot")
        self.assertEqual(_bot_link("t.me/tiksavesbot"), "https://t.me/tiksavesbot")
        self.assertEqual(_bot_link("https://telegram.me/tiksavesbot"), "https://t.me/tiksavesbot")

    def test_referral_params_stripped(self):
        self.assertEqual(
            _bot_link("https://t.me/tiksavesbot?start=abc123"),
            "https://t.me/tiksavesbot",
        )
        self.assertEqual(
            _bot_link("https://t.me/tiksavesbot?start=abc#frag"),
            "https://t.me/tiksavesbot",
        )

    def test_bad_input(self):
        self.assertIsNone(_bot_link(""))
        self.assertIsNone(_bot_link("   "))
        self.assertIsNone(_bot_link("https://example.com/bot"))
        self.assertIsNone(_bot_link("https://t.me/+privateinvite"))


class ChatRefTests(unittest.TestCase):
    def test_username(self):
        self.assertEqual(normalize_ref("@tiktok_chat"), "@tiktok_chat")
        self.assertEqual(normalize_ref("tiktok_chat"), "@tiktok_chat")
        self.assertEqual(normalize_ref("https://t.me/tiktok_chat"), "@tiktok_chat")
        self.assertEqual(normalize_ref("t.me/tiktok_chat/"), "@tiktok_chat")

    def test_ids(self):
        self.assertEqual(normalize_ref("-1001234567890"), "-1001234567890")
        self.assertEqual(normalize_ref("1234567890"), "1234567890")

    def test_invite_links(self):
        self.assertEqual(
            normalize_ref("https://t.me/+abcDEF"), "https://t.me/+abcDEF"
        )

    def test_empty(self):
        self.assertIsNone(normalize_ref(""))
        self.assertIsNone(normalize_ref("   "))


class PhoneTests(unittest.TestCase):
    def test_plus_form(self):
        self.assertEqual(_norm_phone("+7 999 123-45-67"), "+79991234567")

    def test_russian_8(self):
        self.assertEqual(_norm_phone("8 (999) 123-45-67"), "+79991234567")

    def test_ten_digits(self):
        self.assertEqual(_norm_phone("9991234567"), "+79991234567")

    def test_other_country(self):
        self.assertEqual(_norm_phone("+44 7700 900123"), "+447700900123")

    def test_international_dial_prefix(self):
        self.assertEqual(_norm_phone("0044 7700 900123"), "+447700900123")

    def test_bad(self):
        self.assertEqual(_norm_phone(""), "")
        self.assertEqual(_norm_phone("abc"), "")


class EnvFileTests(unittest.TestCase):
    def test_env_file_is_optional_and_does_not_override(self):
        import os
        import tempfile
        from pathlib import Path

        from config import load_env_file

        fd, path = tempfile.mkstemp(suffix=".env")
        os.close(fd)
        Path(path).write_text(
            'BOT_TOKEN="123:abc"\n# comment\nAPI_ID=12345\nEMPTY=\n',
            encoding="utf-8",
        )
        saved = {k: os.environ.get(k) for k in ("BOT_TOKEN", "API_ID")}
        try:
            for key in saved:
                os.environ.pop(key, None)
            load_env_file(Path(path))
            self.assertEqual(os.environ["BOT_TOKEN"], "123:abc")
            self.assertEqual(os.environ["API_ID"], "12345")
            self.assertNotIn("EMPTY", os.environ)

            os.environ["BOT_TOKEN"] = "keep"
            load_env_file(Path(path))
            self.assertEqual(os.environ["BOT_TOKEN"], "keep")
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            os.unlink(path)


class GapTests(unittest.TestCase):
    def test_range(self):
        self.assertEqual(_parse_gap("90-300"), (90, 300))
        self.assertEqual(_parse_gap("20 – 60"), (20, 60))
        self.assertEqual(_parse_gap(" 90 - 300 "), (90, 300))

    def test_single_value(self):
        self.assertEqual(_parse_gap("45"), (45, 45))
        self.assertEqual(_parse_gap("1"), (5, 5))

    def test_reversed(self):
        self.assertEqual(_parse_gap("300-90"), (90, 300))

    def test_floor(self):
        self.assertEqual(_parse_gap("1-3"), (5, 5))

    def test_bad(self):
        self.assertIsNone(_parse_gap("abc"))
        self.assertIsNone(_parse_gap("10-"))
        self.assertIsNone(_parse_gap("-"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
