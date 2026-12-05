"""Fault injection for image quality (A2 Section 8.5): blurred and over-exposed frames."""
import cv2
import numpy as np


def _decode(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def _encode(img):
    return cv2.imencode(".jpg", img)[1].tobytes()


def blur(data, sigma):
    return _encode(cv2.GaussianBlur(_decode(data), (0, 0), sigma))


def overexpose(data, gain):
    return _encode(cv2.convertScaleAbs(_decode(data), alpha=gain, beta=0))
