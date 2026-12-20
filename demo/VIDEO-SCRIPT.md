# Demo video — shot list and script

Two videos matter. **A** is the cooking footage you feed the app. **B** is the
submission video. Film A first; B depends on it.

---

## A. The cooking footage (film this first, today)

Keep it **90–150 seconds**. Shorter is better: fewer Bedrock calls, faster demo, less
that can go wrong.

**Setup**
- Phone on a tripod or propped on a stack of books, **locked off**, landscape.
- Frame it so **hands, the utensil, and the pan are all visible** at once — roughly a
  3/4 overhead angle. This is non-negotiable: the whole project is about reading the
  gesture, so the gesture must be in frame.
- Phone **close to her** for audio (within ~1 m). Kitchen fans and exhaust kill ASR —
  switch them off while recording.
- Good light. A dark pan is an unreadable pan.

**What she should do and say** — ask for these three beats explicitly, they are what
the demo turns on:

1. **A vague amount with a visible gesture.** *"Kadhai mein thoda sa ghee daalo"* while
   she clearly lifts a spoon or tips a katori. Pause for a beat so a frame lands on it.
2. **A pinch.** *"Ek chutki kesar daal do"* — thumb and two fingers, held up visibly.
3. **A visual checkpoint.** *"Jab tak aise na dikhe, tab tak doodh mat daalna"* while
   she points at the pan. This is the shot that becomes the recipe's checkpoint image.

Let her speak naturally in Hinglish. Don't script her sentences — the messiness is the
point. Just make sure those three beats happen.

**Then immediately:** run it through the app once end to end, and copy the resulting
recipe JSON over `demo/golden.json` and `web/src/golden.json`, then rebuild the
frontend. That makes your safety net a *real* result rather than a placeholder.

---

## B. The submission video — 2 minutes

Record with QuickTime (Cmd-Shift-5 → selected portion) or Loom at 1080p. Browser
zoomed to ~125% so text reads on a projector. Hide bookmarks, close other tabs.

Write the VO out and read it — do not improvise. Record audio separately if your mic
is better on headphones.

| Time | On screen | Voiceover |
|---|---|---|
| **0:00–0:12** | 5 seconds of raw footage of her cooking, her voice audible. Then the landing page. | "My grandmother has made gajar ka halwa every winter for forty years. There is no recipe. There never was one." |
| 0:12–0:22 | Cursor on the pitch text, then the file picker. | "The brief asked for the hard part: lining up what she *says* with what she *does* — when 'thoda sa' comes with a gesture the microphone can't hear." |
| 0:22–0:34 | Select the video. Frame-extraction progress runs, then upload, then "Listening to Dadi". | "The browser pulls a frame every two seconds. Transcribe reads her Hinglish with word-level timing. Those timestamps are how the words and the pictures find each other." |
| 0:34–0:48 | Recipe card appears. Scroll slowly to a checkpoint step. | "Here's the recipe. Step five isn't just text — it carries the actual frame from the second she said it." |
| **0:48–1:10** | **Stop scrolling.** Click the `"thoda sa" → 1 tbsp` chip. Let the panel open. Hold still. | "And this is the part I care about. She said 'thoda sa'. The system says one tablespoon — and it shows you why: a tablespoon, over a two-litre kadhai. The model never guessed an amount. It reported what it could see in her hand, and a lookup table did the arithmetic." |
| 1:10–1:22 | Click "Hear Dadi say it" on that step. Her voice plays. | "Every step plays back the six seconds it came from, in her voice. Nothing is paraphrased away." |
| 1:22–1:34 | Scroll to a low-confidence step showing the *"Dadi's call"* badge. | "And when the camera couldn't settle it — bad angle, no utensil in frame — it says so, instead of inventing a number. An honest 'Dadi's call' is more useful than a confident wrong answer." |
| 1:34–1:50 | Architecture diagram from the README. | "Transcribe for timing, Claude on Bedrock for what's in frame, Lambda, S3, DynamoDB, Amplify. Uploads are private and deleted after a week — these are family videos." |
| **1:50–2:00** | Back to the recipe card, slow scroll, then hold on the title. | "Everyone else on this track turns audio into text. We turned a gesture into a measurement. Dadi Ki Diary — a recipe that remembers who taught it." |

### Rules for the recording

- **Do the live run once before you record**, so the result is cached and warm. Then
  record against a run you've already seen work. Never let the take be the first
  attempt.
- If the live upload is slow on the day, open with the **"see a finished recipe"**
  link, show the card, *then* start a live upload in a second tab and come back to it.
  Demoing the cached result first is not cheating — it is how you avoid dead air.
- **The 0:48 beat is the whole video.** Everything before it is setup and everything
  after is proof. Don't rush it, and don't talk over the panel opening.
- Cut anything that doesn't serve that beat. A tight 100 seconds beats a loose 180.
- Export 1080p, under 100 MB, and **upload it somewhere before the deadline hour** —
  not at the deadline.

### If something is broken on the day

Record the demo against `FORCE_DEMO=1` or the bundled recipe, and say plainly in the
submission text which parts ran live. Judges reward a working feature honestly
described far more than a polished claim they can't verify.
