from playwright.sync_api import sync_playwright
import requests
import json

PERSISTED_REVIEWS_HASH = "d389bc70c27f09c00b663705f0112254e8a7c75cde1cfd30e63a2d98c1080c87"

def fetch_all_reviews(imdb_url):
    imdb_id = imdb_url.split("/title/")[1].split("/")[0]

    print(f"\n🔎 Scraping reviews for {imdb_id}...\n")

    # 1. Launch headless browser only to obtain cookies
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()

        page = context.new_page()
        page.goto(imdb_url, wait_until="networkidle")

        print("📥 Extracting cookies from browser session...")

        cookies = context.cookies()
        cookie_header = "; ".join(
            f"{c.get('name')}={c.get('value')}"
            for c in cookies
            if c.get("name") and c.get("value")
        )

        browser.close()

    # 2. GraphQL pagination
    graphql_url = "https://caching.graphql.imdb.com/"

    all_reviews = []
    cursor = None
    partial_counter = 1   # 🆕 new tracker

    while True:
        variables = {
            "const": imdb_id,
            "filter": {},
            "first": 25,
            "locale": "en-US",
            "sort": {"by": "HELPFULNESS_SCORE", "order": "DESC"}
        }

        if cursor:
            variables["after"] = cursor

        payload = {
            "operationName": "TitleReviewsRefine",
            "variables": variables,
            "extensions": {
                "persistedQuery": {
                    "sha256Hash": PERSISTED_REVIEWS_HASH,
                    "version": 1
                }
            }
        }

        headers = {
            "User-Agent": "Mozilla/5.0",
            "Content-Type": "application/json",
            "Origin": "https://www.imdb.com",
            "Referer": imdb_url,
            "x-imdb-client-name": "imdb-web-next",
            "x-imdb-client-routing": "AWSCLOUD_US",
            "Cookie": cookie_header
        }

        response = requests.post(graphql_url, headers=headers, json=payload)
        data = response.json()

        if "data" not in data:
            print("\n❌ IMDb error:")
            print(json.dumps(data, indent=2))
            break

        reviews_chunk = data["data"]["title"]["reviews"]["edges"]
        print(f"📄 Loaded {len(reviews_chunk)} more reviews...")

        for edge in reviews_chunk:
            node = edge["node"]
            raw_html = node["text"]["originalText"]["plaidHtml"]

            clean_text = (
                raw_html.replace("<br/>", "\n")
                .replace("&#39;", "'")
                .replace("&quot;", '"')
            )

            all_reviews.append({
                "rating": node.get("authorRating") or "",
                "author": node["author"]["username"]["text"],
                "date": node.get("submissionDate"),
                "title": node["summary"]["originalText"],
                "content": clean_text
            })

            # 🆕 SAVE EVERY 50 REVIEWS
            if len(all_reviews) % 50 == 0:
                partial_file = f"{imdb_id}_partial_{len(all_reviews)}.json"
                with open(partial_file, "w", encoding="utf-8") as pf:
                    json.dump(all_reviews, pf, indent=4, ensure_ascii=False)
                print(f"💾 Saved partial → {partial_file}")

        info = data["data"]["title"]["reviews"]["pageInfo"]
        if not info["hasNextPage"]:
            print("\n✅ No more pages.\n")
            break

        cursor = info["endCursor"]

    return imdb_id, all_reviews


def main():
    print("\n🎬 IMDb FULL Review Scraper (Review-Only)")
    print("----------------------------------------")
    imdb_url = input("Enter IMDb reviews URL: ").strip()

    imdb_id, reviews = fetch_all_reviews(imdb_url)

    if not reviews:
        print("\n❌ Could not extract any reviews.\n")
        return

    # -------- SORTING (newest → oldest) --------
    from datetime import datetime

    reviews_with_date = [r for r in reviews if r.get("date")]

    reviews_with_date.sort(
        key=lambda r: datetime.strptime(r["date"], "%Y-%m-%d"),
        reverse=True
    )

    reviews = reviews_with_date + [r for r in reviews if not r.get("date")]
    # -------------------------------------------

    out_file = f"{imdb_id}_reviews.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(reviews, f, indent=4, ensure_ascii=False)

    print(f"\n✅ Saved {len(reviews)} reviews → {out_file}\n")


if __name__ == "__main__":
    main()
