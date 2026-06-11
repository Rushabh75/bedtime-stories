# Moonlit Tales — a bedtime storyteller with a judge panel

A small web app that turns any bedtime-story request into a story for ages 5–10.
It is built around a few ideas:

1. **A wind-down arc.** Bedtime stories should not end on a high. A dedicated
   judge estimates the story's energy at the beginning, middle, and end and only
   accepts stories that clearly settle down into a calm, sleepy ending.
2. **A small judge panel.** Three specialist reviewers (Safety, Bedtime-Calm,
   Engagement) score every draft. If it falls short, a reviser rewrites it using
   their notes, and it is judged again — a bounded loop.
3. **A conversation.** After a story appears, you can ask for changes in plain
   language ("make it shorter", "add a puppy", "sillier"). Each change runs back
   through the judge loop, so revisions stay safe and stay calm.
4. **Tailored by category.** Each new request is first sorted into a category
   (overcoming a fear, adventure, friendship, animals & nature, silly fun,
   calming routine, or general), and the storyteller uses a strategy suited to
   that category — e.g. a "fear" request models courage and safety rather than
   just entertaining.

The model is fixed to `gpt-3.5-turbo`, as required by the assignment.

---

## How it works

```
                  ┌───────────────┐
   listener  ───▶ │   Chat UI     │   index.html  (+ "Read aloud" button)
   request        │  (browser)    │ ◀── story + score report
                  └──────┬────────┘
                         │  POST /chat  { message, story? }
                         ▼
                  ┌───────────────┐
                  │    main.py    │   FastAPI: new story vs. revise existing
                  └──────┬────────┘
                         ▼
     ┌───────────────────────────────────────────────┐
     │                   engine.py                     │
     │                                                 │
     │   Classifier ──▶ category (tailors the prompt)  │
     │        │                                        │
     │        ▼                                        │
     │   Storyteller ───▶ draft                        │
     │        ▲              │                         │
     │        │              ▼                         │
     │     Reviser  ◀───  Judge panel                  │
     │   (uses notes)    • Safety       (hard gate)    │
     │                   • Bedtime-Calm + energy arc   │
     │                   • Engagement                  │
     │                                                 │
     │   loop until all judges pass OR max rounds      │
     └───────────────────┬─────────────────────────────┘
                         ▼
                final story + score report
```

- **`prompts.py`** — every prompt (classifier, storyteller, reviser, three judges).
- **`engine.py`** — the classifier, storyteller, judge panel, and refiner loop.
- **`main.py`** — FastAPI app; serves the UI and the `/chat` endpoint.
- **`index.html`** — the chat interface (one file, no build step).

The judges return small JSON objects. The Bedtime-Calm judge also returns an
**energy curve** (`{beginning, middle, end}` on a 1–5 scale), which the UI draws
as a little "wind-down meter" so you can see the story settle toward sleep.

### Reading aloud
Every story has a **Read aloud** button. It uses the browser's built-in speech
synthesis (the Web Speech API) at a gently slowed pace, so a parent can play the
story out loud — fitting for a bedtime app, with no extra dependency or API. It
works in current Chrome, Edge, and Safari.

### A deliberate design choice
The safety and calm checks are **guardrails, not preferences**. If a listener
asks to "make it scary" or "end on a big adventure", the judge loop gently pulls
the story back toward safe and sleepy. For a bedtime app aimed at young children
that is the right default — it mirrors the "be reliably safe" posture you want in
any product that talks to vulnerable users.

### Watching the judge loop (terminal debug)
While the app runs, the engine prints the full loop to the **terminal** (not to
the user): the chosen category, each round's judge verdicts, the energy curve,
any revision notes, and the final result. Example:

```
==========================================================
NEW STORY REQUEST: "A story about a little turtle afraid of the dark"
  category : overcoming_fear
  [draft] generated (~430 words)
  ---- Round 1 ----
    safety     : pass=True  score=9
    calm       : score=6  ends_calm=False  energy(start,mid,end)=[2,4,3]
    engagement : score=8
    verdict: FAIL -> revising
    notes:
      - BEDTIME CALM: slow the final scene; let the turtle settle in and drift to sleep
  [revise] ...
  ---- Round 2 ----
    safety     : pass=True  score=9
    calm       : score=8  ends_calm=True  energy(start,mid,end)=[2,3,1]
    engagement : score=8
    verdict: PASS
  DONE after 1 revision(s)
==========================================================
```

Set `STORY_DEBUG=0` in your environment to silence it.

---

## Run it

Requires **Python 3.10+**.

```bash
# 1. install dependencies
pip install -r requirements.txt

# 2. add your OpenAI key
cp .env.example .env
#    then open .env and paste your key

# 3. start the app
python main.py

# 4. open the UI
#    http://127.0.0.1:8000
```

---
