from __future__ import annotations
import argparse
import json
import os
import time
from pathlib import Path

from .llm_client import make_client, MODEL
from .cases import Case, default_case, find_case, reset_active_case, set_active_case
from . import events, leakage

from .tools import TOOLS, DISPATCH, tools_for, check_predicted_regions
from . import debate as debate_mod
from .skills import load_skill
from .runlog import RunRecorder

# Defined in skills/investigator.md (the real source); inline text is fallback.
SYSTEM_PROMPT = load_skill("investigator",
    "You are an autonomous interface-investigation agent. Decide which tools to call "
    "and in what order. Never invent residues or scores — every number comes from a "
    "tool. There is no experimental FAT10-MAD2 complex, so nothing is ground truth: "
    "report contradictions as fact, do not declare a winner, recommend an experiment. "
    "Think step by step before each tool call. When done, call submit_adjudication once.")


def _reasoning_of(msg) -> str | None:
    """DeepSeek-R1 returns the chain-of-thought in `reasoning_content`."""
    val = getattr(msg, "reasoning_content", None)
    if val:
        return val
    extra = getattr(msg, "model_extra", None) or {}
    return extra.get("reasoning_content")


# Benchmark pairs: same loop, a generic prompt (skills/pair_investigator.md).
PAIR_PROMPT = load_skill("pair_investigator",
    "You are an autonomous interface-investigation agent. Predict, for each of two "
    "proteins, the sequence region that forms their interface. Every fact comes from a "
    "tool; tools with no data report 'pending'. Submit once with submit_adjudication.")


def run(user_goal: str, model: str = MODEL, max_steps: int = 16, verbose: bool = True,
        case: Case | None = None, adaptive: bool | None = None,
        debate_on_conflict: bool = True):
    """`adaptive=False` restores the scripted flow: no evidence state fed back, no
    self-chosen stop, no repeat guard. Default comes from $AGENT_ADAPTIVE."""
    case = case or default_case()
    token = set_active_case(case)               # the tools act on this protein pair, for this run only
    leakage.clear_cache()                       # the leak filter's live PDBe lookups are per run
    try:
        return _loop(user_goal, model, max_steps, verbose, case,
                     ADAPTIVE_DEFAULT if adaptive is None else adaptive,
                     debate_on_conflict=debate_on_conflict)
    finally:
        reset_active_case(token)


MAX_EMPTY_RESUBMITS = 2      # times an empty residue list is sent back before it is marked as missing
MAX_REGION_RESUBMITS = 2     # times an unscorable predicted_regions is sent back before it stands

# --- the adaptive loop ------------------------------------------------------------------------
# What changes against the scripted flow: after every tool result the agent is handed the
# state of its own evidence - what it holds, how each item is sourced, what is still
# unsupported, and what is left of the budget - and decides the next action from that. It
# also decides when to stop. Nothing new is called: the same tools, the same debate.
ADAPTIVE_DEFAULT = os.environ.get("AGENT_ADAPTIVE", "1").strip().lower() not in {"0", "off", "false", "no"}

# What kind of evidence each tool yields. The per-tool prose version of this lives in
# api/webview.py for the web client; this is the three-label version the agent needs, and
# the label is refined from the result itself below, which is where provenance actually is.
TOOL_EVIDENCE = {
    "fetch_structures": "live", "get_partner_interfaces": "live", "search_literature": "live",
    "get_expected_interface_region": "cited", "get_md_interface_scores": "cited",
    "get_tool_prediction": "cited", "list_interface_tools": "cited",
    "map_residues": "derived", "validate_residues": "derived", "convene_debate": "judgement",
}


def _label(name: str, out) -> tuple[str, str]:
    """(label, why) for one tool result. Provenance comes from the result where the result
    carries it, and from the tool's kind only where it does not."""
    if not isinstance(out, dict):
        return "pending", "the tool returned no structured result"
    if out.get("error"):
        return "pending", str(out["error"])[:120]
    if out.get("status") == "pending" or out.get("pending"):
        return "pending", str(out.get("reason") or "the tool reported pending")[:120]
    if out.get("retrieved_live") is False:
        return "pending", str(out.get("reason") or "nothing was retrieved")[:120]
    source = str(out.get("source") or "")
    if out.get("retrieved_live") is True or "live" in source or "graph-api" in source:
        return "live", source or "retrieved live"
    if source:
        kind = "cited" if any(w in source.lower() for w in
                              ("verified", "snapshot", "feature table", "committed")) else "live"
        return kind, source[:120]
    return TOOL_EVIDENCE.get(name, "derived"), "no provenance field in the result"


