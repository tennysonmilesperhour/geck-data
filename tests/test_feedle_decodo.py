"""Feedle through Decodo. Run from repo root:

    python3 -m unittest tests.test_feedle_decodo
"""
from __future__ import annotations

import base64
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scrape_cross_platform as scp  # noqa: E402
from lib.decodo_client import DecodoClient  # noqa: E402

FLIGHT = '0:{"a":"$@1"}\n1:{"data":[{"id":"p1"}],"count":1}\n'


def decodo_body(status: int, content: str) -> mock.Mock:
    resp = mock.Mock(status_code=200)
    resp.json.return_value = {"results": [{"status_code": status, "content": content}]}
    return resp


class DecodoPost(unittest.TestCase):
    def test_post_body_is_base64_and_headers_are_forced(self) -> None:
        client = DecodoClient(auth="Basic abc", min_request_interval=0)
        with mock.patch.object(client.session, "post", return_value=decodo_body(200, "ok")) as post:
            out = client.fetch(
                "https://air.feedle.me/",
                headless=None,
                http_method="post",
                body='[{"sold":null}]',
                headers={"Next-Action": "abc"},
            )
        self.assertEqual(out.html, "ok")
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["http_method"], "POST")
        self.assertEqual(base64.b64decode(sent["payload"]).decode(), '[{"sold":null}]')
        self.assertEqual(sent["headers"], {"Next-Action": "abc"})
        self.assertTrue(sent["force_headers"])
        self.assertNotIn("headless", sent)

    def test_decodo_429_reason_reaches_the_error(self) -> None:
        client = DecodoClient(auth="Basic abc", min_request_interval=0)
        limited = mock.Mock(status_code=429, text='{"message":"Subscription expired"}')
        with mock.patch.object(client.session, "post", return_value=limited), \
                mock.patch("lib.decodo_client.time.sleep"):
            with self.assertRaises(RuntimeError) as caught:
                client.fetch("https://air.feedle.me/", max_retries=2)
        self.assertIn("Subscription expired", str(caught.exception))
        self.assertIn("HTTP 429", str(caught.exception))

    def test_api_key_uses_the_web_data_api(self) -> None:
        with mock.patch.dict(os.environ, {"DECODO_API_KEY": "k123", "DECODO_AUTH": "Basic old"}):
            client = DecodoClient(min_request_interval=0)
        self.assertEqual(client.endpoint, "https://data.decodo.com/v1/scrape")
        self.assertEqual(client.session.headers["Authorization"], "Bearer k123")
        with mock.patch.object(client.session, "post", return_value=decodo_body(200, "ok")) as post:
            client.fetch("https://air.feedle.me/", headless=None)
        self.assertEqual(post.call_args.args[0], "https://data.decodo.com/v1/scrape")

    def test_legacy_token_without_api_key(self) -> None:
        with mock.patch.dict(os.environ, {"DECODO_API_KEY": "", "DECODO_AUTH": "dXNlcjpwYXNz"}):
            client = DecodoClient(min_request_interval=0)
        self.assertEqual(client.endpoint, "https://scraper-api.decodo.com/v2/scrape")
        self.assertEqual(client.session.headers["Authorization"], "Basic dXNlcjpwYXNz")

    def test_plain_get_sends_no_post_fields(self) -> None:
        client = DecodoClient(auth="Basic abc", min_request_interval=0)
        with mock.patch.object(client.session, "post", return_value=decodo_body(200, "ok")) as post:
            client.fetch("https://example.com/")
        sent = post.call_args.kwargs["json"]
        for key in ("http_method", "payload", "headers", "force_headers"):
            self.assertNotIn(key, sent)


class FeedleTransport(unittest.TestCase):
    def setUp(self) -> None:
        scp._FEEDLE_DECODO.clear()
        self.env = mock.patch.dict(
            os.environ,
            {"DECODO_AUTH": "Basic abc", "DECODO_API_KEY": "", "FEEDLE_FETCH": "auto", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": ""},
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        scp._FEEDLE_DECODO.clear()

    def test_mode(self) -> None:
        self.assertEqual(scp.feedle_fetch_mode(), "decodo")
        with mock.patch.dict(os.environ, {"DECODO_AUTH": "", "DECODO_API_KEY": "k"}):
            self.assertEqual(scp.feedle_fetch_mode(), "decodo")
        with mock.patch.dict(os.environ, {"DECODO_AUTH": ""}):
            self.assertEqual(scp.feedle_fetch_mode(), "direct")
            with mock.patch.dict(os.environ, {"FEEDLE_FETCH": "decodo"}):
                with self.assertRaises(RuntimeError):
                    scp.feedle_fetch_mode()
        with mock.patch.dict(os.environ, {"FEEDLE_FETCH": "direct"}):
            self.assertEqual(scp.feedle_fetch_mode(), "direct")

    def test_get_pet_list_goes_through_decodo(self) -> None:
        client = scp.feedle_decodo()
        with mock.patch.object(client.session, "post", return_value=decodo_body(200, FLIGHT)) as post, \
                mock.patch.object(scp.SESSION, "post", side_effect=AssertionError("direct POST")):
            result = scp.feedle_get_pet_list("act123", {"sold": None})
        self.assertEqual(result["data"], [{"id": "p1"}])
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["url"], "https://air.feedle.me/")
        self.assertEqual(sent["headers"]["Next-Action"], "act123")
        self.assertEqual(json.loads(base64.b64decode(sent["payload"])), [{"sold": None}])

    def test_feedle_429_is_retried_then_raised(self) -> None:
        client = scp.feedle_decodo()
        with mock.patch.object(client.session, "post", return_value=decodo_body(429, "slow down")) as post, \
                mock.patch.object(scp.time, "sleep"):
            with self.assertRaises(RuntimeError):
                scp.feedle_get("https://air.feedle.me/")
        self.assertEqual(post.call_count, scp.FEEDLE_DECODO_TRIES)
        self.assertEqual(scp._FEEDLE_DECODO["requests"], scp.FEEDLE_DECODO_TRIES)

    def test_chunks_try_direct_first(self) -> None:
        direct = mock.Mock(text="js")
        with mock.patch.object(scp, "polite_get", return_value=direct), \
                mock.patch.object(scp, "_feedle_via_decodo", side_effect=AssertionError("decodo")):
            self.assertEqual(scp.feedle_get("https://air.feedle.me/_next/a.js", prefer_direct=True), "js")
        with mock.patch.object(scp, "polite_get", side_effect=RuntimeError("429")), \
                mock.patch.object(scp, "_feedle_via_decodo", return_value="js2"):
            self.assertEqual(scp.feedle_get("https://air.feedle.me/_next/a.js", prefer_direct=True), "js2")


if __name__ == "__main__":
    unittest.main()
