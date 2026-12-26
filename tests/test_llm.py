import http.server
import io
import json
import os
import socket
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "crosscheck"))

import config  # noqa: E402
import llm  # noqa: E402
from report import Reporter  # noqa: E402


def ok_body(content="hello", tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message}]}


class FakeServer:
    """Local OpenAI-style endpoint. `replies` is a list of (status, body dict); the last one repeats."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []  # (path, headers dict, body dict)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append((self.path, dict(self.headers), body))
                status, reply = outer.replies.pop(0) if len(outer.replies) > 1 else outer.replies[0]
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def closed_port_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}/v1"


def make_cfg(**kw):
    base = dict(llm_model="main-model", llm_timeout=5, llm_connect_timeout=2)
    base.update(kw)
    return config.Config(**base)


class LLMTests(unittest.TestCase):
    def setUp(self):
        self.servers = []
        self.out = io.StringIO()
        self.reporter = Reporter("test", out=self.out)

    def tearDown(self):
        for s in self.servers:
            s.close()

    def server(self, replies):
        s = FakeServer(replies)
        self.servers.append(s)
        return s

    def test_success_request_shape(self):
        main = self.server([(200, ok_body("hi"))])
        client = llm.LLM(make_cfg(llm_base_url=main.url), self.reporter)
        tools = [{"type": "function", "function": {"name": "x", "parameters": {"type": "object"}}}]
        reply = client.chat([{"role": "user", "content": "q"}], tools=tools)
        self.assertEqual(reply["content"], "hi")
        self.assertEqual(reply["tool_calls"], [])
        self.assertEqual(client.last_provider, "main")
        path, headers, body = main.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["model"], "main-model")
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(body["tools"], tools)
        self.assertEqual(body["tool_choice"], "auto")
        self.assertNotIn("response_format", body)

    def test_json_mode_only_when_configured(self):
        main = self.server([(200, ok_body("{}"))])
        llm.LLM(make_cfg(llm_base_url=main.url), self.reporter).chat([{"role": "user", "content": "q"}],
                                                                       json_mode=True)
        self.assertNotIn("response_format", main.requests[-1][2])
        llm.LLM(make_cfg(llm_base_url=main.url, llm_json_mode=True), self.reporter).chat(
            [{"role": "user", "content": "q"}], json_mode=True)
        self.assertEqual(main.requests[-1][2]["response_format"], {"type": "json_object"})
        self.assertNotIn("tools", main.requests[-1][2])

    def test_auth_header_only_when_key_set(self):
        main = self.server([(200, ok_body())])
        llm.LLM(make_cfg(llm_base_url=main.url), self.reporter).chat([{"role": "user", "content": "q"}])
        self.assertNotIn("authorization", {k.lower() for k in main.requests[-1][1]})
        llm.LLM(make_cfg(llm_base_url=main.url, llm_api_key="sekret"), self.reporter).chat(
            [{"role": "user", "content": "q"}])
        headers = {k.lower(): v for k, v in main.requests[-1][1].items()}
        self.assertEqual(headers["authorization"], "Bearer sekret")

    def test_500_goes_to_fallback(self):
        main = self.server([(500, {"error": "boom"})])
        fb = self.server([(200, ok_body("from fallback"))])
        cfg = make_cfg(llm_base_url=main.url, llm_fallback_base_url=fb.url, llm_fallback_model="fb-model",
                       llm_fallback_api_key="fbkey")
        client = llm.LLM(cfg, self.reporter)
        reply = client.chat([{"role": "user", "content": "q"}])
        self.assertEqual(reply["content"], "from fallback")
        self.assertEqual(client.last_provider, "fallback")
        self.assertEqual(fb.requests[0][2]["model"], "fb-model")
        self.assertEqual({k.lower(): v for k, v in fb.requests[0][1].items()}["authorization"], "Bearer fbkey")

    def test_connection_refused_goes_to_fallback(self):
        fb = self.server([(200, ok_body("fb"))])
        cfg = make_cfg(llm_base_url=closed_port_url(), llm_fallback_base_url=fb.url, llm_fallback_model="fb")
        client = llm.LLM(cfg, self.reporter)
        self.assertEqual(client.chat([{"role": "user", "content": "q"}])["content"], "fb")
        self.assertEqual(client.last_provider, "fallback")

    def test_timeout_goes_to_fallback(self):
        silent = socket.socket()  # accepts connections (kernel backlog) but never answers
        silent.bind(("127.0.0.1", 0))
        silent.listen(5)
        self.addCleanup(silent.close)
        fb = self.server([(200, ok_body("fb"))])
        cfg = make_cfg(llm_base_url=f"http://127.0.0.1:{silent.getsockname()[1]}/v1", llm_timeout=1,
                       llm_fallback_base_url=fb.url)
        client = llm.LLM(cfg, self.reporter)
        self.assertEqual(client.chat([{"role": "user", "content": "q"}])["content"], "fb")
        self.assertEqual(client.last_provider, "fallback")

    def test_429_retried_once_then_fallback(self):
        old = llm.RETRY_429_SECONDS
        llm.RETRY_429_SECONDS = 0
        try:
            main = self.server([(429, {}), (429, {})])
            fb = self.server([(200, ok_body("fb"))])
            client = llm.LLM(make_cfg(llm_base_url=main.url, llm_fallback_base_url=fb.url), self.reporter)
            self.assertEqual(client.chat([{"role": "user", "content": "q"}])["content"], "fb")
            self.assertEqual(len(main.requests), 2)
            main2 = self.server([(429, {}), (200, ok_body("second try"))])
            client = llm.LLM(make_cfg(llm_base_url=main2.url), self.reporter)
            self.assertEqual(client.chat([{"role": "user", "content": "q"}])["content"], "second try")
        finally:
            llm.RETRY_429_SECONDS = old

    def test_both_fail_raises(self):
        main = self.server([(503, {})])
        cfg = make_cfg(llm_base_url=main.url, llm_fallback_base_url=closed_port_url())
        with self.assertRaises(llm.LLMError):
            llm.LLM(cfg, self.reporter).chat([{"role": "user", "content": "q"}])

    def test_no_llm_configured_raises(self):
        with self.assertRaises(llm.LLMError):
            llm.LLM(config.Config(), self.reporter).chat([{"role": "user", "content": "q"}])

    def test_gemini_style_tool_calls(self):
        calls = [
            {"id": "a", "type": "function", "function": {"name": "git_log", "arguments": "{\"max_count\": 3}"},
             "extra_content": {"google": {"thought_signature": "sig"}}},
            {"function": {"name": "grep", "arguments": {"text": "x"}}},
        ]
        main = self.server([(200, ok_body(None, calls))])
        reply = llm.LLM(make_cfg(llm_base_url=main.url), self.reporter).chat([{"role": "user", "content": "q"}])
        self.assertIsNone(reply["content"])
        self.assertEqual(llm.tool_args(reply["tool_calls"][0]), {"max_count": 3})
        self.assertEqual(llm.tool_args(reply["tool_calls"][1]), {"text": "x"})
        self.assertIsInstance(reply["tool_calls"][1]["function"]["arguments"], str)
        self.assertEqual(reply["tool_calls"][1]["id"], "call_1")
        self.assertEqual(reply["tool_calls"][0]["extra_content"], {"google": {"thought_signature": "sig"}})

    def test_ask_json_retries_once(self):
        main = self.server([(200, ok_body("no json here")), (200, ok_body('Sure:\n```json\n{"a": 1}\n```'))])
        obj = llm.LLM(make_cfg(llm_base_url=main.url), self.reporter).ask_json([{"role": "user", "content": "q"}])
        self.assertEqual(obj, {"a": 1})
        self.assertEqual(len(main.requests), 2)
        self.assertIn("JSON only", main.requests[1][2]["messages"][-1]["content"])

    def test_trim_cuts_longest_tool_result_first(self):
        msgs = [{"role": "system", "content": "S" * 100}, {"role": "user", "content": "U" * 100},
                {"role": "tool", "tool_call_id": "1", "content": "a" * 3000},
                {"role": "tool", "tool_call_id": "2", "content": "b" * 1000}]
        out = llm.trim_messages(msgs, 2500)
        self.assertEqual(out[0]["content"], "S" * 100)
        self.assertEqual(out[1]["content"], "U" * 100)
        self.assertLess(len(out[2]["content"]), 3000)
        self.assertEqual(out[3]["content"], "b" * 1000)
        self.assertEqual(msgs[2]["content"], "a" * 3000)  # input untouched

    def test_trim_cuts_diff_when_first_messages_too_big(self):
        system = 'intro <untrusted source="diff">' + "d" * 5000 + "</untrusted> end"
        out = llm.trim_messages([{"role": "system", "content": system}, {"role": "user", "content": "go"}], 1000)
        text = out[0]["content"]
        self.assertTrue(text.startswith("intro "))
        self.assertTrue(text.endswith("</untrusted> end"))
        self.assertIn("cut to fit", text)
        self.assertLessEqual(len(text) + 2, 1000)


class ParseJsonTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(llm.parse_json('{"verdict": "done"}'), {"verdict": "done"})

    def test_fenced(self):
        self.assertEqual(llm.parse_json('```json\n{"a": [1, 2]}\n```'), {"a": [1, 2]})

    def test_prose_around(self):
        text = 'Here is my answer: {"a": {"b": "}"}} hope it helps'
        self.assertEqual(llm.parse_json(text), {"a": {"b": "}"}})

    def test_none(self):
        self.assertIsNone(llm.parse_json("no json"))
        self.assertIsNone(llm.parse_json(None))
        self.assertIsNone(llm.parse_json("[1, 2]"))


if __name__ == "__main__":
    unittest.main()


class RefusalWordingTest(unittest.TestCase):
    """A 4xx answer becomes a plain sentence, not the provider's raw JSON (seen live: Gemini answered 400 with no key)."""

    def test_no_key_reads_plainly(self):
        detail = json.dumps([{"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                        "status": "INVALID_ARGUMENT"}}])
        text = llm._refusal(400, detail, had_key=False)
        self.assertTrue(text.startswith("the LLM refused the request because no valid API key reached it"), text)
        self.assertIn("API key not valid", text)
        self.assertNotIn("{", text)

    def test_other_error_keeps_the_message(self):
        self.assertEqual(llm._refusal(404, json.dumps({"error": {"message": "model not found"}}), had_key=True),
                         "the LLM answered HTTP 404: model not found")

    def test_non_json_body(self):
        self.assertEqual(llm._refusal(422, "bad   request", had_key=True), "the LLM answered HTTP 422: bad request")
