"""The grounding engine.

Transcribe gives us words with timestamps. The browser gave us frames with
timestamps. This worker lines the two up, then for each spoken segment asks
Claude what it can SEE at that moment - which utensil, which vessel, what the
food looks like - and converts that observation into a measurement using a
deterministic table (measure.py). The model never invents a number.
"""

import base64
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import boto3

import measure

BUCKET = os.environ["BUCKET"]
TABLE = os.environ["TABLE"]
REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "anthropic.claude-opus-5-5")
ENDPOINT_STYLE = os.environ.get("BEDROCK_ENDPOINT_STYLE", "mantle")
FORCE_DEMO = os.environ.get("FORCE_DEMO") == "1"

MAX_STEPS = 14
FRAMES_PER_STEP = 3
GAP_SPLIT_SEC = 1.1
MAX_WORDS_PER_STEP = 28

s3 = boto3.client("s3", region_name=REGION)
ddb = boto3.client("dynamodb", region_name=REGION)
transcribe = boto3.client("transcribe", region_name=REGION)

UTENSILS = sorted(measure.UTENSIL_BASE.keys()) + ["none"]
VESSELS = sorted(measure.VESSEL_FACTOR.keys())

RECORD_STEP_TOOL = {
    "name": "record_step",
    "description": (
        "Record one cooking step. Report only what you can actually see in the "
        "frames and hear in the words. Never guess an amount - report the "
        "utensil and vessel you observe and the measurement is computed from them."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "instruction", "ingredient", "visual_cue", "is_checkpoint",
            "vague_quantity_phrase", "utensil", "vessel", "confidence", "reason",
        ],
        "properties": {
            "instruction": {
                "type": "string",
                "description": "One clear imperative step a first-time cook can follow, in English.",
            },
            "ingredient": {
                "type": "string",
                "description": "Main ingredient this step acts on, or empty string.",
            },
            "visual_cue": {
                "type": "string",
                "description": (
                    "What the food should LOOK like at the end of this step, "
                    "described from the frames. Empty string if the frames show no cue."
                ),
            },
            "is_checkpoint": {
                "type": "boolean",
                "description": "True if a cook must judge this step by eye before moving on.",
            },
            "vague_quantity_phrase": {
                "type": "string",
                "description": (
                    "The exact vague phrase she used for an amount (e.g. 'thoda sa', "
                    "'ek chutki'). Empty string if she gave an explicit amount or none."
                ),
            },
            "utensil": {
                "type": "string",
                "enum": UTENSILS,
                "description": "The measuring implement VISIBLE in the frames. 'none' if you cannot see one.",
            },
            "vessel": {
                "type": "string",
                "enum": VESSELS,
                "description": "The cooking vessel visible in the frames.",
            },
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "reason": {
                "type": "string",
                "description": "One short sentence on what in the frames led to the utensil/vessel call.",
            },
        },
    },
}

SYSTEM = """You are helping preserve a family recipe from a video of a grandmother cooking.

You receive: the exact words she spoke during one segment (Hinglish, as transcribed,
possibly with transcription errors) and 1-3 still frames from the video during that
same segment.

Your job for this one segment:
1. Write ONE clear instruction a first-time cook can follow.
2. If the frames show what the food should look like, describe that as visual_cue.
3. If she used a vague amount word, copy that exact phrase into vague_quantity_phrase
   and report which measuring implement and cooking vessel you can SEE. Do not state
   an amount yourself - reporting what you see is how the amount gets computed.
4. Set confidence honestly. If the frames are blurry, dark, or do not show her hands,
   say low. A low-confidence step is useful; a confidently wrong one is not.

Call the record_step tool exactly once. Do not write prose outside the tool call."""


