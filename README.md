# Dadi Ki Diary

**A recipe that remembers who taught it.**

Every winter she makes gajar ka halwa. Nobody ever wrote it down — and *"thoda sa"*
comes with a gesture no microphone can hear.

Record her once. Dadi Ki Diary lines up **what she says** with **what she does**, and
produces a recipe a first-timer can actually cook: every step carries a still from
the exact second she described it, every vague amount is converted into a real
measurement based on the utensil she was visibly holding, and anything the camera
couldn't settle is marked *"Dadi's call"* instead of being invented.

Amazon Winter Hacks · track: **Andaaz Se**

---

## The hard part, and how this solves it

> *"Lining up what she says with what she does, especially when 'thoda sa' comes with
> a gesture the microphone can't capture."*

Most approaches transcribe the audio and hand it to a model. That throws away the
gesture — the exact thing the brief says is hard. This project keeps it:

1. **Amazon Transcribe** returns **word-level timestamps** for her Hinglish commentary
   (`IdentifyMultipleLanguages` over `hi-IN` + `en-IN`). Those timestamps are the spine.
2. The browser extracts a **frame every 2 seconds**, each tagged with its millisecond
   offset. (No ffmpeg, no Lambda layer — a `<video>` seek painted onto a `<canvas>`.)
3. Speech is split into segments on natural pauses. For each segment, the worker loads
   the **3 frames from that exact moment** and asks Claude on Amazon Bedrock a narrow
   question: *which measuring implement and which vessel can you actually see, and what
   does the food look like?*
4. **The model never states an amount.** It reports an observation
   (`fingers_chutki`, `kadhai_2l`) and `measure.py` — a plain Python lookup table —
   converts that into `1/4 tsp`. Deterministic, inspectable, and the UI shows the
   reasoning chain on tap.

That last step is the design decision the whole project rests on. A model asked
"how much is thoda sa?" guesses. A model asked "what is in her hand?" observes.

---

## Architecture

```
Browser (React/Vite on Amplify Hosting)
  │  probe video → extract frames to canvas → JPEG blobs
  ├─ POST ?action=start   ──► Lambda api ──► presigned PUT URLs + DynamoDB job row
  ├─ PUT video + frames   ──────────────────► S3 (private, BPA on, 7-day lifecycle)
  ├─ POST ?action=process ──► Lambda api ──► async invoke ──┐
  └─ GET  ?action=job     ◄── Lambda api ◄── DynamoDB       │
                                                            ▼
                                                     Lambda worker (15 min)
                                                       ├─ Amazon Transcribe
                                                       │    hi-IN + en-IN,
                                                       │    word-level timing
                                                       ├─ segment on pauses
                                                       ├─ 3 frames per segment
                                                       ├─ Claude on Bedrock
                                                       │    (record_step tool,
                                                       │     strict schema)
                                                       └─ measure.py → amount
```

**AWS services:** S3 · Amazon Transcribe · Claude on Amazon Bedrock · Lambda (Function
URL) · DynamoDB · Amplify Hosting · IAM

---

## Deploy

> **Use your personal AWS Free Tier account, not a corporate one.** Check with
> `aws sts get-caller-identity` before you start.

### Full deployment from Windows using AWS CloudShell

The full app accepts anonymous uploads. Anyone with the URL can incur charges on
your account. Check your AWS billing alerts before sharing it. Free Tier does
not guarantee free video processing or model calls.

