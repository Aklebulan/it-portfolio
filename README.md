# Trent's practical IT portfolio

A starter portfolio for IT support, help desk, data entry and website support. The portfolio page and projects were created with AI assistance for practice. They are demonstrations, not completed client work, and do not claim independent authorship. Trent can learn from, test, adapt and extend them before describing his own contributions.

## What is inside

- `index.html`: mobile-friendly portfolio with interactive support-ticket triage and equipment inventory, a troubleshooting guide, and a fictional business landing page.
- `projects/asset-audit/`: a Python CSV inventory checker and fictional sample data.
- `projects/ticket-triage/`: a Python help-desk triage demonstration and fictional sample data.
- [`projects/steady-tasks/`](projects/steady-tasks/): a Python and SQLite to-do web app with task timing, deadlines, and [detailed code documentation](projects/steady-tasks/DOCUMENTATION.md). It runs locally, not on GitHub Pages.

The portfolio works without installing Python. The Python projects need Python 3 and use only its standard library. All data is fictional; avoid uploading private customer data.

## Try the Python projects

Run from the repository root:

```bash
python3 projects/asset-audit/asset_audit.py projects/asset-audit/sample_assets.csv
python3 projects/ticket-triage/triage.py projects/ticket-triage/sample_tickets.csv
```

The asset audit deliberately finds two issues in its sample data: a duplicate ID and an unsupported status. It exits 1 when issues are found, 2 for a file or format error, and 0 when no issues are found. Triage prints four suggested priorities. Priority rules are illustrative, not an actual organisation's policy.

## Put the portfolio on GitHub

1. Create a GitHub account if needed, then create a new public repository, for example `it-portfolio`. A public repository and GitHub Pages are visible to everyone.
2. Upload the contents of this folder, including `index.html`, `README.md`, and the `projects` folder. Do not upload a ZIP as the only file. Keep `index.html` at the top level of the repository.
3. Open the repository's **Settings → Pages**. Under **Build and deployment**, select **Deploy from a branch**; choose the default branch (usually `main`) and `/ (root)`, then save.
4. GitHub displays the address on the Pages settings screen after the site deploys. For a project repository, the usual format is `https://USERNAME.github.io/it-portfolio/`; substitute the actual username and repository name. A first deploy can take several minutes.
5. Section links can be made from that GitHub Pages address by appending `#network`, `#triage`, `#inventory`, or `#webdemo`. Test each link before sharing it.

## Short links

Paste a tested destination URL into Bitly to create a short link. Changing the destination of an existing Bitly link is available on some paid plans; check the plan before relying on this feature. The website itself can be updated in GitHub without changing its URL.

## Suggested practice

1. Run each program on the sample data and explain what the output means.
2. Change one sample row and rerun it to observe the difference.
3. Add a feature, document the change, and record exactly what Trent contributed.
4. Replace the fictional examples only with work he has permission to share, without sensitive details.
