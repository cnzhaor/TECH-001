import errno
import json
import shutil
import unittest
from http.client import HTTPMessage
from types import SimpleNamespace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from scripts import studio
from scripts import studio_flow as flow
from scripts import product_analysis as analysis
from scripts.collect import save_json

SAMPLES = Path(__file__).resolve().parents[1] / "samples/1688"
RACK = SAMPLES / "940904738256"
RACK_SKU = "5840649585397"


def fixture_fetch(folder):
    assets = {row["url"]: row for row in flow.read(folder / "manifest.json")["assets"] if row["status"] == "ready"}
    return lambda url, offer: (folder / assets[url]["file"]).read_bytes()


class StudioFlowTests(unittest.TestCase):
    def test_caption_overlay_renders_in_requested_band(self):
        from PIL import Image, ImageChops
        from scripts.card_generation import caption_layout, render_caption

        source = Image.new("RGB", (1080, 1440), "#808080")
        copy = "Складная сушилка для посуды\nВыдерживает до 3 кг"
        styles = ["headline", "badge"]
        blocks, _ = caption_layout(copy, styles)
        self.assertEqual([block["style"] for block in blocks], styles)
        self.assertGreater(blocks[0]["font"].size, blocks[1]["font"].size)
        for position in ("top", "bottom"):
            with self.subTest(position=position):
                result = render_caption(source, copy, position, "dark", styles)
                difference = ImageChops.difference(result, source)
                self.assertIsNotNone(difference.getbbox())
                self.assertIsNone(difference.crop((0, 500, 1080, 900)).getbbox())

    def test_live_photo_selection_tracks_sku_and_retries(self):
        with TemporaryDirectory() as tmp, patch.object(flow, "ROOT", Path(tmp)), \
                patch.object(flow.collect, "fetch", side_effect=fixture_fetch(RACK)):
            state = flow.create((RACK / "export.json").read_bytes())
            d = flow.job(state["id"])
            answers = [json.dumps([{"index": 12, "reason": "展示置物场景"}]), "[]",
                       json.dumps([{"index": 99, "reason": "越界"}])]
            with (patch.object(analysis, "reasoning", side_effect=[(a, {}) for a in answers]) as model,
                  patch.object(analysis, "client_from"), patch.object(analysis, "model_from")):
                flow.work(d, state, "collect_recommend", {"offer": RACK.name, "sku": RACK_SKU})
                selected = flow.snapshot(d)
                self.assertEqual(selected["phase"], "assets")
                self.assertEqual(selected["selectedDetails"], [12])
                self.assertEqual(selected["photoReasons"], {"12": "展示置物场景"})
                prompt, (mime, sheet) = model.call_args.args[2:]
                self.assertIn(selected["skuName"], prompt)
                self.assertIn(json.dumps(selected["details"]), prompt)
                self.assertEqual(mime, "image/jpeg")
                self.assertTrue(sheet.startswith(b"\xff\xd8"))
                flow.work(d, selected, "recommend", {"details": [12]})
                self.assertEqual(flow.snapshot(d)["selectedDetails"], [])
                flow.work(d, flow.snapshot(d), "recommend", {"details": [3]})
                failed = flow.snapshot(d)
                self.assertEqual(failed["selectedDetails"], [3])
                self.assertIn("无效编号", failed["message"])
                self.assertEqual(model.call_count, 3)

    def test_recommendations_cover_later_pages_and_limit_final_selection(self):
        details = list(range(21))
        batches = []
        def packet(raw, manifest, sku, batch, **kwargs):
            batches.extend(batch)
            return {"fields": {"productName": "商品"}}, b"sheet"
        def rows(indices):
            return [{"index": i, "reason": f"图 {i} 的选用理由"} for i in indices]
        with (patch.object(analysis, "source_packet", side_effect=packet),
              patch.object(analysis, "ask", side_effect=[rows(range(8)), rows([19, 20]), [20, 7, 19]]) as model):
            result = analysis.recommend_details(b"", Path("manifest.json"), "sku", details, Path("selection"))
        self.assertEqual(batches, details)
        self.assertEqual(list(result), [20, 7, 19])
        self.assertEqual(model.call_count, 3)

    def test_dimension_photo_decision_in_six_card_plan(self):
        field = "detailImages[1]"
        keys = sorted(set.union(*analysis.SIX_ROLES.values()))
        facts = {key: {"status": "candidate", "sources": [field]} for key in keys}
        cards = [{"role": role, "factKeys": sorted(topics), "sourceFields": [field],
                  "photoField": field, "crop": [0, 0, 100, 100]} for role, topics in analysis.SIX_ROLES.items()]
        measure = next(row for row in cards if row["role"] == "dimensions")
        state = {"ozonReference": {"library": "test"}, "factKeys": keys}
        body = {"keys": keys, "cardCount": 6, "designRules": dict.fromkeys(analysis.SIX_ROLES, ""),
                "photoLayouts": dict.fromkeys(flow.PHOTO_ROLES, "light")}
        with TemporaryDirectory() as tmp, patch.object(analysis, "storyboard"):
            d = Path(tmp)
            save_json(d / "analysis/candidates.json", {"facts": facts})
            save_json(d / "analysis/input.json", {"images": {field: {}}})
            measure.pop("crop")
            save_json(d / "analysis/storyboard.json", {"cards": cards})
            self.assertEqual(flow.plan(d, state, body)["photos"]["dimensions"], field)
            measure["photoField"] = None
            save_json(d / "analysis/storyboard.json", {"cards": cards})
            self.assertNotIn("dimensions", flow.plan(d, state, body)["photos"])
            del measure["photoField"]
            save_json(d / "analysis/storyboard.json", {"cards": cards})
            with self.assertRaisesRegex(ValueError, "缺少选材结果"):
                flow.plan(d, state, body)

    def test_model_settings_display_and_update_each_endpoint(self):
        handler = studio.Handler.__new__(studio.Handler)
        handler.server = SimpleNamespace(server_port=studio.PORT)
        handler.path = "/configuration"
        handler.headers = HTTPMessage()
        handler.headers["Host"] = handler.host
        handler.headers["Origin"] = "http://" + handler.host
        handler.headers["Content-Type"] = "application/json"
        initial = {"REASONING_BASE_URL": "https://reason.example/v1", "IMAGE_BASE_URL": "https://image.example/v1",
                   "REASONING_API_KEY": "reason-secret", "IMAGE_API_KEY": "image-secret",
                   "REASONING_MODEL": "reason-model", "IMAGE_MODEL": "image-model"}

        def post(body):
            raw = json.dumps(body).encode()
            handler.rfile = BytesIO(raw)
            handler.headers["Content-Length"] = str(len(raw))
            try:
                handler.do_POST()
            finally:
                del handler.headers["Content-Length"]

        with patch.dict(studio.os.environ, initial, clear=True), patch.object(handler, "send") as send:
            handler.do_GET()
            expected = {"reason": True, "image": True, "reasonBaseUrl": initial["REASONING_BASE_URL"],
                        "imageBaseUrl": initial["IMAGE_BASE_URL"], "model": "reason-model", "imageModel": "image-model",
                        "reasonKeyConfigured": True, "imageKeyConfigured": True}
            self.assertEqual(json.loads(send.call_args.args[1]), expected)
            post({"reasonBaseUrl": "https://other.example/v1", "imageBaseUrl": "http://bad.example"})
            self.assertEqual(send.call_args.args[0], 400)
            self.assertEqual(studio.configuration(), expected)
            post({"reasonBaseUrl": "", "imageBaseUrl": "https://new.example/api/", "imageKey": "",
                  "imageModel": "new-image-model"})
            self.assertEqual(send.call_args.args[0], 202)
            self.assertEqual(studio.configuration(), expected | {"imageBaseUrl": "https://new.example/api",
                                                                 "imageModel": "new-image-model"})
            self.assertEqual(studio.os.environ["IMAGE_API_KEY"], initial["IMAGE_API_KEY"])
            studio.os.environ["REASONING_API_KEY"] = ""
            settings = studio.configuration()
            self.assertFalse(settings["reasonKeyConfigured"])
            self.assertFalse(settings["reason"])
            self.assertEqual(settings["model"], "reason-model")

    def test_stale_workflow_page_cannot_read_or_change_a_task(self):
        handler = studio.Handler.__new__(studio.Handler)
        handler.server = SimpleNamespace(server_port=studio.PORT)
        handler.headers = HTTPMessage()
        handler.headers["Host"] = handler.host
        handler.headers["Origin"] = "http://" + handler.host
        handler.headers["Content-Type"] = "application/json"
        verified = {"phase": "facts", "verifiedKeys": ["product_type"]}
        with (patch.object(handler, "send") as send,
              patch.object(flow, "job") as job,
              patch.object(flow, "snapshot", return_value=verified)):
            handler.path = "/"
            handler.do_GET()
            self.assertIn(f"/workflow.js?build={studio.BUILD}".encode(), send.call_args.args[1])
            handler.path = "/flow/" + "a" * 32 + "/state"
            handler.do_GET()
            self.assertEqual(send.call_args.args[0], 409)
            self.assertIn("刷新当前页面", json.loads(send.call_args.args[1])["message"])
            handler.headers["X-Workbench-Build"] = "old-build"
            handler.path = "/flow-action"
            handler.do_POST()
            self.assertEqual(send.call_args.args[0], 409)
            job.assert_not_called()
            handler.headers.replace_header("X-Workbench-Build", studio.BUILD)
            handler.path = "/flow/" + "a" * 32 + "/state"
            handler.do_GET()
            self.assertEqual(send.call_args.args[0], 200)
            self.assertEqual(json.loads(send.call_args.args[1]), verified)
            job.reset_mock()
            with patch.object(studio, "workbench_build", return_value="new-files"):
                handler.do_GET()
                self.assertEqual(send.call_args.args[0], 409)
                self.assertIn("重新启动工作台", json.loads(send.call_args.args[1])["message"])
                job.assert_not_called()

    def test_launcher_skips_occupied_port_and_opens_bound_address(self):
        with (patch("sys.argv", ["studio", "--open"]),
              patch.object(studio, "current_instance", return_value=False),
              patch.object(studio, "StudioServer") as bind,
              patch.object(studio.webbrowser, "open") as launch):
            server = MagicMock()
            bind.side_effect = [OSError(errno.EADDRINUSE, "busy"), server]
            studio.main()
            self.assertEqual(bind.call_args.args[0], ("127.0.0.1", studio.PORT + 1))
            launch.assert_called_once_with(f"http://127.0.0.1:{studio.PORT + 1}/")
            server.serve_forever.assert_called_once()

    def test_launcher_reuses_fallback_even_if_default_is_free(self):
        with (patch("sys.argv", ["studio", "--open"]),
              patch.object(studio, "current_instance", side_effect=[False, True]),
              patch.object(studio, "StudioServer") as bind,
              patch.object(studio.webbrowser, "open") as launch):
            studio.main()
            bind.assert_not_called()
            launch.assert_called_once_with(f"http://127.0.0.1:{studio.PORT + 1}/")

    def test_import_to_zip_uses_reviewed_inputs(self):
        """Exercise real collection, analysis validation, reviews, rendering and packaging."""
        with TemporaryDirectory() as tmp, patch.object(flow, "ROOT", Path(tmp)):
            state = flow.create((SAMPLES / "export.json").read_bytes())
            state.pop("compositionVersion")
            d = flow.job(state["id"])
            self.assertGreater(len(state["products"][0]["skus"]), 1)
            with patch.object(flow.collect, "fetch", side_effect=fixture_fetch(SAMPLES)):
                state.update(flow.materialize(d, state, {"offer": "1018002071801", "sku": "6194052738830"}))
            # Synthetic model replies exercise the workflow without a saved generation run.
            sku_field = state["skuField"]
            roles = [
                ("product", "product_type", sku_field), ("detail", "surface_appearance", "detailImages[18]"),
                ("selling_point", "appearance", sku_field), ("function", "usage", "detailImages[14]"),
                ("dimensions", "product_dimensions", "detailImages[20]"), ("scene", "usage", "detailImages[11]"),
            ]
            facts = {key: {"status": "unknown", "sources": [], "value": ""} for key in analysis.TOPICS}
            facts["material_composition"]["status"] = "conflict"
            cards = []
            for role, key, field in roles:
                facts[key].update(status="candidate", value="25 × 25 cm" if role == "dimensions" else "测试事实")
                facts[key]["sources"].append(field)
                photo = field if role in flow.PHOTO_ROLES else None
                cards.append({"role": role, "factKeys": [key], "sourceFields": [field],
                              "copyRu": "25 × 25 см" if role == "dimensions" else "Салфетка",
                              "copyStyles": ["dimension"] if role == "dimensions" else ["headline"],
                              "compositionZh": "测试构图", "photoField": photo,
                              "crop": [0, 0, 100, 100] if photo else None})
            design = {"library": "test", "rules": dict.fromkeys(analysis.SIX_ROLES, "测试规则"),
                      "photoLayouts": dict.fromkeys(flow.PHOTO_ROLES, "light")}

            def model(client, model, prompt, *args):
                return json.dumps(cards if "俄语套图分镜" in prompt else facts), {"test": True}

            with (patch.object(analysis, "reasoning", model), patch.object(analysis, "client_from"),
                  patch.object(analysis, "model_from"), patch.object(flow.ozon_library, "select", return_value=design)):
                state.update(flow.extract(d, state, {"details": [10,11,13,14,15,17,18,20]}))
                save_json(d / "flow.json", state)
                visible = flow.snapshot(d)
                self.assertEqual(set(visible["verifiedKeys"]), {
                    "product_type", "product_dimensions", "surface_appearance", "usage", "appearance"
                })
                self.assertEqual(visible["facts"], state["facts"])
                self.assertEqual(visible["facts"]["material_composition"]["status"], "conflict")
                with self.assertRaises(ValueError):
                    flow.reference_step(d, state, {"keys": ["material_composition"]})
                state.update(flow.reference_step(d, state, {"keys": visible["verifiedKeys"]}))
                state.update(flow.plan(d, state, {"keys": visible["verifiedKeys"], "designRules": design["rules"],
                                                  "photoLayouts": design["photoLayouts"]}))
                edits = {r["role"]: {"copy": r["copyRu"], "composition": r["compositionZh"],
                         "photo": r.get("photoField"), "crop": r.get("crop")} for r in cards}
                wrong = edits | {"dimensions": edits["dimensions"] | {"copy": "Размер салфетки\n99 × 99 см"}}
                with self.assertRaisesRegex(ValueError, "尺寸"):
                    flow.confirm(d, state, {"cards": wrong})
                self.assertFalse((d / "analysis/storyboard-review.json").exists())
                self.assertFalse((d / "suites").exists())
                selected = "detailImages[18]"
                photo_edit = edits["dimensions"] | {"photo": selected, "crop": [0, 5, 100, 48]}
                edited = flow.confirm(d, state, {"cards": edits | {"dimensions": photo_edit}})
                measure = next(row for row in edited["cards"] if row["role"] == "dimensions")
                self.assertEqual(measure["photoField"], selected)
                self.assertNotIn(selected, measure["sourceFields"])
                self.assertEqual(edited["photoCrops"]["dimensions"], {"field": selected, "bounds": [0, 5, 100, 48]})
                edits["scene"]["crop"] = [0, 0, 100, 100]
                state.update(flow.confirm(d, state, {"cards": edits}))
                self.assertNotIn("scene", state["photoCrops"])
            files = flow.SIX_FILES
            calls = []
            def provider(payload, output, *, basename):
                self.assertEqual(payload["model"], "card-model")
                calls.append((output.name, payload["prompt"]))
                if output.name == "detail-0":
                    save_json(output/"result.json", {"state": "failed", "request": payload})
                    return False
                if output.name == "scene-0" and not output.exists():
                    save_json(output/"result.json", {"state": "awaiting_original_result", "request": payload})
                    return False
                from PIL import Image, ImageDraw
                output.mkdir(parents=True, exist_ok=True)
                file = basename + ".png"
                visual = Image.new("RGB", (360, 480), (100, 30 * len(calls), 50))
                draw = ImageDraw.Draw(visual)
                for x in range(0, visual.width, 12):
                    draw.line((x, 0, x, visual.height), fill="white", width=2)
                visual.save(output / file)
                save_json(output/"result.json", dict(request=payload, state="delivered", file=file,
                                                     sha256=flow.sha((output/file).read_bytes())))
                return True
            translated = {r["role"]: "Use the approved SKU shape in soft light." for r in state["cards"]}
            with (patch.object(flow, "submit_reference", provider), patch.object(analysis, "ask", return_value=translated),
                  patch.object(flow.card_generation, "read_env", return_value={"IMAGE_MODEL": "card-model"})):
                state.update(flow.generate(d, state, {}))
                self.assertEqual(state["phase"], "failed")
                self.assertEqual(state["failedCard"], "detail")
                state.update(flow.retry_cards(d, state, {}))
                self.assertEqual(state["phase"], "pending")
                self.assertEqual(len(state["cardDigests"]), 5)
                flow.work(d, state, "recover", {})
                self.assertEqual(state["history"][-1]["action"], "recover")
                self.assertEqual(state["history"][-1]["status"], "completed")
            self.assertEqual([c[0] for c in calls], ["product-0", "detail-0", "detail-1", "selling_point-0",
                                                          "function-0", "dimensions-0", "scene-0", "scene-0"])
            self.assertEqual(len({c[1] for c in calls}), 6)
            for role, prompt in calls:
                self.assertNotRegex(prompt, r"[\u3400-\u9fff]")
                row = next(row for row in state["cards"] if row["role"] == role.rsplit("-", 1)[0])
                self.assertNotIn(row["copyRu"], prompt)
                self.assertIn("Do not render text", prompt)
            batch_plan = flow.read(d / "card-generations" / state["cardBatch"] / "requests.json")
            self.assertTrue(all(card["copyLayout"] == "overlay" for card in batch_plan["cards"].values()))
            self.assertEqual(state["cards"][4]["copyStyles"], ["dimension"])
            self.assertEqual(state["phase"], "done")
            save_json(d / "flow.json", state)
            first_suite = flow.ensure_suite(d, state)
            with patch.object(flow, "RENDER_BUILD", "updated-layout"), patch.object(flow, "submit_reference") as request:
                handler = studio.Handler.__new__(studio.Handler)
                handler.server = SimpleNamespace(server_port=studio.PORT)
                handler.headers = {"Host": handler.host, "X-Workbench-Build": studio.BUILD}
                handler.path = f"/flow/{state['id']}/state"
                with patch.object(handler, "send") as send:
                    handler.do_GET()
                    self.assertEqual(send.call_args.args[0], 200)
                    version = json.loads(send.call_args.args[1])["suiteVersion"]
                    self.assertNotEqual(version, first_suite.name)
                    handler.path = f"/flow/{state['id']}/suite.zip?version={first_suite.name}"
                    handler.do_GET()
                    self.assertEqual(send.call_args.args[1], (first_suite / "suite.zip").read_bytes())
                    handler.path = f"/flow/{state['id']}/suite.zip"
                    handler.do_GET()
                    self.assertEqual(send.call_args.args[0], 200)
                    suite = d / "suites" / version
                    self.assertEqual(send.call_args.args[1], (suite / "suite.zip").read_bytes())
                request.assert_not_called()
            self.assertTrue((first_suite / "suite.zip").is_file())
            with ZipFile(suite / "suite.zip") as z:
                self.assertEqual({n for n in z.namelist() if "/" not in n}, {*files, "overview.png", "suite-manifest.json"})
                index = json.loads(z.read("trace/index.json"))
                self.assertEqual(index["suiteVersion"], suite.name)
                self.assertEqual(index["currentBatch"], state["cardBatch"])
                self.assertEqual(json.loads(z.read(index["timeline"])), state["history"])
                paths = {row["file"] for row in index["records"]}
                self.assertTrue(paths <= set(z.namelist()))
                for file in ["export.json", "selection.json", "analysis/vision-run.json", "analysis/review.json",
                             "analysis/source-sheet.jpg", "analysis/storyboard-review.json", "analysis/storyboard.json",
                             f"card-generations/{state['cardBatch']}/detail-0/result.json",
                             f"card-generations/{state['cardBatch']}/detail-1/result.json"]:
                    self.assertEqual(z.read("trace/" + file), (d / file).read_bytes())
                self.assertTrue(any("/images/" in n for n in paths))
                self.assertFalse(any(n.endswith("suite.zip") for n in paths))
                manifest=json.loads(z.read("suite-manifest.json"))
                self.assertEqual(manifest["renderBuild"], "updated-layout")
                self.assertNotIn("chineseOCR", manifest)
                self.assertNotIn("font", manifest)
                self.assertEqual([(c["width"], c["height"]) for c in manifest["cards"]], [(1080,1440)]*6)
                _, detail, _, _, dimensions, scene = manifest["cards"]
                self.assertEqual({card["visualSource"] for card in manifest["cards"]}, {"generated"})
                self.assertEqual(len({card["imageSha256"] for card in manifest["cards"]}), 6)
                self.assertEqual(detail["sources"][-1]["path"], "detailImages[18]")
                self.assertEqual(scene["sources"][-1]["path"], "detailImages[11]")
                self.assertIn("25 × 25 см", dimensions["approvedCopy"])
                self.assertEqual(dimensions["copyStyles"], ["dimension"])
                from PIL import Image, ImageChops
                for card in manifest["cards"]:
                    role = card["role"]
                    folder = d / "card-generations" / state["cardBatch"] / f"{role}-{state['cardAttempts'].get(role, 0)}"
                    with Image.open(folder / "visual.png") as visual, Image.open(BytesIO(z.read(card["file"]))) as final:
                        expected = visual.resize((1080, 1440), Image.Resampling.LANCZOS)
                        self.assertIsNotNone(ImageChops.difference(final, expected).getbbox())
                    self.assertEqual(card["copyLayout"], "overlay")

            # Reopen a completed job and submit a new batch while keeping the first export accessible.
            old_zip = (first_suite / "suite.zip").read_bytes()
            old_batch = state["cardBatch"]
            revised = flow.step(d, "revise", {"revision": state["revision"]})
            self.assertEqual(revised["phase"], "board")
            self.assertNotIn("cardBatch", revised)
            self.assertEqual(revised["history"][-1]["action"], "revise")
            records = studio.studio_trace.artifacts(d)
            old_record = next(row for file, row in records.values() if file == first_suite / "suite.zip")
            self.assertEqual(flow.read(first_suite / "storyboard.json")["cards"], state["cards"])
            edits["product"]["copy"] = "Кухонная салфетка"
            with (patch.object(analysis, "client_from"), patch.object(analysis, "model_from")):
                revised.update(flow.confirm(d, revised, {"cards": edits}))
            def regenerated(payload, folder, *, basename):
                original = d / "card-generations" / old_batch / folder.name
                if folder.name == "detail-0":
                    original = original.with_name("detail-1")
                report = flow.read(original / "result.json")
                folder.mkdir(parents=True)
                shutil.copyfile(original / report["file"], folder / report["file"])
                save_json(folder / "result.json", report | {"request": payload})
                return True
            with (patch.object(flow, "submit_reference", side_effect=regenerated),
                  patch.object(analysis, "ask", return_value=translated),
                  patch.object(flow.card_generation, "read_env", return_value={"IMAGE_MODEL": "card-model"})):
                revised.update(flow.generate(d, revised, {}))
            self.assertEqual(revised["phase"], "done")
            self.assertNotEqual(revised["cardBatch"], old_batch)
            new_plan = flow.read(d / "card-generations" / revised["cardBatch"] / "requests.json")
            self.assertNotIn(edits["product"]["copy"], new_plan["cards"]["product"]["payload"]["prompt"])
            self.assertEqual(new_plan["cards"]["product"]["copyLayout"], "overlay")
            with ZipFile(flow.ensure_suite(d, revised) / "suite.zip") as latest:
                self.assertEqual(json.loads(latest.read("trace/index.json"))["currentBatch"], revised["cardBatch"])
                self.assertEqual(json.loads(latest.read("trace/analysis/storyboard.json"))["cards"], revised["cards"])
                self.assertEqual(json.loads(latest.read(f"trace/suites/{first_suite.name}/storyboard.json"))["cards"],
                                 state["cards"])
            handler.path = f"/flow/{state['id']}/trace"
            with patch.object(handler, "send") as send:
                handler.do_GET()
                self.assertIn(old_record, json.loads(send.call_args.args[1]))
                handler.path = f"/flow/{state['id']}/" + old_record["file"]
                handler.do_GET()
                self.assertEqual(send.call_args.args[1], old_zip)

    def test_reference_review_requires_the_same_sku_and_each_fact_source(self):
        with TemporaryDirectory() as tmp, patch.object(analysis, "REFERENCE_REVIEW", Path(tmp)):
            path = Path(tmp)
            packet = {"offerId": "1", "skuId": "2", "rawSha256": "raw", "fields": {"name": "商品"},
                      "images": {"detail": {"sha256": "photo"}}}
            save_json(path / "input.json", packet)
            facts = {"product_type": {"status": "candidate", "sources": ["name"]},
                     "surface_appearance": {"status": "candidate", "sources": ["detail"]}}
            save_json(path / "candidates.json", {"facts": facts, "inputSha256": flow.sha((path / "input.json").read_bytes())})
            save_json(path / "review.json", {"approvedKeys": list(facts),
                      "candidateSha256": flow.sha((path / "candidates.json").read_bytes())})
            packet["images"]["detail"]["sha256"] = "changed"
            verified, _ = analysis.reviewed_reference(packet)
            self.assertEqual(set(verified), {"product_type"})
            self.assertEqual(analysis.reviewed_reference(packet | {"skuId": "3"}), ({}, None))

    def test_out_of_order_or_stale_action_is_rejected(self):
        with TemporaryDirectory() as tmp, patch.object(flow, "ROOT", Path(tmp)):
            s = flow.create((SAMPLES/"export.json").read_bytes())
            for action, rev in [("generate", 0), ("collect", 7)]:
                with self.assertRaises(ValueError):
                    flow.step(flow.job(s["id"]), action, {"revision": rev})

    def test_combined_action_validates_before_billing_and_keeps_approved_edits(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            board = {"phase": "board", "revision": 2}
            with patch.object(flow, "confirm", side_effect=ValueError("尺寸错误")), patch.dict(flow.OPS) as ops:
                with patch.dict(ops, {"generate": unittest.mock.Mock()}):
                    flow.work(d, dict(board), "confirm_generate", {})
                    ops["generate"].assert_not_called()
                    self.assertEqual(flow.read(d / "flow.json")["phase"], "board")
            with patch.object(flow, "confirm", return_value={"phase": "planned", "photos": {"scene": "edited"}}):
                def generate(d, state, body):
                    self.assertEqual(flow.read(d / "flow.json")["photos"], {"scene": "edited"})
                    raise ValueError("请检查额度")
                with patch.dict(flow.OPS, {"generate": generate}):
                    flow.work(d, dict(board), "confirm_generate", {})
                    saved = flow.read(d / "flow.json")
                    self.assertEqual((saved["phase"], saved["message"]), ("planned", "请检查额度"))
