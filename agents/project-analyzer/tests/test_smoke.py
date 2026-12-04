"""Smoke tests: config loading + report formatting with a mocked Loki response.

Runnable both via pytest and directly:
    python3 -m pytest agents/project-analyzer/tests/ -q
    python3 agents/project-analyzer/tests/test_smoke.py
"""
from __future__ import annotations

import io
import json
import os
import runpy
import socket
import sys
import unittest
from contextlib import ExitStack, contextmanager, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.analyzer import (  # noqa: E402
    _action_name, _duration_ms, _error_key, _is_error_entry, _try_logfmt,
    summarize_actions, summarize_performance,
)
from lib import dashboard_reporter  # noqa: E402
from lib.config import load_config  # noqa: E402
from lib.loki_client import LokiClient, LogEntry, QueryResult  # noqa: E402
from lib.report import format_remediation_brief, format_report  # noqa: E402
from run import (  # noqa: E402
    _analyze_project, _resolve_config_path, build_arg_parser, write_report_files,
)


CONFIG_PATH = ROOT / "config.example.yaml"
REPORTER_URL = "https://dashboard.invalid/api/v1"


@contextmanager
def _isolated_reporter_io(root, *, unavailable=False):
    """Guard only reporter-sensitive cases; never let swallowed I/O escapes pass."""
    root = Path(os.path.abspath(root))
    config = Path(os.path.abspath(CONFIG_PATH))
    real_mkdir, real_open = Path.mkdir, Path.open
    violations = []

    def deny(kind):
        violations.append(kind)
        raise AssertionError(f"Reporter fixture blocked {kind}")

    def guarded_mkdir(path, *args, **kwargs):
        if not Path(os.path.abspath(path)).is_relative_to(root):
            deny("filesystem escape")
        return real_mkdir(path, *args, **kwargs)

    def guarded_open(path, mode="r", *args, **kwargs):
        target = Path(os.path.abspath(path))
        if not (target.is_relative_to(root) or
                (target == config and mode in {"r", "rt", "rb"})):
            deny("filesystem escape")
        return real_open(path, mode, *args, **kwargs)

    def deny_network(*args, **kwargs):
        deny("network escape")

    def respond(url, **kwargs):
        registration = url == f"{REPORTER_URL}/agents/register"
        if not registration and url not in {
            f"{REPORTER_URL}/agents/synthetic-agent/heartbeat",
            f"{REPORTER_URL}/agents/synthetic-agent/tasks",
        }:
            deny("unexpected HTTP route")
        fields = {"json", "timeout"} if registration else {"json", "headers", "timeout"}
        if (set(kwargs) != fields or not isinstance(kwargs["json"], dict) or
                kwargs["timeout"] != (10 if registration else 5)):
            deny("unexpected HTTP arguments")
        if unavailable:
            raise requests.ConnectionError("synthetic unavailable reporter")
        response = requests.Response()
        response.status_code = 201 if registration else 204
        response.encoding = "utf-8"
        response._content = json.dumps({
            "agent_id": "synthetic-agent", "api_key": "synthetic-only",
        }).encode() if registration else b""
        return response

    with ExitStack() as stack:
        stack.enter_context(patch.object(Path, "mkdir", guarded_mkdir))
        stack.enter_context(patch.object(Path, "open", guarded_open))
        # Stop before requests can prepare auth/netrc, not merely at Session.send.
        stack.enter_context(patch.object(requests.sessions.Session, "request", deny_network))
        for owner, name in ((socket, "getaddrinfo"), (socket, "create_connection"),
                            (socket.socket, "connect"), (socket.socket, "connect_ex")):
            stack.enter_context(patch.object(owner, name, deny_network))
        stack.enter_context(patch.object(dashboard_reporter, "STATE_DIR", root / "reporter-state"))
        stack.enter_context(patch.dict(os.environ, {
            "AGENT_OPS_BASE_URL": REPORTER_URL, "AGENT_OPS_NAME": "synthetic-daily",
        }))
        post = stack.enter_context(patch.object(dashboard_reporter.requests, "post", side_effect=respond))
        try:
            yield post
        finally:
            if violations:
                raise AssertionError(f"Reporter fixture recorded blocked I/O: {violations}")


def _fake_loki_payload(lines):
    values = [[str(ts), line] for ts, line in lines]
    return {
        "status": "success",
        "data": {
            "resultType": "streams",
            "result": [
                {
                    "stream": {"app": "Financial", "level": "info"},
                    "values": values,
                }
            ],
        },
    }


