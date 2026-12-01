"""Write listing cards, their overview and the file verification manifest."""
import io

from PIL import Image

from .collect import atomic, save_json, sha


CANVAS = (1080, 1440)


def png_bytes(canvas):
    memory = io.BytesIO()
    canvas.save(memory, "PNG")
    return memory.getvalue()


def write_frames(output, offer, sku, frames, *, encoded_frames=None, **metadata):
    columns = 3 if len(frames) > 4 else min(len(frames), 4)
    rows = (len(frames) + columns - 1) // columns
    overview = Image.new("RGB", (columns * 288 + 20, rows * 378 + 22), "#dbe4d2")
    records = []
    for index, (filename, canvas, record) in enumerate(frames):
        encoded = encoded_frames[filename] if encoded_frames is not None else png_bytes(canvas)
        atomic(output / filename, encoded)
        thumb = canvas.resize((270, 360), Image.Resampling.LANCZOS)
        overview.paste(thumb, (20 + (index % columns) * 288, 20 + (index // columns) * 378))
        records.append(record | {"file": filename, "width": CANVAS[0], "height": CANVAS[1],
                                 "sha256": sha(encoded)})
    atomic(output / "overview.png", png_bytes(overview))
    save_json(output / "suite-manifest.json", {"schemaVersion": 1, "offerId": offer,
              "skuId": sku,
              "cards": records, **metadata})
