"""The evidence tools still run (they are how the report's numbers are reproduced)."""
import subprocess
import sys


def test_evaluate_writes_the_e05_report(tmp_path):
    out = tmp_path / "e05.md"
    subprocess.run([sys.executable, "-m", "tools.evaluate", str(out)], check=True, capture_output=True, timeout=300)
    text = out.read_text()
    assert "## Per-field results" in text and "qwen3.5-4b-16k+p2" in text and "J02: TRUNCATED" in text