def _set(job_id, **fields):
    names, values, sets = {}, {}, []
    for i, (k, v) in enumerate(fields.items()):
        names[f"#n{i}"] = k
        values[f":v{i}"] = {"S": str(v)}
        sets.append(f"#n{i} = :v{i}")
    ddb.update_item(
        TableName=TABLE,
        Key={"jobId": {"S": job_id}},
        UpdateExpression="SET " + ", ".join(sets),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def _client():
    if ENDPOINT_STYLE == "mantle":
        from anthropic import AnthropicBedrockMantle
        return AnthropicBedrockMantle(aws_region=REGION)
    return boto3.client("bedrock-runtime", region_name=REGION)


# ---------------------------------------------------------------- transcription

def run_transcribe(job_id, video_key, ext):
    name = f"dadi-{job_id}"
    transcribe.start_transcription_job(
        TranscriptionJobName=name,
        Media={"MediaFileUri": f"s3://{BUCKET}/{video_key}"},
        MediaFormat="mp4" if ext in ("mov", "m4v") else ext,
        IdentifyMultipleLanguages=True,
        LanguageOptions=["hi-IN", "en-IN"],
        OutputBucketName=BUCKET,
        OutputKey=f"jobs/{job_id}/transcript.json",
    )

    deadline = time.time() + 600
    while time.time() < deadline:
        got = transcribe.get_transcription_job(TranscriptionJobName=name)
        status = got["TranscriptionJob"]["TranscriptionJobStatus"]
        if status == "COMPLETED":
            break
        if status == "FAILED":
            raise RuntimeError(
                got["TranscriptionJob"].get("FailureReason", "transcription failed")
            )
        time.sleep(8)
    else:
        raise TimeoutError("transcription timed out")

    raw = s3.get_object(Bucket=BUCKET, Key=f"jobs/{job_id}/transcript.json")["Body"].read()
    data = json.loads(raw)

    words = []
    for item in data["results"]["items"]:
        if item["type"] != "pronunciation":
            continue
        words.append({
            "w": item["alternatives"][0]["content"],
            "t0": float(item["start_time"]),
            "t1": float(item["end_time"]),
        })
    return words


def segment(words):
    """Split the word stream into speech segments on natural pauses."""
    if not words:
        return []

    segs, cur = [], [words[0]]
    for prev, word in zip(words, words[1:]):
        gap = word["t0"] - prev["t1"]
        too_long = len(cur) >= MAX_WORDS_PER_STEP
        if (gap >= GAP_SPLIT_SEC and len(cur) >= 6) or too_long:
            segs.append(cur)
            cur = []
        cur.append(word)
    if cur:
        segs.append(cur)

    # Merge the shortest neighbours until we are under the Bedrock call budget.
    while len(segs) > MAX_STEPS:
        i = min(range(len(segs) - 1), key=lambda j: len(segs[j]) + len(segs[j + 1]))
        segs[i] = segs[i] + segs[i + 1]
        del segs[i + 1]

    return [{
        "t0": s[0]["t0"],
        "t1": s[-1]["t1"],
        "text": " ".join(w["w"] for w in s),
    } for s in segs if s]


# ------------------------------------------------------------------- grounding

def pick_frames(seg, frame_ms_list):
    """Up to 3 frames: nearest to the start, middle and end of the segment."""
    if not frame_ms_list:
        return []
    targets = [seg["t0"], (seg["t0"] + seg["t1"]) / 2, seg["t1"]]
    chosen, seen = [], set()
    for t in targets[:FRAMES_PER_STEP]:
        ms = min(frame_ms_list, key=lambda m: abs(m / 1000.0 - t))
        if ms not in seen:
            seen.add(ms)
            chosen.append(ms)
    return chosen


def load_frame(job_id, ms):
    key = f"jobs/{job_id}/frames/{ms}.jpg"
    body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read(600 * 1024 + 1)
    if len(body) > 600 * 1024:
        raise ValueError("Frame exceeds 600 KB")
    return base64.b64encode(body).decode()


def ground_segment(client, job_id, idx, seg, frame_ms_list):
    frames = pick_frames(seg, frame_ms_list)

    content = []
    for ms in frames:
        try:
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": load_frame(job_id, ms),
                },
            })
        except Exception as exc:  # noqa: BLE001 - a missing frame is not fatal
            print(f"frame {ms} unavailable: {exc!r}")

    content.append({
        "type": "text",
        "text": (
            f"Segment {idx + 1}, from {seg['t0']:.1f}s to {seg['t1']:.1f}s.\n\n"
            f"She said (Hinglish, as transcribed): \"{seg['text']}\"\n\n"
            f"The {len(frames)} image(s) above are frames from this exact moment.\n\n"
            "Call record_step once for this segment."
        ),
    })

    request = dict(
        max_tokens=2000,
        system=SYSTEM,
        thinking={"type": "adaptive"},
        output_config={"effort": "high"},
        tools=[RECORD_STEP_TOOL],
        tool_choice={"type": "auto"},
        messages=[{"role": "user", "content": content}],
    )

    if ENDPOINT_STYLE == "mantle":
        msg = client.messages.create(model=MODEL_ID, **request).model_dump()
    else:
        request["anthropic_version"] = "bedrock-2023-05-31"
        response = client.invoke_model(
            modelId=MODEL_ID, contentType="application/json", body=json.dumps(request)
        )
        msg = json.loads(response["body"].read())

    if msg.get("stop_reason") == "refusal":
        raise RuntimeError("model declined this segment")

    payload = None
    for block in msg["content"]:
        if block.get("type") == "tool_use" and block["name"] == "record_step":
            payload = block["input"]
            break
    if payload is None:
        raise RuntimeError("no record_step call returned")

    # Deterministic grounding happens HERE, in Python, not in the model.
    amount_text, amount_why = (None, None)
    phrase = payload.get("vague_quantity_phrase", "")
    if phrase:
        amount_text, amount_why = measure.ground(
            phrase, payload.get("utensil", "none"), payload.get("vessel", "unknown")
        )

    return {
        "n": idx + 1,
        "instruction": payload["instruction"],
        "ingredient": payload.get("ingredient", ""),
        "visualCue": payload.get("visual_cue", ""),
        "isCheckpoint": bool(payload.get("is_checkpoint")),
        "quote": seg["text"],
        "tStart": round(seg["t0"], 2),
        "tEnd": round(seg["t1"], 2),
        "frameMs": frames[len(frames) // 2] if frames else None,
        "confidence": payload.get("confidence", "medium"),
        "grounding": {
            "phrase": phrase,
            "amount": amount_text,
            "why": amount_why,
            "utensil": payload.get("utensil", "none"),
            "vessel": payload.get("vessel", "unknown"),
            "observation": payload.get("reason", ""),
        } if phrase else None,
    }


# ----------------------------------------------------------------------- entry

def handler(event, _ctx):
    job_id = event["jobId"]
    try:
        got = ddb.get_item(TableName=TABLE, Key={"jobId": {"S": job_id}}, ConsistentRead=True)
        item = got["Item"]
        video_key = item["videoKey"]["S"]
        ext = item["ext"]["S"]
        frame_count = int(item["frameCount"]["N"])
        frame_ms_list = [i * 2000 for i in range(frame_count)]

        if FORCE_DEMO:
            time.sleep(5)
            with open("golden.json", encoding="utf-8") as fh:
                recipe = json.load(fh)
            _set(job_id, status="done", stage="Ready", recipe=json.dumps(recipe))
            return {"ok": True, "demo": True}

        size = s3.head_object(Bucket=BUCKET, Key=video_key)["ContentLength"]
        if not 0 < size <= 80 * 1024 * 1024:
            raise ValueError("Please choose a video of up to 80 MB.")
        _set(job_id, stage="Listening to Dadi (Hinglish transcription)")
        words = run_transcribe(job_id, video_key, ext)
        if not words:
            raise RuntimeError("no speech found in the video")

        segs = segment(words)
        _set(job_id, stage=f"Watching her hands across {len(segs)} steps")

        client = _client()
        steps = [None] * len(segs)

        def work(pair):
            i, seg = pair
            try:
                steps[i] = ground_segment(client, job_id, i, seg, frame_ms_list)
            except Exception as exc:  # noqa: BLE001 - one bad step must not kill the recipe
                print(f"segment {i} failed: {exc!r}")
                steps[i] = {
                    "n": i + 1,
                    "instruction": seg["text"],
                    "ingredient": "",
                    "visualCue": "",
                    "isCheckpoint": False,
                    "quote": seg["text"],
                    "tStart": round(seg["t0"], 2),
                    "tEnd": round(seg["t1"], 2),
                    "frameMs": None,
                    "confidence": "low",
                    "grounding": None,
                }

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(work, enumerate(segs)))

        steps = [s for s in steps if s]
        if all(s["frameMs"] is None for s in steps):
            raise RuntimeError("Video analysis failed. Check Bedrock model access and the worker logs.")
        recipe = {
            "title": "Dadi's Gajar Ka Halwa",
            "subtitle": "Captured from video, grounded in what she showed",
            "steps": steps,
            "groundedCount": sum(1 for s in steps if s.get("grounding", {}) and s["grounding"].get("amount")),
            "checkpointCount": sum(1 for s in steps if s["isCheckpoint"]),
        }

        _set(job_id, status="done", stage="Ready", recipe=json.dumps(recipe))
        return {"ok": True, "steps": len(steps)}

    except Exception as exc:  # noqa: BLE001
        print(f"JOB {job_id} FAILED: {exc!r}")
        _set(job_id, status="error", stage="Something went wrong", error=str(exc))
        return {"ok": False}
