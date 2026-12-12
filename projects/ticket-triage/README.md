# Help desk ticket triage

A beginner-friendly Python tool that assigns example priorities to support tickets from a CSV file. This is an AI-assisted practice demonstration, not a completed client job. The sample tickets are fictional; actual organisations use their own policies.

Run from the repository root: `python3 projects/ticket-triage/triage.py projects/ticket-triage/sample_tickets.csv`

The expected priorities are Low, Medium, High and Critical. Each CSV row needs `ticket_id`, `summary`, `impact` and `urgency`; both numbers must be 1, 2 or 3. A 3/3 ticket is Critical; otherwise a combined score of 5 or more is High, 3 or 4 is Medium, and 2 is Low. Invalid inputs return an error without partial results. No network or external packages are used.
