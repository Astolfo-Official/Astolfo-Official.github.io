#!/usr/bin/env python

import json
import os
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yaml

OUTPUT_FILE = "_data/citations.yml"
SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
SERPAPI_PAGE_SIZE = 100
SERPAPI_MAX_PAGES = 10
SERPAPI_MONTHLY_LIMIT = 240
SERPAPI_CREDIT_RESERVE = 10


class CitationFetchError(RuntimeError):
    """Raised when a citation provider cannot return usable data."""


class CitationBudgetExhausted(CitationFetchError):
    """Keep cached data when the account request budget is exhausted."""


class SerpApiBudget:
    """Conservatively reserve one credit for every attempt, including retries."""

    def __init__(self, account: dict):
        used = to_int(account.get("this_month_usage"), -1)
        left = to_int(account.get("total_searches_left"), -1)
        if used < 0 or left < 0:
            raise CitationFetchError(
                "Account API returned no usable quota information."
            )
        self.remaining = max(
            0, min(SERPAPI_MONTHLY_LIMIT - used, left - SERPAPI_CREDIT_RESERVE)
        )

    def reserve(self):
        if self.remaining <= 0:
            raise CitationBudgetExhausted(
                "Monthly citation budget reached; keeping cached data."
            )
        self.remaining -= 1


def load_scholar_user_id() -> str:
    """Load the Google Scholar user ID from the configuration file."""
    config_file = "_data/socials.yml"
    if not os.path.exists(config_file):
        raise CitationFetchError(
            f"Configuration file {config_file} not found. Please ensure the file exists and contains your Google Scholar user ID."
        )

    try:
        with open(config_file, "r", encoding="utf-8") as file:
            config = yaml.safe_load(file) or {}
    except yaml.YAMLError as error:
        raise CitationFetchError(
            f"Error parsing YAML file {config_file}: {error}. Please check the file for correct YAML syntax."
        ) from error

    scholar_user_id = config.get("scholar_userid")
    if not scholar_user_id:
        raise CitationFetchError(
            "No 'scholar_userid' found in _data/socials.yml. Please add your Google Scholar user ID."
        )
    return str(scholar_user_id)


def load_existing_data() -> dict:
    """Load the existing citation file, returning an empty dictionary if absent."""
    if not os.path.exists(OUTPUT_FILE):
        return {}

    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as file:
            data = yaml.safe_load(file)
        return data if isinstance(data, dict) else {}
    except Exception as error:
        print(
            f"Warning: Could not read existing citation data from {OUTPUT_FILE}: {error}. The file may be missing or corrupted."
        )
        return {}


def to_int(value, default: int = 0) -> int:
    """Convert API values to integers without failing on empty fields."""
    try:
        return int(value.replace(",", "")) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return default


def parse_summary_citation_count(value) -> int:
    """Only an explicit nonnegative integer can confirm a zero-citation paper."""
    count = to_int(value, -1) if type(value) in (int, str) else -1
    if count < 0:
        raise CitationFetchError(
            "Author summary returned no valid paper citation count."
        )
    return count


def request_serpapi(
    params: dict, *, endpoint=SERPAPI_ENDPOINT, before_request=None
) -> dict:
    """Request JSON without exposing credentials in logs or exception messages."""
    request = Request(
        f"{endpoint}?{urlencode(params)}",
        headers={"Accept": "application/json", "User-Agent": "citation-updater/1.0"},
    )

    last_error = "unknown error"
    for attempt in range(1, 4):
        if before_request:
            before_request()
        try:
            with urlopen(request, timeout=45) as response:
                payload = json.load(response)

            if payload.get("error"):
                raise CitationFetchError("SerpApi reported an unsuccessful request.")
            if payload.get("search_metadata", {}).get("status") == "Error":
                raise CitationFetchError("SerpApi reported an unsuccessful search.")
            return payload
        except HTTPError as error:
            last_error = f"HTTP {error.code}"
        except URLError as error:
            last_error = f"network error: {error.reason}"
        except (json.JSONDecodeError, TimeoutError) as error:
            last_error = error.__class__.__name__
        except CitationFetchError as error:
            last_error = str(error)

        if attempt < 3:
            delay = 2**attempt
            print(
                f"SerpApi request attempt {attempt} failed ({last_error}); retrying in {delay} seconds."
            )
            time.sleep(delay)

    raise CitationFetchError(f"SerpApi failed after 3 attempts ({last_error}).")


