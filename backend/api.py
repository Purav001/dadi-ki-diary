"""Public API behind a Lambda Function URL.

Routes (all POST/GET on one function, dispatched on `action` query param):
  POST ?action=start    -> mint presigned PUT URLs for video + frames, create job
  POST ?action=process  -> fire the worker asynchronously
  GET  ?action=job&id=  -> job status + recipe
  GET  ?action=media&id=&key= -> presigned GET for one frame / the video

Security posture (public demo, deliberately anonymous):
  * object keys are chosen HERE, never by the caller
  * presigned PUTs expire in 5 min
  * bucket has Block Public Access on; nothing is readable without a presign
  * frame count is capped so one caller cannot mint thousands of URLs
"""

import json
import os
import re
import time
import uuid

import boto3

BUCKET = os.environ["BUCKET"]
TABLE = os.environ["TABLE"]
WORKER_FN = os.environ["WORKER_FN"]
REGION = os.environ.get("AWS_REGION", "us-east-1")

MAX_FRAMES = 120
MAX_VIDEO_BYTES = 80 * 1024 * 1024      # 80 MB
MAX_FRAME_BYTES = 600 * 1024            # 600 KB
PRESIGN_TTL = 300                       # 5 minutes

s3 = boto3.client("s3", region_name=REGION)
ddb = boto3.client("dynamodb", region_name=REGION)
lam = boto3.client("lambda", region_name=REGION)

# Lambda Function URL configuration supplies CORS, including preflight responses.
HEADERS = {"Content-Type": "application/json"}

JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
FRAME_KEY_RE = re.compile(r"^frames/\d{1,8}\.jpg$")


def _resp(code, body):
    return {"statusCode": code, "headers": HEADERS, "body": json.dumps(body)}


def handler(event, _ctx):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    if method == "OPTIONS":
        return {"statusCode": 204, "headers": HEADERS, "body": ""}

    qs = event.get("queryStringParameters") or {}
    action = qs.get("action", "")
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        body = {}

    try:
        if action == "start":
            return _start(body)
        if action == "process":
            return _process(body)
        if action == "job":
            return _job(qs)
        if action == "media":
            return _media(qs)
        return _resp(404, {"error": "unknown action"})
    except Exception as exc:  # noqa: BLE001 - surface a usable message to the UI
        print(f"ERROR action={action}: {exc!r}")
        return _resp(500, {"error": "The request failed. Check the API logs."})


def _start(body):
    frame_count = int(body.get("frameCount") or 0)
    if not 1 <= frame_count <= MAX_FRAMES:
        return _resp(400, {"error": f"frameCount must be 1..{MAX_FRAMES}"})

    ext = str(body.get("ext") or "mp4").lower()
    if ext not in ("mp4", "mov", "webm", "mkv", "m4v"):
        return _resp(400, {"error": "unsupported video format"})

    duration = float(body.get("duration") or 0)
    if duration <= 0 or duration > 900:
        return _resp(400, {"error": "video must be between 0 and 15 minutes"})

    job_id = uuid.uuid4().hex
    prefix = f"jobs/{job_id}"
    video_key = f"{prefix}/source.{ext}"

    video_url = s3.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": BUCKET,
            "Key": video_key,
            "ContentType": f"video/{'quicktime' if ext == 'mov' else ext}",
        },
        ExpiresIn=PRESIGN_TTL,
    )

    frames = []
    for i in range(frame_count):
        ms = i * 2000
        key = f"{prefix}/frames/{ms}.jpg"
        frames.append({
            "ms": ms,
            "url": s3.generate_presigned_url(
                "put_object",
                Params={"Bucket": BUCKET, "Key": key, "ContentType": "image/jpeg"},
                ExpiresIn=PRESIGN_TTL,
            ),
        })

    ddb.put_item(
        TableName=TABLE,
        Item={
            "jobId": {"S": job_id},
            "status": {"S": "uploading"},
            "stage": {"S": "Waiting for the video"},
            "videoKey": {"S": video_key},
            "ext": {"S": ext},
            "duration": {"N": str(duration)},
            "frameCount": {"N": str(frame_count)},
            "createdAt": {"N": str(int(time.time()))},
            "ttl": {"N": str(int(time.time()) + 7 * 86400)},
        },
    )

    return _resp(200, {
        "jobId": job_id,
        "videoUrl": video_url,
        "frames": frames,
        "maxVideoBytes": MAX_VIDEO_BYTES,
        "maxFrameBytes": MAX_FRAME_BYTES,
    })


def _process(body):
    job_id = str(body.get("jobId") or "")
    if not JOB_ID_RE.match(job_id):
        return _resp(400, {"error": "bad jobId"})

    try:
        ddb.update_item(
            TableName=TABLE,
            Key={"jobId": {"S": job_id}},
            ConditionExpression="#s = :uploading AND #ttl > :now",
            UpdateExpression="SET #s = :s, stage = :g",
            ExpressionAttributeNames={"#s": "status", "#ttl": "ttl"},
            ExpressionAttributeValues={
                ":uploading": {"S": "uploading"},
                ":now": {"N": str(int(time.time()))},
                ":s": {"S": "running"},
                ":g": {"S": "Listening to Dadi"},
            },
        )
    except ddb.exceptions.ConditionalCheckFailedException:
        return _resp(409, {"error": "Job missing, expired, or already started."})

    lam.invoke(
        FunctionName=WORKER_FN,
        InvocationType="Event",
        Payload=json.dumps({"jobId": job_id}).encode(),
    )
    return _resp(202, {"ok": True})


def _job(qs):
    job_id = str(qs.get("id") or "")
    if not JOB_ID_RE.match(job_id):
        return _resp(400, {"error": "bad id"})

    got = ddb.get_item(TableName=TABLE, Key={"jobId": {"S": job_id}})
    item = got.get("Item")
    if not item:
        return _resp(404, {"error": "no such job"})

    out = {
        "jobId": job_id,
        "status": item["status"]["S"],
        "stage": item.get("stage", {}).get("S", ""),
        "duration": float(item.get("duration", {}).get("N", 0)),
    }
    if "recipe" in item:
        out["recipe"] = json.loads(item["recipe"]["S"])
    if "error" in item:
        out["error"] = item["error"]["S"]
    return _resp(200, out)


def _media(qs):
    """Presigned GET so the browser can show frames + replay clips.

    The bucket stays private; the caller may only name a frame under its own
    job prefix, or the word `source` for that job's video.
    """
    job_id = str(qs.get("id") or "")
    key = str(qs.get("key") or "")
    if not JOB_ID_RE.match(job_id):
        return _resp(400, {"error": "bad id"})

    if key == "source":
        got = ddb.get_item(
            TableName=TABLE,
            Key={"jobId": {"S": job_id}},
            ProjectionExpression="videoKey",
        )
        if "Item" not in got:
            return _resp(404, {"error": "no such job"})
        obj_key = got["Item"]["videoKey"]["S"]
    elif FRAME_KEY_RE.match(key):
        obj_key = f"jobs/{job_id}/{key}"
    else:
        return _resp(400, {"error": "bad key"})

    url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": BUCKET, "Key": obj_key},
        ExpiresIn=3600,
    )
    return _resp(200, {"url": url})
