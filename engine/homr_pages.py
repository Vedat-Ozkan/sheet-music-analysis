import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pypdfium2

pdf, folder, width, most_pixels = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
with ThreadPoolExecutor(1) as writer:
    written = []
    for number, page in enumerate(pypdfium2.PdfDocument(pdf), start=1):
        scale = width / page.get_width()
        if width * page.get_height() * scale > most_pixels:
            print(f"page {number} is too tall to draw", file=sys.stderr)
            sys.exit(int(sys.argv[5]))
        picture = page.render(scale=scale).to_pil().convert("RGB")
        written.append(writer.submit(picture.save, folder / f"page-{number}.png", compress_level=1))
for page in written:
    page.result()
