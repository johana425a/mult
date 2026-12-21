"""Offline smoke test for approval cards through the actual DeepTutor chat socket.

Run as a standalone script using the installation's Python -I -B -X utf8.
No desktop driver or real model is used. The only shell action is multiplication.
"""
import asyncio
from contextlib import chdir
import json
import os
from pathlib import Path
import re
import sys
import tempfile


TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from harness_chat_smoke import exercise


def local_only(event, args):
    if event == "socket.connect" and isinstance(args[1], tuple):
        if args[1][0] not in ("127.0.0.1", "::1"):
            raise RuntimeError("External connections are disabled in this test")


async def scenario(*, ws, send, workspace, profile_id, key, mode, requests, folder):
    import portal.app as gateway
    from integration import harness_turn

    assert mode.resolve().is_relative_to(folder)
    assert gateway.DATA.resolve().is_relative_to(folder)
    transport = gateway.harness_bridge().transport
    assert (await transport.host("GET", "/workspace-access"))["default_access"] == "workspace"
    session = None
    card_ids = set()
    prior_approval = None
    for case in ("deny", "cancel", "continue", "external", "text", "once", "replay", "full", "computer"):
        mode.write_text(case, "ascii")
        if case == "full":
            # Only enable the disposable Host. Its next workspace-limited turn
            # must still deny desktop tools even with this broader default.
            access = await transport.host("POST", "/workspace-access", {"default_access": "full"})
            assert access["default_access"] == "full"
        start = len(requests())
        await send(type="start_turn", capability="chat", workspace_id=workspace,
                   **({"session_id": session} if session else {}), language="en", tools=[],
                   content=f"Arithmetic approval fixture {case}",
                   workspace_access="full" if case in ("deny", "full") else "workspace",
                   llm_selection={"profile_id": profile_id, "model_id": key, "reasoning_effort": "none"})
        turn = None
        cards = []
        text = ""
        stale_ack = False
        retired = False
        async with asyncio.timeout(50):
            while True:
                event = json.loads(await ws.recv())
                kind = event["type"]
                meta = event.get("metadata") or {}
                if kind == "error" and case == "cancel" and event.get("content") == "Turn cancelled":
                    continue
                if kind in {"error", "protocol_error"}:
                    raise AssertionError((case, kind, str(event.get("content") or event.get("error_code"))[:220]))
                if kind == "session":
                    assert session in (None, event["session_id"])
                    session, turn = event["session_id"], event["turn_id"]
                if kind == "content":
                    text += event.get("content") or ""
                if meta.get("trace_kind") == "ask_user_closed":
                    assert case == "external" and meta["ask_user_resolved"] and not meta.get("answers")
                    retired = True
                if kind == "command_ack" and event["command_id"] == "reuse-first-version":
                    assert not event["accepted"] and event["error_code"] == "turn_not_waiting_input"
                    stale_ack = True
                ask = (meta.get("tool_metadata") or {}).get("ask_user")
                if kind == "tool_result" and ask:
                    assert case not in ("continue", "full", "computer"), ("unexpected approval", case)
                    question, = ask["questions"]
                    card = question["id"]
                    assert re.fullmatch(r"terminal_permission_[a-f0-9]{32}", card)
                    review = ask["permission_review"]
                    assert review["question_id"] == card
                    assert review["detail"].startswith("```\nPowerShell\n")
                    assert review["detail"].endswith("\n\nWrite-Output (817 * 463)\n```")
                    assert card not in card_ids
                    card_ids.add(card)
                    assert question["allow_free_text"] is False and question["multi_select"] is False
                    deny, allow = (opt["label"] for opt in question["options"])
                    assert (deny, allow) in {("Deny", "Allow once"), ("不允许", "仅允许这次")}
                    assert "PowerShell" in text and text.count("Write-Output (817 * 463)") == len(cards) + 1
                    version = meta["waiting_version"]
                    assert type(version) is int and version > 0 and turn == event["turn_id"]
                    assert sum(bool(r.get("started")) for r in requests()[start:]) == len(cards)
                    cards.append(version)
                    print(case, "review", len(cards), "waiting version", version, flush=True)
                    if case == "cancel":
                        await send(type="cancel_turn", turn_id=turn, command_id="cancel-permission")
                        continue
                    if case == "external":
                        # Use the independent workspace question path while the
                        # native chat is still parked on this exact Host card.
                        entry, = [item for item in harness_turn._contexts.values()
                                  if item["context"].runtime.turn_id == turn]
                        host_session = entry["harness_task"]["session_id"]
                        state = await gateway.harness_capability_state(host_session)
                        pending, = state["pending_questions"]
                        assert pending["questions"][0]["id"] == "terminal_permission"
                        await gateway.harness_bridge().answer_question(host_session, pending["id"], cancel=True)
                        continue
                    reply = dict(type="submit_user_reply", turn_id=turn, waiting_version=version,
                                 command_id=f"{case}-{len(cards)}")
                    if case == "text":
                        # The visible allow label is insufficient without an option selection.
                        await send(**reply, text=allow)
                        continue
                    if case == "once" and len(cards) == 1:
                        prior_approval = [{"questionId": card, "text": allow}]
                        await send(**reply, answers=prior_approval)
                        continue
                    if case == "once":
                        assert len(cards) == 2 and version > cards[0]
                        await send(type="submit_user_reply", turn_id=turn, waiting_version=cards[0],
                                   command_id="reuse-first-version", answers=prior_approval)
                    # A valid current version with a previous card's id must still fail closed.
                    answers = prior_approval if case == "replay" else [{"questionId": card, "text": deny}]
                    await send(**reply, answers=answers)
                if kind == "done":
                    assert turn == event["turn_id"]
                    assert meta["status"] == ("cancelled" if case == "cancel" else "completed")
                    break
        rows = requests()[start:]
        assert not any("blocked" in row for row in requests()), rows
        wire = [r for r in rows if "index" in r]
        starts = sum(1 for r in rows if r.get("started"))
        print(case, meta["status"], "cards", len(cards), "shell starts", starts, flush=True)
        assert all(row["mode"] == case for row in rows), rows
        assert len(cards) == {"continue": 0, "full": 0, "computer": 0, "once": 2}.get(case, 1)
        assert starts == int(case in ("once", "full")), rows
        assert len(wire) == {"cancel": 1, "continue": 1, "once": 3}.get(case, 2), rows
        assert wire[0]["offered"] or case == "continue", rows
        if case != "cancel":
            assert text.count("Fixture complete.") == 1, case
        if case in ("cancel", "continue"):
            continue
        assert all(r["result"] for r in wire[1:]), rows
        if case == "computer":
            assert wire[-1]["unavailable"] and wire[-1]["noDesktopTools"], rows
        if case in ("once", "full"):
            assert wire[1]["computed"], rows
        if case == "external":
            assert retired, "Stale native approval remained open"
        if case in ("deny", "text", "once", "replay", "external"):
            assert wire[-1]["denied"] and not wire[-1]["computed"], rows
        if case == "once":
            assert stale_ack, "Previous waiting version accepted without rejection"
    print("PASS - offline chat permission cards, cancellation, replay and access modes")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="ds-permission-", ignore_cleanup_errors=True) as tmp, chdir(tmp):
        for name in list(os.environ):
            if name.startswith(("DEEPSTEAM_", "DSH_")) or name.endswith(("_API_KEY", "_PROXY")):
                os.environ.pop(name)
        for name in ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE"):
            os.environ[name] = tmp
        os.environ["NO_PROXY"] = "*"
        sys.addaudithook(local_only)
        asyncio.run(exercise(Path(tmp).resolve(), transport="companion-permission-transport.mjs", scenario=scenario))
