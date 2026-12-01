import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from scripts import card_composition as composition, card_generation, product_analysis as analysis, studio_flow as flow
from scripts.collect import atomic, save_json, sha
from scripts.suite import png_bytes


class CardCompositionTests(unittest.TestCase):
    def test_measurement_routes_use_corresponding_axes(self):
        self.assertEqual(composition.dimension_anchors("Размеры\n25 × 25 см"), {"mode": "spec"})
        self.assertEqual(composition.dimension_anchors("Размеры\n30 × 20 × 10 см",
                         {"shape": "box", "mode": "diagram"})["shape"], "box")
        circle = {"shape": "diameter", "endpoints": [[0, 50, 100, 50]]}
        self.assertEqual(composition.dimension_anchors("Диаметр\n18 см", circle), circle)
        with self.assertRaises(ValueError):
            composition.dimension_anchors("Размеры\n25 × 25 см", circle)
        old = {"shape": "rectangle", "mode": "diagram", "endpoints": [[16,85,78,85],[84,17,84,79]]}
        self.assertEqual(composition.dimension_anchors("25 × 25 см", old)["endpoints"],
                         [[0,100,100,100],[0,0,0,100]])
        old["mode"] = "photo"
        self.assertEqual(composition.dimension_anchors("25 × 25 см", old), old)

    def test_photo_free_measurement_renders_with_evidence_and_no_sources(self):
        sizes = (("25 × 25 см", "rectangle"), ("37 × 24 см", "rectangle"),
                 ("18 см", "diameter"), ("18 × 32 см", "cylinder"), ("30 × 20 × 10 см", "box"))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index, (copy, shape) in enumerate((*sizes, ("25 × 25 см", None))):
                row = {"role": "dimensions", "copyRu": copy,
                       "measurement": {"mode": "diagram", "shape": shape} if shape else {"mode": "spec"}}
                facts = {"product_dimensions": {"value": copy, "sources": ["skuList[0].name"]}}
                request = card_generation.composition_requests([row], {}, {}, {}, facts)["dimensions"]
                self.assertEqual(request["sources"], [])
                self.assertEqual(request["composition"]["measurementEvidence"], facts["product_dimensions"])
                result = card_generation.compose_attempt(folder / str(index), request, row, {})
                self.assertEqual(result["visualSource"], "diagram" if shape else "spec")
                self.assertEqual(composition.check_materials({"dimensions": result["composition"]}, {}), {"dimensions": []})
            # Standard rectangular schematic axes cover the actual geometry, independent of photo bounds.
            recipe = {"photos": [], "position": "top"}
            canvas = Image.new("RGB", composition.CANVAS, "white")
            from PIL import ImageDraw
            box, axes = composition.draw_diagram(ImageDraw.Draw(canvas), canvas, recipe, {"shape": "rectangle"},
                                                 [370, 240], "black", card_generation.caption_font(30))
            x0, y0, x1, y1 = box
            self.assertAlmostEqual((x1-x0)/(y1-y0), 37/24, places=2)
            self.assertEqual(axes, [((x0,y1),(x1,y1)),((x0,y0),(x0,y1))])

    def make_task(self, path, *, with_size=False):
        field = "skuList[0]._skuImage"
        original = Image.new("RGB", (200, 200), "red")
        original.paste("blue", (55, 45, 150, 155))
        raw = png_bytes(original)
        product = path / "collected/o/s/input"
        atomic(product / "images/sku.png", raw)
        save_json(product / "manifest.json", {"assets": [
            {"status": "ready", "url": "https://img.alicdn.com/sku.png", "file": "images/sku.png", "sourceFields": [field], "sha256": sha(raw)}
        ]})
        save_json(product / "product.json", {})
        atomic(path / "export.json", b"[]")
        out = path / "analysis"
        save_json(out / "input.json", {"images": {field: {"sha256": sha(raw)}}, "fields": {}})
        claims = {"product_type": "商品", "appearance": "蓝色", "surface_appearance": "平整",
                  "usage": "普通使用"}
        if with_size:
            claims["product_dimensions"] = "25 × 25 cm"
        facts = {key: {"status": "candidate", "value": value, "sources": [field]} for key, value in claims.items()}
        save_json(out / "candidates.json", {"facts": facts, "offerId": "7", "skuId": "8",
                                          "inputSha256": sha((out / "input.json").read_bytes())})
        save_json(out / "review.json", {"candidateSha256": sha((out / "candidates.json").read_bytes()),
                                      "approvedKeys": list(facts), "compositionVersion": 1})
        roles = analysis.listing_roles(facts)
        rows = [{"role": role, "factKeys": [sorted(keys & facts.keys())[0]], "sourceFields": [field],
                 "compositionZh": "展示", "imageBriefEn": "Show the product.", "subjectCrop": [30, 25, 70, 75], "copyRu": "Товар", "copyStyles": ["headline"]}
                for role, keys in roles.items()]
        size = next(row for row in rows if row["role"] == "dimensions")
        if with_size:
            size.update(copyRu="Размеры\n25 × 25 см", copyStyles=["headline", "dimension"],
                        measurement={"mode": "diagram", "shape": "rectangle"})
        else:
            size["purpose"] = "alternate"
        save_json(out / "storyboard.json", {"stage": "reviewed", "offerId": "7", "skuId": "8", "compositionVersion": 1,
                                          "reviewSha256": sha((out / "review.json").read_bytes()), "cards": rows})
        return {"id": path.name, "phase": "planned", "revision": 1, "compositionVersion": 1, "offer": "7", "sku": "8",
                "manifest": str(product / "manifest.json"), "skuField": field, "photos": {}, "cards": rows}

    def test_integrated_generation_exports_directly_and_legacy_review_opens_download(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp) / ("a" * 32)
            state = self.make_task(d)
            field = "detailImages[3]"
            manifest_path = Path(state["manifest"])
            manifest = flow.read(manifest_path)
            sku_asset = manifest["assets"][0]
            duplicate = "detailImages[4]"
            sku_asset["sourceFields"].append(duplicate)
            detail = png_bytes(Image.new("RGB", (108, 144), "green"))
            item = sku_asset | {"url": "https://img.alicdn.com/detail.png", "sourceFields": [field],
                                "sha256": sha(detail), "file": "images/detail.png"}
            atomic(manifest_path.parent / item["file"], detail)
            manifest["assets"].append(item)
            save_json(manifest_path, manifest)
            inputs = flow.read(d / "analysis/input.json")
            inputs["images"][field] = {"sha256": item["sha256"]}
            inputs["images"][duplicate] = {"sha256": sku_asset["sha256"]}
            save_json(d / "analysis/input.json", inputs)
            candidates = flow.read(d / "analysis/candidates.json")
            candidates["inputSha256"] = sha((d / "analysis/input.json").read_bytes())
            save_json(d / "analysis/candidates.json", candidates)
            review = flow.read(d / "analysis/review.json")
            review["candidateSha256"] = sha((d / "analysis/candidates.json").read_bytes())
            save_json(d / "analysis/review.json", review)
            board = flow.read(d / "analysis/storyboard.json")
            board["reviewSha256"] = sha((d / "analysis/review.json").read_bytes())
            board["styleOnlyReference"] = True
            board["ozonReference"] = {
                "selections": {"function": {"id": "4057875552", "number": 2, "layouts": ["top", "action"],
                                            "imageUrl": "https://ir-20.ozone.ru/example.jpg"}},
                "rules": {"function": "Copy the snowy patio in the reference."},
            }
            save_json(d / "analysis/storyboard.json", board)
            state["photos"]["function"] = field
            state["photos"]["detail"] = duplicate
            def deliver(payload, folder, *, basename):
                if folder.name == "function-0":
                    self.assertEqual(payload["image"], [item["url"]])
                    self.assertIn("Layout only: Give the main action", payload["prompt"])
                    self.assertNotIn("snowy patio", payload["prompt"])
                if folder.name in {"detail-0", "product-0"}:
                    self.assertNotIn("image", payload)
                raw = png_bytes(Image.new("RGB", (108, 144), "blue"))
                atomic(folder / "visual.png", raw)
                save_json(folder / "result.json", {"state": "delivered", "request": payload, "file": "visual.png",
                                                  "sha256": sha(raw)})
                return True
            with patch.object(flow, "submit_reference", side_effect=deliver) as request, \
                    patch.object(card_generation, "read_env", return_value={"IMAGE_MODEL": "test"}):
                state.update(flow.generate(d, state, {}))
            self.assertEqual(request.call_count, 6)  # This SKU has a sixth alternative card in place of a size card.
            self.assertEqual(state["phase"], "done")
            save_json(d / "flow.json", state | {"phase": "review"})
            final = flow.snapshot(d)
            self.assertEqual(final["phase"], "done")
            folder = flow.ensure_suite(d, final)
            with ZipFile(folder / "suite.zip") as archive:
                self.assertIsNone(archive.testzip())
                self.assertTrue(set(flow.SIX_FILES) <= set(archive.namelist()))
            self.assertEqual(flow.read(folder / "suite-manifest.json")["cards"][4]["purpose"], "alternate")

    def test_verified_sizes_use_model_artwork_and_local_caption(self):
        with TemporaryDirectory() as tmp:
            task = Path(tmp)
            state = self.make_task(task, with_size=True)
            out = task / "analysis"
            board = flow.read(out / "storyboard.json")
            size = next(row for row in board["cards"] if row["role"] == "dimensions")
            size["imageBriefEn"] = "Show the flat product from above."
            with patch.object(card_generation, "read_env", return_value={"IMAGE_MODEL": "test"}):
                requests = card_generation.prepare(out, state, board, flow.assets(state), roles=["dimensions"])
                request = requests["dimensions"]
                self.assertEqual(request["layout"], "model")
                self.assertNotIn("image", request["payload"])
                self.assertIn("straight overhead view", request["payload"]["prompt"])
                self.assertNotIn(size["copyRu"], request["payload"]["prompt"])
                size["copyRu"] = "Размеры\n30 × 25 см"
                with self.assertRaisesRegex(ValueError, "与已核准"):
                    card_generation.prepare(out, state, board, flow.assets(state), roles=["dimensions"])
            size["copyRu"] = "Размеры\n25 × 25 см"
            folder = task / "dimensions-0"
            raw = png_bytes(Image.new("RGB", (108, 144), "blue"))
            atomic(folder / "visual.png", raw)
            report = {"state": "delivered", "request": request["payload"], "file": "visual.png", "sha256": sha(raw)}
            save_json(folder / "result.json", report)
            edges = {"shape": "rectangle", "endpoints": [[15, 75, 80, 75], [80, 25, 80, 75]]}
            with patch.object(analysis, "ask", side_effect=[None, edges]) as locate:
                with self.assertRaisesRegex(ValueError, "无法在成图"):
                    card_generation.locate_dimensions(folder, size, request, report)
                card_generation.locate_dimensions(folder, size, request, report)
                card_generation.locate_dimensions(folder, size, request, report)
                self.assertEqual(locate.call_count, 2)
            state.update(cardAttempts={}, cardDigests={"dimensions": sha(raw)})
            _, rendered, record = card_generation.frames(task, state, board | {"cards": [size]}, requests,
                                                          ["05-dimensions.png"])[0]
            self.assertEqual(rendered.getpixel((540, 700)), (0, 0, 255))
            self.assertNotEqual(rendered.getpixel((540, 52)), (0, 0, 255))
            self.assertEqual(record["approvedCopy"][-1], "25 × 25 см")
            self.assertEqual(record["measurementEvidence"]["value"], "25 × 25 cm")
            self.assertEqual(record["measurementGeometry"]["endpoints"], edges["endpoints"])
            self.assertNotEqual(rendered.getpixel((906, 430)), (0, 0, 255))

    def test_context_must_be_visible_and_static_copy_matches_presentation(self):
        row = {"role": "function", "factKeys": ["usage"], "copyRu": "Как протереть тарелку"}
        field = "skuList[0]._skuImage"
        edit = {"photo": field, "presentation": "action", "crop": [0, 0, 100, 100]}
        with self.assertRaisesRegex(ValueError, "确实能看到动作"):
            flow.edit_composed_card(row, edit, field, {field: {}})
        result = flow.edit_composed_card(row, edit | {"presentation": "usage"}, field, {field: {}})
        self.assertEqual(result["copyRu"], "Назначение товара")

    def test_automatic_confirmation_ignores_optional_source_photo_callout(self):
        sku = "skuList[0]._skuImage"
        detail = {"role": "detail", "factKeys": ["surface_appearance"], "copyRu": "Сегментированная планка",
                  "copyStyles": ["headline"], "compositionZh": "展示横梁", "subjectField": sku,
                  "callouts": [{"text": "Сегментированная планка", "point": [0.93, 0.47]}]}
        state = {"compositionVersion": 1, "skuField": sku, "cards": [detail], "photos": {"detail": sku}}
        edit = flow.default_board_edits(state)["cards"]["detail"]
        confirmed = flow.edit_composed_card(detail, edit, sku, {sku: {}})
        self.assertEqual(confirmed["callouts"], [])
        self.assertEqual(confirmed["copyRu"], detail["copyRu"])

    def test_storyboard_keeps_selected_visual_reference_separate_from_fact_sources(self):
        with TemporaryDirectory() as tmp:
            task = Path(tmp)
            state = self.make_task(task, with_size=True)
            out = task / "analysis"
            sku, selected, unselected = state["skuField"], "detailImages[5]", "detailImages[7]"
            inputs = flow.read(out / "input.json")
            inputs["images"].update({selected: {}, unselected: {}})
            save_json(out / "input.json", inputs)
            board = flow.read(out / "storyboard.json")
            next(row for row in board["cards"] if row["role"] == "product").update(subjectField=selected)
            next(row for row in board["cards"] if row["role"] == "detail").update(subjectField=unselected)
            save_json(out / "storyboard.json", board)
            keys = list(flow.read(out / "candidates.json")["facts"])
            state.update(selectedDetails=[5], factKeys=keys, ozonReference={"library": "test"})
            with patch.object(analysis, "storyboard"):
                result = flow.plan(task, state, {"keys": keys, "designRules": dict.fromkeys(analysis.SIX_ROLES, ""),
                                                "photoLayouts": dict.fromkeys(flow.PHOTO_ROLES, "light")})
            self.assertEqual(result["photos"]["product"], selected)
            self.assertEqual(result["photos"]["detail"], sku)
            self.assertEqual(result["cards"][0]["sourceFields"], [sku])

    def test_material_checks_mark_low_resolution_and_duplicate_sources(self):
        material = {"path": "sku", "sha256": "same-file", "cropPercent": [80,30,90,46]}
        recipes = {key: {"photos": [material]} for key in ("detail", "selling_point")}
        result = composition.check_materials(recipes, {"sku": {"width": 800, "height": 800}})
        self.assertIn("80 × 128", result["detail"][0]["message"])
        self.assertEqual(result["selling_point"][1]["role"], "detail")

    def test_detail_photo_requires_explicit_same_sku_confirmation(self):
        row = {"role": "function"}
        with self.assertRaisesRegex(ValueError, "确实对应"):
            flow.subject_controls(row, {"copy": "Товар"}, "detailImages[0]", [0, 0, 100, 100],
                                  "skuList[0]._skuImage", {"detailImages[0]": {}})

    def test_board_defaults_fall_back_to_sku_without_confirming_suggested_detail(self):
        sku = "skuList[0]._skuImage"
        detail = "detailImages[6]"
        sku_crop = [20, 24, 80, 61]
        state = {
            "skuField": sku,
            "cards": [
                {"role": "product", "subjectField": sku},
                {"role": "scene", "subjectField": detail, "presentation": "environment"},
                {"role": "dimensions", "subjectField": sku,
                 "measurement": {"mode": "diagram", "shape": "rectangle"}},
            ],
            "photos": {"product": sku, "scene": detail, "dimensions": sku},
            "photoCrops": {"product": {"field": sku, "bounds": sku_crop},
                           "scene": {"field": detail, "bounds": [1, 24, 99, 98]}},
        }
        defaults = flow.composition_defaults(state)
        self.assertEqual(defaults["scene"]["photo"], sku)
        self.assertEqual(defaults["scene"]["crop"], [0, 0, 100, 100])
        self.assertEqual(defaults["scene"]["presentation"], "static")
        self.assertFalse(defaults["scene"]["sameSku"])
        self.assertEqual(defaults["dimensions"]["photo"], sku)
        selected = flow.composition_defaults(state | {"selectedDetails": [6]})["scene"]
        self.assertEqual((selected["photo"], selected["crop"], selected["presentation"]),
                         (detail, [1, 24, 99, 98], "environment"))
        self.assertTrue(selected["contextConfirmed"])
        self.assertEqual(state["photos"]["scene"], detail)
        self.assertEqual(flow.composition_defaults(state, reuse_confirmed=True)["scene"]["photo"], detail)

    def test_text_free_scene_reference_keeps_storyboard_renderable(self):
        with TemporaryDirectory() as tmp:
            task = Path(tmp)
            state = self.make_task(task)
            out = task / "analysis"
            review_file = out / "review.json"
            review = flow.read(review_file)
            review["ozonReference"] = {"rules": {"scene": "画面无字"}}
            save_json(review_file, review)
            result = deepcopy(state["cards"])
            result[-1].update(copyRu="", copyStyles=[])
            with patch.object(analysis, "ask", return_value=result) as model:
                analysis.storyboard(SimpleNamespace(out=out, review=review_file))
            self.assertIn("仍须返回 copyRu", model.call_args.args[0])
            scene = flow.read(out / "storyboard.json")["cards"][-1]
            self.assertEqual(scene["copyRu"], analysis.STATIC_SCENE_COPY)
            self.assertEqual(scene["copyStyles"], ["headline"])
            _, facts = analysis.approved(out, review_file)
            result[-1]["copyRu"] = " "
            with self.assertRaisesRegex(ValueError, "scene"):
                analysis.validate_plan(result, facts)


if __name__ == "__main__":
    unittest.main()