def _args_key(name: str, args: dict) -> str:
    """Identity of a call, for the repeat guard: the same tool with the same arguments."""
    return name + "|" + json.dumps(args, sort_keys=True, default=str)


def evidence_state(transcript: list, case: Case) -> dict:
    """What the agent holds, and what it still has nothing for.

    This is the input the adaptive loop feeds back into planning. It is derived entirely
    from the transcript, so it cannot claim evidence that was not collected.
    """
    items, counts = [], {"live": 0, "cited": 0, "pending": 0, "derived": 0, "judgement": 0}
    seen_tools, accessions_covered = set(), set()
    for entry in transcript:
        for action in entry["actions"]:
            if "result" not in action:
                continue
            label, why = _label(action["tool"], action["result"])
            counts[label] = counts.get(label, 0) + 1
            seen_tools.add(action["tool"])
            items.append({"tool": action["tool"], "label": label, "why": why,
                          "args": action.get("args") or {}})
            if label in {"live", "cited"}:
                blob = json.dumps(action.get("args") or {}) + json.dumps(action["result"],
                                                                        default=str)[:4000]
                for acc in (case.uniprot_a, case.uniprot_b):
                    if acc and acc in blob:
                        accessions_covered.add(acc)

    missing = []
    for acc, name in ((case.uniprot_a, case.name_a), (case.uniprot_b, case.name_b)):
        if acc and acc not in accessions_covered:
            missing.append(f"no live or cited evidence mentions {name} ({acc}) yet")
    if "validate_residues" not in seen_tools:
        missing.append("no residue label has been checked against the real sequence "
                       "(validate_residues)")
    if counts["pending"] and counts["live"] + counts["cited"] == 0:
        missing.append("every tool so far reported pending - nothing is supported")
    return {"items": items, "counts": counts, "missing": missing,
            "tools_used": sorted(seen_tools)}


def _budget_state(rec: RunRecorder, started: float) -> dict:
    """What is left of the per-run budget in config/budgets.yaml. The agent stops itself on
    this rather than on a fixed round count."""
    try:
        from . import budgets
        limits = (budgets.load().get("run") or {})
    except Exception:
        limits = {}
    used = {"llm_calls": rec.llm_calls, "wall_clock_s": round(time.time() - started, 1),
            "prompt_tokens": rec.prompt_tokens}
    over = [k for k, v in used.items()
            if limits.get(f"max_{k}") is not None and v >= limits[f"max_{k}"]]
    return {"used": used, "limits": {k: limits.get(f"max_{k}") for k in used}, "over": over}


def _state_message(state: dict, budget: dict, step: int, max_steps: int) -> str:
    lines = [f"EVIDENCE STATE after step {step}. You decide what happens next; nothing is "
             f"scheduled for you.", ""]
    if state["items"]:
        lines.append("What you hold:")
        for it in state["items"][-12:]:
            lines.append(f"  - {it['tool']} -> {it['label'].upper()}: {it['why']}")
    else:
        lines.append("You hold no evidence yet.")
    c = state["counts"]
    lines += ["", f"Counts: live {c['live']}, cited {c['cited']}, pending {c['pending']}, "
                  f"derived {c['derived']}."]
    if state["missing"]:
        lines.append("Not supported by anything yet:")
        lines += [f"  - {m}" for m in state["missing"]]
    else:
        lines.append("Every protein in this pair has at least one live or cited item, and "
                     "residue labels have been checked.")
    u, lim = budget["used"], budget["limits"]
    lines += ["", f"Budget used: {u['llm_calls']}/{lim.get('llm_calls')} model calls, "
                  f"{u['wall_clock_s']}s/{lim.get('wall_clock_s')}, "
                  f"{u['prompt_tokens']}/{lim.get('prompt_tokens')} prompt tokens. "
                  f"Step {step + 1} of at most {max_steps}.", "",
              "Choose ONE: call another tool you have not yet called with those arguments; "
              "call convene_debate if the evidence conflicts; or call submit_adjudication to "
              "stop. Stop when more calls cannot add support - submit what you have and mark "
              "what stayed pending, rather than calling tools to look busy.",
              "Begin your reply with one line: WHY: <why this action, and what is missing>."]
    return "\n".join(lines)


