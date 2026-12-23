"""Pages -> words. Digital text through pdfium, everything else through OCR."""
import os
from dataclasses import replace

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytesseract
from PIL import Image, ImageOps, ImageSequence

from .config import settings
from .errors import PermanentError
from .extract_rules import repair_labels, suspicion
from .layout import Word, to_lines

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # parallelism comes from worker processes


# ---------------------------------------------------------------- digital PDF
def open_pdf(path):
    try:
        pdf = pdfium.PdfDocument(str(path))
        n = len(pdf)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise PermanentError("encrypted", "The PDF is password-protected.")
        raise PermanentError("corrupted", "The PDF is damaged and cannot be opened.")
    if n == 0:
        raise PermanentError("corrupted", "The PDF has no readable pages.")
    return pdf


def pdf_words(page):
    """Word boxes from the text layer, grouping characters by whitespace and horizontal gaps."""
    H = page.get_height()
    tp = page.get_textpage()
    n = raw.FPDFText_CountChars(tp)
    rect = raw.FS_RECTF()
    words, buf, box = [], [], None

    def flush():
        nonlocal buf, box
        if buf:
            words.append(Word("".join(buf), box[0], box[1], box[2], box[3]))
        buf, box = [], None

    bad = 0
    for i in range(n):
        code = raw.FPDFText_GetUnicode(tp, i)
        ch = chr(code) if code else "\ufffd"
        if ch.isspace() or code in (0x200B, 0xFEFF, 0x02):
            flush()
            continue
        if code == 0 or code == 0xFFFD or 0xE000 <= code <= 0xF8FF:
            bad += 1
        raw.FPDFText_GetLooseCharBox(tp, i, rect)            # font box, not ink box: equal heights for '-' and 'H'
        x0, x1, y0, y1 = rect.left, rect.right, H - max(rect.top, rect.bottom), H - min(rect.top, rect.bottom)
        if box and (x0 - box[2] > 0.35 * max(box[3] - box[1], 4) or x0 < box[0] - 1 or y0 > box[3] or y1 < box[1]):
            flush()
        buf.append(ch)
        box = [x0, y0, x1, y1] if box is None else [min(box[0], x0), min(box[1], y0), max(box[2], x1), max(box[3], y1)]
    flush()
    tp.close()
    chars = sum(len(w.text) for w in words)
    return words, (chars >= 25 and bad / max(chars, 1) < 0.2)


def read_pdf_page(pdf, index):
    page = pdf[index]
    try:
        words, usable = pdf_words(page)
        if usable:
            return words, "text", None
        # no usable text layer: scanned page, or fonts without a character map
        w, h = page.get_size()
        scale = min(settings.ocr_dpi / 72, (settings.max_image_pixels / max(w * h, 1)) ** 0.5)
        img = page.render(scale=scale, grayscale=True).to_numpy()
        ocr, conf = ocr_image(img)
        if not ocr and words:
            return words, "text", None
        return ocr, "ocr", conf
    finally:
        page.close()


# ---------------------------------------------------------------- OCR
def _rotate(img, angle):
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=int(np.percentile(img, 90)))


def _skew(img):
    """Projection-profile skew estimate in degrees, within +-6."""
    s = 800 / max(img.shape)
    small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img
    ink = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)

    def score(a):
        h, w = ink.shape
        r = cv2.warpAffine(ink, cv2.getRotationMatrix2D((w / 2, h / 2), a, 1), (w, h), flags=cv2.INTER_NEAREST)
        p = r.sum(axis=1, dtype=np.float64)
        return float(((p[1:] - p[:-1]) ** 2).sum())

    best = max(np.arange(-6, 6.1, 1.0), key=score)
    best = max(np.arange(best - 0.8, best + 0.81, 0.2), key=score)
    return float(best) if score(best) > 1.03 * score(0) else 0.0


