import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import image_smoke as smoke
from scripts import product_analysis as analysis


class BatchRegression(unittest.TestCase):
    def test_request_recovery(self):
        digest = hashlib.sha256(b"old-key").hexdigest()
        self.assertEqual(smoke.recovery_url({"idempotencyKey": " old-key "}),
                         smoke.BASE + "/images/requests/nerv-idem-" + digest + "?response_format=b64_json")
        self.assertEqual(smoke.PAYLOAD["image_size"], "1K")
        self.assertNotIn("size", smoke.PAYLOAD)

    def test_cached_response_has_no_model_call(self):
        with TemporaryDirectory() as tmp:
            record = Path(tmp) / "run.json"
            record.write_text(json.dumps({"prompt": "original", "answer": '```json\n{"ok":true}\n```'}))
            with patch.object(analysis, "reasoning", side_effect=AssertionError("unexpected API call")):
                self.assertEqual(analysis.ask("original", None, record), {"ok": True})
                with self.assertRaises(ValueError):
                    analysis.ask("changed", None, record)

    def test_review_rejects_changed_facts(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "candidates.json").write_text("{}")
            review = out / "review.json"
            review.write_text('{"candidateSha256":"stale"}')
            with self.assertRaises(ValueError):
                analysis.approved(out, review)

    def test_rejects_cross_role_fact(self):
        rows = [{"role": k, "factKeys": ["pack_quantity"]} for k in analysis.ROLES]
        with self.assertRaises(ValueError):
            analysis.validate_plan(rows, {"pack_quantity": {}})

    def test_size_copy_uses_reviewed_values_and_units(self):
        facts = {"product_dimensions": {"value": "本体12.5×30cm"}}
        row = {"role": "dimensions", "factKeys": ["product_dimensions"]}
        for copy in ("12,5 × 30 см", "125 × 300 мм"):
            analysis.check_size_copy(row | {"copyRu": copy}, facts)
        for copy in ("12,5 × 30 мм", "12,5 × 30 см\n99 см", "99 × 99", "Размер изделия"):
            with self.subTest(copy=copy), self.assertRaisesRegex(ValueError, "尺寸"):
                analysis.check_size_copy(row | {"copyRu": copy}, facts)

        facts["product_dimensions"]["value"] = "规格名【37*24cm】，参数图约37cm×24cm"
        for copy in ("≈37 × 24 см", "37 см × 240 мм"):
            analysis.check_size_copy(row | {"copyRu": copy}, facts)
        with self.assertRaisesRegex(ValueError, "尺寸"):
            analysis.check_size_copy(row | {"copyRu": "37 cm × 24 см"}, facts)
        self.assertEqual(analysis.dimension_axes("37 см × 240 мм")[0], ["37 см", "240 мм"])
        facts["product_dimensions"]["value"] = "规格名37*24cm，横向约37cm、纵向约24cm"
        analysis.check_size_copy(row | {"copyRu": "≈37 × 24 см"}, facts)
        facts["product_dimensions"]["value"] += "；另标25cm"
        with self.assertRaisesRegex(ValueError, "尺寸"):
            analysis.check_size_copy(row | {"copyRu": "≈37 × 24 см"}, facts)
