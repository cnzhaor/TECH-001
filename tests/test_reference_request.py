import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import reference_hero as hero
from scripts.collect import save_json


class ReferenceRequestTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.analysis = root / "analysis"
        shutil.copytree(hero.PILOT, self.analysis)
        self.facts = root / "facts.json"
        facts = json.loads(hero.DEFAULT_FACTS.read_bytes())
        # The committed sample photos suffice in a clean checkout.
        for row in [facts["referenceAssets"], *(f["evidence"] for f in facts["facts"])]:
            for item in row:
                if "file" in item:
                    item["file"] = str(Path("samples/1688/images") / Path(item["file"]).name)
        save_json(self.facts, facts)

    def test_request_uses_reviewed_composition_and_verified_references(self):
        board_path = self.analysis / "storyboard.json"
        board = json.loads(board_path.read_bytes())
        board["cards"][0]["compositionZh"] += " 柔光从右侧照向布面。"
        save_json(board_path, board)
        payload = hero.build_request(self.analysis, self.facts)
        self.assertIn(board["cards"][0]["compositionZh"], payload["prompt"])
        self.assertNotIn(board["cards"][0]["copyRu"], payload["prompt"])
        refs = json.loads(self.facts.read_bytes())["referenceAssets"]
        self.assertEqual(payload["image"], [refs[0]["url"], next(
            item["url"] for item in refs if item["path"] == "detailImages[18]")])

    def test_mismatched_detail_is_blocked_before_submission(self):
        data = json.loads(self.facts.read_bytes())
        fact = next(f for f in data["facts"] if f["id"] == "F04")
        fact["evidence"][-1]["sha256"] = "changed"
        save_json(self.facts, data)
        with patch.object(hero, "run") as submit, self.assertRaisesRegex(ValueError, "绒面"):
            hero.generate_reference(self.analysis, self.analysis.parent / "generation", self.facts)
        submit.assert_not_called()
