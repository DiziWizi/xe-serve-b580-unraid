#!/usr/bin/env python3
"""Publish a KeyShelf release to a Forgejo instance.

This replaces the GitHub-only ``gh release create`` step so tag builds can
publish from the canonical Forgejo repository.  It uses only the Python
standard library and deliberately reads the token from the environment so a
token never appears in argv or logs.

Usage:
    FORGEJO_TOKEN=... python3 tools/publish_release.py \
        --server https://forgejo.example \
        --repository SlopWare/keyshelf \
        --tag v0.3.0 \
        --title "KeyShelf 0.3.0" \
        --notes-file dist/release-notes.md \
        --asset dist/keyshelf-0.3.0-linux-amd64 \
        --asset dist/keyshelf-0.3.0-linux-arm64 \
        --asset dist/SHA256SUMS
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

TOKEN_ENV = "FORGEJO_TOKEN"
USER_AGENT = "keyshelf-release-publisher/1"


class ReleaseError(RuntimeError):
    """A release API request failed."""


def _api_url(server: str, repository: str, path: str) -> str:
    owner, separator, name = repository.partition("/")
    if not separator or not owner or not name or "/" in name:
        raise ReleaseError(
            f"repository must be OWNER/NAME, got {repository!r}"
        )
    return (
        f"{server.rstrip('/')}/api/v1/repos/"
        f"{urllib.parse.quote(owner, safe='')}/"
        f"{urllib.parse.quote(name, safe='')}{path}"
    )


def _request(
    method: str,
    url: str,
    token: str,
    *,
    body: bytes | None = None,
    content_type: str | None = None,
) -> tuple[int, Any]:
    headers = {
        "Accept": "application/json",
        "Authorization": f"token {token}",
        "User-Agent": USER_AGENT,
    }
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(
        url, data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read()
            if not raw:
                return response.status, None
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace").strip()
        raise ReleaseError(
            f"{method} {url} failed with HTTP {error.code}: {detail[:800]}"
        ) from error
    except urllib.error.URLError as error:
        raise ReleaseError(f"{method} {url} failed: {error.reason}") from error


def _json_request(
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    return _request(
        method,
        url,
        token,
        body=body,
        content_type="application/json" if body is not None else None,
    )


def _release_for_tag(
    server: str, repository: str, token: str, tag: str
) -> dict[str, Any] | None:
    url = _api_url(
        server,
        repository,
        f"/releases/tags/{urllib.parse.quote(tag, safe='')}",
    )
    try:
        _, release = _json_request("GET", url, token)
    except ReleaseError as error:
        if "HTTP 404" in str(error):
            return None
        raise
    return release if isinstance(release, dict) else None


def _create_or_update_release(
    server: str,
    repository: str,
    token: str,
    *,
    tag: str,
    title: str,
    notes: str,
    target: str,
) -> dict[str, Any]:
    payload = {
        "tag_name": tag,
        "target_commitish": target,
        "name": title,
        "body": notes,
        "draft": False,
        "prerelease": False,
    }
    create_url = _api_url(server, repository, "/releases")
    existing = _release_for_tag(server, repository, token, tag)
    if existing is None:
        status, release = _json_request("POST", create_url, token, payload)
    else:
        release_id = existing.get("id")
        if not isinstance(release_id, int):
            raise ReleaseError(f"release for {tag} has no numeric id")
        status, release = _json_request(
            "PATCH",
            _api_url(server, repository, f"/releases/{release_id}"),
            token,
            payload,
        )
    if not isinstance(release, dict) or not isinstance(release.get("id"), int):
        raise ReleaseError(f"unexpected release response (HTTP {status})")
    return release


def _multipart_asset(path: Path) -> tuple[bytes, str]:
    boundary = f"----roost-{secrets.token_hex(16)}"
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    prefix = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="attachment"; '
        f'filename="{path.name}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    suffix = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return prefix + path.read_bytes() + suffix, f"multipart/form-data; boundary={boundary}"


def _upload_asset(
    server: str,
    repository: str,
    token: str,
    release: dict[str, Any],
    asset: Path,
) -> None:
    release_id = release["id"]
    # Re-running a failed release must replace an old copy rather than fail.
    assets = release.get("assets") or []
    for existing in assets:
        if existing.get("name") == asset.name and isinstance(existing.get("id"), int):
            _json_request(
                "DELETE",
                _api_url(
                    server,
                    repository,
                    f"/releases/{release_id}/assets/{existing['id']}",
                ),
                token,
            )
    body, content_type = _multipart_asset(asset)
    upload_url = _api_url(
        server,
        repository,
        f"/releases/{release_id}/assets?name="
        f"{urllib.parse.quote(asset.name, safe='')}",
    )
    _request(
        "POST",
        upload_url,
        token,
        body=body,
        content_type=content_type,
    )


def publish(args: argparse.Namespace) -> dict[str, Any]:
    token = os.environ.get(TOKEN_ENV)
    if not token:
        raise ReleaseError(f"{TOKEN_ENV} is not set")
    if args.attach_only:
        release = _release_for_tag(
            args.server, args.repository, token, args.tag
        )
        if release is None:
            raise ReleaseError(f"release for {args.tag} does not exist yet")
    else:
        if not args.title or not args.notes_file:
            raise ReleaseError("--title and --notes-file are required")
        notes = Path(args.notes_file).read_text(encoding="utf-8")
        release = _create_or_update_release(
            args.server,
            args.repository,
            token,
            tag=args.tag,
            title=args.title,
            notes=notes,
            target=args.target,
        )
    for asset_name in args.asset:
        asset = Path(asset_name)
        if not asset.is_file():
            raise ReleaseError(f"release asset does not exist: {asset}")
        _upload_asset(args.server, args.repository, token, release, asset)
    return release


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, help="Forgejo base URL")
    parser.add_argument("--repository", required=True, help="OWNER/NAME")
    parser.add_argument("--tag", required=True, help="Git tag, e.g. v0.48.0")
    parser.add_argument("--title", help="Release title (required unless --attach-only)")
    parser.add_argument(
        "--notes-file",
        help="Markdown release notes (required unless --attach-only)",
    )
    parser.add_argument(
        "--attach-only",
        action="store_true",
        help="Upload assets to an existing release without changing its metadata",
    )
    parser.add_argument(
        "--target",
        default="main",
        help="Target branch for a new release (default: main)",
    )
    parser.add_argument(
        "--asset",
        action="append",
        default=[],
        help="Release asset path; repeat for multiple files",
    )
    args = parser.parse_args(argv)
    try:
        release = publish(args)
    except ReleaseError as error:
        print(f"release failed: {error}", file=sys.stderr)
        return 1
    print(
        f"published release {release.get('tag_name')} "
        f"({release.get('html_url', 'no url')})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
