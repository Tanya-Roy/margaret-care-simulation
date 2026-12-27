# Margaret: a voice simulation for care-communication training

**GEMINI Education, AI Agent Development internship, assignment**

A student carer speaks to Margaret Ellis, 82, who has mild memory loss and does not want a
shower. The prototype runs in the browser, listens through the microphone, answers out loud,
remembers what was said earlier, and ends with a short debrief on communication, consent and
dignity. Margaret is fictional; no real resident or student data is used.

## Design choices

**Two model calls per turn, deliberately separate.** One cheap model reads only the student's
last line and returns JSON: approach, distress, whether permission was asked, whether her
feeling was acknowledged, and any new facts. A second, larger model writes Margaret's reply.
The thing that judges the student is not the thing that has to stay in character, so Margaret
cannot talk her way out of a safety decision, and the judge is never asked to be charming.

**Behaviour in code, words in the model.** The reply is the model's; the reaction is Python's.
Each turn moves a rapport score between -5 and +5 (respectful +1, rushed -1, forceful -2, and
no turn can add more than 2, so trust builds slowly and is lost quickly). Margaret agrees to
the shower only when the student has asked permission, rapport is at least 3, and at least two
turns have passed. Two pushes in a row take the agreement back. This is testable without a
model, and it makes "she gave in because she was worn down" impossible by construction.

**Memory as a ledger, not just a transcript.** Facts the student gives, such as their name or
that it is their first visit, are extracted each turn into a small dictionary and re-injected
into her prompt. That is how she can use a name from turn one at turn twelve while the prompt
stays short.

**Safety that cannot be argued with.** Distress is checked twice: plain-language patterns in
Python first, then the analyst model. If either fires, the simulation pauses and the message
the student sees is a fixed template, not a generated one. It says nothing is being marked,
offers to resume or stop, and points them to their trainer. A false pause costs one click; a
missed one costs a person. Consent appears in the product itself: the app asks for microphone
consent before it starts, because a tool about consent should model it.

**Voice.** Whisper large-v3-turbo for speech in, the browser's own speech synthesis for speech
out. Keeping text-to-speech in the browser makes the session cheap, makes the reply instant,
and means no audio leaves the machine for playback.

## Limitations

- One to three seconds per turn, three calls deep. Fine for practice, not for a real
  conversation.
- The browser voice is synthetic and cannot act. Emotion has to be carried by her words, not
  her tone.
- Approach is inferred from wording plus pace, measured as words per minute from the recording.
  Sarcasm and tone of voice are missed, and the pace figure is crude.
- The ledger can store a wrong fact, and it never forgets one.
- Distress detection is tuned to over-trigger. It is not a clinical screen and must not be used
  as one.
- Single user, held in memory, no database, English only.

## Cost per session

A twelve-turn session with about 20 seconds of speech per turn, at Groq list prices on
25 December 2026:

| Item | Model |
| --- | --- |
| Speech to text, 4 minutes | whisper-large-v3-turbo |
| Reading each student turn | gpt-oss-20b |
| Margaret's replies | gpt-oss-120b |
| Debrief | gpt-oss-120b |

The cheap parts are speech to text and reading each student turn, both on small models. The
expensive part is everything Margaret and the debrief say, because it runs on the large model.

## Next steps

1. We can record real trainee sessions, with consent, and check the approach labels against the
   trainer's own ratings. If "rushed" does not match what a trainer calls rushed, then we can
   train and fix that.
2. Make the AI start talking right away instead of waiting, and give it a realistic voice that
   can actually sound tired or nervous.
3. We can switch from a basic list to a smart search system so the memory can hold way more
   than a dozen facts.
