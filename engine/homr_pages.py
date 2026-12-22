import sys
from pathlib import Path

import pypdfium2

pdf, folder, width, most_pixels = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
for number, page in enumerate(pypdfium2.PdfDocument(pdf), start=1):
    scale = width / page.get_width()
    if width * page.get_height() * scale > most_pixels:
        print(f"page {number} is too tall to draw", file=sys.stderr)
        sys.exit(int(sys.argv[5]))
    page.render(scale=scale).to_pil().convert("RGB").save(folder / f"page-{number}.png", compress_level=1)
