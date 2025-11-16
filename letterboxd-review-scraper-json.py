#!/usr/bin/env python3
# ------------------------------------------------------------
# Letterboxd Review Scraper v3.3  (JSON-output branch)
# ------------------------------------------------------------
# Only IO changed: partial autosaves -> JSON arrays
# Final merge will also write JSON (handled in later parts)
# ------------------------------------------------------------

import os, re, sys, time, random, unicodedata, asyncio, json, tempfile, shutil
import pandas as pd, requests, langid
from bs4 import BeautifulSoup
from datetime import datetime
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed
from deep_translator import GoogleTranslator, MyMemoryTranslator
from googletrans import Translator
from langdetect import detect, DetectorFactory

# Fix randomness in language detection for consistent results
DetectorFactory.seed = 0

# ------------------------------------------------------------
# Configuration Constants
# ------------------------------------------------------------
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
AUTOSAVE_INTERVAL, DEFAULT_THREADS, DEFAULT_DELAY, MAX_PAGES = 5, 8, 1.5, 1000
FOOTER_SNIPPET = "Letterboxd is an independent service created by a small team"

# Mapping ISO codes to readable language names
LANGUAGE_NAMES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German",
    "it": "Italian", "pt": "Portuguese", "ja": "Japanese", "ko": "Korean",
    "zh-cn": "Chinese (Simplified)", "zh-tw": "Chinese (Traditional)",
    "ru": "Russian", "ar": "Arabic", "hi": "Hindi", "tr": "Turkish",
    "nl": "Dutch", "sv": "Swedish", "pl": "Polish", "bn": "Bengali",
    "ro": "Romanian", "ca": "Catalan", "cy": "Welsh", "da": "Danish",
    "fi": "Finnish", "no": "Norwegian", "el": "Greek", "he": "Hebrew",
    "id": "Indonesian", "th": "Thai", "vi": "Vietnamese", "uk": "Ukrainian",
    "cs": "Czech", "sk": "Slovak", "hu": "Hungarian", "sr": "Serbian",
    "hr": "Croatian", "bg": "Bulgarian", "lt": "Lithuanian", "lv": "Latvian",
    "et": "Estonian", "unknown": "Unknown",
}

# ------------------------------------------------------------
# Utility Functions (kept the same, casual comments)
# ------------------------------------------------------------

def normalize_stylized_text(text):
    """Normalize stylized unicode characters back to plain-ish text."""
    if not text:
        return text
    text = unicodedata.normalize("NFKD", text)
    plain = []
    for ch in text:
        try:
            name = unicodedata.name(ch)
            if any(k in name for k in ("MATHEMATICAL", "FULLWIDTH", "DOUBLE-STRUCK")):
                parts = name.split()
                last = parts[-1] if parts else ""
                if len(last) == 1 and last.isalpha():
                    plain.append(last.upper() if "CAPITAL" in name else last.lower())
                    continue
        except Exception:
            pass
        plain.append(ch)
    return re.sub(r"[\u200B-\u200F\uFEFF]", "", "".join(plain)).strip()


def sanitize_for_excel(text):
    """A tiny helper — keep original behavior for fields that used to be Excel-escaped."""
    if not text:
        return ""
    t = text.strip()
    if t.startswith(("=", "+", "-", "@")):
        t = "'" + t
    return t


def format_date(raw_date):
    """Convert common date-ish strings to ISO YYYY-MM-DD when possible."""
    if not raw_date or raw_date == "N/A":
        return "N/A"
    s = str(raw_date).strip()
    for fmt in ("%Y-%m-%d", "%d %b %Y"):
        try:
            return datetime.strptime(s.split("T")[0], fmt).strftime("%Y-%m-%d")
        except Exception:
            pass
    return s


def clean_review_prefix(text):
    """Strip the annoying 'X's review published on Letterboxd:' prefix if present."""
    if not text:
        return text
    t = unicodedata.normalize("NFKD", text)
    t = re.sub(r"[’`´ʹ]", "'", t).strip()
    return re.sub(r"^[^:]{2,50}['’]s review published on Letterboxd:\s*", "", t, flags=re.IGNORECASE).strip()


