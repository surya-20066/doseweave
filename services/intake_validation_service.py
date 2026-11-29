"""
DoseWeave - Intake Validation, Image Quality Assessment, Multi-Object Region Proposal & PDF/Abbreviation Parsing
Uses OpenCV (cv2), Pillow, and PyMuPDF (fitz). Never fabricates recognition results.
"""

import io
import os
import re
from typing import Dict, Any, List, Optional, Tuple
import numpy as np
from PIL import Image, ImageOps, ImageEnhance

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

try:
    import fitz  # PyMuPDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_IMAGE_EXTS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_RX_EXTS = {"jpg", "jpeg", "png", "webp", "pdf"}

# Clear, unambiguous prescription abbreviations
RX_ABBREVIATIONS = {
    "od": "Once daily",
    "qd": "Once daily",
    "bd": "Twice a day",
    "bid": "Twice a day",
    "tds": "Three times daily",
    "tid": "Three times daily",
    "qid": "Four times daily",
    "hs": "At bedtime",
    "sos": "As needed (SOS)",
    "prn": "As needed (PRN)",
    "ac": "Before meals",
    "pc": "After meals",
}


def validate_medicine_text_input(query: str) -> Tuple[bool, str]:
    """
    Validates manual search text. Rejects empty input, pure unrelated numbers (unless RxCUI-like lookup),
    and obvious gibberish/non-medicine strings.
    """
    q = (query or "").strip()
    if not q:
        return False, "Please enter a medicine name, active ingredient, or RxNorm ID."
    if len(q) < 2:
        return False, "Search query must be at least 2 characters."
    if re.fullmatch(r"[^a-zA-Z0-9]+", q):
        return False, "Invalid input: contains no letters or numbers."
    # Pure numbers: only treat 2-7 digit numbers as potential RxCUI; reject 1-digit or very long random numbers
    if q.isdigit():
        if 2 <= len(q) <= 7:
            return True, "RxCUI candidate"
        return False, "Invalid input: unrelated numeric string."
    # Reject keyboard-smash / gibberish (e.g. 5+ consecutive consonants or repeated single char)
    if re.fullmatch(r"(.)\1{3,}", q.lower()):
        return False, "Invalid input: unrecognized repetitive text."
    letters = re.findall(r"[a-zA-Z]", q)
    if letters and not re.search(r"[aeiouyAEIOUY]", q):
        return False, "Invalid input: text does not resemble a medicine name."
    return True, "Valid query"


def assess_and_preprocess_image(file_bytes: bytes, filename: str = "upload.png") -> Dict[str, Any]:
    """
    Validates file size, format, integrity, resolution, blur (Laplacian variance),
    and lighting brightness. Returns preprocessed image, quality feedback, and candidate object regions.
    """
    ext = os.path.splitext(filename or "")[1].lower().lstrip(".")
    if ext not in ALLOWED_IMAGE_EXTS:
        return {
            "valid": False,
            "error": f"Unsupported image format '.{ext}'. Supported formats: JPG, JPEG, PNG, WEBP.",
            "suggestions": ["Upload a JPG, PNG, or WEBP image file."],
        }
    if not file_bytes or len(file_bytes) > MAX_UPLOAD_BYTES:
        return {
            "valid": False,
            "error": "File is empty or exceeds the 10 MB upload limit.",
            "suggestions": ["Upload a valid image smaller than 10 MB."],
        }

    try:
        raw_img = Image.open(io.BytesIO(file_bytes))
        raw_img.verify()
        raw_img = Image.open(io.BytesIO(file_bytes))
        raw_img = ImageOps.exif_transpose(raw_img).convert("RGB")
    except Exception as e:
        return {
            "valid": False,
            "error": f"Corrupted or unreadable image file: {e}",
            "suggestions": ["Re-capture or export the image and upload again."],
        }

    w, h = raw_img.size
    if w < 120 or h < 120:
        return {
            "valid": False,
            "error": f"Image resolution ({w}x{h}) is too low for reliable recognition.",
            "suggestions": ["Capture the medicine from a closer distance at higher resolution."],
        }

    arr = np.array(raw_img)
    gray = arr.mean(axis=2)
    mean_brightness = float(gray.mean())

    blur_score = None
    if HAS_CV2:
        cv_gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        blur_score = float(cv2.Laplacian(cv_gray, cv2.CV_64F).var())
    else:
        # Finite-difference gradient sharpness fallback
        gx = np.diff(gray, axis=1)
        gy = np.diff(gray, axis=0)
        blur_score = float(np.var(gx) + np.var(gy))

    warnings_list = []
    suggestions = []
    quality_ok = True

    if mean_brightness < 35.0:
        quality_ok = False
        warnings_list.append("Image is too dark.")
        suggestions.append("Improve lighting and avoid shadows over the packaging.")
    elif mean_brightness > 240.0:
        quality_ok = False
        warnings_list.append("Image is overexposed / washed out.")
        suggestions.append("Reduce direct flash glare so printed text is readable.")

    if blur_score < 25.0:
        quality_ok = False
        warnings_list.append(f"Image appears blurry (sharpness={blur_score:.1f}).")
        suggestions.append("Hold the camera steady and focus clearly on the tablet imprint or label.")

    # Preprocessing: mild contrast enhancement + resize cap for fast inference
    proc_img = ImageEnhance.Contrast(raw_img).enhance(1.15)
    proc_img.thumbnail((1280, 1280))

    # Multi-object region proposals using OpenCV contours
    regions: List[Dict[str, Any]] = []
    if HAS_CV2 and quality_ok:
        regions = _propose_medicine_regions(proc_img)

    return {
        "valid": quality_ok,
        "error": "; ".join(warnings_list) if not quality_ok else None,
        "suggestions": suggestions,
        "width": w,
        "height": h,
        "brightness": round(mean_brightness, 1),
        "blur_score": round(blur_score, 1),
        "original_image": raw_img,
        "preprocessed_image": proc_img,
        "detected_regions": regions,
    }


