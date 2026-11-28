import io
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts.collect import image_url, ingest, products_from, select, variants


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.url = "https://cbu01.alicdn.com/a.jpg"
        self.detail = "https://cbu01.alicdn.com/b.png"
        self.p = {"offerId": "12", "images": [self.url], "detailImages": [self.detail],
                  "packageDimensions": {"length_cm": 10}, "skuList": [
                      {"_skuId": "21", "_skuImage": self.url}, {"specId": "22"}]}
        self.raw = json.dumps([self.p]).encode("utf-8-sig")
        buffer = io.BytesIO()
        Image.new("RGB", (3, 4), "red").save(buffer, "PNG")
        self.png = buffer.getvalue()

    def run_import(self, loader, download=True):
        return ingest(self.raw, self.p, *variants(self.p)[0], self.out, download, loader)

    def test_selection_and_raw_archive(self):
        self.assertEqual(products_from(self.raw), [self.p])
        with self.assertRaises(ValueError):
            select(variants(self.p), None, "SKU")
        path, m = self.run_import(None, False)
        self.assertEqual((m["status"], m["total"]), ("indexed", 2))
        self.assertEqual(m["assets"][0]["sourceFields"], ["skuList[0]._skuImage", "images[0]"])
        self.assertEqual(m["assets"][1]["scope"], "product_shared_review_required")
        snapshot = json.loads((path.parent / "product.json").read_text())
        self.assertEqual((self.out / snapshot["rawPath"]).read_bytes(), self.raw)
        self.assertEqual(snapshot["packaging"]["packageDimensions"], {"length_cm": 10})

    def test_invalid_image_and_retry(self):
        _, partial = self.run_import(lambda url, _: self.png if url == self.url else b"html")
        self.assertEqual((partial["status"], partial["ready"]), ("partial", 1))
        calls = []
        def retry(url, _):
            calls.append(url)
            return self.png
        path, ready = self.run_import(retry)
        self.assertEqual(calls, [self.detail])
        self.assertEqual((ready["status"], ready["ready"]), ("ready", 2))
        image = ready["assets"][0]
        self.assertEqual((image["width"], image["height"]), (3, 4))
        self.assertEqual((path.parent / image["file"]).read_bytes(), self.png)
        self.run_import(lambda *_: self.fail("unexpected download"))

    def test_interrupt_resume(self):
        def first(url, _):
            if url == self.detail:
                raise KeyboardInterrupt
            return self.png
        with self.assertRaises(KeyboardInterrupt):
            self.run_import(first)
        calls = []
        def resumed(url, _):
            calls.append(url)
            return self.png
        self.run_import(resumed)
        self.assertEqual(calls, [self.detail])

    def test_all_skus_preserves_shared_image_source_fields(self):
        self.p["skuList"][1]["_skuImage"] = self.url
        raw = json.dumps(self.p).encode()
        path, report = ingest(
            raw, self.p, "all", None, None, self.out,
            loader=lambda *_: self.png, all_skus=True,
        )
        sku_image, detail_image = report["assets"]
        self.assertEqual((report["status"], report["ready"]), ("ready", 2))
        self.assertEqual(sku_image["skuKeys"], ["21", "22"])
        self.assertEqual(sku_image["sourceFields"], [
            "skuList[0]._skuImage", "skuList[1]._skuImage", "images[0]",
        ])
        self.assertEqual(detail_image["skuKeys"], [])
        self.assertEqual(detail_image["scope"], "product_shared_review_required")
        self.assertEqual(sku_image["file"], detail_image["file"])
        snapshot = json.loads((path.parent / "product.json").read_text())
        self.assertIsNone(snapshot["selectedSku"])
        self.assertEqual(snapshot["skuList"], self.p["skuList"])

    def test_damaged_cached_image_is_downloaded_again(self):
        buffer = io.BytesIO()
        Image.new("RGB", (3, 4), "blue").save(buffer, "PNG")
        images = {self.url: self.png, self.detail: buffer.getvalue()}
        path, first = self.run_import(lambda url, _: images[url])
        damaged = path.parent / first["assets"][0]["file"]
        damaged.write_bytes(b"corrupt")
        calls = []

        def retry(url, _):
            calls.append(url)
            return images[url]

        _, repaired = self.run_import(retry)
        self.assertEqual(calls, [self.url])
        self.assertEqual(repaired, first)
        self.assertEqual(damaged.read_bytes(), self.png)

    def test_no_images(self):
        self.p.update(images=[], detailImages=[], skuList=[{"skuId": "only"}])
        _, report = self.run_import(None)
        self.assertEqual(report["status"], "no_assets")

    def test_invalid_sources(self):
        for url in ("file:///tmp/x", "http://localhost/a", "https://alicdn.com.invalid/a"):
            with self.assertRaises(ValueError):
                image_url(url)