def request_serpapi_page(
    api_key: str, scholar_user_id: str, start: int, budget=None
) -> dict:
    return request_serpapi(
        {
            "engine": "google_scholar_author",
            "author_id": scholar_user_id,
            "api_key": api_key,
            "hl": "en",
            "num": SERPAPI_PAGE_SIZE,
            "start": start,
        },
        before_request=budget.reserve if budget else None,
    )


def fetch_with_serpapi(api_key: str, scholar_user_id: str, budget=None) -> dict:
    """Fetch citation metrics through SerpApi's Google Scholar Author API."""
    print("Fetching Google Scholar citations through SerpApi.")
    first_page = None
    articles = []
    start = 0

    for _ in range(SERPAPI_MAX_PAGES):
        page = request_serpapi_page(api_key, scholar_user_id, start, budget)
        if first_page is None:
            first_page = page

        page_articles = page.get("articles") or []
        articles.extend(page_articles)
        if len(page_articles) < SERPAPI_PAGE_SIZE:
            break
        start += len(page_articles)
    else:
        raise CitationFetchError(
            f"SerpApi pagination exceeded {SERPAPI_MAX_PAGES} pages."
        )

    if not first_page or not articles:
        raise CitationFetchError(
            f"SerpApi returned no publications for Google Scholar ID '{scholar_user_id}'."
        )

    cited_by = first_page.get("cited_by") or {}
    h_index = None
    total_citations = None
    for row in cited_by.get("table") or []:
        metric = row.get("h_index")
        if metric:
            h_index = to_int(metric.get("all"))
        citations = row.get("citations")
        if citations:
            total_citations = to_int(citations.get("all"), -1)

    citations_by_year = {
        str(item["year"]): to_int(item.get("citations"))
        for item in cited_by.get("graph") or []
        if item.get("year") is not None
    }

    papers = {}
    for article in articles:
        publication_id = article.get("citation_id")
        if not publication_id:
            print(
                f"Warning: SerpApi returned a publication without a citation ID: {article.get('title', 'Unknown')}."
            )
            continue

        title = article.get("title") or "Unknown Title"
        year = str(article.get("year") or "Unknown Year")
        # Validate individual counts when merging with the cache. One missing
        # value must not discard the other articles or trigger direct scraping.
        citations = (article.get("cited_by") or {}).get("value")
        print(f"Found: {title} ({year}) - Citations: {citations}")
        papers[publication_id] = {
            "title": title,
            "year": year,
            "citations": citations,
        }

    return {
        "source": "serpapi",
        "h_index": h_index,
        "total_citations": total_citations,
        "citations_by_year": citations_by_year,
        "papers": papers,
    }


