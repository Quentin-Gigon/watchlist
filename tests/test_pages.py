"""The pages themselves: what they load, how they are kept by browsers, and what they must never do."""

import json
import re
import struct
import unittest
from html.parser import HTMLParser

from watchlist.api import TINTS
from watchlist.server import STATIC

from .support import ServerCase

SCRIPTS = sorted((STATIC / "js").glob("*.js"))
STYLE = (STATIC / "style.css").read_text(encoding="utf-8")


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.addresses = []
        self.tags = []
        self.attributes = set()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        for name, value in attrs:
            self.attributes.add(name)
            if name in ("src", "href"):
                self.addresses.append(value)


def light(colour):
    """The brightness of a colour as contrast rules count it."""
    digits = colour.lstrip("#")
    digits = "".join(d * 2 for d in digits) if len(digits) == 3 else digits
    parts = [int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    red, green, blue = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one, other):
    low, high = sorted((light(one), light(other)))
    return (high + 0.05) / (low + 0.05)


class Loading(ServerCase):
    def setUp(self):
        super().setUp()
        self.page = self.ask("GET", "/").body.decode("utf-8")
        self.links = Links()
        self.links.feed(self.page)

    def test_everything_the_page_asks_for_is_there(self):
        self.assertNotIn("{version}", self.page)
        files = [a for a in self.links.addresses if "." in a]
        self.assertGreater(len(files), 12)
        for address in files:
            with self.subTest(address):
                self.assertTrue(address.startswith("/") and not address.startswith("//"), "nothing from outside")
                self.assertEqual(self.ask("GET", address).status, 200)

    def test_every_script_is_fetched_early(self):
        fetched = {a.rsplit("/", 1)[1] for a in self.links.addresses if a.endswith(".js")}
        self.assertEqual(fetched, {script.name for script in SCRIPTS})

    def test_tmdb_logo_uses_the_versioned_static_path(self):
        settings = next(a for a in self.links.addresses if a.endswith("/js/settings.js"))
        logo = settings.removesuffix("/js/settings.js") + "/tmdb-logo.svg"
        answer = self.ask("GET", logo)
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["Content-Type"], "image/svg+xml")

    def test_browsers_keep_files_until_they_change(self):
        address = next(a for a in self.links.addresses if a.endswith("style.css"))
        self.assertIn("immutable", self.ask("GET", address).headers["Cache-Control"])
        old = re.sub(r"[0-9a-f]{12}", "0" * 12, address)
        self.assertEqual(self.ask("GET", old).headers["Cache-Control"], "no-cache")
        self.assertEqual(self.ask("GET", "/").headers["Cache-Control"], "no-cache")

    def test_nothing_inline(self):
        self.assertFalse([name for name in self.links.attributes if name.startswith("on") or name == "style"])
        self.assertNotIn("<style", self.page)
        for tag, attributes in self.links.tags:
            if tag == "script":
                self.assertIn("src", attributes)

    def test_the_home_screen(self):
        answer = self.ask("GET", "/manifest.webmanifest")
        self.assertEqual(answer.headers["Content-Type"], "application/manifest+json")
        manifest = json.loads(answer.body.decode("utf-8"))
        icons = [(icon["src"], int(icon["sizes"].split("x")[0])) for icon in manifest["icons"]]
        self.assertIn("maskable", [icon.get("purpose") for icon in manifest["icons"]])
        for address, size in icons + [("/apple-touch-icon.png", 180)]:
            with self.subTest(address):
                picture = self.ask("GET", address).body
                self.assertEqual(picture[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", picture[16:24]), (size, size))


class Files(unittest.TestCase):
    def test_text_never_becomes_markup(self):
        for script in SCRIPTS:
            code = script.read_text(encoding="utf-8")
            for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                with self.subTest(script.name, risky=risky):
                    self.assertNotIn(risky, code)

    def test_scripts_only_load_each_other(self):
        for script in SCRIPTS:
            code = script.read_text(encoding="utf-8")
            self.assertNotIn("import(", code)
            for name in re.findall(r'^(?:import .*|\} )from "([^"]+)";$', code, re.M):
                with self.subTest(script.name, name=name):
                    self.assertTrue(name.startswith("./") and (script.parent / name).is_file())

    def test_the_style_loads_nothing_from_outside(self):
        self.assertNotIn("@import", STYLE)
        for address in re.findall(r"url\(([^)]*)\)", STYLE):
            self.assertTrue((STATIC / address.strip("\"'")).is_file(), address)

    def test_every_card_colour_can_be_read(self):
        tints = {
            int(number): colours
            for number, *colours in re.findall(r"\.tint-(\d+) \{ background: (#\w+); color: (#\w+); \}", STYLE)
        }
        self.assertEqual(sorted(tints), list(range(TINTS)))
        for number, (field, letters) in tints.items():
            with self.subTest(number):
                self.assertGreater(contrast(field, letters), 4.5)

    def test_the_typeface_comes_with_its_licence(self):
        self.assertIn("SIL OPEN FONT LICENSE", (STATIC / "fonts" / "OFL.txt").read_text(encoding="utf-8").upper())
