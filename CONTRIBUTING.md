# Contributing

This page tells you how to get a bug fixed or a change merged into ARAGON.

- **Report bugs** with the bug report issue template. Include the exact command and the full error.
- **Keep pull requests small**, one change each. Run `python3 painel/test_painel.py` and `python3 scripts/test_scrape.py` before you open the PR.
- **Keep it dependency-free.** The panel uses the Python standard library only, so do not add pip dependencies.
- **Send engine changes upstream.** Changes to the engine itself belong in
  [gosom/google-maps-scraper](https://github.com/gosom/google-maps-scraper).
- **Never commit scrape output.** CSV and result files are git-ignored because they hold personal data.
- **Turn on the privacy check** once per clone: `git config core.hooksPath .githooks`. It blocks commits and
  pushes that carry phone numbers, e-mails or chat IDs from your own `painel/dados/`, and `.env` secrets.
  Use fictitious numbers in tests.
