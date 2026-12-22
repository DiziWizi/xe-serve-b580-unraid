#!/usr/bin/env python3
"""Provisioning integration test using a local HTTP fixture server.

No model weights are downloaded: fixtures are a few KB served from memory and
XES_HF_BASE points the entrypoint at 127.0.0.1. A stub `xe-serve` is placed on
PATH so no GPU is needed. Covers fresh download, marker skip on re-run, Vision
group selection, SHA-256 mismatch, HTTP Range resume and XES_DOWNLOAD_ONLY.
"""
from __future__ import annotations

import hashlib
import http.server
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRY = ROOT / "entrypoint.sh"

REPO = "fixture/model"
REV = "0" * 40
PLAIN = b"tiny fixture config\n"
SMALL = b"g" * 4096
BLOB = os.urandom(220 * 1024)
VISION = b"v" * 1024
VIRTUAL = {
    f"/{REPO}/resolve/{REV}/config.json": PLAIN,
    f"/{REPO}/resolve/{REV}/small.json": SMALL,
    f"/{REPO}/resolve/{REV}/model.safetensors": BLOB,
    f"/PLE/resolve/{REV}/ngram_lm4_row128.bin": SMALL,
    f"/PLE/resolve/{REV}/qwen4_mtp_1207_xebit4.safetensors": VISION,
    f"/VIS/resolve/{REV}/qwen4_vision.safetensors": VISION,
}
SHA = {p: hashlib.sha256(b).hexdigest() for p, b in VIRTUAL.items()}

STATE = {"requests": [], "ranges": []}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        STATE["requests"].append(path)
        body = VIRTUAL.get(path)
        if body is None:
            self.send_error(404)
            return
        rng = self.headers.get("Range")
        start = 0
        if rng and rng.startswith("bytes=") and rng.endswith("-"):
            start = int(rng[len("bytes="):-1] or 0)
            STATE["ranges"].append((path, start))
            if start >= len(body):
                self.send_response(416)
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            self.wfile.write(body[start:])
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def write_manifest(path: Path, *, bad_blob_sha: bool = False) -> None:
    def row(group, repo, fpath, dest, data, sha_key=None):
        sha = SHA[sha_key or fpath]
        if bad_blob_sha and group == "exl3-3.65" and fpath.endswith("model.safetensors"):
            sha = "0" * 64
        return "\t".join([group, repo, REV, Path(fpath).name, dest, str(len(data)), sha])

    rows = [
        "group\trepo\trevision\tpath\tdest\tbytes\tsha256",
        row("exl3-3.65", REPO, "config.json", "Qwen4-35B-A3B-exl3-3.65/config.json", PLAIN, f"/{REPO}/resolve/{REV}/config.json"),
        row("exl3-3.65", REPO, "small.json", "Qwen4-35B-A3B-exl3-3.65/small.json", SMALL, f"/{REPO}/resolve/{REV}/small.json"),
        row("exl3-3.65", REPO, "model.safetensors", "Qwen4-35B-A3B-exl3-3.65/model.safetensors", BLOB, f"/{REPO}/resolve/{REV}/model.safetensors"),
        row("ple-lm4", "PLE", "ngram_lm4_row128.bin", "PLE/ngram_lm4_row128.bin", SMALL, f"/PLE/resolve/{REV}/ngram_lm4_row128.bin"),
        row("mtp", "PLE", "qwen4_mtp_1207_xebit4.safetensors", "PLE/qwen4_mtp_1207_xebit4.safetensors", VISION, f"/PLE/resolve/{REV}/qwen4_mtp_1207_xebit4.safetensors"),
        row("vision", "VIS", "qwen4_vision.safetensors", "PLE/qwen4_vision.safetensors", VISION, f"/VIS/resolve/{REV}/qwen4_vision.safetensors"),
    ]
    # non-LFS small files are size-only ('-') to mirror the real manifest
    rows[1] = rows[1].rsplit("\t", 1)[0] + "\t-"
    rows[2] = rows[2].rsplit("\t", 1)[0] + "\t-"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def make_stub(bin_dir: Path) -> None:
    stub = bin_dir / "xe-serve"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        "case \"$1\" in\n"
        "  --version) echo 'xe-serve 0.18.0-test' ;;\n"
        "  --list-devices) echo 'Device 0: Intel(R) Arc(TM) B580 Graphics (BMG G21)' ;;\n"
        "  doctor) echo 'doctor test stub' ;;\n"
        "  serve|run) echo \"STUB EXEC: $*\" ;;\n"
        "  *) echo \"stub $*\" ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)


