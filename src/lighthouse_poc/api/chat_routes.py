"""Chat, conversation and Playground routes (X-121, moved from ``create_app``)."""

from __future__ import annotations
import json
import logging
from typing import Any
from fastapi import HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import iterate_in_threadpool
from .errors import CATALOG, chat_error_event
from .job_routes import job_started, requester_of
from .org_scope import dataset_owner, scope_of


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    model: str | None = None
    session_id: str | None = None
    agent_id: str | None = Field(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")  # None = the default agent


class PromptRunRequest(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    prompt_name: str = Field(min_length=1, max_length=300)
    version: str | None = Field(default=None, max_length=20)  # None = published (@champion)
    case_id: str | None = Field(default=None, max_length=100)
    input: str | None = Field(default=None, max_length=8000)
    variables: dict[str, str] | None = None


class PlaygroundRequest(BaseModel):
    models: list[str] = Field(min_length=1, max_length=4)
    prompt: str = Field(min_length=1, max_length=8000)
    system: str | None = Field(default=None, max_length=8000)


async def _chat_events(services, started):
    """A new turn's events: what started it, then the reply as the worker writes it (X-83)."""
    turn_id = None
    async for event in iterate_in_threadpool(started):  # storing the message and queueing the turn block
        if event.get("type") == "turn":
            turn_id = event["job_id"]
        yield event
    if turn_id is not None:
        async for event in services.chats.follow_turn(turn_id):
            yield event


async def _sse(events, logger: logging.Logger | None = None) -> Any:
    """Server-Sent Events; error events (and a failure mid-stream) become catalogued notices."""

    def frame(event: dict) -> str:
        return f"event: {event.get('type', 'message')}\ndata: {json.dumps(event, default=str)}\n\n"

    try:
        async for event in events:
            if event.get("type") == "error":
                notice = chat_error_event(
                    CATALOG,
                    category=event.get("category"),
                    text=str(event.get("message", "")),
                    type_names=event.get("error_types") or (),  # an error raised in the worker (Q11)
                )
                if logger:
                    logger.warning(
                        "chat_error_event",
                        extra={
                            "reference": notice["reference"],
                            "error_code": notice["code"],
                            "error_category": event.get("category"),
                        },
                    )
                event = notice
            yield frame(event)
    except Exception as exc:  # the stream has started: report in-band, log the cause
        notice = chat_error_event(CATALOG, exc=exc)
        if logger:
            logger.error(
                "chat_stream_failed",
                exc_info=exc,
                extra={
                    "reference": notice["reference"],
                    "error_code": notice["code"],
                    "error_type": type(exc).__name__,
                },
            )
        yield frame(notice)


def install_chat(web):
    _own_prompt = web._own_prompt
    _registry_call = web._registry_call
    app = web.app
    log = web.log
    services = web.services

    @app.post("/api/chat")
    def chat(request: ChatRequest, http: Request):
        services.live_config.refresh_config(background=True)
        started = services.chats.chat(
            request.message,
            request.model,
            request.session_id,
            request.agent_id,
            owner=_owner(http),
            viewer=_viewer(http),
        )
        return StreamingResponse(
            _sse(_chat_events(services, started), log),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/sessions")
    def sessions(request: Request, agent: str | None = Query(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")):
        """Conversations, newest first; ?agent=<agent_id> lists one agent's conversations. Signed in:
        only the person's own (and their organization's from before sign-in)."""
        principal_id, org_id = _viewer(request)
        listed = services.store.list(agent_id=agent, principal_id=principal_id, org_id=org_id)
        return {
            "sessions": [
                {
                    "session_id": s.session_id,
                    "title": s.title,
                    "updated_at": s.updated_at,
                    "model": s.model,
                    "agent_id": s.agent_id,
                }
                for s in listed
            ]
        }

    def _own_session(request: Request, session_id: str):
        found = services.store.get(session_id)
        if found is None or not found.visible_to(*_viewer(request)):
            raise HTTPException(404, "session not found")  # someone else's: not found, never "forbidden"
        return found

    def _owner(request: Request) -> tuple[str | None, str | None]:
        """Who a new conversation belongs to (recorded whenever someone is signed in)."""
        ctx = getattr(request.state, "access", None)
        return (ctx.principal.principal_id, ctx.org_id) if ctx is not None else (None, None)

    def _viewer(request: Request) -> tuple[str | None, str | None]:
        """Whose conversations and agents a request sees: only enforced (audit never filters)."""
        return _owner(request) if scope_of(request) is not None else (None, None)

    @app.get("/api/sessions/{session_id}")
    def session(session_id: str, request: Request):
        found = _own_session(request, session_id)
        return {
            "session_id": found.session_id,
            "title": found.title,
            "model": found.model,
            "agent_id": found.agent_id,
            "messages": [m.__dict__ for m in found.messages],
            "turn": _open_turn(found.session_id),  # a reply still being made in the background (Q11)
        }

    def _open_turn(session_id: str) -> dict | None:
        turn = services.store.open_turn(session_id)
        if turn is None:
            return None
        job = services.chats._job_state(turn.turn_id)
        if job is not None and not job.status.open:  # ended in a worker that could not write it down
            return None
        return {"turn_id": turn.turn_id, "status": turn.status, "events": len(turn.events)}

    @app.get("/api/sessions/{session_id}/turns/{turn_id}")
    def follow_turn(session_id: str, turn_id: str, request: Request, after: int = Query(default=0, ge=0)):
        """The events of a turn of the person's own conversation from ``after`` on, as they come (Q11): the page
        follows a reply it left or that another tab started."""
        _own_session(request, session_id)
        turn = services.store.turn(turn_id)
        if turn is None or turn.session_id != session_id:
            raise HTTPException(status_code=404, detail="turn not found")
        return StreamingResponse(
            _sse(services.chats.follow_turn(turn_id, after), log),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str, request: Request):
        _own_session(request, session_id)
        services.store.delete(session_id)
        return {"deleted": session_id}

    @app.post("/api/playground")
    def playground(body: PlaygroundRequest, request: Request):
        """Starts a ``playground.run`` job (Q7): ``202`` with its ID; the Playground follows it and opens the result
        from its history."""
        unknown = [m for m in body.models if m not in services.offered_models]
        if unknown:
            raise HTTPException(400, f"unknown models: {unknown}")
        started = services.playgrounds.start_playground(requester_of(request), body.models, body.prompt, body.system)
        return JSONResponse(job_started(services, started), 202)

    @app.get("/api/playground/history")
    def playground_history(request: Request, limit: int = 10, offset: int = 0):
        """The signed-in person's own runs, newest first, without text (Q7)."""
        return services.playgrounds.playground_history(requester_of(request), limit, offset)

    @app.get("/api/playground/history/{job_id}")
    def playground_history_item(job_id: str, request: Request):
        """One of the person's own runs with what the models answered; anyone else's is not found (Q7)."""
        return services.playgrounds.playground_item(requester_of(request), job_id, owns=dataset_owner(request))

    @app.get("/api/playground/prompts")
    def playground_prompts(request: Request):
        published = _registry_call(services.registry_service.published_prompts)
        development = _registry_call(services.registry_service.development_prompts)
        scope = scope_of(request)
        if scope:
            published, development = scope.keep("prompt", published), scope.keep("prompt", development)
        return {"prompts": published, "development": development}

    @app.get("/api/playground/cases")
    def playground_cases(request: Request, prompt_name: str | None = None):
        _own_prompt(prompt_name, request)
        cases = _registry_call(lambda: services.playgrounds.cases(prompt_name, owns=dataset_owner(request)))
        return {
            "cases": [
                {
                    "case_id": c["case_id"],
                    "label": c.get("label") or (c.get("product_segment") or "").replace("_", " "),
                    "inputs": c.get("inputs"),
                }
                for c in cases
            ]
        }

    @app.post("/api/playground/run")
    def playground_run(body: PromptRunRequest, request: Request):
        _own_prompt(body.prompt_name, request)
        if body.model not in services.offered_models:
            raise HTTPException(400, f"unknown model: {body.model}")
        started = _registry_call(
            lambda: services.playgrounds.start_playground_prompt(
                requester_of(request),
                body.model,
                body.prompt_name,
                body.case_id,
                body.input,
                body.variables,
                body.version,
                owns=dataset_owner(request),
            )
        )
        return JSONResponse(job_started(services, started), 202)