def detect_language(text: str) -> str:
    """Detect language with langdetect/langid + ASCII heuristics (unchanged)."""
    if not text or text.strip() == "":
        return "Unknown"
    if len(text.split()) <= 3 and not re.search(r"[a-zA-Z]{3,}", text):
        return "Unknown"
    if re.fullmatch(r"[\W_]+", text):
        return "Unknown"

    text = normalize_stylized_text(text)
    detected = "Unknown"

    try:
        code = detect(text[:1000])
        detected = LANGUAGE_NAMES.get(code.lower(), "Unknown")
    except Exception:
        pass

    if detected == "Unknown":
        try:
            code, _ = langid.classify(text)
            detected = LANGUAGE_NAMES.get(code.lower(), "Unknown")
        except Exception:
            pass

    if detected == "Unknown":
        if text.isascii() and re.search(
            r"\b(the|and|is|was|to|of|in|that|for|with|you|it|this|my|i|we|be)\b",
            text, re.I):
            detected = "English"

    if detected in ("Catalan", "Portuguese"):
        spanish_tokens = len(re.findall(
            r"\b(y|de|la|el|los|las|una|un|que|por|con|en|para|del|se|su|al)\b", text.lower()))
        english_tokens = len(re.findall(
            r"\b(the|and|is|was|to|of|in|that|for|with|you|it|this|my|i|we|be)\b", text.lower()))
        if spanish_tokens > english_tokens * 1.5:
            detected = "Spanish"

    return detected


def maybe_translate(text, target_lang="en"):
    """
    Attempt translation with fallbacks.
    Returns (detected_language, translated_text_or_empty).
    """
    if not text or not text.strip():
        return ("Unknown", "")

    cleaned = text.strip()
    try:
        src_code = detect(cleaned[:1000])
    except Exception:
        src_code = "unknown"

    if src_code in (None, "unknown"):
        try:
            src_code, _ = langid.classify(cleaned)
        except Exception:
            src_code = "unknown"

    lang_full = LANGUAGE_NAMES.get(src_code.lower(), "Unknown")

    contains_non_ascii = any(ord(ch) > 127 for ch in cleaned)
    likely_english = bool(re.search(r"\b(the|and|is|was|to|of|in|that|for|with|you|it)\b", cleaned, re.I))

    if src_code.lower().startswith("en") and likely_english and not contains_non_ascii:
        return ("English", cleaned)

    try:
        translated = robust_translate_multilang(cleaned, target_lang)
        if translated and translated.strip() and translated != cleaned:
            return (lang_full, translated)
    except Exception:
        pass

    try:
        gt = Translator()
        result = gt.translate(cleaned, dest=target_lang)
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
        tr = getattr(result, "text", str(result)).strip()
        if tr and tr != cleaned:
            return (lang_full, tr)
    except Exception:
        pass

    for trans in (MyMemoryTranslator, GoogleTranslator):
        try:
            tr = trans(source="auto", target=target_lang).translate(cleaned)
            if tr and tr != cleaned:
                return (lang_full, tr)
        except Exception:
            pass

    try:
        if src_code not in (None, "unknown"):
            tr = GoogleTranslator(source=src_code, target=target_lang).translate(cleaned)
            if tr and tr != cleaned:
                return (lang_full, tr)
    except Exception:
        pass

    return (lang_full, "")


# ------------------------------------------------------------
# Scraping and Parsing helpers (same as before)
# ------------------------------------------------------------

