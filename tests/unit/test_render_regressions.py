"""Rendering regressions: markup in user data, over-quota cost, live key lookups."""

from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner
from rich.console import Console

from ocmonitor.models.session import InteractionFile, SessionData, TimeData, TokenUsage
from ocmonitor.models.tool_usage import ModelToolUsage, ToolUsageStats
from ocmonitor.services.report_generator import ReportGenerator
from ocmonitor.ui.dashboard import DashboardUI
from ocmonitor.ui.tables import TableFormatter
from ocmonitor.ui.theme import get_theme

BRACKET_TITLE = "Fix [/api] route and [red]colors[/red]"


def _console() -> Console:
    return Console(record=True, width=200, theme=get_theme("dark"), color_system=None)


def _session(tmp_path, title=BRACKET_TITLE, project_path="/work/[proj]") -> SessionData:
    f = tmp_path / "inter.json"
    f.write_text("{}")
    created = int(datetime(2026, 11, 1, 10, 0).timestamp() * 1000)
    interaction = InteractionFile(
        file_path=f,
        session_id="ses_x",
        model_id="claude-sonnet-4",
        provider_id="anthropic",
        tokens=TokenUsage(input=150_000, output=1_000),
        time_data=TimeData(created=created, completed=created + 10_000),
        project_path=project_path,
        raw_data={"cost": 4.5},
    )
    return SessionData(
        session_id="ses_x", session_path=tmp_path, files=[interaction], session_title=title
    )


def _text(console: Console, *renderables) -> str:
    for r in renderables:
        console.print(r)
    return console.export_text()


class TestMarkupInUserData:
    def test_sessions_table_renders_bracketed_title(self, tmp_path):
        console = _console()
        table = TableFormatter(console).create_sessions_table([_session(tmp_path)], {})
        out = _text(console, table)
        assert "[/api]" in out

    def test_single_session_table_title(self, tmp_path):
        console = _console()
        table = TableFormatter(console).create_session_table(_session(tmp_path), {})
        out = _text(console, table)
        assert "Fix [/api] route" in out

    def test_workflow_table_renders_bracketed_title_and_project(self, tmp_path):
        console = _console()
        analyzer = MagicMock()
        analyzer.pricing_data = {}
        generator = ReportGenerator(analyzer, console=console)
        generator._display_workflow_sessions_table([_session(tmp_path)], {})
        out = console.export_text()
        assert "[/api]" in out
        assert "[red]colors[/red]" in out

    def test_dashboard_header_renders_bracketed_title(self, tmp_path):
        console = _console()
        header = DashboardUI(console).create_header(_session(tmp_path))
        out = _text(console, header)
        assert "[/api]" in out

    def test_tool_names_with_brackets(self):
        console = _console()
        usage = ModelToolUsage(
            model_name="m",
            tool_stats=[ToolUsageStats(tool_name="[b]x", total_calls=1, success_count=1)],
        )
        panel = DashboardUI(console).create_model_tool_panel(usage)
        out = _text(console, panel)
        assert "[b]x" in out


class TestOverQuotaCost:
    def test_status_panel_shows_real_cost_percentage(self, tmp_path):
        console = _console()
        panel = DashboardUI(console).create_status_panel(
            _session(tmp_path), {}, quota=Decimal("1.00")
        )
        out = _text(console, panel)
        assert "450%" in out


class TestLiveModelKeys:
    def test_model_panel_shows_context_for_provider_qualified_model(self, tmp_path):
        """Context dict keyed by display model must be found by the model panel."""
        console = _console()
        session = _session(tmp_path)
        context = {"anthropic/claude-sonnet-4": {"usage_percentage": 75.0}}
        rates = {"anthropic/claude-sonnet-4": 42.0}
        panel = DashboardUI(console).create_model_panel(
            session, {}, per_model_output_rates=rates, per_model_context=context
        )
        out = _text(console, panel)
        assert "75%" in out
        assert "42.0 tok/s" in out

    def test_tool_grid_resolves_bare_model_name(self, tmp_path):
        """Tool stats use bare model IDs; the grid must still find tokens and context."""
        console = _console()
        session = _session(tmp_path)
        breakdown = session.get_model_breakdown({})
        usage = ModelToolUsage(
            model_name="claude-sonnet-4",
            tool_stats=[ToolUsageStats(tool_name="read", total_calls=2, success_count=2)],
        )
        layout = DashboardUI(console).create_tool_grid_panel(
            [usage],
            model_breakdown=breakdown,
            per_model_context={"anthropic/claude-sonnet-4": {"usage_percentage": 75.0}},
        )
        out = _text(console, layout)
        assert "151,000" in out
        assert "75%" in out

    def test_live_monitor_context_keyed_by_display_model(self, tmp_path):
        from ocmonitor.config import PathsConfig
        from ocmonitor.services.live_monitor import LiveMonitor

        monitor = LiveMonitor(
            pricing_data={}, paths_config=PathsConfig(messages_dir=str(tmp_path))
        )
        result = monitor._get_session_context_usage(_session(tmp_path))
        assert set(result) == {"anthropic/claude-sonnet-4"}
        assert result["anthropic/claude-sonnet-4"]["usage_percentage"] == 75.0


class TestCliOptionRanges:
    @pytest.mark.parametrize(
        "args",
        [
            ["sessions", "--limit", "0"],
            ["sessions", "--limit", "-1"],
            ["live", "--interval", "0"],
            ["metrics", "--port", "0"],
        ],
    )
    def test_out_of_range_values_are_rejected(self, args, tmp_path, monkeypatch):
        from ocmonitor.cli import cli

        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert "Invalid value" in result.output
