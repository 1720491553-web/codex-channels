"""Offline regression tests for the manual Codex provider picker.

Run from the project root with python -B tests/test_manual.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "scripts"))

import native
import route

MODEL_ONE = "example-model-one"
MODEL_TWO = "example-model-two"
NEW = "example-model-new"
API_NAMES = {"a": "示例渠道 A", "b": "示例渠道 B", "c": "示例渠道 C"}
HEADERS = {"Thread-Id": "same-test-thread", "Authorization": "Bearer local-sample"}


def provider(k):
    return (
        f'\n[model_providers.{k}]\nname = "{API_NAMES[k]}"\n'
        f'base_url = "https://{k}.example.invalid/v1"\n'
        f'env_key = "TEST_{k.upper()}_API_KEY"\nwire_api = "responses"\n'
    )


def item(m):
    return dict(slug=m, display_name=m.upper(), context_window=128000,
                supported_reasoning_levels=[{"effort": "low"}, {"effort": "high"}],
                tool_mode="code_mode_only", input_modalities=["text"],
                visibility="list", supported_in_api=True)


def picked(model, cid):
    return model + "__via__" + cid


class MockResponse:
    def __init__(self, status):
        self.status = status

    def read(self, *args):
        return b'{}'

    def getheader(self, key, default=None):
        return default

    def close(self):
        pass


class ManualPicker(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "channel-router"
        self.root.mkdir()
        self.cfg = self.home / "config.toml"
        self.original = (
            'model_provider = "codex_picker"\n'
            'model = "' + picked(MODEL_ONE, "a") + '"\n'
            'model_catalog_json = ' + json.dumps(str(self.root / "models.json")) + '\n'
            + provider("a") + provider("b")
            + '\n[model_providers.codex_picker]\nname = "本机手选"\n'
            'base_url = "http://127.0.0.1:10101/v1"\nwire_api = "responses"\n'
        )
        self.cfg.write_text(self.original, encoding="utf8")
        native.put(self.root / "base-models.json", {"models": [item(MODEL_ONE), item(MODEL_TWO)]})
        native.put(self.root / "settings.json", {"mode": "manual", "preferred": "a", "daily_limit": 0})
        self.listings = {"a": [MODEL_ONE], "b": [MODEL_ONE]}
        env = {f"TEST_{k.upper()}_API_KEY": "sample-" + k for k in API_NAMES}
        for guard in (
            patch.dict(os.environ, env),
            patch.object(native, "discover", side_effect=self.fetch),
            patch("http.client.HTTPSConnection.connect", side_effect=AssertionError("network forbidden")),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.sent = []
        self.reg = native.Registry(self.home)
        self.refresh()

    def fetch(self, channel, version):
        results = self.listings[channel["id"]]
        if isinstance(results, Exception):
            raise results
        return native.model_facts(json.dumps({"models": [item(m) for m in results]}))

    def refresh(self):
        self.reg.refresh(force=True, fetch=self.fetch)
        self.reg.publish()

    def models(self):
        rows = native.read_json(self.root / "models.json")["models"]
        self.assertEqual(len(rows), len({row["slug"] for row in rows}), "duplicate picker slug")
        return {row["slug"]: row["display_name"] for row in rows}

    def request(self, public, status=200, complete=True):
        def transport(channel, path, headers, data, upstream):
            self.assertEqual(data["reasoning"], {"effort": "high"})
            self.assertEqual(data["input"], "offline-test")
            self.sent.append((channel["id"], upstream))
            self.assertLess(len(self.sent), 12, "unbounded retry loop")
            if isinstance(status, Exception):
                raise status
            response = MockResponse(status)
            return response, response

        def receive(response, model, effort):
            self.assertEqual(effort, "high")
            return dict(complete=complete, matched=complete, tool_stream=False)

        body = {"model": public, "reasoning": {"effort": "high"}, "input": "offline-test",
                "stream": True, "store": False}
        route.run(self.reg, "/v1/responses", HEADERS, body, receive,
                  transport=transport, sleep=lambda _: None)

    def test_split_same_model_has_distinct_names_and_no_unlisted_template(self):
        names = self.models()
        self.assertEqual(set(names), {picked(MODEL_ONE, "a"), picked(MODEL_ONE, "b")})
        for cid in "ab":
            self.assertTrue(names[picked(MODEL_ONE, cid)].endswith(API_NAMES[cid]), names)

    def test_new_model_without_template_supports_data_id_only(self):
        def minimal(channel, version):
            if channel["id"] == "a":
                return native.model_facts(json.dumps({"data": [{"id": NEW}, {"id": MODEL_ONE}]}))
            return self.fetch(channel, version)
        self.reg.refresh(force=True, fetch=minimal)
        self.reg.publish()
        self.assertIn(picked(NEW, "a"), self.models())
        self.assertNotIn(picked(NEW, "b"), self.models())
        self.request(picked(NEW, "a"))
        self.assertEqual(self.sent, [("a", NEW)])

    def test_delisting_removes_only_that_provider_and_rejects_stale_selection(self):
        self.listings["a"] = [MODEL_TWO]
        self.refresh()
        self.assertEqual(set(self.models()), {picked(MODEL_TWO, "a"), picked(MODEL_ONE, "b")})
        with self.assertRaises(route.Stop):
            self.request(picked(MODEL_ONE, "a"))
        self.assertFalse(self.sent)
        self.request(picked(MODEL_ONE, "b"))
        self.assertEqual(self.sent, [("b", MODEL_ONE)])

    def test_successful_empty_catalog_removes_all_rows(self):
        self.listings = {"a": [], "b": []}
        self.refresh()
        self.assertEqual(self.models(), {})
        with self.assertRaises(route.Stop):
            self.request(picked(MODEL_ONE, "b"))
        self.assertFalse(self.sent)

    def test_timeout_keeps_last_listing_until_confirmed_empty(self):
        self.listings.update(a=TimeoutError(), b=[MODEL_TWO])
        self.refresh()
        self.assertEqual(set(self.models()), {picked(MODEL_ONE, "a"), picked(MODEL_TWO, "b")})
        self.listings["a"] = []
        self.refresh()
        self.assertEqual(set(self.models()), {picked(MODEL_TWO, "b")})

    def test_corrupt_catalog_does_not_count_as_empty(self):
        self.listings["a"] = ValueError("incomplete model list")
        self.refresh()
        self.assertIn(picked(MODEL_ONE, "a"), self.models())

    def test_new_and_removed_provider_without_restart(self):
        self.listings["c"] = [MODEL_ONE]
        self.cfg.write_text(self.original + provider("c"), encoding="utf8")
        self.refresh()
        self.assertIn(picked(MODEL_ONE, "c"), self.models())
        self.request(picked(MODEL_ONE, "c"))
        self.cfg.write_text(self.original, encoding="utf8")
        self.refresh()
        self.assertNotIn(picked(MODEL_ONE, "c"), self.models())
        with self.assertRaises(route.Stop):
            self.request(picked(MODEL_ONE, "c"))
        self.assertEqual(self.sent, [("c", MODEL_ONE)])

    def test_manual_switch_in_place_same_thread_and_no_config_writes(self):
        before = self.cfg.read_bytes()
        for cid in "bab":
            self.request(picked(MODEL_ONE, cid))
        self.assertEqual(self.sent, [(k, MODEL_ONE) for k in "bab"])
        self.assertEqual(before, self.cfg.read_bytes())

    def test_ambiguous_or_unknown_provider_never_guessed(self):
        for slug in (MODEL_ONE, picked(MODEL_ONE, "missing"), picked(NEW, "a")):
            with self.subTest(slug=slug), self.assertRaises(route.Stop):
                self.request(slug)
        self.assertFalse(self.sent)

    def test_http_payload_replaces_picker_id_and_uses_only_selected_token(self):
        connection = Mock()
        connection.getresponse.return_value = MockResponse(200)
        body = {"model": picked(MODEL_ONE, "b"), "input": "offline-test", "stream": True,
                "reasoning": {"effort": "high"}, "store": False}
        with patch.object(route, "conn", return_value=connection) as connect:
            route.run(self.reg, "/v1/responses", HEADERS, body,
                      lambda *_: {"complete": True, "matched": True, "tool_stream": False})
        self.assertEqual(connect.call_args.args[0]["id"], "b")
        connection.request.assert_called_once()
        args, kwargs = connection.request.call_args
        self.assertEqual(args[:2], ("POST", "/v1/responses"))
        payload = json.loads(args[2] if len(args) > 2 else kwargs["body"])
        sent_headers = args[3] if len(args) > 3 else kwargs["headers"]
        self.assertEqual(payload["model"], MODEL_ONE)
        self.assertEqual(payload["reasoning"], {"effort": "high"})
        self.assertEqual(sent_headers["Authorization"], "Bearer sample-b")
        self.assertNotIn("local-sample", str(sent_headers))

    def test_duplicate_rows_do_not_generate_duplicate_picker_options(self):
        self.listings["a"] = [MODEL_ONE, MODEL_ONE]
        self.refresh()
        self.assertEqual(set(self.models()), {picked(MODEL_ONE, "a"), picked(MODEL_ONE, "b")})

    def test_provider_renamed_without_changing_selection_id(self):
        self.cfg.write_text(self.original.replace('"示例渠道 A"', '"示例渠道 A新名"'), encoding="utf8")
        self.refresh()
        self.assertTrue(self.models()[picked(MODEL_ONE, "a")].endswith("示例渠道 A新名"))
        self.request(picked(MODEL_ONE, "a"))
        self.assertEqual(self.sent, [("a", MODEL_ONE)])

    def test_503_never_auto_switches(self):
        with self.assertRaises(route.Stop):
            self.request(picked(MODEL_ONE, "b"), 503)
        self.assertTrue(self.sent)
        self.assertEqual(set(self.sent), {("b", MODEL_ONE)})

    def test_404_never_auto_switches(self):
        with self.assertRaises(route.Stop):
            self.request(picked(MODEL_ONE, "a"), 404)
        self.assertTrue(self.sent)
        self.assertEqual(set(self.sent), {("a", MODEL_ONE)})

    def test_uncertain_result_never_replayed(self):
        with self.assertRaises(route.Stop):
            self.request(picked(MODEL_ONE, "a"), TimeoutError())
        self.assertEqual(self.sent, [("a", MODEL_ONE)])

    def test_partial_stream_not_replayed(self):
        self.request(picked(MODEL_ONE, "b"), complete=False)
        self.assertEqual(self.sent, [("b", MODEL_ONE)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
