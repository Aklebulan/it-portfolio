# Asset inventory audit

A beginner-friendly Python tool that summarises a CSV inventory and flags missing values, duplicate asset IDs and unsupported statuses. AI-assisted practice demonstration; not a completed client project. The supplied records are fictional.

Run from the repository root: `python3 projects/asset-audit/asset_audit.py projects/asset-audit/sample_assets.csv`

Expected: five assets, with a duplicate ID and an unrecognised status. Exit code 1 means audit issues were found, 2 means the file or format could not be read, and 0 means no issues were found. Required CSV columns: `asset_id`, `equipment`, `status`. Allowed statuses: `available`, `in use`, `needs repair` (case-insensitive). No network or external packages are used.
