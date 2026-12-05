"""Print blur and exposure scores for the dataset and degraded copies, so thresholds can be chosen by a person."""
from pathlib import Path

from app.frameprep import quality
from simulator.degrade import blur, overexpose

rows = []
for path in sorted(Path("dataset/images").glob("*.jpg")):
    data = path.read_bytes()
    rows.append((path.stem, "original", quality(data)))
    for sigma in (1, 2, 4):
        rows.append((path.stem, f"blur sigma={sigma}", quality(blur(data, sigma))))
    for gain in (2.0, 3.0):
        rows.append((path.stem, f"exposure x{gain}", quality(overexpose(data, gain))))

print(f"{'image':6} {'variant':16} {'blur':>8} {'clipped':>8} {'mean':>6}")
for image, variant, q in rows:
    print(f"{image:6} {variant:16} {q['blur']:8.1f} {q['clipped']:8.4f} {q['mean']:6.1f}")