def fetch_with_scholarly(scholar_user_id: str) -> dict:
    """Fetch citation metrics directly as a best-effort fallback."""
    from scholarly import scholarly

    print(
        "Fetching Google Scholar citations directly with scholarly (best-effort fallback)."
    )
    scholarly.set_timeout(20)
    scholarly.set_retries(2)

    try:
        author = scholarly.search_author_id(scholar_user_id)
        author_data = scholarly.fill(
            author, sections=["indices", "counts", "publications"]
        )
    except Exception as error:
        raise CitationFetchError(
            f"Direct Google Scholar fetch failed: {error}"
        ) from error

    publications = author_data.get("publications") or []
    if not publications:
        raise CitationFetchError(
            f"No publications found for Google Scholar ID '{scholar_user_id}'."
        )

    papers = {}
    for publication in publications:
        publication_id = publication.get("pub_id") or publication.get("author_pub_id")
        if not publication_id:
            print(
                f"Warning: No ID found for publication: {publication.get('bib', {}).get('title', 'Unknown')}."
            )
            continue

        bibliography = publication.get("bib") or {}
        title = bibliography.get("title") or "Unknown Title"
        year = str(bibliography.get("pub_year") or "Unknown Year")
        citations = publication.get("num_citations")
        print(f"Found: {title} ({year}) - Citations: {citations}")
        papers[publication_id] = {
            "title": title,
            "year": year,
            "citations": citations,
        }

    return {
        "source": "scholarly",
        "h_index": author_data.get("hindex"),
        "total_citations": author_data.get("citedby"),
        "citations_by_year": {
            str(year): to_int(count)
            for year, count in (author_data.get("cites_per_year") or {}).items()
        },
        "papers": papers,
    }


def fetch_citations(scholar_user_id: str, budget=None) -> dict:
    """Use SerpApi when configured and retain scholarly as a fallback."""
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    if api_key:
        try:
            return fetch_with_serpapi(api_key, scholar_user_id, budget)
        except CitationBudgetExhausted:
            raise
        except CitationFetchError as error:
            print(f"Warning: {error}")
            print("Falling back to a direct Google Scholar request.")
    else:
        print(
            "SERPAPI_API_KEY is not configured; direct Google Scholar requests may be rate-limited."
        )

    return fetch_with_scholarly(scholar_user_id)


def build_citation_data(fetched: dict, existing_data: dict, today: str) -> dict:
    """Normalize provider data and preserve existing metrics if a field is absent."""
    papers = {}
    refreshed_papers = 0
    for paper_id, fetched_paper in (fetched.get("papers") or {}).items():
        existing_paper = (existing_data.get("papers") or {}).get(paper_id, {})
        try:
            citations = parse_summary_citation_count(fetched_paper.get("citations"))
        except CitationFetchError:
            # Missing does not mean zero. Keep the complete previous snapshot,
            # including its history date, while allowing other papers to update.
            try:
                parse_summary_citation_count(existing_paper.get("citations"))
            except CitationFetchError:
                print(
                    f"Warning: No valid citation count or cache for {paper_id}; skipping this paper."
                )
            else:
                papers[paper_id] = dict(existing_paper)
                print(
                    f"Warning: No valid citation count for {paper_id}; keeping its cached snapshot."
                )
            continue

        refreshed_papers += 1
        paper = {
            **existing_paper,
            **fetched_paper,
            "citations": citations,
        }
        if paper["citations"] == 0:
            # The fresh summary already determines the entire annual history.
            # No detail request is needed, even if an earlier one failed.
            paper.update(citations_by_year={}, history_total=0, history_updated=today)
        papers[paper_id] = paper
    if not refreshed_papers:
        raise CitationFetchError(
            "The citation provider returned no usable publications."
        )

    h_index = fetched.get("h_index")
    if h_index is None:
        if "h_index" in existing_data:
            print("Warning: Provider returned no h-index; keeping the existing value.")
            h_index = existing_data["h_index"]
        else:
            citation_counts = sorted(
                (paper["citations"] for paper in papers.values()), reverse=True
            )
            h_index = sum(
                count >= position
                for position, count in enumerate(citation_counts, start=1)
            )

    citations_by_year = fetched.get("citations_by_year") or {}
    if not citations_by_year and existing_data.get("citations_by_year"):
        print(
            "Warning: Provider returned no annual citation history; keeping the existing history."
        )
        citations_by_year = existing_data["citations_by_year"]

    total_citations = to_int(fetched.get("total_citations"), -1)
    if total_citations < 0:
        total_citations = sum(paper["citations"] for paper in papers.values())

    return {
        "metadata": {
            **(existing_data.get("metadata") or {}),
            "last_updated": today,
            "source": fetched["source"],
        },
        "citations_by_year": citations_by_year,
        "h_index": to_int(h_index),
        "total_citations": total_citations,
        "papers": papers,
    }


