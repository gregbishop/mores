"""Re-edit a completed Autopilot report from kept history, preserving prior reports."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import autopilot_stories, worldui


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,100}', args.job):
        parser.error('Use the saved job ID')
    directory = Path('reports/autopilot')/args.job
    plan = json.loads((directory/'plan.json').read_text())
    progress = json.loads((directory/'status.json').read_text())
    if progress['status'] != 'complete':
        parser.error('Wait for the existing pipeline to complete')
    report = autopilot_stories.build_report(plan['job_id'], **plan['stories'])
    history = directory/'previous-reports'/datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    history.mkdir(parents=True)
    for name in ('report.json', 'report.md'):
        shutil.copy2(directory/name, history/name)
    worldui._write_json(directory/'report.json', report)
    temporary = directory/'.report.md.tmp'
    temporary.write_text(autopilot_stories.markdown(report))
    temporary.replace(directory/'report.md')
    print(f"Updated {len(report['candidates'])} story candidates from verified history; prior reports preserved.")


if __name__ == '__main__':
    main()