def _md_seen(transcript: list) -> bool:
    """True once a get_md_interface_scores result with real occupancy values is in the transcript."""
    return any(a["tool"] == "get_md_interface_scores" and isinstance(a.get("result"), dict)
               and a["result"].get("occupancy") for e in transcript for a in e["actions"])


def _loop(user_goal: str, model: str, max_steps: int, verbose: bool, case: Case,
          adaptive: bool = False, debate_on_conflict: bool = True):
    tools = tools_for(case)
    client = make_client()
    messages = [
        {"role": "system", "content": PAIR_PROMPT if case.generic else SYSTEM_PROMPT},
        {"role": "user", "content": user_goal},
    ]
    transcript = []   # rich per-step record incl. the agent's reasoning
    result = None
    rec = RunRecorder("agent", model, user_goal, case.id)
    empty_resubmits = 0
    region_resubmits = 0
    seen_features: dict = {}     # UniProt feature tables the agent was already shown, by accession
    started = time.time()
    calls_made: dict[str, str] = {}      # repeat guard: call identity -> how it went
    stopped_by = None

    for step in range(max_steps):
        if adaptive and step:
            state = evidence_state(transcript, case)
            budget = _budget_state(rec, started)
            if budget["over"]:
                # The budget, not a round count, is what ends a run that keeps going.
                stopped_by = f"budget: {', '.join(budget['over'])}"
                messages.append({"role": "user", "content":
                                 f"BUDGET REACHED ({stopped_by}). Call submit_adjudication "
                                 "now with what you have; mark anything unsupported as "
                                 "pending rather than filling it in."})
            else:
                messages.append({"role": "user",
                                 "content": _state_message(state, budget, step - 1, max_steps)})
        resp = client.chat.completions.create(
            model=model, messages=messages, tools=tools,
            tool_choice="auto", temperature=0)
        rec.llm(resp)
        msg = resp.choices[0].message
        messages.append(msg.model_dump())

        entry = {
            "step": step,
            "reasoning": _reasoning_of(msg),       # R1 chain-of-thought, if any
            "thought": msg.content,                # the model's own written reasoning
            "actions": [],
        }
        if verbose and (msg.content or entry["reasoning"]):
            print(f"[step {step}] THINK: {(entry['reasoning'] or msg.content or '')[:200]}")

        if not msg.tool_calls:
            result = {"final_text": msg.content}
            transcript.append(entry)
            break

        if adaptive:
            # The model was asked to open with WHY:. Its own words are the decision reason;
            # what was missing at that moment comes from the state, not from the model.
            said = (msg.content or "").strip()
            why = next((ln[4:].strip() for ln in said.splitlines()
                        if ln.strip().upper().startswith("WHY:")), said[:200] or None)
            entry["decision"] = {
                "why": why,
                "missing_at_this_point": evidence_state(transcript, case)["missing"],
                "chose": [tc.function.name for tc in msg.tool_calls],
            }
            rec.decision(step, why, entry["decision"]["missing_at_this_point"],
                         entry["decision"]["chose"])

        done = False
        for tc in msg.tool_calls:
            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            if adaptive and name != "submit_adjudication":
                key = _args_key(name, args)
                if key in calls_made:
                    # Re-running an identical call cannot add evidence; say so and hand back
                    # what it returned, so the step is spent deciding rather than repeating.
                    entry["actions"].append({"tool": name, "args": args,
                                             "rejected": "repeat call"})
                    events.emit("repeat_call_blocked", tool=name, args=args)
                    messages.append({"role": "tool", "tool_call_id": tc.id,
                                     "content": json.dumps({
                                         "error": "repeat call: this tool was already called "
                                                  "with these arguments in this run and "
                                                  "returned " + calls_made[key] + ". Calling "
                                                  "it again cannot add evidence - choose a "
                                                  "different tool, or submit.",
                                         "previous_result": calls_made[key]})})
                    continue
            if verbose:
                print(f"[step {step}] CALL {name}({json.dumps(args)[:160]})")
            events.emit("tool_call", tool=name, args=args)
            tool_t0 = time.perf_counter()

            if name == "submit_adjudication":
                # MD data was retrieved but no residues were submitted: send it back (twice at most),
                # then keep the submission and mark it, never fill the list in ourselves.
                if (not case.generic and not args.get("consensus_interface")
                        and _md_seen(transcript + [entry])):
                    if empty_resubmits < MAX_EMPTY_RESUBMITS:
                        empty_resubmits += 1
                        entry["actions"].append({"tool": name, "args": args, "rejected": "empty consensus_interface"})
                        events.emit("resubmit_requested", attempt=empty_resubmits)
                        rec.tool(name, seconds=time.perf_counter() - tool_t0, result=args)
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps({
                            "error": "rejected: consensus_interface is empty although MD contact data was "
                                     "retrieved. Submit again with the residues you conclude form the "
                                     "interface (list the disputed ones in `disputed`)."})})
                        continue
                    args = dict(args, residues_missing=True)
                # For a benchmark pair, predicted_regions is what gets scored. Send back a
                # submission that cannot be scored, or that is a UniProt annotation rather
                # than an interface, with the reason - twice at most, then it stands. Nothing
                # is ever filled in on the agent's behalf.
                if case.generic:
                    complaint = check_predicted_regions(
                        args.get("predicted_regions"), case, seen_features)
                    if complaint and region_resubmits < MAX_REGION_RESUBMITS:
                        region_resubmits += 1
                        entry["actions"].append({"tool": name, "args": args,
                                                 "rejected": complaint})
                        events.emit("resubmit_requested", attempt=region_resubmits,
                                    reason="predicted_regions")
                        rec.tool(name, seconds=time.perf_counter() - tool_t0, result=args)
                        messages.append({"role": "tool", "tool_call_id": tc.id,
                                         "content": json.dumps({
                                             "error": f"rejected: {complaint}"})})
                        continue
                    if complaint:
                        args = dict(args, regions_unscorable=complaint)
                result = args
                rec.tool(name, seconds=time.perf_counter() - tool_t0, result=args)
                entry["actions"].append({"tool": name, "args": args})
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": "ok"})
                done = True
                break

            if case.generic:
                # only schema arguments: no off-schema path arguments (e.g. scores_path)
                allowed = next((t["function"]["parameters"]["properties"] for t in tools
                                if t["function"]["name"] == name), {})
                args = {k: v for k, v in args.items() if k in allowed}
            if name not in DISPATCH:
                out = {"error": f"unknown tool {name}"}
            else:
                try:
                    out = DISPATCH[name](**args)
                except TypeError as exc:
                    # The model called a real tool with the wrong arguments. Hand the error
                    # back so it can correct itself; a malformed call must not end the run.
                    out = {"error": f"bad arguments for {name}: {exc}", "arguments_received": args}
                except Exception as exc:
                    out = {"error": f"{name} failed: {type(exc).__name__}: {exc}"}
            if case.generic and name == "map_residues" and not {"domain_lo", "domain_hi"} <= args.keys():
                out = {"error": "domain_lo and domain_hi are required for this protein pair"}
            if case.benchmark:
                out = leakage.guard(out, case)  # never show a held-out complex to the agent
            if name == "get_expected_interface_region" and isinstance(out, dict):
                # Remember the UniProt feature table the agent was just shown, so the
                # submission guard can compare against it without fetching anything again.
                for accession, feats in (out.get("proteins") or {}).items():
                    items = feats if isinstance(feats, list) else (feats or {}).get("features")
                    if items:
                        seen_features[accession] = items
            rec.tool(name, seconds=time.perf_counter() - tool_t0, result=out)
            if adaptive:
                label, why_label = _label(name, out)
                calls_made[_args_key(name, args)] = f"{label} ({why_label})"
            entry["actions"].append({"tool": name, "args": args, "result": out})
            events.emit("tool_result", tool=name, args=args, result=out)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(out)})

        transcript.append(entry)
        if done:
            break

    # The loop convenes the debate itself. It used to be only a line in the system prompt
    # ("call convene_debate if the evidence conflicts"), which left it to the model to notice a
    # conflict and choose the tool - on the benchmark pairs it never did. Now the collected
    # evidence is checked for two sources whose claimed regions share no residue, and when one
    # is found the debate is called in code. No new evidence is fetched: detect_conflict reads
    # the transcript that already exists.
    debates = []
    if debate_on_conflict:
        for accession in [a for a in (case.uniprot_a, case.uniprot_b) if a]:
            try:
                conflict = debate_mod.detect_conflict(
                    transcript, accession,
                    # the MD file belongs to protein A, so its scores are not MAD2's evidence
                    md_for=case.uniprot_a if case.md_scores else None)
            except Exception as exc:                      # a detector bug must not lose the run
                events.emit("debate_skipped", uniprot=accession, reason=type(exc).__name__)
                continue
            if not conflict:
                continue
            events.emit("conflict_detected", uniprot=accession, summary=conflict["summary"],
                        sides=[s["source_kind"] for s in conflict["sides"]])
            try:
                verdict = debate_mod.run(conflict)
            except Exception as exc:
                # An unreachable judge degrades to a recorded pending, like any other source.
                verdict = {"status": "pending", "real": False,
                           "note": f"the debate could not be held: {type(exc).__name__}"}
            debates.append({"uniprot": accession, "conflict": conflict, "verdict": verdict})
    if debates:
        transcript.append({"step": "debate", "actions": [
            {"tool": "convene_debate", "args": {"uniprot": d["uniprot"]}, "result": d["verdict"]}
            for d in debates]})
        if isinstance(result, dict):
            result["debate"] = debates

    final = evidence_state(transcript, case)
    rec.stop_reason("adaptive" if adaptive else "scripted",
                    stopped_by or ("submitted" if result else f"step cap {max_steps}"),
                    final["counts"], final["missing"])
    rec.finish(result)
    return result, transcript


