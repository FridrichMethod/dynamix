"""Bilibili opus/dynamic posts through the public web API, one explicit opus ID at a time.

``api.bilibili.com/x/polymer/web-dynamic/v1/opus/detail?id=<id>`` returns the post's modules (author, text, pictures).
Bilibili answers anonymous clients with risk-control code ``-352``/``-412``, HTTP 412 or a captcha page (``验证码``,
``risk-captcha``); each is recorded as a ``challenge`` (blocked, manual access; the API host is not contacted again
in the run) and never worked around: no cookie farming, request signing or captcha solving. Cloudflare's interstitial
markers (``lib.net``) count only in an answer that is markup, never in a JSON answer whose post text quotes one.
Picture URLs on ``*.hdslb.com`` are stored without their ``@...`` resize suffix, which is the original upload as served.

A post is the artist's own only when its author ``mid`` equals the seed's ``params.mid``; while that numeric account ID
is not established, every picture is held as ``pending`` (``unresolved_game``). The observed author (name and mid) is
recorded in each candidate's ``game_evidence``.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from lib import net

from .. import model
from . import base

HOSTS = ["api.bilibili.com", ".hdslb.com"]
API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/opus/detail"
RISK_CODES = {-352: "risk control", -412: "request intercepted", -401: "unauthorized", -403: "access denied"}
CAPTCHA_MARKERS = ("risk-captcha", "验证码_哔哩哔哩", "_riskdata_")
_CHARSET = re.compile(r"charset=[\"']?([A-Za-z0-9._:-]+)", re.IGNORECASE)


def check_seed(seed: Mapping[str, Any], where: str) -> None:
    for index, item in enumerate(base.require_items(seed, where, ["opus_id"])):
        if not item["opus_id"].isdigit():
            raise ValueError(f"{where}: items[{index}].opus_id must be digits")


def is_captcha_page(text: str) -> bool:
    return any(marker in text for marker in CAPTCHA_MARKERS)


def read_answer(ctx: Any, url: str) -> str:
    """The body of ``url`` as text (its declared charset, else UTF-8), read through ``download`` into a temporary
    directory: ``lib.net`` checks a downloaded 200 body for Cloudflare's interstitial markers only when the body is
    markup (it starts with ``<``), while ``get_text`` checks every body and so would take a JSON answer whose post text
    quotes such a token (e.g. ``cf_chl``) for a challenge."""
    with tempfile.TemporaryDirectory(prefix="dynamix-bilibili-") as directory:
        result = ctx.client.download(url, directory, "opus-detail", headers={"Accept": "application/json"})
        data = Path(result.temp_path).read_bytes()
    declared = _CHARSET.search(result.content_type or "")
    try:
        return data.decode(declared.group(1) if declared else "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def opus_detail(ctx: Any, opus_id: str, page_url: str) -> Any:
    """The parsed ``opus/detail`` answer, read as text (:func:`read_answer`) so that a captcha page in place of the JSON
    is recognized: it and Bilibili's anti-crawler HTTP 412 raise :class:`lib.net.ChallengeError` after the API host is
    marked blocked. The errors raised here name ``page_url``, the post's page, as the committed records do."""
    try:
        body = read_answer(ctx, f"{API}?{urlencode({'id': opus_id})}")
    except net.HttpError as error:
        if error.http_status != 412:
            raise
        ctx.client.mark_blocked(API, "HTTP 412")
        raise net.ChallengeError(
            f"Bilibili {RISK_CODES[-412]} (HTTP 412) for an anonymous client", url=page_url, http_status=412
        ) from None
    try:
        return json.loads(body)
    except ValueError as error:
        if is_captcha_page(body):
            ctx.client.mark_blocked(API, "captcha page")
            raise net.ChallengeError(
                "Bilibili captcha page for an anonymous client", url=page_url, http_status=200
            ) from None
        raise net.FetchError(f"response is not valid JSON: {error}", url=page_url, http_status=200) from None


def _walk(value: Any) -> Iterable[Any]:
    stack = [value]
    while stack:
        current = stack.pop()
        yield current
        if isinstance(current, dict):
            stack.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            stack.extend(reversed(current))


def original_picture_url(url: str) -> str | None:
    """``https://i0.hdslb.com/bfs/...png@1192w.webp`` -> ``https://i0.hdslb.com/bfs/...png`` (hdslb.com only)."""
    if not isinstance(url, str) or not url:
        return None
    url = ("https:" + url) if url.startswith("//") else url.replace("http://", "https://", 1)
    url = url.split("@", 1)[0]
    host = (urlsplit(url).hostname or "").lower()
    return url if host == "hdslb.com" or host.endswith(".hdslb.com") else None


