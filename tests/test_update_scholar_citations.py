import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse

import yaml

SCRIPT_PATH = Path(__file__).parents[1] / "bin" / "update_scholar_citations.py"
SPEC = importlib.util.spec_from_file_location("update_scholar_citations", SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class UpdateScholarCitationsTest(unittest.TestCase):
    def test_serpapi_response_is_normalized(self):
        payload = {
            "search_metadata": {"status": "Success"},
            "cited_by": {
                "table": [{"citations": {"all": 8}}, {"h_index": {"all": 3}}],
                "graph": [
                    {"year": 2025, "citations": 3},
                    {"year": 2026, "citations": 5},
                ],
            },
            "articles": [
                {
                    "citation_id": "user:paper",
                    "title": "Example paper",
                    "year": "2026",
                    "cited_by": {"value": 5},
                }
            ],
        }

        with patch.object(MODULE, "request_serpapi_page", return_value=payload):
            result = MODULE.fetch_with_serpapi("secret", "user")

        self.assertEqual(result["source"], "serpapi")
        self.assertEqual(result["h_index"], 3)
        self.assertEqual(result["total_citations"], 8)
        self.assertEqual(result["citations_by_year"], {"2025": 3, "2026": 5})
        self.assertEqual(result["papers"]["user:paper"]["citations"], 5)

    def test_missing_summary_metrics_keep_existing_values(self):
        existing = {"h_index": 4, "citations_by_year": {"2026": 9}}
        fetched = {
            "source": "serpapi",
            "h_index": None,
            "citations_by_year": {},
            "papers": {
                "user:paper": {
                    "title": "Example paper",
                    "year": "2026",
                    "citations": 9,
                }
            },
        }

        result = MODULE.build_citation_data(fetched, existing, "2026-10-09")

        self.assertEqual(result["h_index"], 4)
        self.assertEqual(result["citations_by_year"], {"2026": 9})
        self.assertEqual(result["total_citations"], 9)

    def test_missing_or_invalid_summary_count_cannot_erase_history(self):
        for cited_by in (
            None,
            {},
            {"value": None},
            {"value": ""},
            {"value": "N/A"},
            {"value": -1},
            {"value": False},
            {"value": 0.5},
        ):
            with self.subTest(cited_by=cited_by):
                payload = {
                    "articles": [
                        {"citation_id": "a", "cited_by": cited_by},
                        {"citation_id": "b", "cited_by": {"value": "6"}},
                    ]
                }
                with patch.object(MODULE, "request_serpapi_page", return_value=payload):
                    fetched = MODULE.fetch_with_serpapi("test-key", "user")

                existing = self.weekly_cache()
                result = MODULE.build_citation_data(fetched, existing, "2026-12-03")
                self.assertEqual(result["papers"]["a"], existing["papers"]["a"])
                self.assertEqual(result["papers"]["b"]["citations"], 6)
                self.assertEqual(result["total_citations"], 10)
                self.assertEqual(result["metadata"]["last_updated"], "2026-12-03")
                self.assertEqual(existing, self.weekly_cache())

    def test_missing_count_without_cache_is_not_invented_as_zero(self):
        fetched = {
            "source": "serpapi",
            "papers": {"new": {"citations": None}, "known": {"citations": 8}},
        }
        result = MODULE.build_citation_data(fetched, {}, "2026-12-07")
        self.assertNotIn("new", result["papers"])
        self.assertEqual(result["papers"]["known"]["citations"], 8)

    def test_no_valid_counts_cannot_mark_cached_data_as_refreshed(self):
        fetched = {"source": "serpapi", "papers": {"a": {"citations": None}}}
        for existing in ({}, self.weekly_cache()):
            with self.subTest(existing=existing):
                with self.assertRaises(MODULE.CitationFetchError):
                    MODULE.build_citation_data(fetched, existing, "2026-12-07")

    def test_partial_summary_updates_file_and_weekly_history_without_scraping(self):
        # Regression: the last article lacks a count, after a valid 7 -> 8 update.
        data = self.weekly_cache("2026-11-30")
        data["metadata"]["last_updated"] = "2026-12-05"
        data["metadata"]["monthly_details"] = {"month": "2026-12", "pending": []}
        data["papers"]["a"].update(
            citations=7, history_total=7, citations_by_year={"2025": 2, "2026": 5}
        )
        data["papers"]["b"].update(citations=0, history_total=0, citations_by_year={})

        def response(request, timeout):
            url = urlparse(request.full_url)
            if url.path == "/account.json":
                payload = {"this_month_usage": 30, "total_searches_left": 220}
            elif "view_op" in parse_qs(url.query):
                self.assertEqual(parse_qs(url.query)["citation_id"], ["a"])
                payload = {
                    "citation": {
                        "total_citations": {
                            "cited_by": {"total": 8},
                            "table": [
                                {"year": 2025, "citations": 2},
                                {"year": 2026, "citations": 6},
                            ],
                        }
                    }
                }
            else:
                payload = {
                    "articles": [
                        {"citation_id": "a", "cited_by": {"value": 8}},
                        {"citation_id": "b", "cited_by": {}},
                    ],
                    "cited_by": {
                        "table": [{"citations": {"all": 8}}, {"h_index": {"all": 1}}],
                        "graph": [
                            {"year": 2025, "citations": 2},
                            {"year": 2026, "citations": 6},
                        ],
                    },
                }
            return io.BytesIO(json.dumps(payload).encode())

        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.dict(MODULE.os.environ, {"SERPAPI_API_KEY": "test-key"}), patch.object(
            MODULE, "load_scholar_user_id", return_value="user"
        ), patch.object(
            MODULE, "urlopen", side_effect=response
        ) as network, patch.object(
            MODULE, "datetime", wraps=MODULE.datetime
        ) as clock, patch.object(
            MODULE, "fetch_with_scholarly"
        ) as direct:
            clock.now.return_value = clock.fromisoformat("2026-12-07").replace(
                tzinfo=MODULE.timezone.utc
            )
            MODULE.write_citation_data(data)
            MODULE.get_scholar_citations()
            saved = MODULE.load_existing_data()

        direct.assert_not_called()
        self.assertEqual(network.call_count, 3)
        self.assertEqual(saved["metadata"]["last_updated"], "2026-12-07")
        self.assertEqual(saved["metadata"]["source"], "serpapi")
        self.assertEqual(saved["total_citations"], 8)
        self.assertEqual(saved["citations_by_year"], {"2025": 2, "2026": 6})
        self.assertEqual(saved["papers"]["a"]["citations"], 8)
        self.assertEqual(saved["papers"]["a"]["history_total"], 8)
        self.assertEqual(
            saved["papers"]["a"]["citations_by_year"], {"2025": 2, "2026": 6}
        )
        self.assertEqual(saved["papers"]["a"]["history_updated"], "2026-12-07")
        self.assertEqual(saved["papers"]["b"], data["papers"]["b"])
        self.assertEqual(saved["metadata"]["weekly_details"]["pending"], [])

    def test_zero_summary_clears_pending_histories_without_detail_requests(self):
        # Cover the existing failed zero-citation paper and a count corrected to zero.
        for old_paper in ({"citations": 0}, self.weekly_cache()["papers"]["a"]):
            with self.subTest(old_paper=old_paper):
                data = self.weekly_cache("2026-11-30")
                data["papers"] = {
                    "a": dict(old_paper, history_last_attempt="2026-12-02")
                }
                data["metadata"]["last_updated"] = "2026-12-02"
                data["metadata"]["weekly_details"]["pending"] = ["a"]
                data["metadata"]["monthly_details"] = {
                    "month": "2026-12",
                    "pending": ["a"],
                }

                def response(request, timeout):
                    url = urlparse(request.full_url)
                    if url.path == "/account.json":
                        payload = {"this_month_usage": 30, "total_searches_left": 220}
                    else:
                        params = parse_qs(url.query)
                        self.assertNotIn(
                            "view_op", params, "Zero citations must not request details"
                        )
                        self.assertEqual(params["author_id"], ["user"])
                        payload = {
                            "articles": [
                                {"citation_id": "a", "cited_by": {"value": "0"}}
                            ]
                        }
                    return io.BytesIO(json.dumps(payload).encode())

                with tempfile.TemporaryDirectory() as directory, patch.object(
                    MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
                ), patch.dict(
                    MODULE.os.environ, {"SERPAPI_API_KEY": "test-key"}
                ), patch.object(
                    MODULE, "load_scholar_user_id", return_value="user"
                ), patch.object(
                    MODULE, "urlopen", side_effect=response
                ) as network, patch.object(
                    MODULE, "datetime", wraps=MODULE.datetime
                ) as clock:
                    MODULE.write_citation_data(data)
                    for today, calls in (
                        ("2026-12-03", 2),  # Free quota check + one author summary.
                        ("2026-12-03", 3),  # Same-day rerun only checks quota.
                        ("2026-12-04", 5),
                        ("2026-12-07", 7),  # Weekly check.
                        ("2027-01-01", 9),  # Monthly check.
                    ):
                        clock.now.return_value = clock.fromisoformat(today).replace(
                            tzinfo=MODULE.timezone.utc
                        )
                        MODULE.get_scholar_citations()
                        self.assertEqual(network.call_count, calls, today)
                        saved = MODULE.load_existing_data()
                        paper = saved["papers"]["a"]
                        self.assertEqual(paper["citations_by_year"], {})
                        self.assertEqual(paper["history_total"], 0)
                        self.assertEqual(paper["history_updated"], today)
                        self.assertEqual(paper["history_last_attempt"], "2026-12-02")
                        self.assertEqual(
                            saved["metadata"]["weekly_details"]["pending"], []
                        )
                        self.assertEqual(
                            saved["metadata"]["monthly_details"]["pending"], []
                        )
                        self.assertEqual(
                            saved["metadata"]["detail_requests"]["count"], 0
                        )

    def test_first_citation_after_zero_summary_waits_for_weekly_refresh(self):
        fetched = {
            "source": "serpapi",
            "papers": {"a": {"citations": 0}, "b": {"citations": 4}},
        }
        data = MODULE.build_citation_data(fetched, self.weekly_cache(), "2026-11-24")
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), [])

        fetched["papers"]["a"]["citations"] = 1
        data = MODULE.build_citation_data(fetched, data, "2026-11-25")
        self.assertEqual(data["papers"]["a"]["history_total"], 0)
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-25"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-30"), ["a"])

    def test_citation_file_is_written_atomically(self):
        citation_data = {
            "metadata": {"last_updated": "2026-10-09", "source": "serpapi"},
            "citations_by_year": {"2026": 5},
            "h_index": 2,
            "papers": {},
        }

        with tempfile.TemporaryDirectory() as directory:
            output_file = Path(directory) / "citations.yml"
            with patch.object(MODULE, "OUTPUT_FILE", str(output_file)):
                MODULE.write_citation_data(citation_data)

            with output_file.open(encoding="utf-8") as file:
                self.assertEqual(yaml.safe_load(file), citation_data)

    def test_new_successful_fetch_date_counts_as_a_change(self):
        existing = {
            "metadata": {"last_updated": "2026-10-08", "source": "serpapi"},
            "citations_by_year": {"2026": 5},
            "h_index": 2,
            "papers": {},
        }
        updated = {
            **existing,
            "metadata": {"last_updated": "2026-10-09", "source": "serpapi"},
        }

        self.assertTrue(MODULE.citation_data_changed(existing, updated))

    def test_daily_summary_preserves_paper_history_and_request_count(self):
        existing = {
            "metadata": {
                "detail_requests": {"date": "2026-11-29", "count": 4},
                "weekly_details": {
                    "week_start": "2026-11-23",
                    "pending": ["user:paper"],
                },
                "monthly_details": {"month": "2026-11", "pending": ["user:paper"]},
            },
            "papers": {
                "user:paper": {
                    "citations": 5,
                    "citations_by_year": {"2025": 2, "2026": 3},
                    "history_total": 5,
                    "history_updated": "2026-11-20",
                }
            },
        }
        fetched = {"source": "serpapi", "papers": {"user:paper": {"citations": 6}}}
        result = MODULE.build_citation_data(fetched, existing, "2026-11-29")
        paper = result["papers"]["user:paper"]
        self.assertEqual(paper["citations"], 6)
        self.assertEqual(paper["history_total"], 5)
        self.assertEqual(paper["citations_by_year"], {"2025": 2, "2026": 3})
        self.assertEqual(result["metadata"]["detail_requests"]["count"], 4)
        self.assertEqual(
            result["metadata"]["weekly_details"], existing["metadata"]["weekly_details"]
        )
        self.assertEqual(
            result["metadata"]["monthly_details"],
            existing["metadata"]["monthly_details"],
        )

    def weekly_cache(self, week_start="2026-11-23"):
        paper = {
            "citations": 4,
            "history_total": 4,
            "citations_by_year": {"2026": 4},
            "history_updated": "2026-11-20",
        }
        return {
            "total_citations": 8,
            "metadata": {
                "weekly_details": {
                    "week_start": week_start,
                    "pending": [],
                },
                "monthly_details": {"month": "2026-11", "pending": []},
            },
            "papers": {"a": dict(paper), "b": dict(paper)},
        }

    def test_weekly_check_refreshes_only_changed_papers_on_monday(self):
        data = self.weekly_cache()
        data["total_citations"] = 9
        data["papers"]["a"]["citations"] = 5
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-29"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-30"), ["a"])

    def test_unchanged_weeks_never_request_details_even_when_old(self):
        data = self.weekly_cache("2026-11-09")
        data["papers"]["a"]["history_updated"] = "2026-10-01"
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 30, "total_searches_left": 220}
        )
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(MODULE, "urlopen") as network:
            for today in ("2026-11-16", "2026-11-23", "2026-11-30"):
                MODULE.refresh_paper_histories(data, "test-key", budget, today)
                data = MODULE.load_existing_data()
            network.assert_not_called()
        self.assertEqual(budget.remaining, 210)

    def test_change_reverted_to_history_total_needs_no_weekly_request(self):
        data = self.weekly_cache()
        data["total_citations"] = 9
        data["papers"]["a"]["citations"] = 5
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), [])
        data["total_citations"] = 8
        data["papers"]["a"]["citations"] = 4
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-25"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-30"), [])

    def test_individual_changes_are_detected_even_if_author_total_is_unchanged(self):
        data = self.weekly_cache()
        data["papers"]["a"]["citations"] = 5
        data["papers"]["b"]["citations"] = 3
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-30"), ["a", "b"])

    def test_new_and_missing_histories_wait_for_weekly_check(self):
        data = self.weekly_cache()
        data["papers"]["new"] = {"citations": 0}
        del data["papers"]["a"]["citations_by_year"]
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-30"), ["a", "new"])

    def test_initial_collection_keeps_existing_matching_histories_including_zero(self):
        data = self.weekly_cache()
        del data["metadata"]["weekly_details"]
        data["papers"]["a"]["citations"] = 5
        data["papers"]["new"] = {"citations": 0}
        data["papers"]["zero"] = {
            "citations": 0,
            "history_total": 0,
            "citations_by_year": {},
            "history_updated": "2026-10-01",
        }
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), ["a", "new"])

    def test_old_full_batch_policy_is_migrated_without_refreshing_unchanged_papers(
        self,
    ):
        data = self.weekly_cache()
        weekly = data["metadata"]["weekly_details"]
        weekly.update(last_total=8, changed=True, pending=["a", "b"])
        data["papers"]["a"]["citations"] = 5
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), ["a"])
        self.assertNotIn("last_total", weekly)
        self.assertNotIn("changed", weekly)

    def test_pending_request_is_dropped_if_count_reverts_before_it_can_run(self):
        data = self.weekly_cache("2026-11-16")
        data["papers"]["a"]["citations"] = 5
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-23"), ["a"])
        data["papers"]["a"]["citations"] = 4
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), [])
        self.assertEqual(data["metadata"]["weekly_details"]["pending"], [])

    def test_missed_monday_is_checked_on_next_successful_run(self):
        data = self.weekly_cache("2026-11-09")
        data["total_citations"] = 7
        data["papers"]["a"]["citations"] = 3
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-17"), ["a"])
        # A completed batch must not be started again during the same week.
        data["metadata"]["weekly_details"]["pending"] = []
        data["papers"]["a"]["history_total"] = 3
        data["total_citations"] = 9
        data["papers"]["a"]["citations"] = 5
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-18"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-23"), ["a"])

    def test_pending_work_survives_unchanged_week_without_requeueing_completed_papers(
        self,
    ):
        data = self.weekly_cache("2026-11-16")
        data["papers"]["a"]["citations"] = 5
        data["metadata"]["weekly_details"]["pending"] = ["removed", "a"]
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-23"), ["a"])
        self.assertEqual(data["metadata"]["weekly_details"]["pending"], ["a"])
        data["papers"]["a"]["history_last_attempt"] = "2026-11-23"
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-23"), [])
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), ["a"])

    def test_failed_paper_does_not_starve_unattempted_papers_in_a_batch(self):
        data = self.weekly_cache()
        data["papers"]["a"]["citations"] = 5
        data["papers"]["b"]["citations"] = 5
        data["metadata"]["weekly_details"]["pending"] = ["a", "b"]
        data["papers"]["a"]["history_last_attempt"] = "2026-11-28"
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-29"), ["b", "a"])

    def test_weekly_changed_papers_and_completed_histories_survive_daily_runs(self):
        data = self.weekly_cache("2026-11-09")
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 30, "total_searches_left": 220}
        )

        def response(request, timeout):
            self.assertEqual(
                parse_qs(urlparse(request.full_url).query)["citation_id"], ["a"]
            )
            count = data["papers"]["a"]["citations"]
            return io.BytesIO(
                json.dumps(
                    {
                        "citation": {
                            "total_citations": {
                                "cited_by": {"total": count},
                                "table": [{"year": 2026, "citations": count}],
                            }
                        }
                    }
                ).encode()
            )

        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(
            MODULE,
            "urlopen",
            side_effect=response,
        ) as network:
            for today, count, requests in (
                ("2026-11-10", 5, 0),
                ("2026-11-16", 5, 1),
                ("2026-11-16", 5, 1),
                ("2026-11-17", 6, 1),
                ("2026-11-23", 6, 2),
                ("2026-11-30", 6, 2),
            ):
                data["total_citations"] = count + 4
                data["papers"]["a"]["citations"] = count
                MODULE.refresh_paper_histories(data, "test-key", budget, today)
                self.assertEqual(network.call_count, requests, today)
                data = MODULE.load_existing_data()
            self.assertEqual(data["metadata"]["weekly_details"]["pending"], [])

    def test_weekly_batch_survives_exhausted_monthly_budget(self):
        data = self.weekly_cache("2026-11-16")
        data["total_citations"] = 9
        data["papers"]["a"]["citations"] = 5
        exhausted = MODULE.SerpApiBudget(
            {"this_month_usage": 240, "total_searches_left": 10}
        )
        available = MODULE.SerpApiBudget(
            {"this_month_usage": 0, "total_searches_left": 250}
        )
        zero = {"citation": {"total_citations": {"cited_by": {"total": 0}}}}
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(
            MODULE,
            "urlopen",
            side_effect=lambda *args, **kwargs: io.BytesIO(json.dumps(zero).encode()),
        ) as network:
            MODULE.refresh_paper_histories(data, "test-key", exhausted, "2026-11-23")
            network.assert_not_called()
            saved = MODULE.load_existing_data()
            self.assertEqual(saved["metadata"]["weekly_details"]["pending"], ["a"])
            MODULE.refresh_paper_histories(saved, "test-key", available, "2026-11-24")
            self.assertEqual(network.call_count, 1)
            self.assertEqual(saved["metadata"]["weekly_details"]["pending"], [])

    def test_monthly_policy_initializes_a_full_baseline(self):
        data = self.weekly_cache()
        del data["metadata"]["monthly_details"]
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-11-24"), ["a", "b"])
        self.assertEqual(data["metadata"]["monthly_details"]["month"], "2026-11")

    def test_missed_first_day_still_queues_monthly_refresh_and_drops_removed_papers(
        self,
    ):
        data = self.weekly_cache()
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-12-03"), ["a", "b"])
        del data["papers"]["b"]
        self.assertEqual(MODULE.detail_refresh_queue(data, "2026-12-04"), ["a"])
        self.assertEqual(data["metadata"]["monthly_details"]["pending"], ["a"])

    def test_monthly_and_weekly_batches_are_deduplicated(self):
        # 2027-02-01 is both a Monday and the first day of the month.
        data = self.weekly_cache("2027-01-25")
        data["metadata"]["monthly_details"]["month"] = "2027-01"
        data["papers"]["a"]["citations"] = 5
        self.assertEqual(MODULE.detail_refresh_queue(data, "2027-02-01"), ["a", "b"])
        self.assertEqual(data["metadata"]["weekly_details"]["pending"], ["a"])
        self.assertEqual(data["metadata"]["monthly_details"]["pending"], ["a", "b"])

    def test_monthly_refresh_corrects_all_eight_histories_in_one_run(
        self,
    ):
        data = self.weekly_cache()
        data["papers"] = {str(i): dict(data["papers"]["a"]) for i in range(8)}
        data["total_citations"] = 32
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 30, "total_searches_left": 220}
        )
        payload = {
            "citation": {
                "total_citations": {
                    "cited_by": {"total": 4},
                    "table": [
                        {"year": 2025, "citations": 1},
                        {"year": 2026, "citations": 3},
                    ],
                }
            }
        }
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(
            MODULE,
            "urlopen",
            side_effect=lambda *args, **kwargs: io.BytesIO(
                json.dumps(payload).encode()
            ),
        ) as network:
            for today, calls in (
                ("2026-12-01", 8),
                ("2026-12-01", 8),
                ("2026-12-02", 8),
                ("2026-12-07", 8),
            ):
                MODULE.refresh_paper_histories(data, "test-key", budget, today)
                self.assertEqual(network.call_count, calls, today)
                data = MODULE.load_existing_data()
            self.assertEqual(data["metadata"]["monthly_details"]["pending"], [])
            for paper in data["papers"].values():
                self.assertEqual(paper["history_total"], 4)
                self.assertEqual(paper["citations_by_year"], {"2025": 1, "2026": 3})
                self.assertEqual(paper["history_updated"], "2026-12-01")
            self.assertEqual(budget.remaining, 202)
            # The next calendar month must force another batch despite identical totals.
            self.assertEqual(len(MODULE.detail_refresh_queue(data, "2027-01-01")), 8)

    def test_monthly_pending_survives_quota_exhaustion_and_failed_requests(self):
        data = self.weekly_cache()
        exhausted = MODULE.SerpApiBudget(
            {"this_month_usage": 240, "total_searches_left": 10}
        )
        available = MODULE.SerpApiBudget(
            {"this_month_usage": 0, "total_searches_left": 250}
        )
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(
            MODULE, "urlopen", side_effect=URLError("offline")
        ) as network, patch.object(
            MODULE.time, "sleep"
        ):
            MODULE.refresh_paper_histories(data, "test-key", exhausted, "2026-12-01")
            network.assert_not_called()
            data = MODULE.load_existing_data()
            MODULE.refresh_paper_histories(data, "test-key", available, "2026-12-02")
            self.assertEqual(network.call_count, 6)
            data = MODULE.load_existing_data()
            self.assertEqual(data["metadata"]["monthly_details"]["pending"], ["a", "b"])
            self.assertEqual(data["papers"]["a"]["history_updated"], "2026-11-20")
            self.assertEqual(
                MODULE.detail_refresh_queue(data, "2026-12-03"), ["a", "b"]
            )

    def test_monthly_batch_stops_at_account_budget_and_resumes_remaining_papers(self):
        data = self.weekly_cache()
        data["papers"] = {str(i): dict(data["papers"]["a"]) for i in range(8)}
        limited = MODULE.SerpApiBudget(
            {"this_month_usage": 237, "total_searches_left": 13}
        )
        renewed = MODULE.SerpApiBudget(
            {"this_month_usage": 0, "total_searches_left": 250}
        )
        payload = {
            "citation": {
                "total_citations": {
                    "cited_by": {"total": 4},
                    "table": [{"year": 2026, "citations": 4}],
                }
            }
        }
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(
            MODULE,
            "urlopen",
            side_effect=lambda *args, **kwargs: io.BytesIO(
                json.dumps(payload).encode()
            ),
        ) as network:
            MODULE.refresh_paper_histories(data, "test-key", limited, "2026-12-01")
            self.assertEqual(network.call_count, 3)
            self.assertEqual(limited.remaining, 0)
            data = MODULE.load_existing_data()
            self.assertEqual(
                data["metadata"]["monthly_details"]["pending"],
                ["3", "4", "5", "6", "7"],
            )
            self.assertNotIn("history_last_attempt", data["papers"]["3"])

            MODULE.refresh_paper_histories(data, "test-key", renewed, "2026-12-02")
            self.assertEqual(network.call_count, 8)
            self.assertEqual(renewed.remaining, 235)
            self.assertEqual(data["metadata"]["monthly_details"]["pending"], [])
            requested = [
                parse_qs(urlparse(call.args[0].full_url).query)["citation_id"][0]
                for call in network.call_args_list
            ]
            self.assertEqual(requested, [str(i) for i in range(8)])

    def test_history_parsing_accepts_zero_but_rejects_missing_data(self):
        zero = {"citation": {"total_citations": {"cited_by": {"total": 0}}}}
        self.assertEqual(
            MODULE.parse_paper_history(zero, "2026-11-29")["citations_by_year"], {}
        )
        for payload in (
            {},
            {"citation": {"total_citations": {"cited_by": {"total": 5}}}},
        ):
            with self.assertRaises(MODULE.CitationFetchError):
                MODULE.parse_paper_history(payload, "2026-11-29")

    def test_history_keeps_preprint_years_and_normalizes_counts(self):
        payload = {
            "citation": {
                "total_citations": {
                    "cited_by": {"total": "1,250"},
                    "table": [
                        {"year": "2024", "citations": "1,200"},
                        {"year": 2026, "citations": "50"},
                    ],
                }
            }
        }
        result = MODULE.parse_paper_history(payload, "2026-11-29")
        self.assertEqual(result["history_total"], 1250)
        self.assertEqual(result["citations_by_year"], {"2024": 1200, "2026": 50})

    def test_account_budget_preserves_reserve_and_counts_other_account_usage(self):
        for account, expected in (
            ({"this_month_usage": 30, "total_searches_left": 220}, 210),
            ({"this_month_usage": 200, "total_searches_left": 50}, 40),
            ({"this_month_usage": 235, "total_searches_left": 15}, 5),
            ({"this_month_usage": 0, "total_searches_left": 12}, 2),
            ({"this_month_usage": 0, "total_searches_left": 10}, 0),
            ({"this_month_usage": 240, "total_searches_left": 100}, 0),
            ({"this_month_usage": 241, "total_searches_left": 100}, 0),
        ):
            self.assertEqual(MODULE.SerpApiBudget(account).remaining, expected)
        with self.assertRaises(MODULE.CitationFetchError):
            MODULE.SerpApiBudget({})

    def test_author_retries_stop_at_monthly_budget(self):
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 239, "total_searches_left": 11}
        )
        with patch.object(
            MODULE, "urlopen", side_effect=URLError("offline")
        ) as network, patch.object(MODULE.time, "sleep"):
            with self.assertRaises(MODULE.CitationBudgetExhausted):
                MODULE.request_serpapi_page("test-key", "user", 0, budget)
        self.assertEqual(network.call_count, 1)

    def test_author_pagination_is_also_budgeted(self):
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 239, "total_searches_left": 11}
        )
        payload = {"articles": [{"citation_id": f"user:{i}"} for i in range(100)]}
        with patch.object(
            MODULE, "urlopen", return_value=io.BytesIO(json.dumps(payload).encode())
        ) as network:
            with self.assertRaises(MODULE.CitationBudgetExhausted):
                MODULE.fetch_with_serpapi("test-key", "user", budget)
        self.assertEqual(network.call_count, 1)

    def test_initial_batch_ignores_old_daily_count_and_does_not_repeat(self):
        data = {
            "metadata": {"detail_requests": {"date": "2026-11-29", "count": 5}},
            "papers": {f"user:{i}": {"citations": 3} for i in range(8)},
        }
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 30, "total_searches_left": 220}
        )
        payload = {
            "citation": {
                "total_citations": {
                    "cited_by": {"total": 3},
                    "table": [{"year": 2026, "citations": 3}],
                }
            }
        }

        def response(request, timeout):
            # Attempts are still recorded before I/O, without enforcing a cap.
            saved = MODULE.load_existing_data()
            self.assertGreater(saved["metadata"]["detail_requests"]["count"], 5)
            paper_id = parse_qs(urlparse(request.full_url).query)["citation_id"][0]
            self.assertEqual(
                saved["papers"][paper_id]["history_last_attempt"], "2026-11-29"
            )
            return io.BytesIO(json.dumps(payload).encode())

        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ):
            with patch.object(MODULE, "urlopen", side_effect=response) as network:
                MODULE.refresh_paper_histories(data, "test-key", budget, "2026-11-29")
                self.assertEqual(network.call_count, 8)
                persisted = MODULE.load_existing_data()
                self.assertEqual(persisted["metadata"]["detail_requests"]["count"], 13)
                MODULE.refresh_paper_histories(
                    persisted, "test-key", budget, "2026-11-29"
                )
                self.assertEqual(network.call_count, 8)
                MODULE.refresh_paper_histories(
                    persisted, "test-key", budget, "2026-11-30"
                )
                self.assertEqual(network.call_count, 8)
                self.assertEqual(persisted["metadata"]["detail_requests"]["count"], 0)
                self.assertTrue(
                    all(
                        "citations_by_year" in paper
                        for paper in persisted["papers"].values()
                    )
                )

    def test_detail_retries_count_and_preserve_old_history(self):
        old = {
            "citations": 6,
            "history_total": 5,
            "citations_by_year": {"2025": 2, "2026": 3},
            "history_updated": "2026-11-20",
        }
        data = {"metadata": {}, "papers": {"user:1": dict(old), "user:2": dict(old)}}
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 30, "total_searches_left": 220}
        )
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ):
            with patch.object(
                MODULE, "urlopen", side_effect=URLError("offline")
            ) as network, patch.object(MODULE.time, "sleep"):
                MODULE.refresh_paper_histories(data, "test-key", budget, "2026-11-29")
                self.assertEqual(network.call_count, 6)
                persisted = MODULE.load_existing_data()
                MODULE.refresh_paper_histories(
                    persisted, "test-key", budget, "2026-11-29"
                )
                self.assertEqual(network.call_count, 6)
            self.assertEqual(
                MODULE.load_existing_data()["metadata"]["detail_requests"]["count"], 6
            )
        self.assertEqual(
            data["papers"]["user:1"]["citations_by_year"], old["citations_by_year"]
        )
        self.assertEqual(data["papers"]["user:2"]["history_updated"], "2026-11-20")
        self.assertEqual(budget.remaining, 204)

    def test_detail_retries_stop_at_account_budget_and_keep_pending_history(self):
        data = self.weekly_cache("2026-11-16")
        data["papers"]["a"]["citations"] = 5
        budget = MODULE.SerpApiBudget(
            {"this_month_usage": 238, "total_searches_left": 12}
        )
        with tempfile.TemporaryDirectory() as directory, patch.object(
            MODULE, "OUTPUT_FILE", str(Path(directory) / "citations.yml")
        ), patch.object(
            MODULE, "urlopen", side_effect=URLError("offline")
        ) as network, patch.object(
            MODULE.time, "sleep"
        ):
            MODULE.refresh_paper_histories(data, "test-key", budget, "2026-11-23")
            self.assertEqual(network.call_count, 2)
            self.assertEqual(budget.remaining, 0)
            saved = MODULE.load_existing_data()
            self.assertEqual(saved["metadata"]["detail_requests"]["count"], 2)
            self.assertEqual(saved["metadata"]["weekly_details"]["pending"], ["a"])
            self.assertEqual(saved["papers"]["a"]["citations_by_year"], {"2026": 4})
            self.assertEqual(saved["papers"]["a"]["history_updated"], "2026-11-20")
            self.assertEqual(MODULE.detail_refresh_queue(saved, "2026-11-23"), [])
            self.assertEqual(MODULE.detail_refresh_queue(saved, "2026-11-24"), ["a"])

    def test_unknown_account_quota_prevents_paid_requests(self):
        with patch.dict(
            MODULE.os.environ, {"SERPAPI_API_KEY": "test-key"}
        ), patch.object(
            MODULE, "load_scholar_user_id", return_value="user"
        ), patch.object(
            MODULE, "load_existing_data", return_value={}
        ), patch.object(
            MODULE, "request_serpapi", return_value={}
        ), patch.object(
            MODULE, "fetch_citations"
        ) as fetch:
            MODULE.get_scholar_citations()
            fetch.assert_not_called()

    def test_same_day_summary_does_not_skip_pending_details(self):
        today = MODULE.datetime.now(MODULE.timezone.utc).strftime("%Y-%m-%d")
        data = {
            "metadata": {"last_updated": today},
            "papers": {"user:1": {"citations": 3}},
        }
        with patch.dict(
            MODULE.os.environ, {"SERPAPI_API_KEY": "test-key"}
        ), patch.object(
            MODULE, "load_scholar_user_id", return_value="user"
        ), patch.object(
            MODULE, "load_existing_data", return_value=data
        ), patch.object(
            MODULE,
            "request_serpapi",
            return_value={"this_month_usage": 30, "total_searches_left": 220},
        ), patch.object(
            MODULE, "fetch_citations"
        ) as summary, patch.object(
            MODULE, "refresh_paper_histories"
        ) as details, patch.object(
            MODULE, "write_citation_data"
        ):
            MODULE.get_scholar_citations()
            summary.assert_not_called()
            details.assert_called_once()


if __name__ == "__main__":
    unittest.main()