def run(env: dict[str, str], base: str) -> subprocess.CompletedProcess:
    e = {"PATH": os.environ["PATH"], "XES_HF_BASE": base, "HOME": "/tmp"}
    e.update(env)
    return subprocess.run(["bash", str(ENTRY)], env=e, capture_output=True, text=True, timeout=120)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="xes-prov-"))
    try:
        fixtures = tmp / "manifest.tsv"
        bad = tmp / "manifest-bad.tsv"
        write_manifest(fixtures)
        write_manifest(bad, bad_blob_sha=True)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        make_stub(bin_dir)

        httpd = socketserver.TCPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{port}"

        def env_for(models: str, manifest: Path, **extra) -> dict[str, str]:
            d = {
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "XES_MANIFEST": str(manifest),
                "XES_MODELS_DIR": str(tmp / models),
                "XES_DATA_DIR": str(tmp / f"{models}-data"),
            }
            d.update(extra)
            return d

        # 1. Fresh download (defaults: vision off).
        m = tmp / "models1"
        p = run(env_for("models1", fixtures), base)
        assert p.returncode == 0, p.stdout + p.stderr
        assert "STUB EXEC: serve" in p.stdout, p.stdout
        for rel, data in [
            ("Qwen4-35B-A3B-exl3-3.65/model.safetensors", BLOB),
            ("Qwen4-35B-A3B-exl3-3.65/config.json", PLAIN),
            ("PLE/ngram_lm4_row128.bin", SMALL),
            ("PLE/qwen4_mtp_1207_xebit4.safetensors", VISION),
            ("PLE/qwen4_vision.safetensors", VISION),
        ]:
            f = m / rel
            assert f.is_file() and f.read_bytes() == data, rel
            assert (m / (rel + ".ok")).is_file(), rel + ".ok"
        assert f"--vision {m}/PLE/qwen4_vision.safetensors --vision-residency ram" in p.stdout, p.stdout
        assert "--no-vision" not in p.stdout

        # 2. Re-run: markers skip every download.
        before = len(STATE["requests"])
        p = run(env_for("models1", fixtures), base)
        assert p.returncode == 0 and "STUB EXEC: serve" in p.stdout
        assert len(STATE["requests"]) == before, "re-run must not re-download"
        assert "downloading" not in p.stdout

        # 3. Vision off: the sidecar is not downloaded and --no-vision is passed.
        mvo = tmp / "models-vision-off"
        p = run(env_for("models-vision-off", fixtures, XES_VISION="false"), base)
        assert p.returncode == 0, p.stderr
        assert (mvo / "PLE/qwen4_mtp_1207_xebit4.safetensors").is_file()
        assert not (mvo / "PLE/qwen4_vision.safetensors").exists(), "vision must not download when disabled"
        assert "--no-vision" in p.stdout and "--vision " not in p.stdout

        # 4. SHA-256 mismatch fails closed and removes the .part.
        m2 = tmp / "models2"
        p = run(env_for("models2", bad), base)
        assert p.returncode != 0
        assert "sha256 mismatch" in p.stderr, p.stderr
        assert not (m2 / "Qwen4-35B-A3B-exl3-3.65/model.safetensors").exists()
        assert not (m2 / "Qwen4-35B-A3B-exl3-3.65/model.safetensors.part").exists()

        # 5. Resume: a pre-existing .part is continued with a Range request.
        m3 = tmp / "models3"
        part = m3 / "Qwen4-35B-A3B-exl3-3.65/model.safetensors.part"
        part.parent.mkdir(parents=True)
        half = len(BLOB) // 2
        part.write_bytes(BLOB[:half])
        STATE["ranges"].clear()
        p = run(env_for("models3", fixtures), base)
        assert p.returncode == 0, p.stderr
        assert (m3 / "Qwen4-35B-A3B-exl3-3.65/model.safetensors").read_bytes() == BLOB
        assert any(s == half for path, s in STATE["ranges"] if path.endswith("model.safetensors")), STATE["ranges"]

        # 6. XES_DOWNLOAD_ONLY provisions and exits without starting the engine.
        m4 = tmp / "models4"
        p = run(env_for("models4", fixtures, XES_DOWNLOAD_ONLY="true"), base)
        assert p.returncode == 0, p.stderr
        assert "XES_DOWNLOAD_ONLY=true" in p.stdout
        assert "STUB EXEC" not in p.stdout
        assert (m4 / "Qwen4-35B-A3B-exl3-3.65/model.safetensors").is_file()
        assert (m4 / "PLE/qwen4_mtp_1207_xebit4.safetensors").is_file()
        assert (m4 / "PLE/qwen4_vision.safetensors").is_file()

        # 7. XES_DOWNLOAD=false with missing files fails with the file names.
        m5 = tmp / "models5"
        m5.mkdir()
        p = run(env_for("models5", fixtures, XES_DOWNLOAD="false"), base)
        assert p.returncode != 0 and "missing or incomplete" in p.stderr, p.stderr
        assert "ngram_lm4_row128.bin" in p.stderr
        assert "qwen4_vision.safetensors" in p.stderr

        httpd.shutdown()
        print("provisioning integration test OK (7 scenarios, no model downloads)")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