def render(goal: str, model: str, result: dict, transcript: list) -> str:
    steps = []
    for e in transcript:
        line = [f"### Step {e['step']}"]
        if e.get("reasoning"):
            line.append(f"_chain-of-thought:_ {e['reasoning']}")
        elif e.get("thought"):
            line.append(f"_reasoning:_ {e['thought']}")
        for a in e["actions"]:
            line.append(f"- **{a['tool']}**({json.dumps(a['args'])[:140]})")
        steps.append("\n\n".join(line))
    steps_md = "\n\n".join(steps)

    if result and "consensus_interface" in result:
        body = f"""**Consensus interface:** {', '.join(result.get('consensus_interface', [])) or '-'}
**Disputed (flag for MD / experiment):** {', '.join(result.get('disputed', [])) or '-'}
**Weak / ambiguous:** {', '.join(result.get('weak', []) or []) or '-'}
**Confidence:** {result.get('confidence', '-')}

**Flags:**
{chr(10).join('- ' + f for f in result.get('flags', []) or []) or '- none'}

**Agent reasoning:**
{result.get('reasoning', '-')}"""
    else:
        body = "**Agent final message:**\n\n" + (result or {}).get("final_text", "(no result)")

    return f"""# Agentic Interface Adjudication

**Goal:** {goal}
**Model:** `{model}`

_The agent drove this end to end: it chose which tools to call, recorded its
reasoning at each step, and reached the verdict below. Numeric data comes from
tools; the decisions are the model's._

## Agent loop (reasoning + tool calls, in order)
{steps_md}

## Adjudication
{body}
"""