def _propose_medicine_regions(img: Image.Image) -> List[Dict[str, Any]]:
    """Detects distinct rectangular/object regions for multi-medicine cropping assistance."""
    if not HAS_CV2:
        return []
    arr = np.array(img)
    h, w = arr.shape[:2]
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 40, 140)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_area = (w * h) * 0.03
    max_area = (w * h) * 0.90
    boxes = []
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        area = bw * bh
        if min_area <= area <= max_area:
            boxes.append((x, y, bw, bh, area))

    boxes.sort(key=lambda b: b[4], reverse=True)
    regions = []
    for idx, (x, y, bw, bh, _) in enumerate(boxes[:6]):
        crop = img.crop((x, y, x + bw, y + bh))
        regions.append({
            "region_index": idx + 1,
            "bbox": [int(x), int(y), int(bw), int(bh)],
            "crop_image": crop,
        })
    return regions


def extract_pdf_prescription(file_bytes: bytes, max_pages: int = 5) -> Dict[str, Any]:
    """Extracts embedded text and page images from a multi-page PDF prescription safely."""
    if not HAS_FITZ:
        return {"ok": False, "error": "PDF parser (PyMuPDF) is not installed.", "pages": [], "text": ""}
    if not file_bytes or len(file_bytes) > MAX_UPLOAD_BYTES:
        return {"ok": False, "error": "PDF is empty or exceeds 10 MB limit.", "pages": [], "text": ""}
    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        if doc.page_count == 0:
            return {"ok": False, "error": "PDF contains no pages.", "pages": [], "text": ""}
        pages_imgs = []
        texts = []
        for i in range(min(doc.page_count, max_pages)):
            page = doc.load_page(i)
            txt = page.get_text("text") or ""
            if txt.strip():
                texts.append(txt.strip())
            pix = page.get_pixmap(dpi=150)
            img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            pages_imgs.append(img)
        return {
            "ok": True,
            "page_count": doc.page_count,
            "processed_pages": len(pages_imgs),
            "pages": pages_imgs,
            "text": "\n".join(texts),
        }
    except Exception as e:
        return {"ok": False, "error": f"Corrupted or unreadable PDF: {e}", "pages": [], "text": ""}


def parse_prescription_text_lines(raw_text: str) -> Dict[str, Any]:
    """
    Parses embedded prescription text lines deterministically without inventing
    missing dosages, frequencies, or durations.
    """
    if not raw_text or not raw_text.strip():
        return {"medications": [], "uncertain_fields": ["No readable text extracted from document."]}

    meds = []
    uncertain = []
    for line in raw_text.splitlines():
        ln = line.strip()
        if len(ln) < 3:
            continue
        # Match lines mentioning a strength (e.g., 500 mg, 10mg, 50 mcg) or Rx prefix
        strength_m = re.search(r"\b(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%))\b", ln, re.IGNORECASE)
        if not strength_m and not re.match(r"^(?:rx|tab|cap|syr|inj)\.?\s+", ln, re.IGNORECASE):
            continue

        strength = strength_m.group(1) if strength_m else ""
        # Extract candidate name before strength or first 2 words
        clean_ln = re.sub(r"^(?:rx|tab|cap|syr|inj)\.?\s+", "", ln, flags=re.IGNORECASE)
        name_part = clean_ln[:strength_m.start()].strip(" -:,") if strength_m and strength_m.start() > 0 else " ".join(clean_ln.split()[:2])
        if not name_part or len(name_part) < 2:
            continue

        # Frequency abbreviation expansion (only clear ones)
        freq = ""
        for abbr, expanded in RX_ABBREVIATIONS.items():
            if re.search(rf"\b{abbr}\b", ln, re.IGNORECASE):
                freq = expanded
                break
        if not freq:
            m_freq = re.search(r"\b(once daily|twice daily|twice a day|three times daily|every \d+ hours)\b", ln, re.IGNORECASE)
            if m_freq:
                freq = m_freq.group(1)

        dur_m = re.search(r"\b(?:for\s+)?(\d+\s*(?:day|days|week|weeks|month|months))\b", ln, re.IGNORECASE)
        duration = dur_m.group(1) if dur_m else ""

        food_timing = ""
        if re.search(r"\b(ac|before food|before meals|empty stomach)\b", ln, re.IGNORECASE):
            food_timing = "Before Food"
        elif re.search(r"\b(pc|after food|after meals|with food|with meals)\b", ln, re.IGNORECASE):
            food_timing = "With Food"

        missing = []
        if not strength:
            missing.append("strength")
        if not freq:
            missing.append("frequency")
        if missing:
            uncertain.append(f"'{name_part}': missing {', '.join(missing)} in extracted text.")

        meds.append({
            "medicine_name": name_part.strip(),
            "generic_name": "",
            "strength": strength,
            "dosage": "",
            "frequency": freq,
            "duration": duration,
            "food_timing": food_timing,
            "special_instructions": ln,
            "verification_status": "PENDING_CONFIRMATION",
        })

    return {"medications": meds, "uncertain_fields": uncertain}