class AuditProjectTests(unittest.TestCase):
    def test_dashboard_repo_preference_fallback_and_scan_exclusions(self):
        audit_script = ROOT.parents[1] / "scripts" / "audit-projects.py"
        for repos in (("shared-telemetry",), ("LokiKit",), ("shared-telemetry", "LokiKit"), ()):
            with self.subTest(repos=repos), TemporaryDirectory() as tmp:
                dev_dir = Path(tmp)
                (dev_dir / "example-app").mkdir()
                for name in repos:
                    dashboards = dev_dir / name / "stack" / "grafana" / "dashboards"
                    dashboards.mkdir(parents=True)
                    (dashboards / "example-app.json").write_text("{}")
                with patch.dict(os.environ, {"DEV_DIR": str(dev_dir)}):
                    audit = runpy.run_path(str(audit_script))
                expected_repo = "shared-telemetry" if "shared-telemetry" in repos else "LokiKit"
                self.assertEqual(audit["TELEMETRY_DIR"], dev_dir / expected_repo)
                self.assertEqual(audit["check_dashboard"]("Example_App"), bool(repos))
                self.assertFalse(audit["check_dashboard"]("missing-app"))
                output = io.StringIO()
                with redirect_stdout(output):
                    audit["main"]()
                self.assertIn("example-app", output.getvalue())
                self.assertNotIn("shared-telemetry", output.getvalue())
                self.assertNotIn("LokiKit", output.getvalue())


class ConfigTests(unittest.TestCase):
    def test_loads_all_known_projects(self):
        cfg = load_config(CONFIG_PATH)
        names = [p.name for p in cfg.projects]
        self.assertEqual(
            set(names),
            {"example-web", "example-ios"},
        )
        self.assertTrue(cfg.loki.url.startswith("http"))
        self.assertGreater(cfg.loki.query_limit, 0)

    def test_env_overrides_loki_url(self):
        with patch.dict("os.environ", {"LOKI_URL": "http://loki.example:3100"}):
            cfg = load_config(CONFIG_PATH)
        self.assertEqual(cfg.loki.url, "http://loki.example:3100")

    def test_config_path_precedence(self):
        with TemporaryDirectory() as tmp:
            local = Path(tmp) / "config.yaml"
            local.touch()
            env_config = Path(tmp) / "custom.yaml"
            with patch("run.DEFAULT_CONFIG", local), patch.dict(
                "os.environ", {"PROJECT_ANALYZER_CONFIG": str(env_config)}, clear=True
            ):
                parser = build_arg_parser()
                self.assertEqual(_resolve_config_path(parser.parse_args([]).config), env_config)
                args = parser.parse_args(["--config", str(CONFIG_PATH)])
                self.assertEqual(_resolve_config_path(args.config), CONFIG_PATH)
            with patch("run.DEFAULT_CONFIG", local), patch.dict("os.environ", {}, clear=True):
                self.assertEqual(_resolve_config_path(None), local)

    def test_config_path_falls_back_to_example(self):
        with TemporaryDirectory() as tmp:
            local = Path(tmp) / "config.yaml"
            example = Path(tmp) / "config.example.yaml"
            example.touch()
            with patch("run.DEFAULT_CONFIG", local), patch.dict("os.environ", {}, clear=True):
                with self.assertLogs("project-analyzer", level="WARNING") as captured:
                    self.assertEqual(_resolve_config_path(None), example)
                self.assertIn("example config", captured.output[0])


class AnalyzerTests(unittest.TestCase):
    def test_summarize_actions_error_spike(self):
        entries = tuple(
            LogEntry(
                ts_ns=i,
                line=json.dumps({"level": "error", "error_type": "HTTP500"}),
                labels={"app": "Financial"},
            )
            for i in range(10)
        ) + tuple(
            LogEntry(
                ts_ns=100 + i,
                line=json.dumps({"level": "info", "action": "click"}),
                labels={"app": "Financial"},
            )
            for i in range(5)
        )
        result = QueryResult(query="q", entries=entries, truncated=False)
        stats = summarize_actions(result)
        self.assertEqual(stats.total, 15)
        self.assertEqual(stats.errors, 10)
        self.assertAlmostEqual(stats.error_rate, 10 / 15, places=4)
        self.assertEqual(stats.top_errors[0][0], "HTTP500")

    def test_summarize_performance_percentiles(self):
        entries = tuple(
            LogEntry(
                ts_ns=i,
                line=json.dumps({"action": "load", "duration_ms": float(i)}),
                labels={},
            )
            for i in range(1, 101)
        )
        result = QueryResult(query="q", entries=entries, truncated=False)
        perf = summarize_performance(result)
        self.assertEqual(perf.samples, 100)
        self.assertGreaterEqual(perf.p95_ms, 90)
        self.assertLessEqual(perf.p95_ms, 100)
        self.assertEqual(perf.slowest_ops[0][0], "load")


