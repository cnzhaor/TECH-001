import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import image_generation
from scripts import product_analysis as analysis
from scripts.nerv import read_env


class BatchRegression(unittest.TestCase):
    def test_request_recovery(self):
        digest = hashlib.sha256(b"old-key").hexdigest()
        base = "https://images.example.test/custom/v1"
        self.assertEqual(image_generation.recovery_url(base, {"idempotencyKey": " old-key "}),
                         base + "/images/requests/nerv-idem-" + digest + "?response_format=b64_json")
        self.assertEqual(image_generation.recovery_url(base, {"receipt": "nervr_17"}),
                         base + "/images/results/nervr_17?response_format=b64_json")

    def test_generation_uses_dotenv_for_preflight_and_submission(self):
        base = "https://images.example.test/custom/v1"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = root / ".env"
            env.write_text(f"IMAGE_BASE_URL={base}/\nIMAGE_API_KEY=test-key\n"
                           "IMAGE_MODEL=custom-image\n")
            with patch.dict("os.environ", clear=True):
                config = read_env(env)
            catalog = {"data": {"revision": "test", "offers": [
                {"model": "custom-image", "available": True, "currency": "CNY",
                 "tiers": [{"id": "1K", "selectable": True, "effective_unit_price": "0.05"}]}]}}
            responses = [(200, {}, json.dumps(catalog).encode()), (403, {}, b'{"error":{}}')]
            with (patch.object(image_generation, "read_env", return_value=config),
                  patch("scripts.nerv.Nerv.models", return_value=([{"id": "custom-image"}], {})),
                  patch.object(image_generation, "read", side_effect=responses) as send, patch("builtins.print")):
                payload = image_generation.image_parameters(config) | {"prompt": "test image"}
                self.assertFalse(image_generation.run(root / "out", root / "private", allow_create=True, payload=payload))
            price, submit = [call.args[0] for call in send.call_args_list]
            self.assertEqual(price.full_url, "https://images.example.test/api/v1/nerv-images/catalog/public")
            self.assertEqual(submit.full_url, base + "/images/generations")
            self.assertEqual(submit.get_header("Authorization"), "Bearer test-key")
            payload = json.loads(submit.data)
            self.assertEqual((payload["model"], payload["image_size"]), ("custom-image", "1K"))
            self.assertNotIn("size", payload)
            with (patch.object(image_generation, "read_env", return_value=config | {"IMAGE_BASE_URL": base + "2"}),
                  patch.object(image_generation, "read") as send, self.assertRaisesRegex(ValueError, "IMAGE_BASE_URL")):
                image_generation.run(root / "out", root / "private")
            send.assert_not_called()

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

    def test_copy_styles_are_typed_and_match_text_lines(self):
        dimensions = {"role": "dimensions", "copyRu": "37 × 24 см"}
        self.assertEqual(analysis.validate_copy_styles(dimensions), ["dimension"])
        self.assertEqual(analysis.default_copy_styles("product", "Название\nОписание"),
                         ["headline", "body"])
        self.assertEqual(analysis.default_copy_styles("dimensions", "Размер\n37 × 24 см"),
                         ["headline", "dimension"])
        with self.assertRaisesRegex(ValueError, "尺寸数值"):
            analysis.validate_copy_styles(dimensions | {"copyStyles": ["headline"]})
        with self.assertRaisesRegex(ValueError, "逐行选择"):
            analysis.validate_copy_styles(dimensions | {"copyStyles": ["badge", "body"]})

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
