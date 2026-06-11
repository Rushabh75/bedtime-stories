"""
Bedtime Stories - web app entry point.

Run it:
    pip install -r requirements.txt
    # put your key in a .env file (see .env.example), then:
    python main.py
    # open http://127.0.0.1:8000 in your browser

It serves a small chat UI (index.html) and exposes one endpoint, /chat, which
the UI calls to create or revise a story. All the storytelling logic lives in
engine.py; the prompts live in prompts.py.

--------------------------------------------------------------------------
What I would build next with 2 more hours  (edit this to make it your own):
  - Voice-native delivery: have the storyteller emit light SSML (pauses, a
    slower cadence near the end) and read it with a calm TTS voice, so the
    "wind-down" arc is something you HEAR, not just read.
  - Memory across nights: remember recurring characters so tonight's story can
    continue last night's, the way a real bedtime routine does.
  - A child-tunable reading level and a "calm-down dial" the parent can set.
--------------------------------------------------------------------------
"""

import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

load_dotenv()  # read OPENAI_API_KEY from a local .env file if one exists

import engine  # imported after load_dotenv so the key is available

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = FastAPI(title="Bedtime Stories")


class ChatRequest(BaseModel):
    message: str
    story: str | None = None  # the current story, when the listener is revising


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


@app.post("/chat")
def chat(req: ChatRequest):
    message = (req.message or "").strip()
    if not message:
        return JSONResponse(
            {"error": "Please type what kind of story you'd like."},
            status_code=400,
        )

    try:
        if req.story and req.story.strip():
            result = engine.apply_change(req.story, message)
        else:
            result = engine.generate_story(message)
    except RuntimeError as exc:          # e.g. missing API key
        return JSONResponse({"error": str(exc)}, status_code=500)
    except Exception as exc:             # anything from the OpenAI call
        return JSONResponse(
            {"error": f"Something went wrong talking to the model: {exc}"},
            status_code=500,
        )

    return result


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