class SDKWireFormatTests(unittest.TestCase):
    def test_logfmt_quotes_escapes_empty_and_embedded_equals(self):
        self.assertEqual(
            _try_logfmt(r'action="load view" message="failed \"safely\"" code=E=42 empty=""'),
            {"action": "load view", "message": 'failed "safely"', "code": "E=42", "empty": ""},
        )
        for line in ("", "plain event", 'action="unterminated', '{"broken":'):
            with self.subTest(line=line):
                self.assertIsNone(_try_logfmt(line))

    def test_swift_logfmt_apostrophes_and_trailing_tokens_preserve_performance(self):
        for suffix in ("", " trailing", " trailing'", ' ignored="unterminated'):
            with self.subTest(suffix=suffix):
                line = "action=render duration_ms=25 note=can't_retry" + suffix
                fields = _try_logfmt(line)
                self.assertIsNotNone(fields)
                self.assertEqual(fields["note"], "can't_retry")
                entry = LogEntry(1, line, {"event": "performance"})
                perf = summarize_performance(QueryResult("q", (entry,), False))
                self.assertEqual(perf.samples, 1)
                self.assertEqual(perf.p95_ms, 25)
                self.assertEqual(perf.slowest_ops, (("render", 25),))
        self.assertEqual(
            _try_logfmt(r'''path=C:\cache message="can't \"retry\" \\ now" trailing' '''),
            {"path": r"C:\cache", "message": 'can\'t "retry" \\ now'},
        )

    def test_swift_logfmt_and_web_json_actions_and_errors(self):
        entries = (
            LogEntry(1, 'action="load view" status=ok error=false', {"event": "user_action"}),
            LogEntry(2, "action=save status=error error_code=HTTP500", {"event": "user_action"}),
            LogEntry(3, '{"event":"user_action","action":"click"}', {"event": "user_action"}),
            LogEntry(4, '{"event":"user_action","error_type":"HTTP500","error":true}',
                     {"event": "user_action"}),
            LogEntry(5, "code=E42", {"event": "error"}),
        )
        stats = summarize_actions(QueryResult("q", entries, False))
        self.assertEqual(stats.total, 5)
        self.assertEqual(stats.errors, 3)
        self.assertEqual(stats.top_errors, (("HTTP500", 2), ("E42", 1)))
        self.assertEqual(_action_name(entries[0]), "load view")
        self.assertEqual(_action_name(entries[2]), "click")
        self.assertEqual(_action_name(LogEntry(6, "count=1", {"event": "user_action"})), "user_action")
        self.assertEqual(_error_key(LogEntry(7, "", {"event": "error"})), "error")
        self.assertTrue(_is_error_entry(LogEntry(8, "duration_ms=12", {"event": "load.failed"})))
        self.assertFalse(_is_error_entry(LogEntry(9, "status=ok", {"event": "user_action"})))

    def test_swift_and_web_performance_durations_and_names(self):
        entries = (
            LogEntry(1, "action=load duration_ms=12.5", {"event": "performance"}),
            LogEntry(2, '{"event":"performance","action":"render","duration_ms":25}',
                     {"event": "performance"}),
            LogEntry(3, "duration=0.1", {"event": "performance"}),
            LogEntry(4, "duration_ms=50", {"event": "load.completed"}),
            LogEntry(5, '{"name":"legacy","duration_ms":5}', {"stream": "performance"}),
        )
        perf = summarize_performance(QueryResult("q", entries, False))
        self.assertEqual(perf.samples, 5)
        self.assertEqual(perf.p50_ms, 25)
        self.assertEqual(perf.p95_ms, 100)
        self.assertEqual(perf.slowest_ops, (
            ("performance", 100), ("load.completed", 50), ("render", 25),
            ("load", 12.5), ("legacy", 5),
        ))

    def test_duration_aliases_and_invalid_samples(self):
        for key in ("duration_ms", "latency_ms", "elapsed_ms", "took_ms"):
            with self.subTest(key=key):
                self.assertEqual(_duration_ms(LogEntry(1, f"{key}=12.5", {"event": "performance"})), 12.5)
        for key in ("duration", "latency", "elapsed"):
            with self.subTest(key=key):
                self.assertEqual(_duration_ms(LogEntry(1, f"{key}=0.5", {"event": "performance"})), 500)
                self.assertEqual(_duration_ms(LogEntry(2, f"{key}=50", {"event": "performance"})), 50)
        for line in ('duration_ms="not a number"', "duration_ms=-1", "duration_ms=nan",
                     "duration_ms=inf", "duration_ms=true", '{"duration_ms":true}',
                     'duration_ms="unterminated', "unstructured", ""):
            with self.subTest(line=line):
                self.assertIsNone(_duration_ms(LogEntry(1, line, {"event": "performance"})))


