import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.collect import save_json
from scripts.hero import plan_for, sha, submit
from scripts.nerv import NervError, model_from, read_responses_stream


class HeroTests(unittest.TestCase):
    def test_models_accept_exact_ids_and_resolve_display_names(self):
        provider = Mock()
        provider.models.return_value = ([{"id": "gpt-6.1-sol"}, {"id": "GPT-Image-2.6-Flare"}], {})
        with patch("scripts.nerv.client_from", return_value=provider) as client:
            self.assertEqual(model_from({"IMAGE_MODEL": "GPT-Image-2.6-Flare"}, "IMAGE", None),
                             "GPT-Image-2.6-Flare")
            client.assert_not_called()
            self.assertEqual(model_from({"REASONING_MODEL": "GPT‑6.1 Sol"}, "REASONING", None),
                             "gpt-6.1-sol")
            self.assertEqual(model_from({"IMAGE_MODEL": "GPT Image 2.6 Flare"}, "IMAGE", None),
                             "GPT-Image-2.6-Flare")
            with self.assertRaises(ValueError):
                model_from({"IMAGE_MODEL": "GPT Image 9"}, "IMAGE", None)

    def test_stream_requires_completed_event(self):
        raw = b'data: {"type":"response.completed","response":{"id":"resp_1"}}\n\n'
        self.assertEqual(read_responses_stream(raw, {}), {"id": "resp_1"})
        with self.assertRaises(NervError):
            read_responses_stream(b"data: [DONE]\n", {})

    def test_hero_copy_rejects_unconfirmed_claims(self):
        facts = {
            "offerId": "1", "selectedSku": {"skuId": "2"},
            "facts": [
                {"id": "F01", "status": "confirmed", "allowedUses": ["hero_copy"]},
                {"id": "F03", "status": "confirmed", "allowedUses": ["hero_copy"]},
                {"id": "F06", "status": "conflict", "allowedUses": []},
            ],
            "russianCopyDraft": [
                {"text": "Кухонная салфетка", "factIds": ["F01"]},
                {"text": "25 × 25 см", "factIds": ["F03"]},
                {"text": "Состав", "factIds": ["F06"]},
            ],
        }
        self.assertEqual([row["factIds"] for row in plan_for(facts, {})["copy"]], [["F01"], ["F03"]])

    def test_completed_image_reused_and_uncertain_request_stops(self):
        raw = b"test-image"
        model, mode = "model", "edits-multipart"
        plan = {"reference": {"sha256": sha(raw)}, "backgroundPrompt": "plain"}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            config = {"IMAGE_BASE_URL": "https://images.example.test/v1"}
            provider = Mock()
            provider.request.side_effect = NervError({"httpStatus": 503})
            with patch("scripts.hero.client_from", return_value=provider):
                with self.assertRaises(NervError):
                    submit(config, model, plan, raw, out, mode)
                with self.assertRaises(ValueError):
                    submit(config, model, plan, raw, out, mode)
                self.assertEqual(provider.request.call_count, 1)

                record_path = out / "image-request.json"
                record = json.loads(record_path.read_bytes())
                (out / "background.png").write_bytes(raw)
                save_json(record_path, record | {"state": "complete", "backgroundSha256": sha(raw)})
                submit(config, model, plan, raw, out, mode)
                self.assertEqual(provider.request.call_count, 1)
