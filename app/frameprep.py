"""A4 Frame Preparation: quality metrics (PR-04). Redaction and candidate shells come next."""
import cv2
import numpy as np


def quality(image_bytes):
    """Return blur and exposure scores for one frame, or None if the bytes are not an image.

    blur:     variance of the Laplacian on the grayscale image; lower means blurrier.
    clipped:  share of pixels that are near-black (<= 5) or near-white (>= 250); higher means worse exposure.
    """
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    blur = float(cv2.Laplacian(img, cv2.CV_64F).var())
    clipped = float(np.mean((img <= 5) | (img >= 250)))
    return {"blur": round(blur, 1), "clipped": round(clipped, 4), "mean": round(float(img.mean()), 1)}
