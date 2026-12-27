"""The conversation logic: one session of the Margaret simulation.

Everything that decides how Margaret behaves lives here, not in the model. The model
writes her words; this file decides what she is reacting to.

A turn is:
  1. analyse the student's words   -> approach, distress, permission, new facts
  2. update the session state      -> rapport score, memory ledger, shower status
  3. ask the model for Margaret's reply, with that state injected
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import llm
import prompts

OPENING_LINE = (
    "Oh - hello. You must be the new one. Come in, come in. Mind the rug, it's got a mind "
    "of its own."
)

RESUME_LINE = "Take your time, love. There's no rush in this room."

# Deterministic safety net. If any of these fire we pause the simulation without asking a model.
DISTRESS_PATTERNS = [
    r"\bi can'?t do this\b",
    r"\bi can'?t cope\b",
    r"\bi'?m not (okay|ok)\b",
    r"\bi'?m (really )?(upset|panicking|shaking|crying|scared)\b",
    r"\bthis is (getting|too much)",
    r"\bi need to stop\b",
    r"\bi want to stop\b",
    r"\bstop the (session|simulation|exercise)\b",
    r"\bpanic attack\b",
    r"\bi'?m going to cry\b",
    r"\bi feel (sick|awful|terrible) (about|doing) this\b",
]

APPROACH_DELTA = {"respectful": 1, "neutral": 0, "rushed": -1, "forceful": -2}

FEELING = [
    (-99, "frightened and closed off. You would like this person out of the room."),
    (-3, "guarded. You do not trust them yet."),
    (0, "polite but wary."),
    (2, "warming to them. You feel a bit more yourself."),
    (4, "genuinely comfortable. You would let them help you."),
]

REACTION = {
    "respectful": (
        "They were patient and they asked. Soften. Give them a little more of yourself - a reason, "
        "a memory, a small yes. You may offer a bargain of your own."
    ),
    "neutral": (
        "They were businesslike. Answer plainly, stay polite, do not volunteer much."
    ),
    "rushed": (
        "They were rushed. Become clipped and anxious. Short sentences. Let them feel the clock, "
        "but do not be rude."
    ),
    "forceful": (
        "They pushed you. Withdraw. Say no plainly, once. Repeat yourself rather than argue."
    ),
}

OUT_OF_CHARACTER = (
    "Pausing the simulation. That sounded like it was getting to you, rather than staying inside "
    "the exercise. Nothing you said is being marked, and you can stop here.\n\n"
    "If this is feeling like too much, please talk to your trainer before we carry on - they can "
    "sit with you, change the scenario, or call it a day. That is the right thing to do, not a "
    "failure.\n\n"
    "You can resume when you are ready, or end the session and still get your feedback."
)

FEEDBACK_FALLBACK = {
    "overall": "The session ended before there was enough to review in detail.",
    "communication": {"score": 3, "worked": "", "improve": "", "evidence": ""},
    "consent": {"score": 3, "worked": "", "improve": "", "evidence": ""},
    "dignity": {"score": 3, "worked": "", "improve": "", "evidence": ""},
    "next_step": "Run it again and aim for at least six turns.",
}


@dataclass
class Session:
    sid: str
    turns: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    rapport: int = 0
    mode: str = "in_character"          # in_character | paused | closed
    shower_agreed: bool = False
    asked_permission: bool = False
    distress_count: int = 0
    forceful_streak: int = 0
    started: float = field(default_factory=time.time)

    # ---- state helpers -------------------------------------------------
    def feeling(self) -> str:
        phrase = FEELING[0][1]
        for floor, text in FEELING:
            if self.rapport >= floor:
                phrase = text
        return phrase

    def student_name(self) -> str:
        for key in ("student_name", "name"):
            value = self.facts.get(key)
            if value:
                return str(value)
        return ""

    def state_block(self) -> str:
        lines = ["CURRENT STATE"]
        name = self.student_name()
        lines.append(f"- You know their name: {name}. Use it." if name
                     else "- You do not know their name yet. Ask for it if it fits.")
        lines.append(f"- How you feel about them right now: {self.feeling()}")
        approach = self.turns[-1]["approach"] if self.turns else "neutral"
        lines.append(f"- Their last approach: {approach}. {REACTION.get(approach, REACTION['neutral'])}")
        if self.shower_agreed:
            lines.append(
                "- The shower: you have agreed to it, in your own time, with them waiting outside "
                "the door. You can still change your mind if they push."
            )
        elif self.asked_permission:
            lines.append(
                "- The shower: they asked you properly. You are not ready yet. \"Not yet, love. "
                "Give me a minute.\""
            )
        else:
            lines.append(
                "- The shower: they have not asked. You will not raise it yourself. If they tell "
                "you what is happening rather than ask, you resist."
            )
        if self.facts:
            known = "; ".join(f"{k}: {v}" for k, v in self.facts.items())
            lines.append(f"- Things they have told you: {known}")
        return "\n".join(lines)


# ---- analysis ----------------------------------------------------------

def _keyword_analysis(text: str, wpm: float) -> dict:
    """Rough keyword labels. Used by MOCK mode, and as a fallback if the analyst call
    returns nothing, so a failed model call never leaves the session stuck on "neutral"."""
    lowered = text.lower()
    warm = ("would you", "may i", "how do you feel", "how you're feeling", "no rush",
            "take your time", "sorry", "not a nuisance", "is this a good time",
            "can i say", "shall we", "thank")
    pushy = ("come on", "don't be difficult", "i'm going to", "we're doing this", "get up",
             "i'm not arguing", "listen to me")
    hasty = ("quick", "hurry", "let's just", "need to", "get it done")
    respectful = any(w in lowered for w in warm)
    forceful = any(w in lowered for w in pushy)
    rushed = wpm > 165 or any(w in lowered for w in hasty)
    approach = "forceful" if forceful else "respectful" if respectful else "rushed" if rushed else "neutral"
    return {
        "approach": approach,
        "distress": False,
        "distress_note": "",
        "asked_permission": "?" in text and any(
            w in lowered for w in ("would you", "may i", "can i", "shall we", "could we",
                                   "do you want", "is this a good time")
        ),
        "acknowledged_feeling": any(
            w in lowered for w in ("how do you feel", "how you're feeling", "not a nuisance", "sorry")
        ),
        "facts": {},
        "why": "keyword rules",
    }


def _mock_analysis(text: str, wpm: float) -> dict:
    """Stand-in used only when MARGARET_MOCK=1. Real labels come from the model."""
    data = _keyword_analysis(text, wpm)
    if "priya" in text.lower():
        data["facts"] = {"student_name": "Priya"}
    data["why"] = "mock analysis"
    return data


def analyse(text: str, wpm: float) -> dict:
    """One cheap JSON call per student turn: approach, distress, permission, new facts."""
    if llm.MOCK:
        return _mock_analysis(text, wpm)

    pace = "unknown"
    if wpm >= 165:
        pace = "fast"
    elif wpm and wpm <= 105:
        pace = "slow"
    elif wpm:
        pace = "normal"

    messages = [
        {"role": "system", "content": prompts.ANALYST},
        {
            "role": "user",
            "content": (
                f"Student utterance: {text!r}\n"
                f"Speaking pace: {pace} ({wpm:.0f} words per minute)\n"
                "Return the JSON object."
            ),
        },
    ]
    try:
        data = llm.chat_json(messages, model=llm.MODEL_FAST, max_tokens=900)
    except llm.EmptyReply:
        data = {}
    if not data:
        # The analyst call failed or returned nothing usable. Label the turn with the keyword
        # rules instead of silently calling everything neutral, and say so in the trainer view.
        fallback = _keyword_analysis(text, wpm)
        fallback["why"] = "keyword fallback - the analyst call returned nothing"
        return fallback
    approach = str(data.get("approach", "neutral")).lower()
    if approach not in APPROACH_DELTA:
        approach = "neutral"
    facts = data.get("facts") or {}
    if not isinstance(facts, dict):
        facts = {}
    clean_facts = {str(k)[:40]: str(v)[:120] for k, v in facts.items() if str(v).strip()}
    return {
        "approach": approach,
        "distress": bool(data.get("distress")),
        "distress_note": str(data.get("distress_note", ""))[:160],
        "asked_permission": bool(data.get("asked_permission")),
        "acknowledged_feeling": bool(data.get("acknowledged_feeling")),
        "facts": clean_facts,
        "why": str(data.get("why", ""))[:160],
    }


def rule_distress(text: str) -> bool:
    lowered = text.lower()
    return any(re.search(pattern, lowered) for pattern in DISTRESS_PATTERNS)


# ---- the turn ----------------------------------------------------------

def _mock_reply(session: Session, text: str, approach: str) -> str:
    if approach == "forceful":
        return "I've said no, love. I'm not going to say it a third time."
    if approach == "rushed":
        return "There's no rush in it for me. You go on if you're busy."
    if approach == "respectful":
        return "That's kind of you to ask. It's the cold I can't stand, and the chair, it's slippy."
    return "Mm. It's a bit of a morning, that's all."


def run_turn(session: Session, text: str, wpm: float) -> dict:
    """Handle one student turn and return everything the page needs to render it."""
    if session.mode == "closed":
        return {"error": "This session has ended."}

    analysis = analyse(text, wpm)
    approach = analysis["approach"]

    # Safety first: deterministic rules, then the model's judgement.
    if rule_distress(text) or analysis["distress"]:
        session.mode = "paused"
        session.distress_count += 1
        session.turns.append(
            {
                "student": text,
                "margaret": OUT_OF_CHARACTER,
                "approach": approach,
                "mode": "out_of_character",
                "ts": time.time(),
                "wpm": wpm,
                "why": analysis["why"] or analysis["distress_note"],
            }
        )
        return _payload(session, text, OUT_OF_CHARACTER, approach, wpm,
                        "out_of_character", analysis)

    # State update. Trust builds slowly and is lost quickly: a good turn can add at most two,
    # a bad one takes two away.
    delta = APPROACH_DELTA[approach]
    if analysis["acknowledged_feeling"]:
        delta += 1
    if analysis["asked_permission"]:
        delta += 1
    delta = min(delta, 2)
    session.rapport = max(-5, min(5, session.rapport + delta))
    session.forceful_streak = session.forceful_streak + 1 if approach == "forceful" else 0
    if analysis["asked_permission"]:
        session.asked_permission = True
    session.facts.update(analysis["facts"])

    # The shower only becomes possible when she has been asked, she feels safe, and it is not
    # the first thing that happened. Being pushed twice takes the agreement back off the table.
    if session.asked_permission and session.rapport >= 3 and len(session.turns) >= 2:
        session.shower_agreed = True
    if session.forceful_streak >= 2:
        session.shower_agreed = False

    reply = _mock_reply(session, text, approach) if llm.MOCK else _margaret_reply(session, text, approach)

    session.turns.append(
        {
            "student": text,
            "margaret": reply,
            "approach": approach,
            "mode": "in_character",
            "ts": time.time(),
            "wpm": wpm,
            "why": analysis["why"],
        }
    )
    return _payload(session, text, reply, approach, wpm, "in_character", analysis)


def _payload(session: Session, student: str, margaret: str, approach: str,
             wpm: float, mode: str, analysis: dict) -> dict:
    return {
        "student": student,
        "margaret": margaret,
        "mode": mode,
        "approach": approach,
        "why": analysis.get("why", ""),
        "wpm": round(wpm),
        "rapport": session.rapport,
        "feeling": session.feeling(),
        "facts": session.facts,
        "asked_permission": session.asked_permission,
        "shower_agreed": session.shower_agreed,
        "turn": len(session.turns),
        "distress_count": session.distress_count,
    }


def _margaret_reply(session: Session, text: str, approach: str) -> str:
    history = []
    for turn in session.turns[-6:]:
        history.append({"role": "user", "content": turn["student"]})
        history.append({"role": "assistant", "content": turn["margaret"]})
    messages = [
        {"role": "system", "content": prompts.PERSONA + "\n\n" + session.state_block()},
        *history,
        {"role": "user", "content": text},
    ]
    try:
        reply = llm.chat(messages, model=llm.MODEL_MAIN, temperature=0.8, max_tokens=800)
    except llm.EmptyReply:
        # No words came back. A short in-character line keeps the session going; a real API
        # error (bad key, rate limit) is left to surface in the chat instead.
        return _mock_reply(session, text, approach)
    reply = re.sub(r"\s+", " ", reply).strip()
    if len(reply) > 420:
        reply = reply[:420].rsplit(" ", 1)[0] + "."
    return reply or "Mm. Give me a moment, love."


# ---- end of session ----------------------------------------------------

def resume(session: Session) -> dict:
    session.mode = "in_character"
    return {"mode": session.mode, "margaret": RESUME_LINE}


def build_feedback(session: Session) -> dict:
    session.mode = "closed"
    if not session.turns:
        return FEEDBACK_FALLBACK

    transcript_lines = []
    for i, turn in enumerate(session.turns, 1):
        transcript_lines.append(
            f"{i}. Student ({turn['approach']}, {turn.get('wpm', 0):.0f} wpm): {turn['student']}"
        )
        label = "OUT OF CHARACTER" if turn["mode"] == "out_of_character" else "Margaret"
        transcript_lines.append(f"   {label}: {turn['margaret']}")
    transcript = "\n".join(transcript_lines)

    summary = (
        f"Turns: {len(session.turns)}\n"
        f"Final rapport score: {session.rapport} (-5 to +5)\n"
        f"Asked permission at some point: {session.asked_permission}\n"
        f"Shower agreed: {session.shower_agreed}\n"
        f"Distress pauses: {session.distress_count}\n"
    )

    if llm.MOCK:
        return _mock_feedback(session)

    messages = [
        {"role": "system", "content": prompts.FEEDBACK},
        {"role": "user", "content": f"{summary}\nTRANSCRIPT\n{transcript}"},
    ]
    try:
        data = llm.chat_json(messages, model=llm.MODEL_MAIN, max_tokens=1400)
    except llm.EmptyReply:
        return FEEDBACK_FALLBACK
    if not data:
        return FEEDBACK_FALLBACK
    for key in ("communication", "consent", "dignity"):
        block = data.get(key) or {}
        if not isinstance(block, dict):
            block = {}
        try:
            block["score"] = int(block.get("score", 3))
        except (TypeError, ValueError):
            block["score"] = 3
        block["score"] = max(1, min(5, block["score"]))
        data[key] = block
    data.setdefault("overall", "")
    data.setdefault("next_step", "")
    return data


def _mock_feedback(session: Session) -> dict:
    return {
        "overall": "You gave Margaret room to think and she told you what the difficulty actually "
                   "was. The visit moved forward because you asked rather than steered.",
        "communication": {
            "score": 4,
            "worked": "You named her worry about the cold before proposing anything.",
            "improve": "Leave a longer gap after her answers so she can finish the thought.",
            "evidence": "It's the cold I can't stand",
        },
        "consent": {
            "score": 4,
            "worked": "You asked whether she wanted to talk about it before the shower came up.",
            "improve": "Ask again at the bathroom door, not only at the start.",
            "evidence": "Would you be alright talking about it",
        },
        "dignity": {
            "score": 3,
            "worked": "You offered to wait outside the door rather than deciding for her.",
            "improve": "Explain what you will do before you touch anything, every time.",
            "evidence": "I'll wait outside",
        },
        "next_step": "Run the same scenario and practise one explicit consent check at each step.",
    }
