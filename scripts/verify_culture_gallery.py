"""Verify published culture images, their source workflows and every bundle hash."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import continuation, db, imagery


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', type=int, required=True)
    parser.add_argument('--publication', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    root = args.publication.resolve(strict=True)
    manifest = json.loads((root / 'manifest.json').read_text())
    assert manifest['generator'] == 'mores' and manifest['run']['id'] == args.run_id
    files = manifest['files']
    for relative, expected in files.items():
        path = root / relative
        assert not path.is_symlink() and path.is_file(), relative
        assert path.resolve().is_relative_to(root), relative
        with path.open('rb') as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == expected, relative
    gallery = (root / 'culture-images.md').read_text()
    links = re.findall(r'\[\[([^]|]+)(?:\|[^]]*)?\]\]', gallery)
    namespace = f"worlds/{manifest['world']}/generated/{args.run_id}/{root.name}/"
    for link in links:
        assert link.startswith(namespace), link
        relative = link.removeprefix(namespace)
        assert relative in files or relative + '.md' in files, link
    with db.connect(db.resolve_dsn()) as conn:
        continuation.prepare_reads(conn, args.run_id)
        conn.commit()
        conn.execute('set transaction read only')
        roots = [r[0] for r in conn.execute('select id from settlement where run_id=%s '
            'and parent_id is null order by id', (args.run_id,)).fetchall()]
        profiles = dict(conn.execute("select subject,detail from flavor_text where run_id=%s "
            "and kind='material_profile'", (args.run_id,)).fetchall())
        images = dict(conn.execute("select subject,detail from flavor_text where run_id=%s "
            "and kind='image' and subject like 'culture-image:%%'", (args.run_id,)).fetchall())
        names = dict(conn.execute("select subject,text from flavor_text where run_id=%s "
            "and kind='line_name'", (args.run_id,)).fetchall())
    assert len(images) == len(roots) * len(imagery.KINDS)
    checked = []
    for line in roots:
        profile = profiles[f'material:{line}']
        profile_sha = imagery.digest(json.dumps(profile, sort_keys=True).encode())
        line_page = (root / 'lines' / f'line-{line}.md').read_text()
        assert names[f'line:{line}'] in gallery
        for kind in imagery.KINDS:
            detail = images[f'culture-image:{line}:{kind}']
            asset = imagery.verify_asset(detail)
            assert detail['material_profile_sha'] == profile_sha
            assert detail['portrait_year'] == profile['portrait_year']
            graph = json.loads(Path(detail['workflow']).read_text())
            assert imagery.digest(json.dumps(graph, sort_keys=True).encode()) == detail['workflow_sha']
            job = json.loads(Path(detail['workflow']).with_suffix('.job.json').read_text())
            assert job['workflow_sha'] == detail['workflow_sha'] and job['prompt_id']
            relative = 'assets/' + asset.name
            assert files[relative] == detail['sha256']
            assert namespace + relative in gallery and namespace + relative in line_page
            assert f"year {detail['portrait_year']}" in line_page
            checked.append({'line': line, 'kind': kind, 'asset': relative,
                            'sha256': detail['sha256'], 'source_run_id': detail['source_run_id'],
                            'portrait_year': detail['portrait_year']})
    assert len(links) == len(roots) + len(checked)
    result = {'run_id': args.run_id, 'publication': str(root), 'manifest_files_verified': len(files),
              'founding_lines': len(roots), 'gallery_links_verified': len(links),
              'images_verified': checked, 'errors': []}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + '\n')
    print(f'Run {args.run_id}: {len(files)} bundle hashes, {len(checked)} images and '
          f'{len(links)} gallery links verified.')


if __name__ == '__main__':
    main()
