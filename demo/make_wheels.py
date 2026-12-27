"""Build tiny, offline, pure-Python wheel fixtures without external packages."""
from pathlib import Path
import zipfile
import hashlib
import base64
import csv
import io

root = Path(__file__).resolve().parent
wheelhouse = root / "wheelhouse"
wheelhouse.mkdir(exist_ok=True)
names = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta")
for name in names:
    package = f"dbdemo_{name}"
    for version in ("1.0", "2.0"):
        info = f"{package}-{version}.dist-info"
        files = {
            f"{package}/__init__.py": f"__version__ = {version!r}\n",
            f"{info}/METADATA": f"Metadata-Version: 2.1\nName: dbdemo-{name}\nVersion: {version}\n",
            f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: depbisect-demo\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        record = io.StringIO()
        writer = csv.writer(record, lineterminator="\n")
        for path, value in files.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).rstrip(b"=").decode()
            writer.writerow((path, f"sha256={digest}", len(value.encode())))
        writer.writerow((f"{info}/RECORD", "", ""))
        files[f"{info}/RECORD"] = record.getvalue()
        with zipfile.ZipFile(wheelhouse / f"{package}-{version}-py3-none-any.whl", "w") as archive:
            for path, content in files.items():
                archive.writestr(path, content)
for version, filename in (("1.0", "good.txt"), ("2.0", "bad.txt")):
    (root / filename).write_text("".join(f"dbdemo-{name}=={version}\n" for name in names))
print(f"Created 12 local wheels in {wheelhouse}")
