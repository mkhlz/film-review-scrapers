# Film Review Scrapers

Python scripts for collecting user film reviews from Letterboxd and IMDb into structured JSON files, plus a utility to batch-convert CSV files to JSON.

## Repository Contents

| File | Description |
| :--- | :--- |
| `letterboxd-review-scraper-json.py` | Scrapes Letterboxd reviews across earliest and latest sort orders, expands truncated reviews, detects languages, optionally translates reviews, and merges deduplicated results into JSON. |
| `imdb-review-scraper.py` | Uses headless Chromium via Playwright for session cookies and paginates IMDb's GraphQL reviews endpoint to export reviews to JSON. |
| `json_converter.py` | Batch-converts all `.csv` files in the current working directory into `.json` files. |

## Requirements

Install the Python packages used across the scripts:

```bash
pip install requests beautifulsoup4 pandas langdetect langid deep-translator googletrans playwright
```

For `imdb-review-scraper.py`, install Playwright's Chromium browser binary:

```bash
playwright install chromium
```

## Usage

### 1. Letterboxd Review Scraper

Run `letterboxd-review-scraper-json.py` with a Letterboxd film slug (the segment after `/film/` in the film URL):

```bash
python letterboxd-review-scraper-json.py <film-slug> [options]
```

**Options:**

- `--threads N` - Number of worker threads for language detection and translation (default: `8`, capped to `os.cpu_count()`).
- `--delay N` - Base delay in seconds between paginated requests (default: `1.5`).
- `--translate` - Translate non-English reviews into the target language.
- `--target-lang CODE` - Target ISO language code when `--translate` is enabled (default: `en`).
- `--keep-partials` - Keep intermediate `added-earliest` and `added-latest` partial JSON files instead of deleting them after merging.

**Example:**

```bash
python letterboxd-review-scraper-json.py parasite-2019 --threads 4 --delay 2 --translate --target-lang en
```

**Output:**

- Final merged and deduplicated file: `<film-slug>_reviews.json` (sorted by `logged_watch_date` descending).
- Periodic autosaves every 5 pages: `<film-slug>_added-earliest_partial.json` and `<film-slug>_added-latest_partial.json` (removed on completion unless `--keep-partials` is passed).
- Fields per review: `user_id`, `profile`, `rating`, `logged_watch_date`, `review_added_date`, `likes`, `original_review`, `review_en`, `letterboxd_review_url`, `film_title`, `director`, `year`, `original_review_language`.

### 2. IMDb Review Scraper

Run `imdb-review-scraper.py` and enter a full IMDb title reviews URL when prompted (for example, `https://www.imdb.com/title/tt0111161/reviews/`):

```bash
python imdb-review-scraper.py
```

**Behavior and Output:**

- Opens the URL in headless Chromium to capture session cookies, then fetches reviews 25 at a time from IMDb's GraphQL API sorted by helpfulness.
- Saves partial snapshots every 50 reviews (`<imdb_id>_partial_<count>.json`).
- Sorts collected reviews from newest to oldest by submission date and writes `<imdb_id>_reviews.json`.
- Fields per review: `rating`, `author`, `date`, `title`, `content`.

### 3. CSV to JSON Converter

Run `json_converter.py` in a directory containing `.csv` files to convert each file into a `.json` array of objects:

```bash
python json_converter.py
```

Each `<name>.csv` (read as `utf-8-sig` with empty values filled as `""`) is written to `<name>.json`.

## License

Licensed under the [GNU General Public License v3.0 (GPL-3.0)](LICENSE).
