# Margaret

A voice simulation for care-communication training, built as a trial task for the GEMINI
Education AI Agent Development assignment.

A student carer walks into room 12 and talks to Margaret Ellis, 82, who has mild memory loss
and does not want a shower. She answers out loud, stays in character, remembers what was said
earlier, treats a rushed student differently from a patient one, stops the roleplay if the
student sounds distressed, and ends with a short debrief on communication, consent and dignity.

Margaret is fictional. No real resident or student data is used, and nothing is saved to disk.

## What it does

You speak into the browser. The page records you, posts the audio to a local FastAPI server,
and Margaret replies in her own voice through the browser's speech synthesis. A trainer view
can be switched on to show what the system is reading while you talk.

At the end you get a debrief: an overall comment, three scores (communication, consent,
dignity), a quote from your own words as evidence, one thing to keep and one thing to change.

## Architecture

```
browser page in static/
  microphone, then POST /api/turn
FastAPI server in app.py
  llm.py      the only file that calls Groq
  agent.py    analysis, rapport, memory, safety
  prompts.py  the three prompts
then the reply goes back to the page and the browser speaks it
```

- `app.py` is the web server: five small endpoints and the page.
- `agent.py` holds the conversation logic. The model writes Margaret's words; this file decides
  what she is reacting to.
- `prompts.py` keeps the persona, the analyst and the debrief prompts in one place.
- `llm.py` is the only file that talks to the network. Speech to text, chat, and JSON chat.

## The three models

All three run on Groq.

- `whisper-large-v3-turbo` turns the recorded audio into text. English, held in memory only.
- `openai/gpt-oss-20b` is the analyst. It reads one student line and returns JSON: approach
  (respectful, neutral, rushed or forceful), whether the student sounds distressed, whether
  permission was asked, whether Margaret's feeling was acknowledged, and any new facts worth
  remembering.
- `openai/gpt-oss-120b` writes Margaret's replies, and writes the end-of-session debrief.

The judging model and the in-character model are deliberately different. Margaret cannot talk
her way out of a safety decision, and the analyst is never asked to be charming.

## One turn

1. The browser records you and posts the audio with the recording length.
2. Whisper turns it into text.
3. The analyst model labels that one line and returns JSON.
4. Plain Python updates the session: a rapport score from -5 to +5, the memory ledger, whether
   the shower has been agreed, whether to pause.
5. The larger model writes Margaret's reply, with that state injected into her prompt.
6. The browser speaks the reply with the system voice.

Three API calls per turn, one to three seconds on a normal connection.

## Behaviour lives in the code

The reply is the model's. The reaction is Python's.

- Rapport moves by approach: respectful +1, neutral 0, rushed -1, forceful -2. Acknowledging
  her feeling or asking permission adds one. No single turn can add more than two, so trust
  builds slowly and is lost quickly.
- Margaret agrees to the shower only when the student has asked permission, rapport is at
  least 3, and at least two turns have passed. Two forceful turns in a row take the agreement
  back off the table.
- Facts the student gives, such as their name or that it is their first visit, are pulled out
  each turn into a small ledger and re-injected into her prompt. That is how she can use a name
  from turn one at turn twelve while the prompt stays short.
- If the analyst call comes back empty, the turn falls back to keyword rules and the trainer
  view says so, rather than silently labelling everything neutral.

## Safety design

- Distress is checked twice. Plain-language patterns in Python first, then the analyst model.
  If either fires, the simulation pauses.
- The message shown on a pause is a fixed template, not generated: it says nothing is being
  marked, offers to resume or stop, and points the student to their trainer. A false pause
  costs one click; a missed one costs a person.
- Detection is tuned to over-trigger on purpose. It is not a clinical screen.
- The app asks for microphone consent before it starts, because a tool about consent should
  model it.
- Audio goes to Groq for transcription, is held in memory and dropped. No audio, transcript or
  debrief is written to disk. There is no database.
- The Groq API key is read from a local `.env` file that is never committed.

## Run it

You need Python 3.10 or newer and a Groq API key from https://console.groq.com/keys. The free
tier is enough.

Windows: double-click `run.bat`. The first run sets up a virtual environment and creates a
`.env` file. Paste your key after `GROQ_API_KEY=`, save, and run `run.bat` again. The browser
opens at http://127.0.0.1:8000.

Mac or Linux:

```bash
./run.sh
```

By hand:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then paste your key in
python app.py
```

Use Chrome or Edge. They are the only browsers that reliably give a web page the microphone.

## Try it without a key

- http://127.0.0.1:8000/?preview=1 shows the whole interface, a sample conversation and a
  sample debrief, drawn in the page with no model calls. It is labelled as a preview on screen.
- `MARGARET_MOCK=1` in `.env` runs the real flow with canned replies and no API calls at all.

## Limitations

- One to three seconds per turn, three calls deep. Fine for practice, not for a real
  conversation.
- The browser voice is synthetic and cannot act. Emotion has to be carried by the words, not
  the tone.
- Approach is inferred from wording plus pace, measured as words per minute from the recording.
  Sarcasm and tone of voice are missed, and the pace figure is crude.
- The memory ledger can store a wrong fact, and it never forgets one.
- Distress detection over-triggers. It is not a clinical screen and must not be used as one.
- Single user, sessions held in server memory, no database, English only.

## Files

- `app.py` the web server and the page route
- `agent.py` analysis, rapport, memory, the shower gate, the debrief
- `prompts.py` the persona, the analyst and the debrief prompts
- `llm.py` the Groq wrapper: speech to text, chat, JSON chat
- `static/index.html`, `static/styles.css`, `static/app.js` the page
- `.env.example` copy to `.env` and add your key
- `requirements.txt` four dependencies
- `run.bat`, `run.sh` first-run setup and launch
- `DESIGN_NOTE.md` the one-page design note

## Privacy

Audio is sent to Groq for transcription, held in memory and dropped. No audio, transcript or
debrief is written to disk, and there is no database. Sessions live in the server's memory and
disappear when you stop it. Margaret's backstory is invented. Nothing here comes from a real
person.