def main() -> None:
    ap = argparse.ArgumentParser(description="DeepSeek-driven interface adjudication agent")
    ap.add_argument("--goal", default=(
        "Investigate where MAD2 (UniProt Q13257) binds FAT10 (UniProt O15205): find "
        "where the literature expects the interface, get the real MD contact evidence, "
        "and determine whether the current model's interface is consistent with the "
        "literature. If they conflict, convene the debate and reach a calibrated verdict."))
    ap.add_argument("--case", default=None, help="case id in cases/ or benchmark/ (default: FAT10-MAD2)")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--max-steps", type=int, default=16)
    args = ap.parse_args()

    case = find_case(args.case) if args.case else None
    if case and args.goal == ap.get_default("goal"):
        args.goal = case.goal
    result, transcript = run(args.goal, model=args.model, max_steps=args.max_steps, case=case)

    out = Path("outputs")
    out.mkdir(exist_ok=True)
    (out / "agent_trace.json").write_text(
        json.dumps({"goal": args.goal, "model": args.model,
                    "transcript": transcript, "result": result}, indent=2),
        encoding="utf-8")
    (out / "agent_report.md").write_text(
        render(args.goal, args.model, result, transcript), encoding="utf-8")

    print("\nWROTE outputs/agent_trace.json")
    print("WROTE outputs/agent_report.md")
    print(json.dumps(result, indent=2)[:800])


if __name__ == "__main__":
    main()
