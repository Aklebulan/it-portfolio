#!/usr/bin/env python3
"""Assign sample support tickets a priority using transparent example rules."""
import argparse
import csv
from pathlib import Path
import sys

REQUIRED = {'ticket_id', 'summary', 'impact', 'urgency'}

def priority(impact, urgency):
    if impact not in (1, 2, 3) or urgency not in (1, 2, 3):
        raise ValueError('impact and urgency must be 1, 2 or 3')
    if impact == urgency == 3:
        return 'Critical'
    if impact + urgency >= 5:
        return 'High'
    if impact + urgency >= 3:
        return 'Medium'
    return 'Low'

def main():
    parser = argparse.ArgumentParser(description='Triage fictional support tickets')
    parser.add_argument('csv_file', type=Path)
    args = parser.parse_args()
    try:
        with args.csv_file.open(newline='', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            if not reader.fieldnames or not REQUIRED.issubset(reader.fieldnames):
                raise ValueError('CSV must contain ticket_id, summary, impact and urgency headers')
            tickets = []
            for line, row in enumerate(reader, start=2):
                try:
                    result = priority(int(row.get('impact') or ''), int(row.get('urgency') or ''))
                except ValueError as error:
                    raise ValueError(f'line {line}: impact and urgency must be 1, 2 or 3') from error
                ticket_id, summary = (row.get('ticket_id') or '').strip(), (row.get('summary') or '').strip()
                if not ticket_id or not summary:
                    raise ValueError(f'line {line}: ticket ID and summary are required')
                tickets.append((ticket_id, result, summary))
        for ticket_id, result, summary in tickets:
            print(f'{ticket_id} | {result} | {summary}')
        return 0
    except (OSError, UnicodeError, csv.Error, ValueError) as error:
        print(f'Unable to triage: {error}', file=sys.stderr)
        return 2

if __name__ == '__main__':
    sys.exit(main())
