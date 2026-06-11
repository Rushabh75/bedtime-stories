"""
The multi-agent bedtime-story engine.

Flow:
    request  ->  Classifier picks a category (tailors the storyteller)
             ->  Storyteller writes a draft
             ->  Judge panel scores it   (Safety, Bedtime-Calm, Engagement)
             ->  if it falls short, the Reviser rewrites it using the judges' notes
             ->  repeat up to MAX_ROUNDS, then return the best story we have

A listener's change request reuses the same Reviser + judge loop, so every
revision stays safe and stays calm.

Only the model name is fixed (gpt-3.5-turbo, per the assignment). Everything else
is ordinary prompting plus a small control loop.

Debug logging: every step of the judge loop is printed to the terminal (not to
the user). Set the env var STORY_DEBUG=0 to silence it.
"""

import os
import re
import sys
import json
import logging
from typing import Optional

from openai import OpenAI

import prompts

MODEL = "gpt-3.5-turbo"  # do NOT change (assignment rule)

# Quality bar a story must clear before we stop revising.
MAX_ROUNDS = 2        # how many times the reviser may try to fix things
CALM_MIN = 7          # minimum bedtime-calm score (out of 10)
ENGAGEMENT_MIN = 7    # minimum engagement score (out of 10)

# ---- Terminal debug logging ----------------------------------------------
# Prints the judge loop to the terminal so you can see exactly what happened.
DEBUG = os.getenv("STORY_DEBUG", "1") != "0"

log = logging.getLogger("bedtime")
log.propagate = False  # keep our trace separate from uvicorn's access logs
if not log.handlers:
    if DEBUG:
        _handler = logging.StreamHandler(sys.stdout)
        _handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(_handler)
        log.setLevel(logging.INFO)
    else:
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.CRITICAL)


_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    """Create the OpenAI client lazily so importing this module never fails."""
    global _client
    if _client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Add it to a .env file or your "
                "environment, then restart the app."
            )
        _client = OpenAI(api_key=api_key)
    return _client


def call_model(prompt: str, system: Optional[str] = None,max_tokens: int = 1200, temperature: float = 0.7,json_mode: bool = False) -> str:
    """One chat completion. The model is always gpt-3.5-turbo."""
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    kwargs = dict(model=MODEL, messages=messages,max_tokens=max_tokens, temperature=temperature)
    try:
        if json_mode:
            resp = _get_client().chat.completions.create(
                response_format={"type": "json_object"}, **kwargs)
        else:
            resp = _get_client().chat.completions.create(**kwargs)
    except Exception:
        # A few older snapshots reject response_format; fall back to a plain call
        # (the JSON parser below is defensive enough to cope).
        if json_mode:
            resp = _get_client().chat.completions.create(**kwargs)
        else:
            raise
    return (resp.choices[0].message.content or "").strip()


def _parse_json(text: str) -> dict:
    """Best-effort JSON parsing for judge replies."""
    if not text:
        return {}
    # Strip markdown fences if the model wrapped its answer.
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(),flags=re.MULTILINE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # Fallback: grab the first {...} block in the text.
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
    return {}


# ---- Agents --------------------------------------------------------------

CATEGORIES = set(prompts.CATEGORY_STRATEGIES.keys())


def classify_request(request: str) -> str:
    """Classifier agent: sort the request into one tailored category."""
    raw = call_model(
        prompts.CLASSIFIER_USER.format(request=request),
        system=prompts.CLASSIFIER_SYSTEM,
        max_tokens=10,
        temperature=0.0,
    )
    token = raw.strip().lower().split()[0] if raw.strip() else "general"
    token = re.sub(r"[^a-z_]", "", token)        # keep just the keyword
    return token if token in CATEGORIES else "general"


def write_story(request: str, category: str = "general") -> str:
    """Storyteller agent: write a fresh draft, tailored to the category."""
    user = prompts.STORYTELLER_USER.format(request=request)
    strategy = prompts.CATEGORY_STRATEGIES.get(category, "")
    if strategy:
        user += "\n\nApproach for this kind of story:\n" + strategy
    return call_model(
        user,
        system=prompts.STORY_RULES,
        max_tokens=1200,
        temperature=0.85,   # a little creative
    )


def revise_story(story: str, instructions: str) -> str:
    """Reviser agent: rewrite a story to satisfy a set of notes."""
    return call_model(
        prompts.REVISER_USER.format(story=story, instructions=instructions),
        system=prompts.STORY_RULES,
        max_tokens=1200,
        temperature=0.7,
    )


def _judge(system: str, story: str) -> dict:
    raw = call_model(
        prompts.JUDGE_USER.format(story=story),
        system=system,
        max_tokens=400,
        temperature=0.0,   # consistent scoring
        json_mode=True,
    )
    return _parse_json(raw)