def detail_refresh_queue(data: dict, today: str) -> list:
    """Refresh histories weekly/monthly, excluding confirmed zero-citation papers."""
    papers = data["papers"]
    zero_citation_papers = {
        paper_id
        for paper_id, paper in papers.items()
        if paper.get("citations") == 0
        and paper.get("history_total") == 0
        and paper.get("citations_by_year") == {}
        and paper.get("history_updated")
    }
    current_date = date.fromisoformat(today)
    week_start = (current_date - timedelta(days=current_date.weekday())).isoformat()
    needs_refresh = {
        paper_id
        for paper_id, paper in papers.items()
        if "citations_by_year" not in paper
        or not paper.get("history_updated")
        or paper.get("history_total") != paper.get("citations")
    }
    metadata = data.setdefault("metadata", {})
    weekly = metadata.get("weekly_details")
    month = today[:7]
    monthly = metadata.get("monthly_details")
    if not monthly:
        # Establish a complete baseline once, including existing cached histories.
        monthly = {"month": month, "pending": sorted(papers)}
        metadata["monthly_details"] = monthly
    elif month > monthly["month"]:
        # A missed first-of-month run is caught up on the next successful run.
        monthly["pending"] = list(dict.fromkeys([*monthly["pending"], *sorted(papers)]))
        monthly["month"] = month
        print(
            "Monthly check: refreshing histories except confirmed zero-citation papers."
        )

    if not weekly:
        # Fill the initial cache once, then admit new work only at weekly checks.
        weekly = {
            "week_start": week_start,
            "pending": sorted(needs_refresh),
        }
        metadata["weekly_details"] = weekly
    elif week_start > weekly["week_start"]:
        # Compare against the last successful history, not yesterday's summary.
        weekly["pending"] = list(
            dict.fromkeys([*weekly["pending"], *sorted(needs_refresh)])
        )
        weekly["week_start"] = week_start
        print(f"Weekly check: {len(needs_refresh)} paper histories need updating.")

    # Remove obsolete fields from the former account-total-based policy.
    weekly.pop("last_total", None)
    weekly.pop("changed", None)
    # Drop removed papers or deferred changes that have reverted to the snapshot.
    weekly["pending"] = [
        paper_id for paper_id in weekly["pending"] if paper_id in needs_refresh
    ]
    # Zero totals have an empty history already established by the summary.
    # Other monthly requests survive unchanged totals, quota limits, and failures.
    monthly["pending"] = [
        paper_id
        for paper_id in monthly["pending"]
        if paper_id in papers and paper_id not in zero_citation_papers
    ]
    pending = dict.fromkeys([*monthly["pending"], *weekly["pending"]])
    # Avoid repeating successful work or retrying a failed paper on same-day reruns.
    # Old failures go behind papers that have not yet had an attempt.
    return sorted(
        (
            paper_id
            for paper_id in pending
            if papers[paper_id].get("history_last_attempt") != today
        ),
        key=lambda paper_id: papers[paper_id].get("history_last_attempt") or "",
    )


def parse_paper_history(payload: dict, today: str) -> dict:
    """Missing history is not zero citations. Never invent a yearly distribution."""
    citation = payload.get("citation") or {}
    total_citations = citation.get("total_citations") or {}
    total = to_int((total_citations.get("cited_by") or {}).get("total"), -1)
    if total < 0:
        raise CitationFetchError("Paper detail returned no valid citation total.")
    table = total_citations.get("table")
    if not isinstance(table, list) and total != 0:
        raise CitationFetchError("Paper detail returned no annual citation history.")
    history = {}
    for row in table or []:
        year = to_int(row.get("year"), -1)
        count = to_int(row.get("citations"), -1)
        if not 1800 <= year <= date.fromisoformat(today).year or count < 0:
            raise CitationFetchError(
                "Paper detail returned an invalid annual citation count."
            )
        history[str(year)] = count
    if not history and total > 0:
        raise CitationFetchError(
            "Paper detail returned an empty annual citation history."
        )
    return {
        "citations_by_year": history,
        "history_total": total,
        "history_updated": today,
    }


