"""Deploy the public API and prebuilt React site from CloudShell or Git Bash."""
import json
import io
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
os.environ.update(AWS_REGION="us-east-1", AWS_DEFAULT_REGION="us-east-1",
                  REGION="us-east-1", AWS_PAGER="", BEDROCK_ENDPOINT_STYLE="runtime",
                  BEDROCK_MODEL_ID="us.anthropic.claude-opus-5-5", PYTHON=sys.executable,
                  FORCE_DEMO="0", MSYS_NO_PATHCONV="1")
STACK = os.environ.get("STACK", "dadi")
APP_NAME = f"{STACK}-ki-diary"
BRANCH = "main"
PLACEHOLDER = b"https://dadi-api-placeholder.invalid"


def aws(*args):
    output = subprocess.check_output(["aws", *args, "--output", "json"])
    return json.loads(output) if output.strip() else {}


def package(url):
    dist = ROOT / "web/dist-aws"
    site = io.BytesIO()
    count = 0
    with ZipFile(site, "w", ZIP_DEFLATED) as archive:
        for file in [dist / "index.html", *sorted((dist / "assets").glob("*"))]:
            data = file.read_bytes()
            count += data.count(PLACEHOLDER)
            archive.writestr(file.relative_to(dist).as_posix(), data.replace(PLACEHOLDER, url.encode()))
    if count != 1:
        sys.exit("Rebuild dist-aws with VITE_API=https://dadi-api-placeholder.invalid before publishing.")
    return site.getvalue()


def verify_api(url):
    request = urllib.request.Request(url + "/?action=job&id=invalid",
                                     headers={"Origin": "https://example.org"})
    for attempt in range(8):
        try:
            with urllib.request.urlopen(request, timeout=15):
                raise RuntimeError("API accepted an invalid job ID")
        except urllib.error.HTTPError as error:
            if (error.code == 400 and error.headers.get_all("Access-Control-Allow-Origin") == ["*"]
                    and json.load(error).get("error") == "bad id"):
                return
            if attempt == 7:
                raise
            time.sleep(4)


def publish(site):
    apps = [a for a in aws("amplify", "list-apps")["apps"] if a["name"] == APP_NAME]
    if len(apps) > 1 or (apps and apps[0].get("tags", {}).get("Project") != "DadiKiDiary"):
        sys.exit("Existing Amplify app has the same name. Check its ownership before publishing.")
    app = apps[0] if apps else aws("amplify", "create-app", "--name", APP_NAME,
                                  "--platform", "WEB", "--tags", "Project=DadiKiDiary")["app"]
    target = ["--app-id", app["appId"]]
    branches = aws("amplify", "list-branches", *target)["branches"]
    target += ["--branch-name", BRANCH]
    if not any(b["branchName"] == BRANCH for b in branches):
        aws("amplify", "create-branch", *target, "--stage", "PRODUCTION", "--no-enable-auto-build")
    deploy = aws("amplify", "create-deployment", *target)
    request = urllib.request.Request(deploy["zipUploadUrl"], data=site, method="PUT",
                                     headers={"Content-Type": "application/zip"})
    with urllib.request.urlopen(request, timeout=90):
        pass
    target += ["--job-id", deploy["jobId"]]
    aws("amplify", "start-deployment", *target)
    url = f"https://{BRANCH}.{app['defaultDomain']}"
    for _ in range(60):
        status = aws("amplify", "get-job", *target)["job"]["summary"]["status"]
        if status in ("FAILED", "CANCELLED"):
            sys.exit(f"Hosting job {status}. Check Amplify Hosting logs.")
        if status == "SUCCEED":
            print("Website:", url, flush=True)
            for _ in range(12):
                try:
                    with urllib.request.urlopen(url, timeout=15) as response:
                        if b"Dadi Ki Diary" in response.read():
                            print("Verified homepage and API. Test a short cooking video before sharing.")
                            return
                except urllib.error.URLError:
                    pass
                time.sleep(5)
            sys.exit("Amplify finished. The homepage is not reachable yet. Check DNS and retry.")
        time.sleep(5)
    sys.exit("Hosting is still pending. Check the Amplify console for " + url)


if __name__ == "__main__":
    package("https://example.invalid")
    account = aws("sts", "get-caller-identity")["Account"]
    print("Deploying public uploads in us-east-1 to account ending", account[-4:], flush=True)
    os.environ["PUBLISH_SITE"] = "1"
    subprocess.run([os.environ.get("BASH_EXE", "bash"), "infra/deploy.sh"], check=True)
    api = aws("lambda", "get-function-url-config", "--function-name", STACK + "-api")["FunctionUrl"].rstrip("/")
    verify_api(api)
    publish(package(api))
