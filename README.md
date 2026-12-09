# Horde AH Market

Price and demand tracker for the WoW Forever **PvP Horde Auction House** (house 113).

- **Collect (hourly):** `.github/workflows/collect.yml` runs `ah_collector.py` on GitHub Actions and stores one snapshot in `ah.db`.
- **Publish (daily, ~7:41am ET):** `.github/workflows/publish.yml` names newly seen items, saves a daily backup, runs `export_dashboard.py`, and deploys `site/` to GitHub Pages.
- **Database:** `ah.db` is too large for git, so it lives as gzipped assets on the [`db` release](../../releases/tag/db). `ci/db.sh` downloads and uploads it. The newest 3 hourly copies and 7 daily backups are kept.

## Secrets

Repository secrets `BLIZZ_ID` and `BLIZZ_SECRET` hold the Blizzard API client credentials.

## Run locally

```sh
GH_TOKEN=$(gh auth token) ci/db.sh download      # get the latest database
pip install -r requirements.txt
python3 export_dashboard.py site/data
python3 -m http.server --directory site          # open http://localhost:8000
```