class LokiClientParseTests(unittest.TestCase):
    def test_query_range_parses_payload(self):
        client = LokiClient(base_url="http://localhost:3100", timeout=5)

        class FakeResp:
            status_code = 200

            def json(self_inner):  # noqa: N802
                return _fake_loki_payload(
                    [
                        (1_700_000_000_000_000_000, '{"action":"click","duration_ms":10}'),
                        (1_700_000_001_000_000_000, '{"level":"error","error_type":"X"}'),
                    ]
                )

        with patch.object(client._session, "get", return_value=FakeResp()):
            result = client.query_range('{app="Financial"}', "5m", limit=10)
        self.assertEqual(len(result.entries), 2)
        self.assertFalse(result.truncated)


class EndToEndReportTests(unittest.TestCase):
    def test_dry_run_produces_report(self):
        cfg = load_config(CONFIG_PATH)
        project = cfg.projects[0]
        report = _analyze_project(None, cfg, project, dry_run=True)
        md = format_report(report)
        self.assertIn(project.name, md)
        self.assertIn("Findings", md)
        # Dry run with zero data → triggers the low-severity "no telemetry" anomaly.
        self.assertTrue(report.findings)
        brief = format_remediation_brief(report)
        self.assertIn(project.repo_path, brief)

    def test_write_report_files(self):
        import tempfile

        cfg = load_config(CONFIG_PATH)
        project = cfg.projects[1]
        report = _analyze_project(None, cfg, project, dry_run=True)
        with tempfile.TemporaryDirectory() as tmp:
            rp, bp = write_report_files(report, output_dir=Path(tmp))
            self.assertTrue(rp.exists())
            self.assertIn(project.name, rp.read_text())
            if bp is not None:
                self.assertTrue(bp.exists())

    def test_arg_parser_help(self):
        # Must be constructible — underpins the --help smoke check.
        parser = build_arg_parser()
        self.assertIn("project-analyzer", parser.prog)


class StorageQueryParsingTests(unittest.TestCase):
    """Smoke tests for Loki /index/stats response parsing."""

    def test_parse_index_stats_response(self):
        from lib.loki_stats import parse_index_stats_response
        mock_response = {
            "streams": 42,
            "chunks": 1234,
            "bytes": 5678900,
            "entries": 99999,
        }
        stats = parse_index_stats_response(mock_response)
        self.assertEqual(stats.streams, 42)
        self.assertEqual(stats.chunks, 1234)
        self.assertEqual(stats.bytes_total, 5678900)
        self.assertEqual(stats.entries, 99999)
        self.assertEqual(stats.line_count_proxy, 99999)

    def test_parse_index_stats_empty(self):
        from lib.loki_stats import parse_index_stats_response
        stats = parse_index_stats_response({})
        self.assertEqual(stats.streams, 0)
        self.assertEqual(stats.bytes_total, 0)

    def test_parse_duration_seconds(self):
        from lib.loki_stats import _parse_duration_seconds
        self.assertEqual(_parse_duration_seconds("24h"), 86400)
        self.assertEqual(_parse_duration_seconds("1d"), 86400)
        self.assertEqual(_parse_duration_seconds("30m"), 1800)


