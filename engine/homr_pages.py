import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pypdfium2

pdf, folder, width, most_pixels = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])


def draw(number):
    page = pypdfium2.PdfDocument(pdf)[number - 1]
    page.render(scale=width / page.get_width()).to_pil().convert("RGB").save(folder / f"page-{number}.png", compress_level=1)


if __name__ == "__main__":
    pages = pypdfium2.PdfDocument(pdf)
    for number, page in enumerate(pages, start=1):
        if width * page.get_height() * width / page.get_width() > most_pixels:
            print(f"page {number} is too tall to draw", file=sys.stderr)
            sys.exit(int(sys.argv[5]))
    with ProcessPoolExecutor() as pool:
        list(pool.map(draw, range(1, len(pages) + 1)))