def flatten(img):
    """Remove uneven lighting, grey paper and sensor noise: divide by an estimate of the blank page."""
    small = cv2.resize(cv2.GaussianBlur(img, (0, 0), 1.0), None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    bg = cv2.resize(cv2.GaussianBlur(bg, (0, 0), 4), (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)
    noise = float(np.median(cv2.absdiff(img, cv2.medianBlur(img, 3))))
    return cv2.divide(cv2.GaussianBlur(img, (0, 0), .6) if noise >= 2 else img, bg, scale=255)


def preprocess(img):
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    if max(img.shape) > 5000:
        f = 5000 / max(img.shape)
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    if img.mean() < 90:                       # light text on dark
        img = 255 - img
    img = flatten(img)
    if max(img.shape) < 1800:
        f = min(3.0, 2200 / max(img.shape))
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    a = _skew(img)
    return _rotate(img, a) if abs(a) >= 0.3 else img


def _tess(img, psm):
    d = pytesseract.image_to_data(Image.fromarray(img), lang=settings.ocr_lang, config=f"--oem 1 --psm {psm}",
                                  output_type=pytesseract.Output.DICT, timeout=60)
    words, confs = [], []
    for t, c, x, y, w, h in zip(d["text"], d["conf"], d["left"], d["top"], d["width"], d["height"]):
        t, c = t.strip(), float(c)
        if not t or c < 0 or (c < 25 and not any(ch.isalnum() for ch in t)) or not t.strip("|_—-~"):
            continue
        words.append(Word(t, x, y, x + w, y + h, c / 100))
        confs += [c / 100] * len(t)
    return words, (float(np.mean(confs)) if confs else 0.0)


def _add_missing(words, extra):
    """Words of a sparse pass that lie where the main pass saw nothing (typically lone digits in a table)."""
    out = list(words)
    for e in extra:
        if e.conf >= .5 and any(ch.isalnum() for ch in e.text) and not any(e.x0 < w.x1 and e.x1 > w.x0 and e.y0 < w.y1 and e.y1 > w.y0 for w in words):
            out.append(e)
    return out


def ocr_image(img):
    """OCR with a self-check: extra passes run only when confidence is low or the page's own arithmetic fails."""
    img = preprocess(np.ascontiguousarray(img))
    best = _tess(img, 6)
    if best[1] < 0.55 or len(best[0]) < 5:                    # sideways or upside down?
        for k in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_180):
            turned = cv2.rotate(img, k)
            alt = _tess(turned, 6)
            if alt[1] > max(best[1] + 0.1, 0.6) and len(alt[0]) >= 5:
                img, best = turned, alt
                break
    check = lambda ws: suspicion(repair_labels(to_lines([replace(w) for w in ws])))
    bad = check(best[0])
    if bad:
        words = _add_missing(best[0], _tess(img, 11)[0])
        if (n := check(words)) < bad:
            best, bad = (words, best[1]), n
    if (bad or best[1] < .8) and max(img.shape) < 4000:
        big = cv2.resize(img, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
        for psm in (6, 4):
            words, conf = _tess(big, psm)
            for w in words:                                   # back to the base scale
                w.x0, w.y0, w.x1, w.y1 = w.x0 / 1.5, w.y0 / 1.5, w.x1 / 1.5, w.y1 / 1.5
            n = check(words)
            if len(words) >= .7 * len(best[0]) and (n, -conf) < (bad, -best[1] + (.03 if n == bad else 0)):
                best, bad = (words, conf), n
            if not bad and best[1] >= .8:
                break
    return best


# ---------------------------------------------------------------- images
def open_image(path):
    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
    try:
        im = Image.open(path)
        w, h = im.size
        if w * h > settings.max_image_pixels:
            raise PermanentError("too_large", f"The image is {w}x{h} pixels, above the limit.")
        return im, getattr(im, "n_frames", 1)
    except PermanentError:
        raise
    except Exception:
        raise PermanentError("corrupted", "The image is damaged and cannot be opened.")


def image_frame(im, index):
    im.seek(index)
    im.load()                                 # raises OSError on truncated data
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(bg, im)
    return im.convert("L")


def read_image_page(im, index):
    words, conf = ocr_image(np.asarray(image_frame(im, index)))
    return words, "ocr", conf
