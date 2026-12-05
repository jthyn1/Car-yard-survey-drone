"""E-04 evidence: run the quality gate and redaction on every dataset image and save the redacted copies.

Usage: python -m tools.redaction_report [output_dir]   (default: data/redaction_report)
"""
import sys
from pathlib import Path

import cv2

from app import frameprep

out = Path(sys.argv[1] if len(sys.argv) > 1 else "data/redaction_report")
out.mkdir(parents=True, exist_ok=True)
print(f"{'image':6} {'blur':>8} {'clipped':>8} {'usable':>7} {'faces':>6} {'plates':>7}")
for path in sorted(Path("dataset/images").glob("*.jpg")):
    img = cv2.imread(str(path))
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur, clipped = frameprep._scores(gray)
    usable = blur >= frameprep.BLUR_MIN and clipped <= frameprep.CLIPPED_MAX
    faces, plates = frameprep.detect(gray)
    cv2.imwrite(str(out / path.name), frameprep.obscure(img, faces + plates))
    print(f"{path.stem:6} {blur:8.1f} {clipped:8.4f} {str(usable):>7} {len(faces):6} {len(plates):7}")
