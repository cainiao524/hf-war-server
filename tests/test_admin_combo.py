import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class SearchableDropdowns(unittest.TestCase):
    def test_every_select_gets_searchable_popup(self):
        js = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "admin" / "app.css").read_text(encoding="utf-8")
        self.assertIn("const combo = (() =>", js)
        # delegated on document so selects rebuilt later are covered; native value + change event stay the API
        self.assertIn('e.target.closest("select")', js)
        self.assertIn('new Event("change", { bubbles: true })', js)
        for k in ("ArrowDown", "ArrowUp", "Enter", "Escape"):
            self.assertIn(f'"{k}"', js)
        # no result cap: every match is rendered (terrain templates ~440 rows), nothing hidden
        self.assertNotIn("LIMIT", js)
        self.assertNotIn("条没显示", js)
        self.assertIn("items = hit;", js)
        self.assertIn(".combo-o.hi", css)


if __name__ == "__main__":
    unittest.main()