def extract(data: Mapping[str, Any]) -> tuple[dict, list[dict], dict[str, str]]:
    """(author {mid, name}, pictures [{url, width, height, size}] in document order, texts) from an opus detail."""
    author: dict = {}
    pictures: list[dict] = []
    seen: set[str] = set()
    words: list[str] = []
    title = ""
    for node in _walk(data):
        if not isinstance(node, dict):
            continue
        if not author and "mid" in node and isinstance(node.get("name"), str):
            author = {"mid": str(node["mid"]), "name": node["name"]}
        if isinstance(node.get("words"), str):
            words.append(node["words"])
        if isinstance(node.get("title"), str) and not title:
            title = node["title"]
        url = original_picture_url(node.get("url") or node.get("src") or "")
        if url and ("width" in node or "height" in node) and url not in seen:
            seen.add(url)
            pictures.append(
                {"url": url, "width": node.get("width"), "height": node.get("height"), "size": node.get("size")}
            )
    texts = {"title": title, "text": " ".join(words), "author": author.get("name", "")}
    return author, pictures, texts


def discover(ctx: Any, seed: Mapping[str, Any]) -> model.Discovery:
    discovery = base.new_discovery(
        seed,
        lists=["seed-posts"],
        api=API,
        evidence_level="live_api",
        scope_notes="Explicit seed opus IDs via Bilibili's public web API; no space listing or search is crawled.",
    )
    expected_mid = str((seed.get("params") or {}).get("mid") or "")
    for item in seed["items"]:
        opus_id = item["opus_id"]
        page_url = f"https://www.bilibili.com/opus/{opus_id}"
        title = f"Bilibili opus {opus_id}"
        try:
            data = opus_detail(ctx, opus_id, page_url)
            code = data.get("code") if isinstance(data, dict) else None
            if code in RISK_CODES:
                ctx.client.mark_blocked(API, f"code {code}")
                raise net.ChallengeError(
                    f"Bilibili {RISK_CODES[code]} (code {code}) for an anonymous client", url=page_url, http_status=200
                )
            if code != 0:
                raise net.FetchError(
                    f"Bilibili API code {code}: {model.clip(str(data.get('message')), 80)}", url=page_url
                )
            author, pictures, texts = extract(data.get("data") or {})
            if not author and not pictures:  # e.g. only ``data.fallback``, the answer for an old column article
                raise net.FetchError("Bilibili API answer holds no post (no author, no picture)", url=page_url)
        except net.FetchError as error:
            discovery.candidates.append(model.error_draft(opus_id, page_url, title, error, phase="discover"))
            base.mark_unread(discovery, "seed-posts", error)
            continue
        observed = (
            f"author: {model.clip(author['name'], 80)} (mid {author['mid']})"
            if author
            else "author: not stated in the API answer"
        )
        if not expected_mid:
            # Without the account's numeric ID the post cannot be attributed to the artist: never admitted as theirs.
            override = {
                "action": "pending",
                "reason": f"unresolved_game: post author not verified (params.mid not established); {observed}",
            }
        elif author.get("mid") != expected_mid:
            override = {
                "action": "pending",
                "reason": f"unresolved_game: post author mid {author.get('mid')} is not "
                f"this source's account {expected_mid}",
            }
        else:
            override = None
        if not pictures:
            discovery.candidates.append(
                model.Draft(
                    upstream_key=opus_id,
                    page_url=page_url,
                    title=title,
                    action="excluded",
                    reason="out_of_scope_other: no pictures",
                )
            )
            continue
        for index, picture in enumerate(pictures, start=1):
            key = f"{opus_id}:{index}"
            rule = model.find_rule(base.rules(seed), key)
            if override:
                rule = model.hold(rule, override["reason"])
            name = base.last_segment(picture["url"])
            discovery.candidates.append(
                model.apply_rule(
                    rule,
                    key=key,
                    page_url=page_url,
                    texts=texts,
                    file_url=picture["url"],
                    default_title=f"{title} image {index}",
                    default_quality=ctx.quality,
                    default_rights=ctx.rights,
                    original_filename=name,
                    base_evidence=[page_url, observed],
                    source_reported=base.reported(
                        url=picture["url"],
                        mime=base.mime_for(name.rsplit(".", 1)[-1]),
                        width=picture["width"],
                        height=picture["height"],
                    ),
                )
            )
    return discovery
