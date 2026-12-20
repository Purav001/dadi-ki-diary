"""Run after the dist-aws build. Include only deployment files, never .env or credentials."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
files = [
    "infra/deploy.sh", "infra/publish.py", "backend/build.sh", "backend/api.py",
    "backend/worker.py", "backend/measure.py", "demo/golden.json", "web/dist-aws/index.html",
]
assets = sorted((root / "web/dist-aws/assets").glob("index-*"))
assert sum(file.read_bytes().count(b"https://dadi-api-placeholder.invalid") for file in assets) == 1
files.extend(file.relative_to(root).as_posix() for file in assets if file.suffix in (".js", ".css"))
with ZipFile(root / "dadi-cloudshell.zip", "w", ZIP_DEFLATED) as archive:
    for name in files:
        data = (root / name).read_bytes()
        if name.endswith(".sh"):
            data = data.replace(b"\r\n", b"\n")
        archive.writestr(name, data)
print("Ready to upload to AWS CloudShell: dadi-cloudshell.zip")