def fetch_full_text(url, session, referer=None, retries=3, timeout=15, fallback_url=None):
    """Fetch the complete review text by visiting its individual page."""
    if not url or url == "N/A":
        return None

    def extract(soup):
        sels = ["div.js-review-body", "div.body-text", "div.review-body",
                "div.prose", "section.review-body", "div.truncate"]
        txts = []
        for sel in sels:
            for node in soup.select(sel):
                for br in node.find_all("br"):
                    br.replace_with("\n")
                t = node.get_text(" ", strip=True)
                if t and FOOTER_SNIPPET not in t:
                    txts.append(t)
        if not txts:
            meta = soup.find("meta", attrs={"property": "og:description"})
            if meta and meta.get("content"):
                txts.append(meta["content"].strip())
        return clean_review_prefix(max(txts, key=len).strip()) if txts else ""

    for _ in range(retries):
        try:
            r = session.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                t = extract(soup)
                if t:
                    return t
        except Exception:
            time.sleep(random.uniform(0.5, 1.5))

    if fallback_url and fallback_url != url:
        try:
            r = session.get(fallback_url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                t = extract(soup)
                if t:
                    return t
        except Exception:
            pass
    return None


def parse_reviews_from_soup(soup, base_url, session, film_slug):
    """Parse reviews from a given Letterboxd review list page."""
    reviews = []
    for li in soup.select("div.listitem"):
        art = li.select_one("article.production-viewing")
        if not art:
            continue

        # Extract user and metadata
        avatar = art.select_one("a.avatar")
        profile = urljoin(base_url, avatar["href"]) if avatar and avatar.has_attr("href") else "N/A"
        uid = profile.strip("/").split("/")[-1] if profile != "N/A" else "N/A"

        # Rating and timestamps
        rating_tag = art.select_one("span.rating")
        rating = float(rating_tag.get_text(strip=True).count("★")) if rating_tag else 0.0
        time_tag = art.select_one("time.timestamp, time")
        logged = format_date(time_tag["datetime"]) if time_tag and time_tag.has_attr("datetime") else "N/A"

        # Extract short text preview
        node = art.select_one("div.js-review-body,div.body-text,div.review-body,div.truncate")
        text = ""
        if node:
            for br in node.find_all("br"):
                br.replace_with("\n")
            text = node.get_text(" ", strip=True)
        if not text:
            meta = art.find("meta", attrs={"property": "og:description"})
            if meta and meta.get("content"):
                text = meta["content"].strip()
        text = clean_review_prefix(text) if text else "N/A"

        # Likes count
        like = art.select_one("p.like-link-target")
        likes = like["data-count"] if like and like.has_attr("data-count") else "0"

        # Review URL
        link = art.select_one("a.review-link,a.has-icon,a.reveal-review")
        review_url = urljoin(base_url, link["href"]) if link and link.has_attr("href") else f"{base_url}/{uid}/film/{film_slug}/"

        # Append structured review data
        reviews.append({
            "user_id": uid,
            "profile": profile,
            "rating": rating,
            "logged_watch_date": logged,
            "review_added_date": "N/A",
            "likes": likes,
            "original_review": sanitize_for_excel(text),
            "review_en": "",
            "letterboxd_review_url": review_url
        })
    return reviews


def get_next_page_url(soup, base_url):
    """Find 'next page' link in pagination."""
    a = soup.select_one("a.next")
    return urljoin(base_url, a["href"]) if a and a.has_attr("href") else None


# ------------------------------------------------------------
# scrape_direction (start) — with JSON autosave logic
# ------------------------------------------------------------
def _atomic_write_json(path, data):
    """Write JSON atomically: write to temp file then rename."""
    dirn = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix="tmp_json_", dir=dirn, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        # move into place
        shutil.move(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        raise


def scrape_direction(film_slug, sort_order, threads, delay, translate, target_lang):
    """
    Scrape reviews for a film sorted by a given direction ('added-earliest' or 'added-latest').
    Only IO changed: partial autosaves are JSON arrays saved to disk.
    """
    base = "https://letterboxd.com"
    s = requests.Session()
    s.headers.update(HEADERS)

    url = f"{base}/film/{film_slug}/reviews/by/{sort_order}/"
    # sanitize slug for safe file naming
    safe_slug = re.sub(r'[^a-zA-Z0-9_-]', '_', film_slug)
    # partials are now JSON arrays (not CSV). we'll append to them by reading-extending-writing.
    tmp = f"{safe_slug}_{sort_order}_partial.json"
    all_reviews = []
    page = 1

    # Attempt to extract film metadata (title, year, director)
    film_title, year, director = film_slug.replace("-", " ").title(), "N/A", "N/A"
    try:
        film_page = s.get(f"{base}/film/{film_slug}/", timeout=15)
        if film_page.status_code == 200:
            soup_title = BeautifulSoup(film_page.text, "html.parser")
            title_tag = soup_title.select_one("h1.headline-1 span[itemprop='name']")
            if title_tag:
                film_title = title_tag.get_text(strip=True)
            page_text = soup_title.get_text(" ", strip=True)
            m = re.search(r"\b(19|20)\d{2}\b", page_text)
            if m:
                year = m.group(0)
            director_link = soup_title.find("a", href=re.compile(r"/director/"))
            if director_link:
                director = director_link.get_text(strip=True)
    except Exception:
        pass

    print(f"\n[▶] Scraping direction: {sort_order} for film: {film_title} ({year}) by {director}")

    # Loop through paginated pages
    while url and page <= MAX_PAGES:
        print(f"  ↳ Fetching page {page}: {url}")
        try:
            r = s.get(url, timeout=20)
            r.raise_for_status()
        except Exception as e:
            print(f"  [!] Page {page} failed: {e}")
            time.sleep(delay * 2)
            continue

        soup = BeautifulSoup(r.text, "html.parser")
        reviews = parse_reviews_from_soup(soup, base, s, film_slug)
        if not reviews:
            break

        # Expand truncated reviews
        for rv in reviews:
            rv.update({"film_title": film_title, "director": director, "year": year})
            expanded = fetch_full_text(rv.get("letterboxd_review_url"), s, fallback_url=rv.get("letterboxd_review_url"))
            if expanded and len(expanded) > len(rv["original_review"]) and FOOTER_SNIPPET not in expanded:
                rv["original_review"] = sanitize_for_excel(expanded)
            time.sleep(random.uniform(0.05, 0.18))

        # Process reviews (detect + translate) using threads
        def process(r):
            text = normalize_stylized_text(r["original_review"])
            if not text or FOOTER_SNIPPET in text:
                r["original_review"] = "N/A"
                r["original_review_language"] = "Unknown"
                r["review_en"] = ""
                return r
            lang = detect_language(text)
            r["original_review_language"] = lang
            if translate and (lang != "English" or any(ord(ch) > 127 for ch in text)):
                _, tr = maybe_translate(text, target_lang)
                r["review_en"] = tr or text
            else:
                r["review_en"] = text
            r["original_review"] = sanitize_for_excel(text)
            return r

        with ThreadPoolExecutor(max_workers=threads) as ex:
            for f in as_completed([ex.submit(process, r) for r in reviews]):
                try:
                    all_reviews.append(f.result())
                except Exception:
                    pass

        # ------------------------
        # Autosave intermediate results (JSON)
        # ------------------------
        if page % AUTOSAVE_INTERVAL == 0 and all_reviews:
            # If partial exists, load it and extend; else create new list.
            try:
                if os.path.exists(tmp):
                    try:
                        with open(tmp, "r", encoding="utf-8") as fh:
                            existing = json.load(fh)
                            if not isinstance(existing, list):
                                existing = []
                    except Exception:
                        existing = []
                else:
                    existing = []

                # append new entries (they are dict-like already)
                existing.extend(all_reviews)

                # atomic write back
                _atomic_write_json(tmp, existing)
                print(f"  💾 Autosaved {len(existing)} reviews to {tmp}")
            except Exception as e:
                print(f"  [!] Autosave failed: {e}")

            # clear in-memory buffer (we wrote to disk)
            all_reviews.clear()

        # next page handling continues in PART 2/4...
        # find next page
        next_url = get_next_page_url(soup, base)
        if not next_url:
            break
        url = next_url
        page += 1
        time.sleep(delay + random.uniform(0.3, 0.8))

    # ------------------------
    # Final append for this direction (JSON)
    # ------------------------
    if all_reviews:
        try:
            if os.path.exists(tmp):
                try:
                    with open(tmp, "r", encoding="utf-8") as fh:
                        existing = json.load(fh)
                        if not isinstance(existing, list):
                            existing = []
                except Exception:
                    existing = []
            else:
                existing = []

            existing.extend(all_reviews)

            _atomic_write_json(tmp, existing)
            print(f"  💾 Final append: {len(all_reviews)} reviews added → {tmp}")
        except Exception as e:
            print(f"  [!] Final append failed: {e}")

    print(f"  ✅ Finished scraping {sort_order}")
    return tmp


# ------------------------------------------------------------
# Merge JSON partials into one pretty JSON file
# ------------------------------------------------------------
def merge_reviews(f1, f2, out_json):
    """Merge two partial JSON arrays into a final cleaned JSON array."""
    print("\n[📄] Merging results...")

    # Load partial 1
    try:
        with open(f1, "r", encoding="utf-8") as fh:
            a = json.load(fh)
            if not isinstance(a, list):
                a = []
    except Exception:
        a = []

    # Load partial 2
    try:
        with open(f2, "r", encoding="utf-8") as fh:
            b = json.load(fh)
            if not isinstance(b, list):
                b = []
    except Exception:
        b = []

    combined = a + b

    # Drop blanks and footer junk
    cleaned = []
    for r in combined:
        try:
            text = str(r.get("original_review", "")).strip()
            if not text:
                continue
            if FOOTER_SNIPPET in text:
                continue
            cleaned.append(r)
        except Exception:
            pass

    # Deduplicate by user_id + URL
    seen = set()
    unique = []
    for r in cleaned:
        key = (r.get("user_id"), r.get("letterboxd_review_url"))
        if key not in seen:
            seen.add(key)
            unique.append(r)

    # Sort by logged_watch_date descending
    def parse_date(d):
        try:
            return datetime.strptime(d, "%Y-%m-%d")
        except Exception:
            return datetime.min

    unique.sort(key=lambda r: parse_date(r.get("logged_watch_date", "0001-01-01")),
                reverse=True)

    # Save pretty JSON output
    try:
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(unique, fh, ensure_ascii=False, indent=2)
        print(f"[✅] Final merged JSON saved → {out_json} ({len(unique)} reviews).")
    except Exception as e:
        print(f"[!] Failed to save final JSON: {e}")
        # ------------------------------------------------------------
# Multi-language translation helper (unchanged)
# ------------------------------------------------------------
def robust_translate_multilang(text: str, target_lang: str = "en") -> str:
    """Detect and translate multilingual text, preserving English segments."""
    import re
    from langdetect import detect
    from deep_translator import GoogleTranslator

    if not text or text.strip() == "":
        return ""

    parts = re.split(r"(?<=[.!?])\s+|\n{2,}", text)
    translated_parts = []

    for part in parts:
        part = part.strip()
        if not part:
            continue
        try:
            lang = detect(part)
        except Exception:
            lang = "unknown"

        # if it's already English-ish → preserve
        if lang.lower().startswith(target_lang) or lang == "en":
            translated_parts.append(part)
            continue

        # try translating
        try:
            tr = GoogleTranslator(source="auto", target=target_lang).translate(part)
            translated_parts.append(tr)
        except Exception:
            translated_parts.append(part)

    return " ".join(translated_parts)


# ------------------------------------------------------------
# Main Execution (updated for JSON output)
# ------------------------------------------------------------
if __name__ == "__main__":
    start_time = time.time()

    if len(sys.argv) < 2:
        print("""
Usage:
  python letterboxd_review_scraper.py <film-slug> 
     [--threads N] [--delay N] [--translate] 
     [--target-lang en] [--keep-partials]
""")
        sys.exit(1)

    # CLI args
    film = sys.argv[1].strip()
    threads = DEFAULT_THREADS
    delay = DEFAULT_DELAY
    translate = "--translate" in sys.argv
    keep_partials = "--keep-partials" in sys.argv
    target_lang = "en"

    lang_display = LANGUAGE_NAMES.get(target_lang.lower(), target_lang)

    # parse threads, delay, target-lang
    for i, arg in enumerate(sys.argv):
        if arg == "--threads" and i + 1 < len(sys.argv):
            try:
                threads = int(sys.argv[i + 1])
            except ValueError:
                print("⚠ Invalid threads value, using default.")
                threads = DEFAULT_THREADS

            max_threads = os.cpu_count() or DEFAULT_THREADS
            if threads > max_threads:
                print(f"⚙️  Capping threads to {max_threads}.")
                threads = max_threads

        elif arg == "--delay" and i + 1 < len(sys.argv):
            try:
                delay = float(sys.argv[i + 1])
            except ValueError:
                print("⚠ Invalid delay value, using default.")
                delay = DEFAULT_DELAY

        elif arg == "--target-lang" and i + 1 < len(sys.argv):
            target_lang = sys.argv[i + 1]
            lang_display = LANGUAGE_NAMES.get(target_lang.lower(), target_lang)

    # Fetch film metadata for banner
    display_title, display_year, display_director = (
        film.replace("-", " ").title(), "N/A", "N/A"
    )
    try:
        meta_sess = requests.Session()
        meta_sess.headers.update(HEADERS)
        film_page = meta_sess.get(f"https://letterboxd.com/film/{film}/", timeout=10)
        if film_page.status_code == 200:
            soup_meta = BeautifulSoup(film_page.text, "html.parser")
            t_tag = soup_meta.select_one("h1.headline-1 span[itemprop='name']")
            if t_tag:
                display_title = t_tag.get_text(strip=True)

            p_text = soup_meta.get_text(" ", strip=True)
            m = re.search(r"\b(19|20)\d{2}\b", p_text)
            if m:
                display_year = m.group(0)

            d_tag = soup_meta.find("a", href=re.compile(r"/director/"))
            if d_tag:
                display_director = d_tag.get_text(strip=True)
    except Exception:
        pass

    # Banner
    print(f"""
    ──────────────────────────────────────────────
    🎞️  Film: {display_title} ({display_year}) by {display_director}
    🌐 Target language: {lang_display}
    🧠 Translate: {'Yes' if translate else 'No'}
    ⚙️  Threads: {threads}
    ⏱️  Base delay: {delay:.2f}s
    🗂️  Keep partials: {'Yes' if keep_partials else 'No (will delete partials)'}
    ──────────────────────────────────────────────
    """)

    # Scrape earliest → partial.json
    earliest_file = scrape_direction(
        film, "added-earliest", threads, delay, translate, target_lang
    )

    # Scrape latest → partial.json
    latest_file = scrape_direction(
        film, "added-latest", threads, delay, translate, target_lang
    )

    # Final merged output filename (now JSON, not CSV)
    safe_film = re.sub(r'[^a-zA-Z0-9_-]', '_', film)
    merged_name = f"{safe_film}_reviews.json"

    # Merge JSON partials
    merge_reviews(earliest_file, latest_file, merged_name)

    # Cleanup partials if user didn't request to keep them
    if not keep_partials:
        for f in (earliest_file, latest_file):
            try:
                if os.path.exists(f):
                    os.remove(f)
                    print(f"🧹 Deleted partial file: {f}")
            except Exception:
                pass
    else:
        print("📁 Partial JSON files have been kept.")

    print(f"""
🎬 All done! Final merged JSON saved as: {merged_name}
⏱️ Total runtime: {time.time() - start_time:.2f}s
──────────────────────────────────────────────
""")