def refresh_paper_histories(
    data: dict, api_key: str, budget: SerpApiBudget, today: str
) -> None:
    """Persist each attempt and successful history; all visitors use this static cache."""
    metadata = data.setdefault("metadata", {})
    # Record daily attempts for diagnostics, without limiting the batch size.
    daily = metadata.get("detail_requests") or {}
    if daily.get("date") != today:
        daily = {"date": today, "count": 0}
    metadata["detail_requests"] = daily

    queue = detail_refresh_queue(data, today)
    # Persist both schedules before requests, including days with no detail work.
    write_citation_data(data)
    for paper_id in queue:
        paper = data["papers"][paper_id]

        def reserve_detail():
            budget.reserve()
            daily["count"] += 1
            paper["history_last_attempt"] = today
            # Save BEFORE the network call so retries and interrupted runs count.
            write_citation_data(data)

        try:
            payload = request_serpapi(
                {
                    "engine": "google_scholar_author",
                    "view_op": "view_citation",
                    "citation_id": paper_id,
                    "api_key": api_key,
                    "hl": "en",
                },
                before_request=reserve_detail,
            )
            paper.update(parse_paper_history(payload, today))
            for schedule in ("weekly_details", "monthly_details"):
                if paper_id in metadata[schedule]["pending"]:
                    metadata[schedule]["pending"].remove(paper_id)
            print(f"Updated annual citation history: {paper_id}")
        except CitationBudgetExhausted as error:
            print(error)
            break
        except CitationFetchError as error:
            print(f"Keeping existing history for {paper_id}: {error}")
        write_citation_data(data)


def citation_data_changed(existing_data: dict, citation_data: dict) -> bool:
    """Return whether citation values or successful-fetch metadata changed."""
    return existing_data != citation_data


def write_citation_data(citation_data: dict) -> None:
    """Atomically replace the citation file so interruptions cannot corrupt it."""
    output_directory = os.path.dirname(OUTPUT_FILE) or "."
    file_descriptor, temporary_path = tempfile.mkstemp(
        dir=output_directory, prefix=".citations-", suffix=".yml"
    )
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as file:
            yaml.safe_dump(citation_data, file, width=1000, sort_keys=True)
        os.replace(temporary_path, OUTPUT_FILE)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def get_scholar_citations() -> None:
    """Fetch and update Google Scholar citation data."""
    scholar_user_id = load_scholar_user_id()
    print(f"Fetching citations for Google Scholar ID: {scholar_user_id}")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    existing_data = load_existing_data()

    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    budget = None
    if api_key:
        try:
            # The Account API is free and follows the provider's billing cycle,
            # including usage elsewhere on this account. Fail closed if unknown.
            account = request_serpapi(
                {"api_key": api_key}, endpoint="https://serpapi.com/account.json"
            )
            budget = SerpApiBudget(account)
        except CitationFetchError as error:
            print(f"Quota could not be verified; keeping cached data. {error}")
            return

    citation_data = existing_data
    if (existing_data.get("metadata") or {}).get("last_updated") != today:
        try:
            fetched = fetch_citations(scholar_user_id, budget)
            citation_data = build_citation_data(fetched, existing_data, today)
            write_citation_data(citation_data)
        except CitationBudgetExhausted as error:
            print(error)
            return

    if api_key and budget and citation_data.get("papers"):
        refresh_paper_histories(citation_data, api_key, budget, today)
        write_citation_data(citation_data)
    print(f"Citation cache ready: {OUTPUT_FILE}")


if __name__ == "__main__":
    try:
        get_scholar_citations()
    except CitationFetchError as error:
        print(f"Citation update failed: {error}")
        sys.exit(1)
    except Exception as error:
        print(f"Unexpected error: {error}")
        sys.exit(1)
