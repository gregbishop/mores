"""Apply a saved, hash-guarded review of newly generated material descriptions."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import db
from mores.flavor import FlavorStore, MATERIAL_SCHEMA


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', type=int, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--review', type=Path, help='apply a saved review')
    mode.add_argument('--prepare', type=Path, help='write a new editable review without changing profiles')
    args = parser.parse_args()
    with db.connect(db.resolve_dsn()) as conn:
        if args.prepare:
            conn.execute('set transaction read only')
            rows = conn.execute("select subject,detail from flavor_text where run_id=%s "
                "and kind='material_profile' order by subject", (args.run_id,)).fetchall()
            review = {'reason': 'State why these visual descriptions need revision', 'profiles': {}}
            for subject, detail in rows:
                if not set(MATERIAL_SCHEMA['required']) <= detail.keys():
                    continue
                review['profiles'][subject] = {
                    'expected_sha': hashlib.sha256(json.dumps(detail, sort_keys=True).encode()).hexdigest(),
                    'updates': {key: detail[key] for key in MATERIAL_SCHEMA['required']},
                }
            if not review['profiles']:
                raise SystemExit('No complete material profiles exist for this run.')
            args.prepare.parent.mkdir(parents=True, exist_ok=True)
            with args.prepare.open('x') as stream:
                stream.write(json.dumps(review, indent=2, ensure_ascii=False) + '\n')
            print(f'Prepared {len(review["profiles"])} profiles for review; no profiles changed.')
            return
        review = json.loads(args.review.read_text())
        count = FlavorStore(conn).review_materials(args.run_id, review)
    print(f'Reviewed {count} profiles; original fields and model provenance retained.')


if __name__ == '__main__':
    main()
