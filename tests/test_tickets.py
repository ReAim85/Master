import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "crosscheck"))

import config  # noqa: E402
import tickets  # noqa: E402
from report import Reporter  # noqa: E402
from tickets import TicketError, fetch, find_key, ticket_type  # noqa: E402
from tickets.github import parse_slug  # noqa: E402
from tickets.jira import adf_to_text  # noqa: E402

TOKEN = "s3cret-token-XYZ"


def reporter():
    return Reporter("ticket", out=io.StringIO())


class FakeServer:
    """A local http.server answering from a {path-prefix: (status, json)} map and recording requests."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append({"path": self.path, "headers": dict(self.headers)})
                status, body = 404, {"message": "Not Found"}
                for prefix, answer in outer.routes.items():
                    if self.path.startswith(prefix):
                        status, body = answer
                        break
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


# ---- ADF helpers ----

def text(t):
    return {"type": "text", "text": t}


def para(*parts):
    return {"type": "paragraph", "content": [text(p) if isinstance(p, str) else p for p in parts]}


def heading(level, t):
    return {"type": "heading", "attrs": {"level": level}, "content": [text(t)]}


def bullets(*items):
    return {"type": "bulletList", "content": [{"type": "listItem", "content": [para(i)]} for i in items]}


def doc(*blocks):
    return {"type": "doc", "version": 1, "content": list(blocks)}


class FindKeyTest(unittest.TestCase):
    def test_default_pattern(self):
        cfg = config.Config()
        self.assertEqual(find_key("PROJ-45: add export (see ABC-1)", cfg), "PROJ-45")

    def test_no_match(self):
        cfg = config.Config()
        self.assertIsNone(find_key("add export", cfg))
        self.assertIsNone(find_key("fix #12", cfg))   # "#12" only for the github source

    def test_github_number_fallback(self):
        cfg = config.Config(ticket_source="github")
        self.assertEqual(find_key("Fix crash (#12)", cfg), "#12")
        self.assertEqual(find_key("PROJ-3 and #12", cfg), "PROJ-3")


class NoneSourceTest(unittest.TestCase):
    def test_none_raises_and_ticket_type_is_none(self):
        cfg = config.Config(ticket_source="none")
        with self.assertRaisesRegex(TicketError, "ticket source is none"):
            fetch("PROJ-1", cfg, reporter())
        self.assertIsNone(ticket_type("PROJ-1", cfg, reporter()))


class FileSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.tmp.name, "tickets"))
        self.cfg = config.Config(ticket_source="file")
        self.cfg.repo_root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        with open(os.path.join(self.tmp.name, "tickets", name), "w", encoding="utf-8") as fh:
            fh.write(content)

    def test_front_matter_and_acceptance_section(self):
        self.write("PROJ-45.md", (
            "---\ntype: Story\nstatus: In Progress\nsummary: CSV export\n---\n"
            "# Export orders\n\nUsers want a CSV.\n\n## Acceptance criteria\n\n- [ ] button on orders page\n"
            "- [ ] file has a header row\n\n### Notes on criteria\nsub-detail\n\n## Out of scope\nPDF\n"))
        t = fetch("PROJ-45", self.cfg, reporter())
        self.assertEqual((t.key, t.type, t.status, t.summary), ("PROJ-45", "Story", "In Progress", "CSV export"))
        self.assertIn("button on orders page", t.acceptance)
        self.assertIn("sub-detail", t.acceptance)        # deeper heading stays inside the section
        self.assertNotIn("PDF", t.acceptance)            # same-level heading ends it
        self.assertNotIn("Users want", t.acceptance)
        self.assertIn("Users want a CSV.", t.description)
        self.assertNotIn("type: Story", t.description)
        self.assertEqual(ticket_type("PROJ-45", self.cfg, reporter()), "Story")

    def test_summary_from_heading_and_whole_body(self):
        self.write("ABC-1.md", "# Fix login\n\nLogin must not crash on empty password.\n")
        t = fetch("ABC-1", self.cfg, reporter())
        self.assertEqual(t.summary, "Fix login")
        self.assertEqual(t.type, "")
        self.assertIn("must not crash", t.acceptance)

    def test_summary_falls_back_to_key(self):
        self.write("ABC-2.md", "just text\n")
        self.assertEqual(fetch("ABC-2", self.cfg, reporter()).summary, "ABC-2")

    def test_hash_key(self):
        self.write("12.md", "# Issue twelve\n")
        self.assertEqual(fetch("#12", self.cfg, reporter()).summary, "Issue twelve")

    def test_traversal_refused(self):
        with open(os.path.join(self.tmp.name, "secret.md"), "w") as fh:
            fh.write("secret")
        for key in ("../secret", "..", "a/b", "PROJ-1.md", "/etc/passwd", "", "x\0y"):
            with self.assertRaises(TicketError, msg=key):
                fetch(key, self.cfg, reporter())

    def test_symlink_out_of_folder_refused(self):
        outside = os.path.join(self.tmp.name, "secret.md")
        with open(outside, "w") as fh:
            fh.write("secret")
        os.symlink(outside, os.path.join(self.tmp.name, "tickets", "EVIL-1.md"))
        with self.assertRaisesRegex(TicketError, "outside"):
            fetch("EVIL-1", self.cfg, reporter())

    def test_missing_file(self):
        with self.assertRaisesRegex(TicketError, "not found"):
            fetch("NOPE-9", self.cfg, reporter())
        self.assertIsNone(ticket_type("NOPE-9", self.cfg, reporter()))


class AdfTest(unittest.TestCase):
    def test_flatten(self):
        adf = doc(
            heading(2, "Context"),
            para("Line one", {"type": "hardBreak"}, "line two ",
                 {"type": "mention", "attrs": {"id": "1", "text": "@Ann"}}, " ",
                 {"type": "emoji", "attrs": {"shortName": ":smile:", "text": "😄"}}),
            bullets("first", "second"),
            {"type": "orderedList", "content": [
                {"type": "listItem", "content": [para("one"), bullets("nested")]},
                {"type": "listItem", "content": [para("two")]}]},
            {"type": "codeBlock", "content": [text("x = 1\ny = 2")]},
            {"type": "table", "content": [
                {"type": "tableRow", "content": [
                    {"type": "tableHeader", "content": [para("Name")]},
                    {"type": "tableHeader", "content": [para("Value")]}]},
                {"type": "tableRow", "content": [
                    {"type": "tableCell", "content": [para("a")]},
                    {"type": "tableCell", "content": [para("1")]}]}]},
            {"type": "panel", "content": [{"type": "mysteryNode", "content": [para("deep text")]}]},
        )
        out = adf_to_text(adf)
        self.assertEqual(out, "\n".join([
            "## Context", "",
            "Line one", "line two @Ann 😄", "",
            "- first", "- second", "",
            "1. one", "   - nested", "2. two", "",
            "```", "x = 1", "y = 2", "```", "",
            "Name | Value", "a | 1", "",
            "deep text",
        ]))

    def test_plain_values(self):
        self.assertEqual(adf_to_text(None), "")
        self.assertEqual(adf_to_text(" plain "), "plain")


class JiraSourceTest(unittest.TestCase):
    PATH = "/ex/jira/cloud-1/rest/api/3/search/jql"

    def cfg(self, server, **kw):
        cfg = config.Config(ticket_source="jira", jira_cloud_id="cloud-1", **kw)
        cfg.jira_api_base = server.url
        return cfg

    def issue(self, fields, key="PROJ-45"):
        base = {"summary": "Add export", "issuetype": {"name": "Story"}, "status": {"name": "To Do"}}
        base.update(fields)
        return {"issues": [{"key": key, "fields": base}]}

    def test_fetch_with_acceptance_section(self):
        description = doc(para("Users want CSV."), heading(3, "Acceptance Criteria"), bullets("button", "header row"),
                          heading(3, "Notes"), para("later"))
        with FakeServer({self.PATH: (200, self.issue({"description": description}))}) as srv:
            t = fetch("PROJ-45", self.cfg(srv, jira_site="team.atlassian.net"), reporter())
            req = srv.requests[0]
        self.assertEqual((t.key, t.summary, t.type, t.status), ("PROJ-45", "Add export", "Story", "To Do"))
        self.assertEqual(t.url, "https://team.atlassian.net/browse/PROJ-45")
        self.assertEqual(t.acceptance, "- button\n- header row")
        self.assertIn("Users want CSV.", t.description)
        self.assertIn("later", t.description)
        self.assertEqual(req["path"], self.PATH + "?jql=key%3DPROJ-45&fields=summary,description,issuetype,status")
        self.assertEqual(req["headers"].get("User-Agent"), "master-crosscheck")
        self.assertNotIn("Authorization", req["headers"])   # no token: the stored secret adds it in Checks

    def test_whole_description_without_section_and_no_url(self):
        with FakeServer({self.PATH: (200, self.issue({"description": doc(para("Do the thing."))}))}) as srv:
            t = fetch("PROJ-45", self.cfg(srv), reporter())
        self.assertEqual(t.acceptance, "Do the thing.")
        self.assertEqual(t.url, "")

    def test_custom_ac_field_and_bearer(self):
        fields = {"description": doc(para("desc")), "customfield_10050": doc(bullets("must A", "must B"))}
        with FakeServer({self.PATH: (200, self.issue(fields))}) as srv:
            t = fetch("PROJ-45", self.cfg(srv, jira_ac_field="customfield_10050", jira_api_token=TOKEN), reporter())
            req = srv.requests[0]
        self.assertEqual(t.acceptance, "- must A\n- must B")
        self.assertTrue(req["path"].endswith("fields=summary,description,issuetype,status,customfield_10050"))
        self.assertEqual(req["headers"].get("Authorization"), f"Bearer {TOKEN}")

    def test_not_found(self):
        with FakeServer({self.PATH: (200, {"issues": []})}) as srv:
            with self.assertRaisesRegex(TicketError, "ticket PROJ-9 not found"):
                fetch("PROJ-9", self.cfg(srv), reporter())

    def test_http_401_hides_token(self):
        with FakeServer({self.PATH: (401, {"message": "Unauthorized"})}) as srv:
            cfg = self.cfg(srv, jira_api_token=TOKEN)
            with self.assertRaises(TicketError) as ctx:
                fetch("PROJ-45", cfg, reporter())
            self.assertIsNone(ticket_type("PROJ-45", cfg, reporter()))
        self.assertIn("401", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_unreachable(self):
        cfg = config.Config(ticket_source="jira", jira_cloud_id="cloud-1", jira_api_token=TOKEN)
        cfg.jira_api_base = "http://127.0.0.1:1"
        with self.assertRaises(TicketError) as ctx:
            fetch("PROJ-45", cfg, reporter())
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_missing_cloud_id(self):
        with self.assertRaisesRegex(TicketError, "JIRA_CLOUD_ID"):
            fetch("PROJ-45", config.Config(ticket_source="jira"), reporter())


class GitHubSourceTest(unittest.TestCase):
    PATH = "/repos/acme/shop/issues/12"

    def cfg(self, server, **kw):
        return config.Config(ticket_source="github", github_repo="acme/shop", github_api_url=server.url, **kw)

    def answer(self, labels, body):
        return {"number": 12, "title": "Crash on empty cart", "body": body, "state": "open",
                "html_url": "https://github.com/acme/shop/issues/12", "labels": [{"name": n} for n in labels]}

    def test_bug_with_acceptance_section(self):
        body = "It crashes.\n\n## Acceptance criteria\n- [ ] no crash\n- [ ] message shown\n\n## Logs\ntrace"
        with FakeServer({self.PATH: (200, self.answer(["Bug", "ui"], body))}) as srv:
            t = fetch("#12", self.cfg(srv), reporter())
            req = srv.requests[0]
        self.assertEqual((t.key, t.summary, t.type, t.status), ("#12", "Crash on empty cart", "Bug", "open"))
        self.assertEqual(t.acceptance, "- [ ] no crash\n- [ ] message shown")
        self.assertEqual(t.url, "https://github.com/acme/shop/issues/12")
        self.assertNotIn("Authorization", req["headers"])

    def test_label_types_and_task_list(self):
        body = "Please add export.\n\n- [ ] CSV button\n- [x] header row\nthanks"
        with FakeServer({self.PATH: (200, self.answer(["enhancement"], body))}) as srv:
            t = fetch("12", self.cfg(srv, github_token=TOKEN), reporter())
            req = srv.requests[0]
        self.assertEqual(t.type, "Story")
        self.assertEqual(t.acceptance, "- [ ] CSV button\n- [x] header row")
        self.assertEqual(req["headers"].get("Authorization"), f"Bearer {TOKEN}")
        with FakeServer({self.PATH: (200, self.answer(["feature"], "x"))}) as srv:
            self.assertEqual(ticket_type("#12", self.cfg(srv), reporter()), "Story")
        with FakeServer({self.PATH: (200, self.answer([], "plain body"))}) as srv:
            t = fetch("#12", self.cfg(srv), reporter())
        self.assertEqual((t.type, t.acceptance), ("Task", "plain body"))

    def test_not_found(self):
        with FakeServer({}) as srv:
            with self.assertRaisesRegex(TicketError, "ticket #99 not found"):
                fetch("#99", self.cfg(srv), reporter())

    def test_bad_key(self):
        with self.assertRaises(TicketError):
            fetch("PROJ-1", config.Config(ticket_source="github", github_repo="a/b"), reporter())

    def test_parse_slug(self):
        for url in ("https://github.com/acme/shop.git", "https://github.com/acme/shop", "git@github.com:acme/shop.git",
                    "ssh://git@github.com/acme/shop.git\n", "https://x-access-token:t@github.com/acme/shop/"):
            self.assertEqual(parse_slug(url), "acme/shop", url)


if __name__ == "__main__":
    unittest.main()
