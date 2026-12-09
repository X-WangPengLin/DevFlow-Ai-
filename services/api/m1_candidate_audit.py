"""Command-line entry point for the M1 candidate audit."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from devflow_rag.m1_candidate_audit import admitted, export_reviewed, main  # noqa: E402


if __name__ == "__main__":
    main()