class DailyJsonSchemaTests(unittest.TestCase):
    """Smoke tests for daily JSON output schema."""

    def test_daily_summary_json_schema(self):
        from lib.daily import (
            DailySummary, UsageStats, PerformanceComparison,
            daily_summary_to_json,
        )
        from lib.loki_stats import StorageStats

        summary = DailySummary(
            project="test-project",
            date="2025-01-15",
            generated_at="2025-01-15T08:00:00+00:00",
            storage=StorageStats(streams=10, chunks=100, bytes_total=5000, entries=200, line_count_proxy=200),
            usage=UsageStats(
                total_actions=50, distinct_action_count=5, unique_sessions=10,
                top_actions=(("click", 20), ("load", 15)),
                error_count=2, error_rate=0.04,
            ),
            performance=PerformanceComparison(
                current_p50_ms=10.0, current_p95_ms=50.0, current_p99_ms=100.0,
                baseline_p50_ms=9.0, baseline_p95_ms=45.0, baseline_p99_ms=90.0,
                samples_current=100, samples_baseline=80, p95_change_pct=11.11,
            ),
        )
        raw = daily_summary_to_json(summary)
        obj = json.loads(raw)
        self.assertEqual(obj["project"], "test-project")
        self.assertEqual(obj["date"], "2025-01-15")
        self.assertIn("storage", obj)
        self.assertIn("usage", obj)
        self.assertIn("performance", obj)
        self.assertEqual(obj["storage"]["streams"], 10)
        self.assertEqual(obj["usage"]["total_actions"], 50)
        self.assertAlmostEqual(obj["performance"]["p95_change_pct"], 11.11)

    def test_daily_dry_run(self):
        """--daily --dry-run should succeed (exit 0)."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, _isolated_reporter_io(tmp) as post:
            from run import run as run_main
            rc = run_main([
                "--config", str(CONFIG_PATH), "--daily", "--dry-run", "--output-dir", tmp,
            ])
            self.assertEqual(rc, 0)
            # Check that at least one .daily.json was created
            json_files = list(Path(tmp).rglob("*.daily.json"))
            self.assertTrue(len(json_files) > 0, "Expected at least one .daily.json file")
            # Validate it's valid JSON with expected keys
            content = json.loads(json_files[0].read_text())
            for key in ("project", "date", "storage", "usage", "performance"):
                self.assertIn(key, content)
            state_file = Path(tmp) / "reporter-state" / "synthetic-daily.json"
            self.assertEqual(json.loads(state_file.read_text()), {
                "agent_id": "synthetic-agent", "api_key": "synthetic-only",
            })
            calls = post.call_args_list
            self.assertEqual(len(calls), 5)
            self.assertEqual(calls[0].args, (f"{REPORTER_URL}/agents/register",))
            self.assertEqual(calls[0].kwargs, {
                "json": {"name": "synthetic-daily", "kind": "telemetry_analyzer",
                         "description": "LokiKit daily project telemetry analyzer"},
                "timeout": 10,
            })
            reports = {path.parent.name: path for path in json_files}
            self.assertEqual(set(reports), {"example-web", "example-ios"})
            headers = {"Content-Type": "application/json", "Authorization": "Bearer synthetic-only"}
            for index, project in enumerate(("example-web", "example-ios")):
                heartbeat, task = calls[1 + index * 2:3 + index * 2]
                date = json.loads(reports[project].read_text())["date"]
                self.assertEqual(heartbeat.args, (f"{REPORTER_URL}/agents/synthetic-agent/heartbeat",))
                self.assertEqual(heartbeat.kwargs, {
                    "json": {"status": "running", "meta": {"project": project, "mode": "daily"}},
                    "headers": headers, "timeout": 5,
                })
                self.assertEqual(task.args, (f"{REPORTER_URL}/agents/synthetic-agent/tasks",))
                self.assertEqual(task.kwargs, {
                    "json": {"kind": "daily_summary", "ref": f"{project}/{date}", "count": 1,
                             "payload": {"project": project, "date": date, "json_path": str(reports[project])}},
                    "headers": headers, "timeout": 5,
                })


class DashboardReporterNoOpTests(unittest.TestCase):
    """Reporter should be no-op when dashboard is unreachable."""

    def test_reporter_noop_when_unreachable(self):
        from lib.dashboard_reporter import DashboardReporter
        with TemporaryDirectory() as tmp, _isolated_reporter_io(tmp, unavailable=True) as post:
            reporter = DashboardReporter(
                name="test-agent", kind="test", description="unit test"
            )
            # A controlled connection failure, never a probe of an unowned port.
            reporter.setup(REPORTER_URL)
            self.assertFalse(reporter.enabled)
            # These should all be silent no-ops
            reporter.heartbeat(status="running")
            reporter.record_task(kind="test", ref="ref/1")
            post.assert_called_once_with(
                f"{REPORTER_URL}/agents/register",
                json={"name": "test-agent", "kind": "test", "description": "unit test"},
                timeout=10,
            )
            self.assertFalse((Path(tmp) / "reporter-state" / "test-agent.json").exists())

    def test_reporter_heartbeat_noop_without_setup(self):
        from lib.dashboard_reporter import DashboardReporter
        with TemporaryDirectory() as tmp, _isolated_reporter_io(tmp) as post:
            reporter = DashboardReporter(name="x", kind="x")
            # No setup called — should not raise
            reporter.heartbeat()
            reporter.record_task(kind="test")
            post.assert_not_called()
            self.assertFalse((Path(tmp) / "reporter-state").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
