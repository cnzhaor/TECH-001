import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import ozon_library, product_analysis, studio_flow


class OzonLibraryTests(unittest.TestCase):
    def test_catalog_has_originals_replacements_and_all_previews(self):
        catalog = json.loads(ozon_library.CATALOG.read_bytes())
        self.assertEqual(len({case["originalUrl"] for case in catalog}), 10)
        self.assertEqual(sum("replacementReason" in case for case in catalog), 3)
        for case in catalog:
            self.assertEqual([r["number"] for r in case["images"]], list(range(1, len(case["images"])+1)))
            for row in case["images"]:
                preview = ozon_library.CATALOG.parent/"ozon-previews"/f'{case["id"]}-{row["number"]}.jpg'
                self.assertTrue(preview.is_file())
                self.assertTrue(row["imageUrl"].startswith("https://"))

    def test_new_jobs_take_current_findings_even_when_a_pilot_review_exists(self):
        with TemporaryDirectory() as tmp, patch.object(studio_flow, "ROOT", Path(tmp)):
            job = studio_flow.job(studio_flow.create_sample("dishcloth")["id"])
            (job/"analysis").mkdir()
            current = {"surface_appearance":{"status":"conflict"}, "usage":{"status":"candidate"}}
            studio_flow.save_json(job/"analysis/candidates.json", {"facts":current})
            studio_flow.save_json(job/"flow.json", {"phase":"facts"})
            state = studio_flow.snapshot(job)
            self.assertEqual(state["verifiedKeys"], ["usage"])
            self.assertEqual(state["facts"], current)

    def test_unknown_image_cannot_enter_export(self):
        row = dict(ref="4057875552/1", reason="完整主体清晰", rule="短标题放在顶部", tone="light")
        response = {r:dict(row) for r in product_analysis.SIX_ROLES}
        response["scene"]["ref"] = "999/2"
        with TemporaryDirectory() as tmp, patch.object(product_analysis, "ask", return_value=response):
            with self.assertRaisesRegex(ValueError, "参考图编号"):
                ozon_library.select(Path(tmp), {})

    def test_caption_allows_only_evidence_backed_rod_count_with_dimensions(self):
        facts = {"product_dimensions":{"value":"12管 37×24cm"}}
        row = {"role":"hero", "factKeys":list(facts), "copyRu":"37 × 24 см · 12 перекладин"}
        product_analysis.check_size_copy(row, facts)
        with self.assertRaises(ValueError):
            product_analysis.check_size_copy(row | {"copyRu":"37 × 24 см · 13 перекладин"}, facts)
