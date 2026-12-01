import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import ozon_library, product_analysis, studio_flow


class OzonLibraryTests(unittest.TestCase):
    def test_catalog_has_originals_replacements_and_remote_images(self):
        catalog = json.loads(ozon_library.CATALOG.read_bytes())
        previews = ozon_library.CATALOG.parent / "ozon-previews"
        self.assertEqual(len({case["originalUrl"] for case in catalog}), 10)
        self.assertEqual(sum("replacementReason" in case for case in catalog), 3)
        for case in catalog:
            self.assertEqual([r["number"] for r in case["images"]], list(range(1, len(case["images"])+1)))
            for row in case["images"]:
                self.assertTrue(row["imageUrl"].startswith("https://"))
                file = previews / f'{case["id"]}-{row["number"]}.jpg'
                self.assertTrue(file.is_file(), f"Missing bundled Ozon preview: {file.name}")

    def test_new_jobs_take_current_findings_even_when_a_pilot_review_exists(self):
        with TemporaryDirectory() as tmp, patch.object(studio_flow, "ROOT", Path(tmp)):
            raw = (Path(__file__).resolve().parents[1] / "samples/1688/export.json").read_bytes()
            job = studio_flow.job(studio_flow.create(raw)["id"])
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

    def test_reference_layout_respects_available_evidence(self):
        row = dict(ref="4057875552/3", reason="分区", rule="标题和商品分区", tone="dark", layout="side")
        response = {role: dict(row) for role in product_analysis.SIX_ROLES}
        response["detail"] = row | {"ref": "6058774631/2", "layout": "callout", "tone": "light"}
        response["function"] = row | {"ref": "4340154873/2", "layout": "action"}
        facts = {"surface_appearance": {"value": "局部结构", "sources": ["detailImages[1]"]},
                 "usage": {"value": "用途", "sources": ["productName"]}}
        photos = {"detailImages[1]": {"width": 600, "height": 800}}
        with TemporaryDirectory() as tmp, patch.object(product_analysis, "ask", return_value=response):
            design = ozon_library.select(Path(tmp), facts, photos=photos)
        self.assertEqual(design["layoutStyles"]["selling_point"], "side")
        self.assertEqual(design["layoutStyles"]["detail"], "callout")
        self.assertEqual(design["layoutStyles"]["function"], "top")
        self.assertEqual(design["photoLayouts"]["detail"], "dark")
        self.assertTrue(design["selections"]["function"]["layoutNote"])

    def test_caption_allows_only_evidence_backed_rod_count_with_dimensions(self):
        facts = {"product_dimensions":{"value":"12管 37×24cm"}}
        row = {"role":"hero", "factKeys":list(facts), "copyRu":"37 × 24 см · 12 перекладин"}
        product_analysis.check_size_copy(row, facts)
        with self.assertRaises(ValueError):
            product_analysis.check_size_copy(row | {"copyRu":"37 × 24 см · 13 перекладин"}, facts)
