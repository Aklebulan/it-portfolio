#!/usr/bin/env python3
"""Summarise a small CSV inventory. Uses Python's standard library only."""
import argparse
import csv
from collections import Counter
from pathlib import Path
import sys

REQUIRED = {'asset_id', 'equipment', 'status'}
VALID = {'available', 'in use', 'needs repair'}

def audit(path):
    with path.open(newline='', encoding='utf-8-sig') as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or not REQUIRED.issubset(reader.fieldnames):
            raise ValueError('CSV must contain asset_id, equipment and status headers')
        rows = list(reader)
    counts = Counter()
    issues = []
    seen = set()
    for line, row in enumerate(rows, start=2):
        asset_id = (row.get('asset_id') or '').strip()
        equipment = (row.get('equipment') or '').strip()
        status = (row.get('status') or '').strip().lower()
        if not asset_id or not equipment or not status:
            issues.append(f'Line {line}: missing required value')
        if asset_id and asset_id.casefold() in seen:
            issues.append(f'Line {line}: duplicate asset ID {asset_id}')
        if asset_id:
            seen.add(asset_id.casefold())
        if status not in VALID:
            issues.append(f'Line {line}: unrecognised status {status or "(blank)"}')
        counts[status or '(blank)'] += 1
    print(f'Assets: {len(rows)}')
    print('Status summary:')
    for status, count in sorted(counts.items()):
        print(f'  {status}: {count}')
    print(f'Issues: {len(issues)}')
    for issue in issues:
        print(f'  - {issue}')
    return bool(issues)

def main():
    parser = argparse.ArgumentParser(description='Audit a CSV equipment list')
    parser.add_argument('csv_file', type=Path)
    args = parser.parse_args()
    try:
        return 1 if audit(args.csv_file) else 0
    except (OSError, UnicodeError, csv.Error, ValueError) as error:
        print(f'Unable to audit: {error}', file=sys.stderr)
        return 2

if __name__ == '__main__':
    sys.exit(main())