1. Sign into your personal AWS account. In [Bedrock](https://console.aws.amazon.com/bedrock/home?region=us-east-1)
   open **Model catalog** and check access to **Claude Opus 5.5**. Review the
   [model access requirements](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html)
   and any Marketplace terms before first use. The CloudShell build uses the
   US inference profile on Bedrock Runtime. AWS may process frames in other US regions.
2. Open [CloudShell in N. Virginia](https://console.aws.amazon.com/cloudshell/home?region=us-east-1).
   Run `aws sts get-caller-identity` and check that you recognize the account.
   Choose **Actions → Upload file** and upload `dadi-cloudshell.zip` from the project root.
   This package contains backend source and the compiled frontend. Do not upload it to Amplify.
3. Run the following in CloudShell. Use a fresh directory for the extracted files.

```bash
work=$(mktemp -d) && unzip -q "$HOME/dadi-cloudshell.zip" -d "$work" && cd "$work" && python3 infra/publish.py
```

The script deploys the public API and worker, checks the API response and browser
access headers, inserts the API URL into the frontend, then publishes to Amplify
Hosting. Open the printed **Website** URL and try a short MP4 with clear speech.
Check the generated steps, images and **Hear Dadi say it** before filming.
See the [filming plan](demo/VIDEO-SCRIPT.md). The sample recipe uses a computer voice.

If Lambda reports insufficient unreserved concurrency, check the regional quota
before retrying. The two reservations together require 25 slots above AWS's
100 unreserved minimum for a new deployment. If publication stops partway, check
for resources already created. To stop anonymous access to an existing deployment,
set the function URL auth type to AWS_IAM in the Lambda console for `dadi-api`.

To rebuild the CloudShell ZIP after editing the project, run these commands
from the project root in PowerShell with Node.js and Python installed.

```powershell
Set-Location web
npm.cmd ci
$env:VITE_API = 'https://dadi-api-placeholder.invalid'
npm.cmd run build -- --outDir dist-aws
Remove-Item Env:VITE_API
Set-Location ..
python infra/cloudshell_bundle.py
```

### Manual deployment from Bash

Use AWS CLI v2 with a signed-in profile (`aws login --profile dadi`), Node 18+
and Python 3.12. The optional Mantle build also requires pip and zip.

**Backend**

```bash
export AWS_PROFILE=dadi
export REGION=us-east-1
export BEDROCK_ENDPOINT_STYLE=runtime
bash infra/deploy.sh          # add --private for an AWS_IAM-gated Function URL
```

It prints the API URL. It is idempotent — re-run it after any backend edit.

**Frontend**

```bash
echo "VITE_API=<the API URL it printed>" > web/.env
cd web && npm install && npm run build
```

Then deploy `web/dist/` to **Amplify Hosting** → *Deploy without Git* → drag the folder in.

---

## Configuration

| Env var | Default | Notes |
|---|---|---|
| `REGION` | `us-east-1` | Must have both Transcribe and Bedrock |
| `BEDROCK_MODEL_ID` | `anthropic.claude-opus-5-5` | Runtime deployment in the US uses `us.anthropic.claude-opus-5-5` |
| `BEDROCK_ENDPOINT_STYLE` | `mantle` | Set to `runtime` if the Mantle endpoint isn't enabled on your account |
| `FORCE_DEMO` | `0` | `1` makes the worker return the bundled recipe — demo insurance |
| `STACK` | `dadi` | Prefix for every resource name |

---

## Demo safety net

The frontend bundles a finished recipe (`web/src/golden.json`). The **"see a finished
recipe"** link renders the full card with zero backend calls, so the demo cannot fail
on stage even with no network, no credentials and no Bedrock access. Replace that file
with the output of your own real run before recording.

---

## Security posture

This is a **public demo**: anyone with the URL can upload a video and trigger Bedrock
calls on the deploying account. That exposure is intentional — judges need to use it —
and is bounded as follows:

- S3 **Block Public Access** on all four settings; no public bucket policy or ACL.
  Nothing in the bucket is world-readable. Objects are reached only through presigned
  URLs.
- Object keys are **chosen server-side**. A caller cannot name a key, read another
  job's prefix, or write outside `jobs/{uuid4}/`.
- Presigned PUTs expire in **5 minutes**. Each job has up to 120 frames.
  The worker checks the 80 MB video and 600 KB frame limits after upload.
  S3 can still receive larger objects through the signed URLs.
- **Reserved concurrency** (worker 5, api 20) limits simultaneous runs. It does
  not cap total charges.
- S3 lifecycle deletes uploads after **7 days**; DynamoDB rows carry a matching TTL.
- Default encryption (AES256) on the bucket. IAM policy is scoped to the single table,
  the single `jobs/*` prefix and the single worker function.
- Local dev servers bind `127.0.0.1` only.

`./infra/deploy.sh --private` sets the Function URL to `AWS_IAM`, so only SigV4-signed
callers reach it. Use that if you'd rather the endpoint not be anonymously reachable;
the frontend then needs signed requests.

Family cooking videos are personal data. They are never public, never indexed, and are
deleted automatically after a week.
