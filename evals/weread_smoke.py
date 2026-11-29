"""Opt-in, read-only WeRead check. Results contain only counts and field names."""

import argparse
import json

from backend.app.providers import ProviderError, WeRead
from backend.app.settings import Settings
from backend.app.store import DataStore


def check(adapter, *, prefer_reviews=False, verify_overview=False, public_title=None):
    count = 15 if prefer_reviews else 1
    overview = adapter.call("/user/notebooks", count=count)
    entries = overview["books"]
    report = {"status": "ok", "skill_version": adapter.skill_version,
              "notebook_page_entries": len(entries), "notebook_cursor_verified": None,
              "review_cursor_verified": None, "source_book_sample_count": int(bool(entries))}
    if verify_overview:
        report["notebook_overview_count"] = sum(1 for _ in adapter.notebook_entries(count=20))
        report["notebook_reported_total"] = overview.get("totalBookCount")
    if public_title:
        books = adapter.search_public_books(public_title)
        report["public_catalog_count"] = len(books)
        report["public_snippets"] = sum(len(book.get("excerpts", [])) for book in books)
        report["public_snippets_are_unverified"] = all(
            item.get("alignment_status") == "snippet_only"
            for book in books for item in book.get("excerpts", [])
        ) if report["public_snippets"] else None
    if not entries:
        return report
    entry = max(entries, key=lambda item: int(item.get("reviewCount") or 0)) if prefer_reviews else entries[0]
    book_id = str(entry["bookId"])
    if overview.get("hasMore") in (1, "1"):
        page = adapter.call("/user/notebooks", count=1, lastSort=entries[-1]["sort"])
        report["notebook_cursor_verified"] = bool(page["books"] and
                                                 page["books"][0]["bookId"] not in {item["bookId"] for item in entries})
    bookmarks = adapter.call("/book/bookmarklist", bookId=book_id)
    reviews = adapter.call("/review/list/mine", bookid=book_id, count=1 if prefer_reviews else 2)
    report.update(bookmark_fields=sorted(bookmarks), review_fields=sorted(reviews),
                  highlight_count=len(bookmarks["updated"]), review_page_count=len(reviews["reviews"]))
    if reviews.get("hasMore") in (1, "1"):
        page = adapter.call("/review/list/mine", bookid=book_id,
                            count=1 if prefer_reviews else 2, synckey=reviews["synckey"])
        first = {item["review"]["reviewId"] for item in reviews["reviews"]}
        later = {item["review"]["reviewId"] for item in page["reviews"]}
        report["review_cursor_verified"] = bool(later and not first.intersection(later))
    if prefer_reviews:
        complete = adapter.review_items(book_id, count=1)
        total = adapter._count(reviews.get("totalCount"))
        report.update(review_unique_count=len(complete), review_reported_total=total,
                      review_complete=len(complete) == total if total is not None else None)

    records = [
        adapter.record(item, "highlight", "bookmarkId", "markText", None, book_id)
        for item in bookmarks["updated"][:2] if item.get("markText")
    ] + [
        adapter.record(item, "note", "reviewId", "content", item.get("chapterName"), book_id)
        for wrapper in reviews["reviews"] if (item := wrapper.get("review")) and item.get("content")
    ]
    store = DataStore("sqlite://")
    try:
        store.initialize()
        book = store.ensure_source_book("smoke", "weread", book_id, "Private fixture", "")
        for record in records:
            record["book_id"] = book["id"]
        if records:
            report["created_on_first_import"] = store.import_annotations("smoke", "weread", records)["created"]
            report["unchanged_on_second_import"] = store.import_annotations("smoke", "weread", records)["unchanged"]
    finally:
        store.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefer-reviews", action="store_true")
    parser.add_argument("--verify-overview", action="store_true")
    parser.add_argument("--public-title")
    options = parser.parse_args()
    token = Settings.from_env().weread_api_key
    if not token:
        print(json.dumps({"status": "not_configured"}))
        return 2
    try:
        report = check(WeRead(token), prefer_reviews=options.prefer_reviews,
                       verify_overview=options.verify_overview, public_title=options.public_title)
    except ProviderError as error:
        print(json.dumps({"status": error.code, "detail": error.detail}, ensure_ascii=True))
        return 2
    except (ValueError, KeyError, TypeError, IndexError) as error:
        print(json.dumps({"status": "unexpected_shape", "error_type": type(error).__name__}))
        return 3
    print(json.dumps(report, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
