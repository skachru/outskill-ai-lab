"""Incident response pipeline API routes.

Exposes endpoints to list scenarios, start incident runs, stream SSE events,
and fetch completed results.
"""

import asyncio
import logging
import os
import time
from collections import deque

from agents import RunConfig, Runner
from fastapi import APIRouter, HTTPException
from sse_starlette.sse import EventSourceResponse

from aiops_incident_response_agent.api.schemas.incident import (
    IncidentRequest,
    IncidentResultResponse,
    IncidentRunResponse,
    ScenarioInfo,
)
from aiops_incident_response_agent.api.streaming import (
    RunState,
    StreamingIncidentHooks,
    _sse_line,
    create_run,
    event_generator,
    get_run,
)
from aiops_incident_response_agent.main import build_agent_pipeline, create_openrouter_model
from aiops_incident_response_agent.simulators.scenario_engine import (
    ScenarioData,
    generate_scenario,
    list_scenarios,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/incident", tags=["incident"])

# Budget protection for a public deployment: every run makes many paid LLM
# calls, so cap how many runs can start per hour and run at the same time.
# Limits are per server process; deploy with a single worker.
MAX_RUNS_PER_HOUR = int(os.getenv("MAX_RUNS_PER_HOUR", "20"))
MAX_CONCURRENT_RUNS = int(os.getenv("MAX_CONCURRENT_RUNS", "2"))
_run_start_times: deque[float] = deque()
_active_runs = 0
# Keep references so running pipelines are not garbage-collected mid-run.
_background_tasks: set[asyncio.Task] = set()


def _check_run_limits() -> None:
    """Reject a new run if the hourly or concurrent run limit is reached.

    Raises:
        HTTPException: 429 when a limit is reached.
    """
    now = time.monotonic()
    while _run_start_times and now - _run_start_times[0] > 3600:
        _run_start_times.popleft()
    if _active_runs >= MAX_CONCURRENT_RUNS:
        raise HTTPException(
            status_code=429,
            detail="Another run is in progress. Please try again in a few minutes.",
        )
    if len(_run_start_times) >= MAX_RUNS_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail="The hourly run limit for this demo has been reached. Please try again later.",
        )


def _build_incident_input(scenario_data: ScenarioData) -> str:
    """Compose the initial user message passed to the triage agent.

    Args:
        scenario_data: Correlated scenario payload from generate_scenario.

    Returns:
        str: Formatted incident alert text for Runner.run input.
    """
    alert_summary = "\n".join(
        f"- [{a.severity.upper()}] {a.service}: {a.message}"
        for a in scenario_data.alerts
    )
    return (
        "INCIDENT ALERT\n"
        "Scenario: %s\n\n"
        "Active Alerts:\n%s\n\n"
        "Please triage this incident, analyze the root cause, "
        "propose remediation, and generate a complete incident report."
    ) % (scenario_data.description, alert_summary)


async def _run_pipeline(run_id: str) -> None:
    """Execute the incident pipeline as a background task.

    Calls generate_scenario, build_agent_pipeline, and Runner.run, then
    enqueues report, phase_change completed, and done SSE events.

    Args:
        run_id: The run identifier.
    """
    global _active_runs
    state = get_run(run_id)
    assert state is not None

    _active_runs += 1
    try:
        await _execute_pipeline(state)
    except Exception:
        logger.exception("Incident pipeline failed: run_id=%s", run_id)
        state.status = "failed"
        await state.queue.put(
            _sse_line("error", {"message": "The incident run failed. Please try again."})
        )
    finally:
        _active_runs -= 1


async def _execute_pipeline(state: RunState) -> None:
    """Run the agent pipeline for a run and enqueue its final SSE events.

    Args:
        state: The run state to execute and report into.
    """
    run_id = state.run_id
    state.status = "running"
    hooks = StreamingIncidentHooks(state)
    model = create_openrouter_model()
    scenario_data = generate_scenario(state.scenario_type)
    triage_agent = build_agent_pipeline(model, hooks)

    incident_input = _build_incident_input(scenario_data)

    run_config = RunConfig(
        workflow_name="aiops_incident_response",
        tracing_disabled=True,
    )

    result = await Runner.run(
        starting_agent=triage_agent,
        input=incident_input,
        context=scenario_data,
        max_turns=40,
        run_config=run_config,
    )

    state.report = result.final_output
    state.status = "completed"
    state.current_phase = "completed"

    await state.queue.put(_sse_line("phase_change", {"phase": "completed"}))
    await state.queue.put(_sse_line("report", {"content": state.report}))
    await state.queue.put(_sse_line("done", {"run_id": run_id}))

    logger.info("Incident pipeline completed: run_id=%s", run_id)


@router.get("/scenarios", response_model=list[ScenarioInfo])
async def list_incident_scenarios() -> list[ScenarioInfo]:
    """List available incident scenarios.

    Returns:
        list[ScenarioInfo]: Scenario type and description for each option.
    """
    return [
        ScenarioInfo(scenario_type=st, description=desc)
        for st, desc in list_scenarios()
    ]


@router.post("", response_model=IncidentRunResponse)
async def start_incident_run(request: IncidentRequest) -> IncidentRunResponse:
    """Start a new incident response run for the given scenario type.

    Args:
        request: Body with scenario_type.

    Returns:
        IncidentRunResponse: run_id and initial pending status.
    """
    _check_run_limits()
    state = create_run(request.scenario_type)
    _run_start_times.append(time.monotonic())
    task = asyncio.create_task(_run_pipeline(state.run_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return IncidentRunResponse(run_id=state.run_id, status="pending")


@router.get("/{run_id}/stream")
async def stream_incident(run_id: str) -> EventSourceResponse:
    """Stream SSE events for an incident run until done or error.

    Args:
        run_id: The run identifier.

    Returns:
        EventSourceResponse: SSE stream of pipeline events.

    Raises:
        HTTPException: 404 if the run does not exist.
    """
    state = get_run(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return EventSourceResponse(event_generator(state))


@router.get("/{run_id}", response_model=IncidentResultResponse)
async def get_incident_result(run_id: str) -> IncidentResultResponse:
    """Fetch the current result snapshot for an incident run.

    Args:
        run_id: The run identifier.

    Returns:
        IncidentResultResponse: Status, scenario, and report text.

    Raises:
        HTTPException: 404 if the run does not exist.
    """
    state = get_run(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Run not found")

    return IncidentResultResponse(
        run_id=state.run_id,
        status=state.status,
        scenario_type=state.scenario_type,
        report=state.report,
    )
