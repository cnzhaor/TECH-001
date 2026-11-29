import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from scripts import studio_flow as flow
from scripts import product_analysis as analysis
from scripts.collect import save_json


class StudioFlowTests(unittest.TestCase):
    def test_import_to_zip_uses_reviewed_inputs(self):
        """Exercise real collection, analysis validation, reviews, rendering and packaging."""
        with TemporaryDirectory() as tmp, patch.object(flow, "ROOT", Path(tmp)):
            state = flow.create((flow.SAMPLE / "export.json").read_bytes())
            d = flow.job(state["id"])
            self.assertGreater(len(state["products"][0]["skus"]), 1)
            state.update(flow.materialize(d, state, {"offer": "1018002071801", "sku": "6194052738830"}))
            def model(client, model, prompt, *args):
                file = "planner-run.json" if "俄语套图分镜" in prompt else "vision-run.json"
                return flow.read(analysis.PILOT / file)["answer"], {"test": True}
            with patch.object(analysis, "reasoning", model), patch.object(analysis, "client_from"), patch.object(analysis, "model_from"):
                state.update(flow.extract(d, state, {"details": [20,18,11,14,15]}))
                with self.assertRaises(ValueError):
                    flow.plan(d, state, {"keys": ["appearance"]})
                state.update(flow.plan(d, state, {"keys": flow.read(analysis.PILOT/"review.json")["approvedKeys"]}))
                edits = {r["role"]: {"copy": r["copyRu"], "composition": r["compositionZh"],
                         "photo": {"scene":"detailImages[11]", "detail":"detailImages[18]"}.get(r["role"])}
                         for r in flow.read(analysis.PILOT/"storyboard.json")["cards"]}
                wrong = edits | {"dimensions": edits["dimensions"] | {"copy": "Размер салфетки\n99 × 99 см"}}
                with self.assertRaisesRegex(ValueError, "尺寸"):
                    flow.confirm(d, state, {"cards": wrong})
                self.assertFalse((d / "analysis/storyboard-review.json").exists())
                self.assertFalse((d / "suite-final/suite.zip").exists())
                state.update(flow.confirm(d, state, {"cards": edits}))
            def provider(payload, output):
                shutil.copytree(analysis.PILOT.parent/"reference-generation-v2", output)
                report = flow.read(output/"result.json")
                save_json(output/"result.json", dict(report, request=payload))
                return True
            with patch.object(flow, "submit_reference", provider):
                state.update(flow.generate(d, state, {}))
            with self.assertRaises(ValueError):
                flow.render(d, state, {"digest":"wrong"})
            self.assertEqual(flow.render(d, state, {"digest":state["digest"]})["phase"], "done")
            with ZipFile(d/"suite-final/suite.zip") as z:
                self.assertEqual(set(z.namelist()), {*flow.FILES, "overview.png", "suite-manifest.json"})
                manifest=json.loads(z.read("suite-manifest.json"))
                self.assertEqual([(c["width"], c["height"]) for c in manifest["cards"]], [(1080,1440)]*4)

    def test_out_of_order_or_stale_action_is_rejected(self):
        with TemporaryDirectory() as tmp, patch.object(flow, "ROOT", Path(tmp)):
            s = flow.create((flow.SAMPLE/"export.json").read_bytes())
            for action, rev in [("generate", 0), ("collect", 7)]:
                with self.assertRaises(ValueError):
                    flow.step(flow.job(s["id"]), action, {"revision": rev})
