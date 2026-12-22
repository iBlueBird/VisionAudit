"""Real backend fixture for browser end-to-end tests; generated data only."""

import os
import random
import tempfile
from pathlib import Path

import uvicorn
from PIL import Image

from visionaudit.api import create_app


def main():
    with tempfile.TemporaryDirectory(prefix="visionaudit-browser-") as folder:
        root = Path(folder)
        data = root / "demo"
        for split in ("train", "test"):
            (data / f"images/{split}").mkdir(parents=True)
            (data / f"labels/{split}").mkdir(parents=True)
        Image.new("RGB", (80, 80), "gray").save(data / "images/train/a.png")
        Image.new("RGB", (80, 80), "gray").save(data / "images/test/a.png")
        (data / "labels/train/a.txt").write_text("0 .5 .5 .4 .4\n")
        (data / "labels/test/a.txt").write_text("1 .5 .5 .2 .2\n")
        (data / "labels/train/orphan.txt").write_text("0 .5 .5 .4 .4\n")
        (data / "classes.txt").write_text("person\nvehicle\n")
        (data / "images/train/corrupt.png").write_bytes(b"not an image")
        rng = random.Random(17)
        for i in range(28):
            image = Image.frombytes("L", (64, 64), rng.randbytes(64 * 64))
            image.save(data / f"images/train/sample{i:02}.png")
        (data / "labels/train/sample00.txt").write_text("0 .5 .5 3 3\n")
        port = int(os.environ.get("VISIONAUDIT_TEST_PORT", "8317"))
        uvicorn.run(
            create_app(root, os.environ["VISIONAUDIT_TOKEN"], port=port),
            host="127.0.0.1",
            port=port,
            access_log=False,
            proxy_headers=False,
        )


if __name__ == "__main__":
    main()
