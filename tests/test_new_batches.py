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

    def test_replay_has_no_model_call(self):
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
