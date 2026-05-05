"""Operator CLI."""

from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel, ValidationError

from runbook_guard.core.errors import RunbookGuardError, WorkflowNotFoundError
from runbook_guard.dependencies import (
    get_audit_store,
    get_settings,
    get_workflow,
    get_workflow_store,
)
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.version import __version__

app = typer.Typer(help="runbook-guard operator CLI", no_args_is_help=True)


class OutputFormat(StrEnum):
    """Supported output formats."""

    json = "json"
    text = "text"
    table = "table"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _setup_logging(verbose: bool) -> None:
    """Configure root logger based on verbosity flag."""
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")


def _load_request(path: Path) -> RunbookRequest:
    """Load and validate a request JSON file from disk.

    Args:
        path: Filesystem path to the JSON file.

    Returns:
        Parsed :class:`~runbook_guard.schemas.request.RunbookRequest`.

    Raises:
        typer.Exit: if the file is missing or the JSON is invalid.
    """
    if not path.exists():
        typer.echo(f"Error: file not found: {path}", err=True)
        raise typer.Exit(1)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        typer.echo(f"Error: invalid JSON in {path}: {exc}", err=True)
        raise typer.Exit(1) from exc
    try:
        return RunbookRequest.model_validate(payload)
    except ValidationError as exc:
        typer.echo(f"Error: request schema validation failed:\n{exc}", err=True)
        raise typer.Exit(1) from exc


def _dump(model: BaseModel, fmt: OutputFormat = OutputFormat.json) -> None:
    """Print a model to stdout in the requested format.

    Args:
        model: Pydantic model to render.
        fmt: Desired output format.
    """
    if fmt == OutputFormat.json:
        typer.echo(json.dumps(model.model_dump(mode="json"), indent=2))
    else:
        # text / table: flat key=value output
        for key, value in model.model_dump(mode="json").items():
            typer.echo(f"{key}: {value}")


def _dump_dict(data: dict, fmt: OutputFormat = OutputFormat.json) -> None:  # type: ignore[type-arg]
    """Print an arbitrary dict to stdout.

    Args:
        data: Dictionary to render.
        fmt: Desired output format.
    """
    if fmt == OutputFormat.json:
        typer.echo(json.dumps(data, indent=2))
    else:
        for key, value in data.items():
            typer.echo(f"{key}: {value}")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@app.command("version")
def version_cmd() -> None:
    """Print the runbook-guard version and exit."""
    typer.echo(f"runbook-guard {__version__}")


@app.command("doctor")
def doctor(
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """Print effective settings for the current environment."""
    _setup_logging(verbose)
    settings = get_settings()
    _dump(settings, output_format)


@app.command("validate")
def validate(
    input_file: Path,
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """Validate a request JSON file against the RunbookRequest schema.

    Exits 0 if validation passes; 1 if it fails.
    """
    _setup_logging(verbose)
    request = _load_request(input_file)  # raises Exit(1) on failure
    _dump_dict(
        {"valid": True, "request_id": request.request_id, "title": request.title},
        output_format,
    )


@app.command("plan")
def plan(
    input_file: Path,
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """Plan a request from a JSON file."""
    _setup_logging(verbose)
    workflow = get_workflow()
    request = _load_request(input_file)
    state = workflow.plan_request(request)
    if state.plan is None:
        typer.echo("Error: planner did not produce a plan.", err=True)
        raise typer.Exit(1)
    _dump_dict(
        {
            "workflow_id": state.workflow_id,
            "status": state.status,
            "approval_status": state.approval.status,
            "evidence_count": len(state.evidence),
            "plan": state.plan.model_dump(mode="json"),
            "messages": state.messages,
        },
        output_format,
    )


@app.command("execute")
def execute(
    input: Path | None = typer.Option(None, help="Input request JSON file."),  # noqa: B008
    workflow_id: str | None = typer.Option(None, help="Existing workflow id."),
    approved: bool = typer.Option(False, help="Approve execution if needed."),
    approver: str | None = typer.Option(None, help="Approver identity."),
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """Execute an existing workflow or an inline request file."""
    _setup_logging(verbose)
    workflow = get_workflow()
    try:
        if workflow_id:
            state, bundle = workflow.execute_existing(
                workflow_id, approved=approved, approver=approver
            )
        elif input:
            request = _load_request(input)
            state, bundle = workflow.execute_request(request, approved=approved, approver=approver)
        else:
            typer.echo("Error: provide either --input or --workflow-id.", err=True)
            raise typer.Exit(1)
    except WorkflowNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    except RunbookGuardError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    _dump_dict(
        {
            "workflow_id": state.workflow_id,
            "status": state.status,
            "approval_status": state.approval.status,
            "receipts": [item.model_dump(mode="json") for item in state.execution_receipts],
            "postcondition_results": [
                item.model_dump(mode="json") for item in state.postcondition_results
            ],
            "audit_id": bundle.audit_id if bundle is not None else None,
            "audit_path": str(bundle.audit_path) if bundle and bundle.audit_path else None,
            "messages": state.messages,
        },
        output_format,
    )


@app.command("status")
def status(
    workflow_id: str,
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """Show workflow status by ID from the in-memory store."""
    _setup_logging(verbose)
    store = get_workflow_store()
    try:
        state = store.get(workflow_id)
    except WorkflowNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _dump_dict(
        {
            "workflow_id": state.workflow_id,
            "status": state.status,
            "approval_status": state.approval.status,
            "evidence_count": len(state.evidence),
            "messages": state.messages,
        },
        output_format,
    )


@app.command("audit-list")
def audit_list(
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """List all audit bundle workflow IDs in the configured audit directory."""
    _setup_logging(verbose)
    store = get_audit_store()
    bundles = store.list_bundles()
    if output_format == OutputFormat.json:
        typer.echo(json.dumps({"bundles": bundles, "count": len(bundles)}, indent=2))
    else:
        typer.echo(f"count: {len(bundles)}")
        for wid in bundles:
            typer.echo(f"  {wid}")


@app.command("audit-show")
def audit_show(
    workflow_id: str,
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--output-format", help="Output format.")
    ] = OutputFormat.json,
) -> None:
    """Show a specific audit bundle by workflow ID."""
    _setup_logging(verbose)
    store = get_audit_store()
    try:
        bundle = store.read(workflow_id)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _dump(bundle, output_format)


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host."),
    port: int = typer.Option(8080, help="Bind port."),
    reload: bool = typer.Option(False, help="Enable auto-reload (dev only)."),
    verbose: Annotated[bool, typer.Option("--verbose", help="Enable debug logging.")] = False,
) -> None:
    """Start the FastAPI server with uvicorn."""
    _setup_logging(verbose)
    try:
        import uvicorn
    except ImportError:
        typer.echo(
            "Error: uvicorn is required to use `serve`. Install it with: pip install uvicorn",
            err=True,
        )
        raise typer.Exit(1) from None

    uvicorn.run(
        "runbook_guard.app:app",
        host=host,
        port=port,
        reload=reload,
        log_level="debug" if verbose else "info",
    )


if __name__ == "__main__":
    app()
