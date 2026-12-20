"""voice a film manifest: each section in its own voice, in cut order.

    uv run python scripts/voice_film.py --film renders/run-3-myth-film/film.json \
        --out renders/run-3-myth-film/audio
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores import db  # noqa: E402
from mores.voice import sections_by_subjects, synthesize_sections  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--film", required=True, help="film.json manifest")
    parser.add_argument("--out", required=True)
    parser.add_argument("--dsn")
    args = parser.parse_args()

    manifest = json.loads(Path(args.film).read_text())
    conn = db.connect(db.resolve_dsn(args.dsn))
    try:
        sections = sections_by_subjects(
            conn, manifest["run_id"],
            [s["subject"] for s in manifest["sections"]],
        )
    finally:
        conn.close()
    voices = [s.get("voice") for s in manifest["sections"]]
    written = synthesize_sections(
        sections, Path(args.out), voices=voices,
        on_progress=lambda i, title, seconds, voice: print(
            f"  section {i + 1}  {seconds:5.1f}s  [{voice}]  {title}"
        ),
    )
    print(f"wrote {len(written)} wav file(s) to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
