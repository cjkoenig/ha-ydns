"""Explicit options-flow menu labels must match the translation files."""
import json
from pathlib import Path
from unittest import TestCase

from custom_components.ydns.menu_labels import menu_labels

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "ydns"
FULL = ["list", "add", "edit_select", "delete_select", "init", "done"]


class MenuLabelsTests(TestCase):
    def test_languages_match_translations(self):
        for lang in ("de", "en"):
            steps = json.loads((ROOT / "translations" / f"{lang}.json").read_text("utf-8"))["options"]["step"]
            self.assertEqual(menu_labels(FULL, lang), steps["zone_menu"]["menu_options"])

    def test_strings_equal_english(self):
        self.assertEqual(json.loads((ROOT / "strings.json").read_text("utf-8")),
                         json.loads((ROOT / "translations" / "en.json").read_text("utf-8")))

    def test_order_and_read_only_menu(self):
        readonly = ["list", "init", "done"]
        self.assertEqual(list(menu_labels(readonly, "de")), readonly)

    def test_locale_fallback(self):
        self.assertEqual(menu_labels(FULL, "de-DE"), menu_labels(FULL, "de"))
        self.assertEqual(menu_labels(FULL, None), menu_labels(FULL, "en"))
        self.assertEqual(menu_labels(FULL, "fr"), menu_labels(FULL, "en"))


class ErrorTranslationTests(TestCase):
    def test_every_error_code_is_translated(self):
        import re
        source = "".join((ROOT / f).read_text("utf-8") for f in ("api.py", "manager.py", "config_flow.py"))
        codes = set(re.findall(r'(?:ApiError|ValueError)\("([a-z_]+)"', source))
        codes |= {"invalid_request", "forbidden", "not_found", "conflict", "server_error"}
        for lang in ("de", "en"):
            errors = json.loads((ROOT / "translations" / f"{lang}.json").read_text("utf-8"))["options"]["error"]
            self.assertEqual(codes - set(errors), set(), lang)
