"""Common page model: digital PDFs, OCR and form-like sheets all become words with boxes, then lines of cells."""
import json
import zlib
from dataclasses import dataclass
from statistics import median


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 1.0


@dataclass
class Cell:
    words: list

    def __post_init__(self):
        self.text = " ".join(w.text for w in self.words)
        self.x0, self.x1 = self.words[0].x0, self.words[-1].x1
        self.conf = min(w.conf for w in self.words)


@dataclass
class Line:
    cells: list
    y: float
    h: float
    page: int

    @property
    def words(self):
        return [w for c in self.cells for w in c.words]

    @property
    def text(self):
        return "   ".join(c.text for c in self.cells)


def pack(words):
    data = [[w.text, round(w.x0, 1), round(w.y0, 1), round(w.x1, 1), round(w.y1, 1), round(w.conf, 2)] for w in words]
    return zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), 3)


def unpack(blob):
    return [Word(*w) for w in json.loads(zlib.decompress(blob))] if blob else []


def to_lines(words, page=1):
    words = [w for w in words if w.text.strip()]
    if not words:
        return []
    hmed = median(w.y1 - w.y0 for w in words) or 1
    groups = []
    for w in sorted(words, key=lambda w: (w.y0 + w.y1) / 2):
        c = (w.y0 + w.y1) / 2
        if groups and abs(c - groups[-1][0]) <= 0.45 * max(hmed, min(w.y1 - w.y0, 1.5 * hmed)):
            g = groups[-1]
            g[1].append(w)
            g[0] += (c - g[0]) / len(g[1])
        else:
            groups.append([c, [w]])
    lines = []
    for c, ws in groups:
        ws.sort(key=lambda w: w.x0)
        h = median(w.y1 - w.y0 for w in ws) or hmed
        cells, cur = [], [ws[0]]
        k = 1.4 if ws[0].conf < 1 else 1.0                   # OCR boxes hug the ink, font boxes include the line gap
        for w in ws[1:]:
            if w.x0 - cur[-1].x1 > k * max(h, 0.8 * hmed):
                cells.append(Cell(cur))
                cur = [w]
            else:
                cur.append(w)
        cells.append(Cell(cur))
        lines.append(Line(cells, c, h, page))
    return lines


def text_of(words):
    return "\n".join(l.text for l in to_lines(words))
