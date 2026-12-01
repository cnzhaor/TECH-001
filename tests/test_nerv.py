import unittest
from unittest.mock import Mock, patch

from scripts.nerv import NervError, model_from, read_responses_stream


class NervTests(unittest.TestCase):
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