def run_judges(story: str) -> dict:
    """Run all three judges and return their structured verdicts."""
    return {
        "safety": _judge(prompts.SAFETY_JUDGE_SYSTEM, story),
        "calm": _judge(prompts.CALM_JUDGE_SYSTEM, story),
        "engagement": _judge(prompts.ENGAGEMENT_JUDGE_SYSTEM, story),
    }


def _passes(report: dict) -> bool:
    """A story passes only if it is safe, calm enough, AND engaging enough."""
    safety = report.get("safety", {})
    calm = report.get("calm", {})
    engagement = report.get("engagement", {})

    safe = bool(safety.get("pass", False))
    calm_ok = (calm.get("score", 0) >= CALM_MIN) and bool(calm.get("ends_calm", False))
    fun_ok = engagement.get("score", 0) >= ENGAGEMENT_MIN
    return safe and calm_ok and fun_ok


def _collect_notes(report: dict) -> str:
    """Turn the judges' verdicts into a single set of revision notes."""
    notes = []

    safety = report.get("safety", {})
    if not safety.get("pass", False) and safety.get("fix_instructions"):
        notes.append("SAFETY (must fix): " + safety["fix_instructions"])

    calm = report.get("calm", {})
    calm_short = (calm.get("score", 0) < CALM_MIN) or not calm.get("ends_calm", False)
    if calm_short and calm.get("fix_instructions"):
        notes.append("BEDTIME CALM: " + calm["fix_instructions"])

    engagement = report.get("engagement", {})
    if engagement.get("score", 0) < ENGAGEMENT_MIN and engagement.get("fix_instructions"):
        notes.append("ENGAGEMENT: " + engagement["fix_instructions"])

    return "\n".join(f"- {n}" for n in notes)


def _log_round(n: int, report: dict) -> None:
    """Print one round of judge verdicts to the terminal."""
    s = report.get("safety", {})
    c = report.get("calm", {})
    e = report.get("engagement", {})
    ec = c.get("energy_curve", {}) or {}
    energy = f"[{ec.get('beginning', '?')},{ec.get('middle', '?')},{ec.get('end', '?')}]"
    log.info(f"  ---- Round {n} ----")
    log.info(f"    safety     : pass={s.get('pass')}  score={s.get('score', '?')}")
    log.info(f"    calm       : score={c.get('score', '?')}  "f"ends_calm={c.get('ends_calm')}  energy(start,mid,end)={energy}")
    log.info(f"    engagement : score={e.get('score', '?')}")


def _polish(story: str) -> dict:
    """Judge a story and revise it until it passes or we run out of rounds."""
    history = []
    report = run_judges(story)
    history.append(report)

    round_no = 1
    _log_round(round_no, report)

    attempt = 0
    while not _passes(report) and attempt < MAX_ROUNDS:
        notes = _collect_notes(report)
        if not notes:
            log.info("    verdict: FAIL, but no actionable notes; stopping here")
            break
        log.info("    verdict: FAIL -> revising")
        log.info("    notes:")
        for line in notes.splitlines():
            log.info("      " + line)

        story = revise_story(story, notes)
        report = run_judges(story)
        history.append(report)
        attempt += 1
        round_no += 1
        _log_round(round_no, report)

    if _passes(report):
        log.info(f"    verdict: PASS")
        log.info(f"  DONE after {attempt} revision(s)")
    else:
        log.info(f"  STILL SHORT after {attempt} revision(s); returning best effort")

    return {
        "story": story,
        "report": report,
        "passed": _passes(report),
        "revisions": attempt,
        "history": history,
    }


# ---- Public entry points (used by main.py) -------------------------------

def generate_story(request: str) -> dict:
    """Create a brand new story from a listener request, then polish it."""
    log.info("\n" + "=" * 58)
    log.info(f'NEW STORY REQUEST: "{request[:120]}"')

    category = classify_request(request)
    log.info(f"  category : {category}")

    draft = write_story(request, category)
    log.info(f"  [draft] generated (~{len(draft.split())} words)")

    result = _polish(draft)
    result["category"] = category
    log.info("=" * 58 + "\n")
    return result


def apply_change(story: str, change_request: str) -> dict:
    """Apply a listener's change to an existing story, then polish it.

    Note: even a listener request can't override the safety / calm guardrails.
    If someone asks to "make it scary" or "end on a big adventure", the judge
    loop will gently pull it back toward safe and sleepy. That is intentional
    for a bedtime app.
    """
    log.info("\n" + "=" * 58)
    log.info(f'REVISION REQUEST: "{change_request[:120]}"')

    instruction = (
        f'The listener asked for this change: "{change_request}". '
        "Apply it naturally while keeping the story safe and ending calm and sleepy."
    )
    revised = revise_story(story, instruction)
    log.info("  [revise] applied the listener's change")

    result = _polish(revised)
    log.info("=" * 58 + "\n")
    return result