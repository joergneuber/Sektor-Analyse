from __future__ import annotations

import datetime as dt
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests
import bitcoin_youtube as btc
import youtube_market_sources as market


VIDEO_ID = "ns4oqLy0rjw"
TRANSCRIPT = "Transcript: This is a test transcript about Bitcoin, Gold and Silver."


class YouTubeTranscriptCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cache_dir = Path(self.temp_dir.name)
        self.original_cache_dir = btc.TRANSCRIPT_CACHE_DIR
        btc.TRANSCRIPT_CACHE_DIR = self.cache_dir
        btc._TRANSCRIPT_FAILURES_THIS_RUN.clear()
        btc._TRANSCRIPT_RESULTS_THIS_RUN.clear()
        self.env = patch.dict(os.environ, {"YOUTUBE_TRANSCRIPT_API_KEY": "test-secret"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        btc.TRANSCRIPT_CACHE_DIR = self.original_cache_dir
        btc._TRANSCRIPT_FAILURES_THIS_RUN.clear()
        btc._TRANSCRIPT_RESULTS_THIS_RUN.clear()
        self.temp_dir.cleanup()

    @staticmethod
    def response(text=TRANSCRIPT, error=None):
        response = Mock()
        response.text = text
        if error:
            response.raise_for_status.side_effect = error
        return response

    @patch("bitcoin_youtube.requests.get")
    def test_authenticated_fetch_is_cached_and_reused(self, get):
        get.return_value = self.response()
        first = btc._fetch_transcript(VIDEO_ID)  # Bitcoin classification
        second = btc._fetch_transcript(VIDEO_ID)  # Gold classification
        third = btc._fetch_transcript(VIDEO_ID)  # Silver classification
        self.assertEqual(first, TRANSCRIPT)
        self.assertEqual(second, TRANSCRIPT)
        self.assertEqual(third, TRANSCRIPT)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer test-secret")
        self.assertEqual(get.call_args.kwargs["timeout"], btc.REQUEST_TIMEOUT)
        cached = json.loads((self.cache_dir / f"{VIDEO_ID}.json").read_text(encoding="utf-8"))
        self.assertEqual(cached["transcript"], TRANSCRIPT)
        self.assertEqual(cached["transcript_sha256"], hashlib.sha256(TRANSCRIPT.encode()).hexdigest())

    @patch("bitcoin_youtube.requests.get")
    def test_one_provider_fetch_feeds_all_three_market_classifications(self, get):
        get.return_value = self.response(
            "Transcript: Bitcoin BTC Gold goldpreis XAU/USD Silver silber XAG/USD "
            "technical analysis trend support resistance."
        )
        video = {
            "video_id": VIDEO_ID,
            "title": "Bitcoin Gold Silver Market Outlook",
            "published": "2026-12-11T00:00:00Z",
            "url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "channel_id": "UC1234567890123456789012",
        }
        btc_dir = self.cache_dir / "btc_state"
        market_dir = self.cache_dir / "market_state"
        configs = copy.deepcopy(market.MARKETS)
        for name in configs:
            configs[name]["briefing"] = self.cache_dir / f"{name}.txt"

        with (
            patch.object(btc, "STATE_DIR", btc_dir),
            patch.object(btc, "STATE_FILE", btc_dir / "state.json"),
            patch.object(btc, "BRIEFING_FILE", self.cache_dir / "Bitcoin.txt"),
            patch.object(market, "STATE_DIR", market_dir),
            patch.object(market, "STATE_FILE", market_dir / "state.json"),
            patch.object(market, "INCLUDED_FILE", market_dir / "included_for_gemini.json"),
            patch.object(market, "MARKETS", configs),
            patch.object(market, "_fetch_channel_entries", return_value=[video]),
        ):
            result = market.prepare_youtube_market_context()

        self.assertEqual(result["bitcoin"], [VIDEO_ID])
        self.assertEqual(result["gold"], [VIDEO_ID])
        self.assertEqual(result["silver"], [VIDEO_ID])
        self.assertEqual(get.call_count, 1)

    @patch("bitcoin_youtube.requests.get")
    def test_historical_bootstrap_queues_all_uploads_from_cutoff(self, get):
        get.return_value = self.response(
            "Transcript: Bitcoin BTC Gold goldpreis XAU/USD Silver silber XAG/USD "
            "technical analysis trend support resistance."
        )
        def entry(video_id, title):
            return {
                "video_id": video_id,
                "title": title,
                "published": "2026-12-11T00:00:00Z",
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "channel_id": "UC1234567890123456789012",
            }

        newest = entry(VIDEO_ID, "Newest Bitcoin Gold Silver Outlook")
        older = entry("older123456", "Older Bitcoin Gold Silver Outlook")
        later = entry("newvid12345", "New Bitcoin Gold Silver Outlook")
        btc_dir = self.cache_dir / "btc_state"
        market_dir = self.cache_dir / "market_state"
        configs = copy.deepcopy(market.MARKETS)
        for name in configs:
            configs[name]["briefing"] = self.cache_dir / f"{name}.txt"

        with (
            patch.object(btc, "STATE_DIR", btc_dir),
            patch.object(btc, "STATE_FILE", btc_dir / "state.json"),
            patch.object(btc, "BRIEFING_FILE", self.cache_dir / "Bitcoin.txt"),
            patch.object(market, "STATE_DIR", market_dir),
            patch.object(market, "STATE_FILE", market_dir / "state.json"),
            patch.object(market, "INCLUDED_FILE", market_dir / "included_for_gemini.json"),
            patch.object(market, "MARKETS", configs),
            patch.object(market, "_fetch_channel_entries", side_effect=[[newest, older], [later, newest, older]]),
        ):
            first = market.prepare_youtube_market_context()
            self.assertEqual(set(first["bitcoin"]), {VIDEO_ID, "older123456"})
            self.assertEqual(set(first["gold"]), {VIDEO_ID, "older123456"})
            self.assertEqual(set(first["silver"]), {VIDEO_ID, "older123456"})
            market.mark_youtube_market_context_processed()

            second = market.prepare_youtube_market_context()

        self.assertEqual(second["bitcoin"], ["newvid12345"])
        self.assertEqual(second["gold"], ["newvid12345"])
        self.assertEqual(second["silver"], ["newvid12345"])
        requested_ids = [call.args[0].rsplit("/", 1)[-1].split(".")[0] for call in get.call_args_list]
        self.assertEqual(set(requested_ids), {VIDEO_ID, "older123456", "newvid12345"})
        self.assertEqual(get.call_count, 3)

    @patch("bitcoin_youtube.requests.get")
    def test_pending_video_reappears_after_report_failure_from_cache(self, get):
        get.return_value = self.response(
            "Transcript: Bitcoin BTC Gold goldpreis XAU/USD Silver silber XAG/USD "
            "technical analysis trend support resistance."
        )
        video = {
            "video_id": VIDEO_ID,
            "title": "Bitcoin Gold Silver Market Outlook",
            "published": "2026-12-11T00:00:00Z",
            "url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "channel_id": "UC1234567890123456789012",
        }
        btc_dir = self.cache_dir / "btc_state"
        market_dir = self.cache_dir / "market_state"
        configs = copy.deepcopy(market.MARKETS)
        for name in configs:
            configs[name]["briefing"] = self.cache_dir / f"{name}.txt"

        with (
            patch.object(btc, "STATE_DIR", btc_dir),
            patch.object(btc, "STATE_FILE", btc_dir / "state.json"),
            patch.object(btc, "BRIEFING_FILE", self.cache_dir / "Bitcoin.txt"),
            patch.object(market, "STATE_DIR", market_dir),
            patch.object(market, "STATE_FILE", market_dir / "state.json"),
            patch.object(market, "INCLUDED_FILE", market_dir / "included_for_gemini.json"),
            patch.object(market, "MARKETS", configs),
            patch.object(market, "_fetch_channel_entries", return_value=[video]),
        ):
            first = market.prepare_youtube_market_context()
            self.assertEqual(first["bitcoin"], [VIDEO_ID])
            # Simulate the next GitHub Actions process after the report gate failed:
            # state/cache persist, while process-local memo dictionaries do not.
            btc._TRANSCRIPT_FAILURES_THIS_RUN.clear()
            btc._TRANSCRIPT_RESULTS_THIS_RUN.clear()
            second = market.prepare_youtube_market_context()

        self.assertEqual(second["bitcoin"], [VIDEO_ID])
        self.assertEqual(second["gold"], [VIDEO_ID])
        self.assertEqual(second["silver"], [VIDEO_ID])
        self.assertEqual(get.call_count, 1)

    @patch("bitcoin_youtube._write_cached_transcript", side_effect=OSError("disk unavailable"))
    @patch("bitcoin_youtube.requests.get")
    def test_cache_write_failure_keeps_one_in_memory_provider_result(self, get, write_cache):
        get.return_value = self.response()
        self.assertEqual(btc._fetch_transcript(VIDEO_ID), TRANSCRIPT)
        self.assertEqual(btc._fetch_transcript(VIDEO_ID), TRANSCRIPT)
        self.assertEqual(get.call_count, 1)
        write_cache.assert_called_once()

    @patch("bitcoin_youtube.requests.get")
    def test_expired_entry_is_deleted_and_refetched(self, get):
        old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=61)
        raw = TRANSCRIPT.encode("utf-8")
        entry = {
            "schema_version": 1, "video_id": VIDEO_ID,
            "fetched_at": old.isoformat(),
            "transcript_sha256": hashlib.sha256(raw).hexdigest(),
            "transcript": TRANSCRIPT,
        }
        path = self.cache_dir / f"{VIDEO_ID}.json"
        path.write_text(json.dumps(entry), encoding="utf-8")
        get.return_value = self.response("Transcript: Fresh transcript.")
        self.assertEqual(btc._fetch_transcript(VIDEO_ID), "Transcript: Fresh transcript.")
        self.assertEqual(get.call_count, 1)
        self.assertTrue(path.exists())
        refreshed = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotEqual(refreshed["fetched_at"], old.isoformat())

    @patch("bitcoin_youtube.requests.get")
    def test_failed_video_is_not_requested_twice_in_one_run(self, get):
        get.return_value = self.response(error=requests.HTTPError("provider unavailable"))
        with self.assertRaises(requests.HTTPError):
            btc._fetch_transcript(VIDEO_ID)
        with self.assertRaisesRegex(RuntimeError, "kein zweiter Provider-Aufruf"):
            btc._fetch_transcript(VIDEO_ID)
        self.assertEqual(get.call_count, 1)
        self.assertFalse((self.cache_dir / f"{VIDEO_ID}.json").exists())

    @patch("bitcoin_youtube.requests.get")
    def test_missing_secret_fails_closed_without_network_request(self, get):
        with patch.dict(os.environ, {"YOUTUBE_TRANSCRIPT_API_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "YOUTUBE_TRANSCRIPT_API_KEY"):
                btc._fetch_transcript(VIDEO_ID)
        get.assert_not_called()

    @patch("bitcoin_youtube.requests.get")
    def test_corrupt_hash_is_removed_and_refetched(self, get):
        path = self.cache_dir / f"{VIDEO_ID}.json"
        path.write_text(json.dumps({
            "schema_version": 1, "video_id": VIDEO_ID,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "transcript_sha256": "0" * 64, "transcript": TRANSCRIPT,
        }), encoding="utf-8")
        get.return_value = self.response()
        self.assertEqual(btc._fetch_transcript(VIDEO_ID), TRANSCRIPT)
        self.assertEqual(get.call_count, 1)

    def test_legacy_processed_state_migrates_without_backfill(self):
        state_dir = self.cache_dir / "market_state"
        state_dir.mkdir()
        state_file = state_dir / "state.json"
        state_file.write_text(json.dumps({
            "initialized": True,
            "processed_video_ids": ["legacyvid001"],
            "pending_by_market": {"gold": [], "silver": []},
        }), encoding="utf-8")
        with (
            patch.object(market, "STATE_DIR", state_dir),
            patch.object(market, "STATE_FILE", state_file),
        ):
            state = market._load_state()
        self.assertEqual(state["processed_by_market"]["gold"], ["legacyvid001"])
        self.assertEqual(state["processed_by_market"]["silver"], ["legacyvid001"])

    def test_gold_and_silver_completion_are_independent_when_market_limit_is_reached(self):
        def entry(video_id, title):
            return {
                "video_id": video_id,
                "title": title,
                "published": "2026-12-11T00:00:00Z",
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "channel_id": "UC1234567890123456789012",
            }

        videos = [
            entry("goldvid0001", "Gold trend support"),
            entry("goldvid0002", "Gold trend support"),
            entry("goldvid0003", "Gold trend support"),
            entry("bothvid0001", "Gold Silver trend support"),
        ]
        btc_dir = self.cache_dir / "btc_state"
        market_dir = self.cache_dir / "market_state"
        configs = copy.deepcopy(market.MARKETS)
        for name in configs:
            configs[name]["briefing"] = self.cache_dir / f"{name}.txt"
        market_dir.mkdir(parents=True)
        (market_dir / "state.json").write_text(json.dumps({
            "initialized": True,
            "processed_video_ids": [],
            "pending_by_market": {"gold": [], "silver": []},
        }), encoding="utf-8")

        def transcript_for(video_id):
            if video_id.startswith("goldvid"):
                return "Transcript: gold goldpreis xau support trend"
            return "Transcript: gold goldpreis xau silver silber xag support trend"

        with (
            patch.object(btc, "STATE_DIR", btc_dir),
            patch.object(btc, "STATE_FILE", btc_dir / "state.json"),
            patch.object(btc, "BRIEFING_FILE", self.cache_dir / "Bitcoin.txt"),
            patch.object(market, "STATE_DIR", market_dir),
            patch.object(market, "STATE_FILE", market_dir / "state.json"),
            patch.object(market, "INCLUDED_FILE", market_dir / "included_for_gemini.json"),
            patch.object(market, "MARKETS", configs),
            patch.object(market, "MAX_NEW_RELEVANT_VIDEOS", 3),
            patch.object(market, "_fetch_channel_entries", return_value=videos),
            patch.object(btc, "prepare_bitcoin_youtube_context", return_value=[]),
            patch.object(btc, "_fetch_transcript", side_effect=transcript_for),
        ):
            first = market.prepare_youtube_market_context()
            self.assertEqual(set(first["gold"]), {"bothvid0001", "goldvid0001", "goldvid0002"})
            self.assertEqual(first["silver"], ["bothvid0001"])
            market.mark_youtube_market_context_processed()

            second = market.prepare_youtube_market_context()
            self.assertEqual(second["gold"], ["goldvid0003"])
            self.assertEqual(second["silver"], [])

            market.mark_youtube_market_context_processed()
            final_state = json.loads((market_dir / "state.json").read_text(encoding="utf-8"))

        self.assertIn("bothvid0001", final_state["processed_video_ids"])
        self.assertIn("bothvid0001", final_state["processed_by_market"]["gold"])
        self.assertIn("bothvid0001", final_state["processed_by_market"]["silver"])
        self.assertEqual(final_state["pending_by_market"]["gold"], [])
        self.assertEqual(final_state["pending_by_market"]["silver"], [])

    def test_main_workflow_persists_cache_but_keeps_regression_suite_out_of_daily_run(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/main.yml").read_text(encoding="utf-8")
        restore_pos = workflow.index("id: youtube-transcript-cache-restore")
        prepare_pos = workflow.index("id: youtube-market-sources")
        save_pos = workflow.index("YouTube-Transcript-Cache nach Abruf speichern")
        gemini_pos = workflow.index("Gemini Chunking/Resume Regressionstest")
        self.assertLess(restore_pos, prepare_pos)
        self.assertLess(prepare_pos, save_pos)
        self.assertLess(save_pos, gemini_pos)
        self.assertNotIn("python -m unittest tests.test_youtube_transcript_cache", workflow)
        self.assertNotIn("YouTube-Transcript-Cache Regressionstest", workflow)
        self.assertIn("YOUTUBE_TRANSCRIPT_API_KEY: ${{ secrets.YOUTUBE_TRANSCRIPT_API_KEY }}", workflow)
        prepare_block = workflow.split("id: youtube-market-sources", 1)[1].split("run: python youtube_market_sources.py", 1)[0]
        self.assertIn("continue-on-error: true", prepare_block)
        self.assertIn("YouTube-Briefings bei Vorbereitungsfehler entfernen", workflow)
        self.assertIn("steps.youtube-market-sources.outcome == 'success'", workflow)
        self.assertIn("path: .youtube_transcript_cache", workflow)
        restore_block = workflow.split("id: youtube-transcript-cache-restore", 1)[1].split(
            "- name: Externe YouTube-Marktquellen vorbereiten", 1
        )[0]
        self.assertIn("continue-on-error: true", restore_block)
        self.assertIn("hashFiles('.youtube_transcript_cache/*.json')", workflow)
        self.assertIn("${{ github.run_attempt }}", workflow)

    @patch("bitcoin_youtube.requests.get")
    def test_daily_budget_limits_provider_requests_to_ten(self, get):
        get.return_value = self.response()
        for index in range(10):
            video_id = f"v{index:010d}"
            self.assertEqual(btc._fetch_transcript(video_id), TRANSCRIPT)
        with self.assertRaisesRegex(RuntimeError, "Tageslimit von 10"):
            btc._fetch_transcript("lastvid0001")
        self.assertEqual(get.call_count, 10)
        budget = json.loads((self.cache_dir / "daily_budget.json").read_text(encoding="utf-8"))
        self.assertEqual(budget["requests_reserved"], 10)

    @patch("bitcoin_youtube.requests.get")
    def test_http_401_blocks_further_provider_requests_for_utc_day(self, get):
        response = self.response(error=requests.HTTPError("unauthorized"))
        response.status_code = 401
        response.headers = {}
        get.return_value = response
        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            btc._fetch_transcript(VIDEO_ID)
        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            btc._fetch_transcript("othervid001")
        self.assertEqual(get.call_count, 1)

    def test_upload_discovery_failure_uses_already_persisted_queue(self):
        queued = {
            "video_id": VIDEO_ID, "title": "Bitcoin Gold Silver Outlook",
            "published": "2026-12-11T00:00:00Z",
            "url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "channel_id": "UC1234567890123456789012",
        }
        btc_dir = self.cache_dir / "btc_state"
        market_dir = self.cache_dir / "market_state"
        market_dir.mkdir()
        (market_dir / "state.json").write_text(json.dumps({
            "initialized": True, "historical_backfill_seeded": True,
            "video_queue": [queued], "processed_by_market": {"gold": [], "silver": []},
            "pending_by_market": {"gold": [], "silver": []},
        }), encoding="utf-8")
        configs = copy.deepcopy(market.MARKETS)
        for name in configs:
            configs[name]["briefing"] = self.cache_dir / f"{name}.txt"
        with (
            patch.object(btc, "STATE_DIR", btc_dir),
            patch.object(btc, "STATE_FILE", btc_dir / "state.json"),
            patch.object(btc, "BRIEFING_FILE", self.cache_dir / "Bitcoin.txt"),
            patch.object(market, "STATE_DIR", market_dir),
            patch.object(market, "STATE_FILE", market_dir / "state.json"),
            patch.object(market, "INCLUDED_FILE", market_dir / "included_for_gemini.json"),
            patch.object(market, "MARKETS", configs),
            patch.object(market, "_fetch_channel_entries", side_effect=RuntimeError("YouTube API unavailable")),
            patch.object(btc, "prepare_bitcoin_youtube_context", return_value=[]),
            patch.object(btc, "_fetch_transcript", return_value="Transcript: gold goldpreis xau support trend silver silber xag resistance"),
        ):
            result = market.prepare_youtube_market_context()
        self.assertIn(VIDEO_ID, result["gold"])
        self.assertIn(VIDEO_ID, result["silver"])
        self.assertTrue((configs["gold"]["briefing"]).exists())

    @patch("youtube_market_sources.requests.get")
    def test_upload_discovery_paginates_until_cutoff(self, get):
        channel_response = Mock()
        channel_response.json.return_value = {
            "items": [{"id": "UC1234567890123456789012", "contentDetails": {
                "relatedPlaylists": {"uploads": "UU1234567890123456789012"}
            }}]
        }
        first_page = Mock()
        first_page.json.return_value = {
            "items": [{
                "snippet": {"title": "Video newer", "publishedAt": "2026-12-11T00:00:00Z",
                            "resourceId": {"videoId": "newvideo0001"}},
                "contentDetails": {"videoId": "newvideo0001"},
            }],
            "nextPageToken": "page-2",
        }
        second_page = Mock()
        second_page.json.return_value = {
            "items": [{
                "snippet": {"title": "Video at cutoff", "publishedAt": "2026-12-01T00:00:00Z",
                            "resourceId": {"videoId": "cutoffvid01"}},
                "contentDetails": {"videoId": "cutoffvid01"},
            }, {
                "snippet": {"title": "Video before cutoff", "publishedAt": "2026-11-30T00:00:00Z",
                            "resourceId": {"videoId": "beforevid01"}},
                "contentDetails": {"videoId": "beforevid01"},
            }],
            "nextPageToken": "page-3",
        }
        get.side_effect = [channel_response, first_page, second_page]
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "youtube-test-key"}):
            entries = market._fetch_channel_entries()
        self.assertEqual({entry["video_id"] for entry in entries}, {"newvideo0001", "cutoffvid01"})
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args_list[2].kwargs["params"]["pageToken"], "page-2")
        self.assertEqual(get.call_args_list[1].kwargs["params"]["maxResults"], 50)

    @patch("bitcoin_youtube.requests.get")
    def test_http_429_honors_retry_after_without_another_request(self, get):
        response = self.response(error=requests.HTTPError("rate limited"))
        response.status_code = 429
        response.headers = {"Retry-After": "3600"}
        get.return_value = response
        with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
            btc._fetch_transcript(VIDEO_ID)
        with self.assertRaisesRegex(RuntimeError, "Retry-After"):
            btc._fetch_transcript("othervid001")
        self.assertEqual(get.call_count, 1)

    def test_corrupt_daily_budget_fails_closed_at_ten(self):
        (self.cache_dir / "daily_budget.json").write_text("not-json", encoding="utf-8")
        budget = btc._load_transcript_daily_budget()
        self.assertEqual(budget["requests_reserved"], 10)

    def test_prune_does_not_delete_daily_budget_file(self):
        budget_path = self.cache_dir / "daily_budget.json"
        budget_path.write_text(json.dumps({"utc_date": dt.datetime.now(dt.timezone.utc).date().isoformat(),
                                           "requests_reserved": 4}), encoding="utf-8")
        btc._prune_transcript_cache()
        self.assertTrue(budget_path.exists())

    def test_merge_queue_keeps_only_post_cutoff_videos_and_orders_oldest_first(self):
        entries = [
            {"video_id": "newvideo0001", "published": "2026-12-11T00:00:00Z"},
            {"video_id": "oldvideo0001", "published": "2026-11-30T23:59:59Z"},
            {"video_id": "midvideo0001", "published": "2026-12-01T00:00:00Z"},
        ]
        queue = market._merge_queue([], entries)
        self.assertEqual([item["video_id"] for item in queue], ["midvideo0001", "newvideo0001"])

    def test_prune_removes_entries_at_60_days(self):
        old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=60)
        raw = TRANSCRIPT.encode("utf-8")
        path = self.cache_dir / f"{VIDEO_ID}.json"
        path.write_text(json.dumps({
            "schema_version": 1, "video_id": VIDEO_ID,
            "fetched_at": old.isoformat(),
            "transcript_sha256": hashlib.sha256(raw).hexdigest(),
            "transcript": TRANSCRIPT,
        }), encoding="utf-8")
        btc._prune_transcript_cache()
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
