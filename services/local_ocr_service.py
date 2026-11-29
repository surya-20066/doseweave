"""
DoseWeave - Local OCR Service (RapidOCR ONNX Runtime)
Extracts printed text from medicine strips, boxes, bottles, tablet imprints,
and printed prescriptions locally without fabricating text when OCR fails.
"""

import re
from typing import Dict, Any, List
import numpy as np
from PIL import Image
from utils.logging_config import logger

try:
    from rapidocr_onnxruntime import RapidOCR
    HAS_RAPIDOCR = True
except ImportError:
    RapidOCR = None
    HAS_RAPIDOCR = False


class LocalOCRService:
    def __init__(self):
        self._engine = None

    def is_available(self) -> bool:
        return HAS_RAPIDOCR

    def _get_engine(self):
        if not HAS_RAPIDOCR:
            return None
        if self._engine is None:
            self._engine = RapidOCR()
        return self._engine

    def extract_text(self, image: Image.Image) -> Dict[str, Any]:
        """Runs local RapidOCR on a PIL Image. Returns extracted lines and parsed packaging cues."""
        if not HAS_RAPIDOCR:
            return {
                "available": False,
                "engine": "unavailable",
                "lines": [],
                "raw_text": "",
                "strengths": [],
                "batch_or_expiry": [],
                "error": "Local OCR engine (rapidocr-onnxruntime) is not installed.",
            }
        try:
            engine = self._get_engine()
            arr = np.array(image.convert("RGB"))
            result, _ = engine(arr)
            lines: List[str] = []
            if result:
                for item in result:
                    # RapidOCR item format: [bbox, text, confidence]
                    if len(item) >= 2 and str(item[1]).strip():
                        lines.append(str(item[1]).strip())

            raw_text = "\n".join(lines)
            # Extract strengths while distinguishing from batch/expiry/MRP numbers
            strengths = re.findall(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%)\b", raw_text, re.IGNORECASE)
            batch_exp = re.findall(
                r"\b(?:batch|b\.?\s*no|lot|mfg|exp|expiry|mrp)\s*[:.\-]?\s*[A-Z0-9/\-]{3,16}\b",
                raw_text,
                re.IGNORECASE,
            )

            return {
                "available": True,
                "engine": "RapidOCR (ONNX)",
                "lines": lines,
                "raw_text": raw_text,
                "strengths": list(dict.fromkeys(strengths)),
                "batch_or_expiry": list(dict.fromkeys(batch_exp)),
                "error": None,
            }
        except Exception as e:
            logger.error(f"Local OCR failed: {e}")
            return {
                "available": True,
                "engine": "RapidOCR (ONNX)",
                "lines": [],
                "raw_text": "",
                "strengths": [],
                "batch_or_expiry": [],
                "error": str(e),
            }


local_ocr_service = LocalOCRService()
