"""Offline tests of ``fetch_wikis.py`` acquisition state across runs (review round 2): Failure records that follow
upstream changes and outages, order-independent supersession, deferred withdrawals, the private work directory and
journal checks, and the internal-error exit code. ``python -I tests/test_fetch_wikis_state.py``.
"""

from __future__ import annotations

import errno
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
# The same import paths as test_fetch_wikis (scripts/ and the fake wikis), so that no import depends on another.
for path in (ROOT / "tests", ROOT / "scripts", ROOT / "tests" / "fixtures" / "wikis"):
    sys.path.insert(0, str(path))

from fakewiki import image_bytes  # noqa: E402

import build_catalog  # noqa: E402
from lib import net  # noqa: E402
from test_fetch_wikis import NOW, WikiRun  # noqa: E402
from wikis import acquire, cli, config, variants  # noqa: E402


class FailureLifecycleTests(WikiRun):
    """A Failure record never makes later runs crash: it follows the candidate's current revision."""

    def fail_package_vocal(self) -> None:
        client = self.scenario.client()
        del client.blobs[next(url for url in client.blobs if "Package_Vocal" in url and "wikitide" in url)]  # 404
        self.assertEqual(self.run_cli("--source", "miraheze", client=client), 1, "\n".join(self.logs))
        self.assertEqual(self.candidate("miraheze", "File:Package Vocal.jpg")["disposition"], "failed")
        self.assertEqual(len(self.manifest()["failures"]), 1)

    def assert_no_failures(self) -> None:
        self.assertEqual(self.manifest()["failures"], [])
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_failure_then_removal(self) -> None:
        self.fail_package_vocal()
        self.scenario.miraheze_names.remove("Package Vocal.jpg")
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assert_no_failures()
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        self.assert_no_failures()

    def test_failure_then_reupload(self) -> None:
        self.fail_package_vocal()
        self.scenario.data["Package Vocal.jpg"] = image_bytes("JPEG", (64, 36), 55)
        self.scenario.overrides[("miraheze", "Package Vocal.jpg")] = {"timestamp": "2026-09-01T00:00:00Z"}
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        candidate = self.candidate("miraheze", "File:Package Vocal.jpg")
        self.assertEqual((candidate["disposition"], candidate["reason"].split(":")[0]), ("pending", acquire.AWAITING))
        self.assert_no_failures()
        client = self.scenario.client()
        self.assertEqual(self.run_cli("--source", "miraheze", client=client), 0, "\n".join(self.logs))
        self.assertEqual(self.candidate("miraheze", "File:Package Vocal.jpg")["disposition"], "downloaded")
        self.assert_no_failures()

    def test_failure_then_reclassification(self) -> None:
        self.fail_package_vocal()
        vocal = dict(self.scenario.miraheze_pages["Vocal"])
        vocal["wikitext"] = vocal["wikitext"].replace("File:Package Vocal.jpg|Package Vocal", "File:Package Vocal.jpg|")
        for pages in (self.scenario.miraheze_pages, self.scenario.fandom_pages):
            pages["Vocal"] = vocal
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assertEqual(
            self.candidate("miraheze", "File:Package Vocal.jpg")["reason"].split(":")[0], "unresolved_role"
        )
        self.assert_no_failures()

    def crash_after_failed_download(self) -> None:
        """An acquiring run journals a failed download of Package Vocal and dies before its final write (disk full,
        OOM, kill -9): the journal keeps [clear_failures, failure, candidate failed]."""
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        client = self.scenario.client()
        del client.blobs[next(url for url in client.blobs if "Package_Vocal" in url and "wikitide" in url)]  # 404
        original, calls = cli.Runner.write, {"count": 0}

        def write(runner: cli.Runner) -> None:
            calls["count"] += 1
            if calls["count"] >= 2:  # the final write after the downloads
                raise OSError("simulated crash before the final write")
            original(runner)

        cli.Runner.write = write
        try:
            code = self.run_cli("--source", "miraheze", "--only", "File:Package Vocal.jpg", client=client)
        finally:
            cli.Runner.write = original
        self.assertEqual(code, 5)
        events = acquire.Journal(self.work / "journal.jsonl", self.root).read()
        self.assertEqual([event["event"] for event in events], ["clear_failures", "failure", "candidate"])
        self.assertEqual(self.manifest()["failures"], [])  # nothing reached the manifest

    def test_crash_then_reclassification(self) -> None:
        """The journaled outcome of a crashed run never overrides what the current complete evidence decides: the
        reclassified candidate keeps no Failure record and the journal is cleared (no run is stuck on reconcile)."""
        self.crash_after_failed_download()
        vocal = dict(self.scenario.miraheze_pages["Vocal"])
        vocal["wikitext"] = vocal["wikitext"].replace("File:Package Vocal.jpg|Package Vocal", "File:Package Vocal.jpg|")
        for pages in (self.scenario.miraheze_pages, self.scenario.fandom_pages):
            pages["Vocal"] = vocal
        for _ in range(2):
            self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
            candidate = self.candidate("miraheze", "File:Package Vocal.jpg")
            self.assertEqual(candidate["reason"].split(":")[0], "unresolved_role")
            self.assertFalse((self.work / "journal.jsonl").exists())
            self.assert_no_failures()

    def test_crash_then_same_classification(self) -> None:
        """Unchanged evidence: the replayed failure is kept (Failure record and failed candidate), exit 1."""
        self.crash_after_failed_download()
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 1, "\n".join(self.logs))
        candidate = self.candidate("miraheze", "File:Package Vocal.jpg")
        self.assertEqual((candidate["disposition"], candidate["reason"]), ("failed", "download http_4xx: HTTP 404"))
        self.assertEqual(len(self.manifest()["failures"]), 1)
        self.assertFalse((self.work / "journal.jsonl").exists())
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_japanese_list_run_keeps_an_interrupted_journal(self) -> None:
        """A run of a Japanese list alone neither replays nor clears an English-wiki journal (it cannot weigh it
        against the evidence and would leave the manifest out of step with the wiki snapshots); the next English-wiki
        run replays it."""
        self.crash_after_failed_download()
        journal = (self.work / "journal.jsonl").read_bytes()
        self.assertEqual(self.run_cli("--source", "atwiki-ja"), 0, "\n".join(self.logs))
        self.assertEqual((self.work / "journal.jsonl").read_bytes(), journal)
        self.assertEqual(self.manifest()["failures"], [])
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 1, "\n".join(self.logs))
        self.assertEqual(self.candidate("miraheze", "File:Package Vocal.jpg")["disposition"], "failed")
        self.assertFalse((self.work / "journal.jsonl").exists())
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_failure_survives_a_partial_allimages_run(self) -> None:
        """An incomplete snapshot leaves the failed candidate out; the next complete run rebuilds the failed
        disposition from the Failure record itself (the upload predates the attempt) instead of crashing."""
        self.fail_package_vocal()
        wikis = self.scenario.wikis()
        wikis[config.MIRAHEZE.api_url].fail[("allimages", 2)] = net.HttpError("HTTP 503", url="x", http_status=503)
        self.assertEqual(
            self.run_cli("--source", "miraheze", "--metadata-only", client=self.scenario.client(wikis)),
            2,
            "\n".join(self.logs),
        )
        self.assertNotIn(
            "wikis:miraheze:File:Package_Vocal.jpg", {c["id"] for c in self.snapshot("miraheze")["candidates"]}
        )
        self.assertEqual(len(self.manifest()["failures"]), 1)  # kept: the incomplete discovery proves nothing
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))
        for _ in range(2):
            client = self.scenario.client()
            del client.blobs[next(url for url in client.blobs if "Package_Vocal" in url and "wikitide" in url)]
            self.assertEqual(self.run_cli("--source", "miraheze", client=client), 1, "\n".join(self.logs))
            candidate = self.candidate("miraheze", "File:Package Vocal.jpg")
            self.assertEqual((candidate["disposition"], candidate["reason"]), ("failed", "download http_4xx: HTTP 404"))
            self.assertFalse(any("Package_Vocal" in url for url in client.downloads))  # a 404 is not retried
            self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_missing_url_is_retried_once_reported(self) -> None:
        wikis = self.scenario.wikis()
        next(row for row in wikis[config.MIRAHEZE.api_url].files if row["name"] == "TwinDynamix.png")["url"] = None
        self.assertEqual(self.run_cli("--source", "miraheze", client=self.scenario.client(wikis)), 1)
        [failure] = self.manifest()["failures"]
        self.assertTrue(failure["retriable"])
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assertEqual(self.candidate("miraheze", "File:TwinDynamix.png")["reason"].split(":")[0], acquire.AWAITING)
        client = self.scenario.client()
        self.assertEqual(self.run_cli("--source", "miraheze", client=client), 0, "\n".join(self.logs))
        self.assertTrue(any("TwinDynamix" in url for url in client.downloads))
        self.assertEqual(self.candidate("miraheze", "File:TwinDynamix.png")["disposition"], "downloaded")
        self.assert_no_failures()

    def test_unexpected_error_has_its_own_exit_code(self) -> None:
        class Broken:
            def __enter__(self):
                raise RuntimeError("boom")

            def __exit__(self, *args):
                return None

        code = cli.main(
            ["--root", str(self.root), "--work-dir", str(self.work), "--metadata-only"],
            client_factory=Broken,
            now=lambda: NOW,
            log=self.logs.append,
        )
        self.assertEqual(code, 5)


class ArchiveStateTests(WikiRun):
    def test_duplicate_sorting_first_takes_over_in_one_run(self) -> None:
        """'Cosmic Pulse copy.png' sorts before CosmicPulseDynamix.png, whose record it points at; the owner is
        re-uploaded with other bytes: the copy title's current bytes keep a current record after one run."""
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        owner = self.asset("miraheze", "File:CosmicPulseDynamix.png")
        copy = self.candidate("miraheze", "File:Cosmic Pulse copy.png")
        self.assertEqual((copy["disposition"], copy["asset_id"]), ("duplicate_bytes", owner["id"]))
        self.scenario.data["CosmicPulseDynamix.png"] = image_bytes("PNG", (64, 36), 77)
        self.scenario.overrides[("miraheze", "CosmicPulseDynamix.png")] = {"timestamp": "2026-09-01T00:00:00Z"}
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        copy = self.candidate("miraheze", "File:Cosmic Pulse copy.png")
        record = {a["id"]: a for a in self.manifest()["assets"]}[owner["id"]]
        self.assertEqual((copy["disposition"], copy["asset_id"]), ("downloaded", owner["id"]))
        self.assertEqual(
            (record["upstream_status"], record["candidate_id"], record.get("superseded_by")),
            ("current", copy["id"], None),
        )
        self.assertNotEqual(self.asset("miraheze", "File:CosmicPulseDynamix.png")["id"], owner["id"])
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_a_title_reuploaded_with_another_titles_bytes_stays_refreshable(self) -> None:
        """TwinDynamix.png is re-uploaded with CosmicPulseDynamix.png's bytes (duplicate_bytes, its own record
        superseded without a successor), later with bytes of its own; and a re-uploaded title that is gone for one
        run comes back. Every run in between works."""
        title = "TwinDynamix.png"

        def upload(data: bytes, day: int) -> None:
            self.scenario.data[title] = data
            self.scenario.overrides[("miraheze", title)] = {"timestamp": f"2026-09-{day:02d}T00:00:00Z"}

        def refresh(*args: str) -> dict:
            self.assertEqual(self.run_cli("--source", "miraheze", *args), 0, "\n".join(self.logs))
            self.assertEqual(self.verify(), 0, "\n".join(self.logs))
            return {asset["id"]: asset for asset in self.manifest()["assets"]}

        refresh()
        first = self.asset("miraheze", f"File:{title}")["id"]
        upload(self.scenario.data["CosmicPulseDynamix.png"], 1)
        for args in ((), (), ("--metadata-only",)):
            assets = refresh(*args)
            candidate = self.candidate("miraheze", f"File:{title}")
            self.assertEqual(candidate["disposition"], "duplicate_bytes")
            self.assertEqual(
                (assets[first]["upstream_status"], assets[first].get("superseded_by")), ("superseded", None)
            )
        upload(image_bytes("PNG", (64, 36), 78), 2)
        assets = refresh()
        second = self.candidate("miraheze", f"File:{title}")["asset_id"]
        self.assertEqual((assets[first]["superseded_by"], assets[second]["upstream_status"]), (second, "current"))
        self.scenario.miraheze_names.remove(title)
        self.assertEqual(refresh()[second]["upstream_status"], "removed")
        self.scenario.miraheze_names.append(title)
        self.assertEqual(refresh()[second]["upstream_status"], "current")

    def test_a_run_that_dies_after_journaling_a_record_is_resumed(self) -> None:
        """The disk is full right after the record of a re-uploaded title is journaled: the journal keeps that record
        without the status events of the records it replaces, and the next run still links them."""
        title, twin, append = "(XD)BG-HQ.png", "TwinDynamix.png", acquire.Journal.append

        def full(journal: acquire.Journal, event: dict) -> None:
            if event["event"] != "asset":
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            append(journal, event)

        def reupload(name: str, data: bytes, day: int) -> dict[str, dict]:
            self.scenario.data[name] = data
            self.scenario.overrides[("miraheze", name)] = {"timestamp": f"2026-09-{day:02d}T00:00:00Z"}
            with mock.patch.object(acquire.Journal, "append", full):
                self.assertEqual(self.run_cli("--source", "miraheze"), 5)
            events = acquire.Journal(self.work / "journal.jsonl", self.root).read()
            self.assertEqual([event["event"] for event in events], ["asset"])
            self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
            self.assertEqual(self.verify(), 0, "\n".join(self.logs))
            return {asset["id"]: asset for asset in self.manifest()["assets"]}

        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        original = self.scenario.data[title]
        first, other = (self.asset("miraheze", f"File:{name}")["id"] for name in (title, twin))
        assets = reupload(title, image_bytes("PNG", (49, 42), 99), 1)
        second = self.asset("miraheze", f"File:{title}")["id"]
        self.assertEqual(assets[first]["superseded_by"], second)
        assets = reupload(title, original, 2)  # a revert: the first record is current again
        self.assertEqual((assets[second]["superseded_by"], assets[first]["upstream_status"]), (first, "current"))
        self.scenario.miraheze_names.remove(title)
        assets = reupload(twin, original, 3)  # the first record moves to another title
        self.assertEqual((assets[other]["superseded_by"], assets[second].get("superseded_by")), (first, None))

    def test_metadata_only_defers_a_reviewed_withdrawal(self) -> None:
        self.assertEqual(self.run_cli("--source", "miraheze"), 0)
        event = self.asset("miraheze", "File:Unused Event.png")
        table = self.scenario.reviews_json()
        entry = next(item for item in table["reviews"] if item["title"] == "File:Unused Event.png")
        entry.update(role="fanart", evidence="visual_inspection: fan-made event poster")
        for key in ("game", "game_evidence", "songs"):
            entry.pop(key)
        table["withdrawals"] = [
            {
                "title": "File:Unused Event.png",
                "sha256": [event["sha256"]],
                "reason": "fanart",
                "evidence": "visual_inspection: fan-made event poster",
            }
        ]
        self.reviews_path.write_text(json.dumps(table), encoding="utf-8")
        record_before = json.dumps(event, sort_keys=True)
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assertTrue((self.root / event["path"]).is_file())
        kept = {a["id"]: a for a in self.manifest()["assets"]}[event["id"]]
        self.assertEqual(json.dumps(kept, sort_keys=True), record_before)  # the displayed corpus is unchanged
        candidate = self.candidate("miraheze", "File:Unused Event.png")
        self.assertEqual(
            (candidate["disposition"], candidate["asset_id"], candidate["role"]),
            ("downloaded", event["id"], "promotional"),
        )
        self.assertIn(acquire.WITHDRAWAL_PENDING_NOTE, candidate["notes"])
        self.assertTrue(any(line.startswith("WITHDRAWAL PENDING") for line in self.logs))
        self.assertFalse(any(line.startswith("WITHDRAWN") for line in self.logs))
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))  # an acquiring run does it
        self.assertFalse((self.root / event["path"]).exists())
        self.assertNotIn(event["id"], {a["id"] for a in self.manifest()["assets"]})
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))


class EarlierRecordTests(WikiRun):
    """Records marked removed or superseded are not refreshed from the wikis, but they stay valid when the song index
    or the kind of their bytes changes: every complete run works, and no mapping is lost."""

    def reupload(self, name: str) -> None:
        self.scenario.data[name] = image_bytes("PNG", (64, 36), 90)
        for wiki in ("miraheze", "fandom"):
            self.scenario.overrides[(wiki, name)] = {"timestamp": "2026-09-01T00:00:00Z"}

    def remove(self, *names: str, wikis: tuple[str, ...] = ("miraheze", "fandom")) -> None:
        for wiki in wikis:
            listed = getattr(self.scenario, f"{wiki}_names")
            listed[:] = [name for name in listed if name not in names]

    def edit(self, page: str, old: str, new: str, *, moved_to: str | None = None) -> None:
        """Edit a page of both wikis (and move it, without leaving a page of the old title)."""
        for pages in (self.scenario.miraheze_pages, self.scenario.fandom_pages):
            text = pages[page]["wikitext"]
            self.assertIn(old, text)
            pages[moved_to or page] = dict(pages.pop(page), wikitext=text.replace(old, new))

    def refresh(self, *args: str) -> dict:
        code, stderr = self.run_cli_stderr(*args)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))
        return {asset["id"]: asset for asset in self.manifest()["assets"]}

    def songs(self, asset: dict) -> tuple:
        return asset["upstream_status"], asset["song_titles"], asset["song_ids"], asset["mapping_status"]

    def test_song_retitled_after_a_reupload_and_a_removal(self) -> None:
        self.refresh()
        covers = [self.asset(wiki, "File:TwinDynamix.png")["id"] for wiki in ("miraheze", "fandom")]
        backgrounds = [self.asset(wiki, "File:SameSizeA.png")["id"] for wiki in ("miraheze", "fandom")]
        self.reupload("TwinDynamix.png")
        self.remove("SameSizeA.png")
        assets = self.refresh()
        self.assertEqual({assets[item]["upstream_status"] for item in covers}, {"superseded"})
        self.edit("Twin Song", "{{Song\n", "{{Song\n|Title = Twin Tune\n")
        for args in (("--metadata-only",), ("--resume",), ()):
            assets = self.refresh(*args)
            self.assertEqual(self.asset("miraheze", "File:TwinDynamix.png")["song_ids"], ["song:twin-tune"])
            for status, ids in (("superseded", covers), ("removed", backgrounds)):
                for item in ids:  # the page is still titled "Twin Song", so the old title names the same song
                    self.assertEqual(
                        self.songs(assets[item]), (status, ["Twin Song"], ["song:twin-tune"], "confirmed_wiki")
                    )

    def test_song_deleted_with_its_files_and_restored(self) -> None:
        self.refresh()
        old = self.asset("miraheze", "File:TwinDynamix.png")
        pages = self.scenario.miraheze_pages.pop("Twin Song"), self.scenario.fandom_pages.pop("Twin Song")
        self.remove("TwinDynamix.png", "SameSizeA.png", "SameSizeB.png", "Abc.png", "ABC.png")
        gone = self.refresh()[old["id"]]
        self.assertEqual(gone, dict(old, upstream_status="removed", song_ids=[]))  # titles and evidence stay
        self.scenario.miraheze_pages["Twin Song"], self.scenario.fandom_pages["Twin Song"] = pages
        self.assertEqual(self.refresh()[old["id"]], dict(old, upstream_status="removed"))

    def test_file_renamed_and_song_retitled_in_letter_case_only(self) -> None:
        """The live case 'Reason Of Fallen' -> 'Reason of Fallen': the song keeps its ID, no page keeps the old title,
        and the first write of the run still holds the record of the old file title."""
        self.refresh()
        old = self.asset("miraheze", "File:SameSizeA.png")
        self.scenario.data["Renamed A.png"] = self.scenario.data["SameSizeA.png"]
        self.remove("SameSizeA.png")
        for names in (self.scenario.miraheze_names, self.scenario.fandom_names):
            names.append("Renamed A.png")
        self.edit("Twin Song", "SameSizeA.png", "Renamed A.png", moved_to="Twin song")
        for _ in range(2):
            assets = self.refresh("--metadata-only")
            self.assertEqual(
                self.songs(assets[old["id"]]),
                ("removed", ["Twin Song", "Twin song"], ["song:twin-song"], "confirmed_wiki"),
            )
        moved = self.refresh()[old["id"]]  # an acquiring run hands the record over to the new file title
        self.assertEqual(self.songs(moved), ("current", ["Twin song"], ["song:twin-song"], "confirmed_wiki"))
        self.assertEqual(moved["candidate_id"], "wikis:miraheze:File:Renamed_A.png")

    def test_old_title_that_now_differs_from_another_song_only_in_punctuation(self) -> None:
        """'Twin Song' leaves the wikis and 'Twin Song!!' takes over its ID: another song, so no link is made up."""
        for pages in (self.scenario.miraheze_pages, self.scenario.fandom_pages):
            pages["Twin Song!!"] = {"wikitext": "{{Song\n|Artist = X\n}}", "categories": ["Category:Songs"]}
        self.refresh()
        old = self.asset("miraheze", "File:TwinDynamix.png")
        self.assertEqual(old["song_ids"], ["song:twin-song"])
        self.remove("TwinDynamix.png", "SameSizeA.png", "SameSizeB.png", "Abc.png", "ABC.png")
        for pages in (self.scenario.miraheze_pages, self.scenario.fandom_pages):
            del pages["Twin Song"]
        self.assertEqual(self.refresh()[old["id"]], dict(old, upstream_status="removed", song_ids=[]))

    def test_incomplete_discovery_leaves_old_records_untouched(self) -> None:
        """A partial song index lacks songs that still exist, so an outage must not unlink anything."""
        self.refresh()
        self.reupload("TwinDynamix.png")
        self.remove("SameSizeA.png")
        before = self.refresh()
        self.assertEqual({asset["upstream_status"] for asset in before.values()}, {"current", "superseded", "removed"})
        self.edit("Twin Song", "{{Song\n", "{{Song\n|Title = Twin Tune\n")

        for wiki in (config.MIRAHEZE, config.FANDOM):
            with self.subTest(wiki=wiki.key):
                wikis = self.scenario.wikis()
                wikis[wiki.api_url].fail[("pages", 1)] = net.HttpError("HTTP 503", url=wiki.api_url, http_status=503)
                client = self.scenario.client(wikis)
                self.assertEqual(self.run_cli(client=client), 2, "\n".join(self.logs))
                self.assertEqual({asset["id"]: asset for asset in self.manifest()["assets"]}, before)
                self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_reclassification_reaches_the_record_of_the_wiki_that_dropped_the_file(self) -> None:
        """One file, one kind (09): Miraheze deletes a file that Fandom keeps; when the file is re-classified later,
        both records of its bytes take the new kind, credits and songs."""
        self.refresh()
        name = "File:Unused Event.png"
        ids = [self.asset(wiki, name)["id"] for wiki in ("miraheze", "fandom")]
        self.remove("Unused Event.png", wikis=("miraheze",))
        assets = self.refresh()
        self.assertEqual([assets[item]["upstream_status"] for item in ids], ["removed", "current"])
        self.assertEqual([assets[item]["kind"] for item in ids], ["promotional"] * 2)
        # The song's Imgsuffix names the file now: song art, which is titled with its song and credits an illustrator.
        self.edit("Twin Song", "TwinDynamix.png", "Unused Event.png\n|Cover Artist = HAT")
        self.remove("TwinDynamix.png")
        for _ in range(2):
            assets = self.refresh()
            removed, current = (assets[item] for item in ids)
            self.assertEqual([removed["upstream_status"], current["upstream_status"]], ["removed", "current"])
            self.assertEqual((removed["kind"], removed["title"]), ("song_art", "Twin Song"))
            for field in ("sha256", "composers", "credit_evidence", "mapping_status", "mapping_evidence"):
                self.assertEqual(removed[field], current[field], field)
            self.assertEqual((removed["song_ids"], removed["illustrators"]), (["song:twin-song"], ["HAT"]))
            page = "https://dynamix.miraheze.org/wiki/File:Unused_Event.png"
            self.assertEqual((removed["page_url"], removed["rights"]["url"]), (page, page))
            self.assertEqual(removed["rights"]["creator"], "HAT")
            self.assertTrue(
                removed["notes"].endswith(
                    "Upstream history: filed as promotional until it took the kind of "
                    f"{current['id']} (the same bytes)."
                )
            )
            build_catalog.check_titles(assets.values())
            build_catalog._group_by_sha(list(assets.values()))

    def test_file_deleted_after_a_run_of_one_wiki_reclassified_it(self) -> None:
        """A ``--source`` run re-classifies one wiki's record only. When both wikis then drop the file, no current
        record is left to follow, so Miraheze's record (the primary one of an entry) decides the kind."""
        for wiki, letter in (("fandom", "A"), ("miraheze", "B")):
            with self.subTest(wiki=wiki):
                name = f"SameSize{letter}.png"
                self.refresh()
                ids = [self.asset(key, f"File:{name}")["id"] for key in ("miraheze", "fandom")]
                self.edit("Twin Song", f'{name}|Used Background "{letter}"', f"{name}|Used Character")
                assets = self.refresh("--source", wiki)
                kinds = {"miraheze": "background", "fandom": "background", wiki: "character"}
                self.assertEqual([assets[item]["kind"] for item in ids], [kinds["miraheze"], kinds["fandom"]])
                self.remove(name)
                for _ in range(2):
                    assets = self.refresh()
                    primary, other = (assets[item] for item in ids)
                    self.assertEqual({primary["upstream_status"], other["upstream_status"]}, {"removed"})
                    self.assertEqual((primary["kind"], other["kind"]), (kinds["miraheze"],) * 2)
                    self.assertNotIn("filed as", primary.get("notes", ""))
                    self.assertIn(f"filed as {kinds['fandom']} until it took the kind of {ids[0]}", other["notes"])
                    build_catalog._group_by_sha(list(assets.values()))


class SourceNoteTests(WikiRun):
    def test_pending_note_describes_the_pending_set(self) -> None:
        def note() -> str:
            return next(s for s in self.manifest()["sources"] if s["id"] == "wikis:miraheze")["notes"]

        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assertRegex(note(), r"Pending: \d+ accepted files await download \(metadata-only run\); \d+ unresolved")
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assertNotIn("await download", note())  # everything accepted is archived
        self.assertRegex(note(), r"Pending: \d+ unresolved \(role or game not established\)\.$")


class WorkDirTests(WikiRun):
    def default_run(self, *args: str, client=None) -> int:
        client = client or self.scenario.client()
        return cli.main(
            ["--root", str(self.root), *args], client_factory=lambda: client, now=lambda: NOW, log=self.logs.append
        )

    def test_default_work_dir_is_private_and_inside_the_root(self) -> None:
        work = acquire.default_work_dir(self.root)
        self.assertEqual(work, self.root.resolve() / ".cache/fetch_wikis/work")
        self.assertEqual(self.default_run("--metadata-only", "--source", "miraheze"), 0, "\n".join(self.logs))
        self.assertEqual(stat.S_IMODE(os.lstat(work).st_mode), 0o700)

    def test_state_dir_is_private(self) -> None:
        state = self.root / ".cache/fetch_wikis"
        self.assertEqual(self.default_run("--metadata-only", "--source", "miraheze"), 0, "\n".join(self.logs))
        self.assertEqual(stat.S_IMODE(os.lstat(state).st_mode), 0o700)
        registry = state / "work-dirs.txt"
        self.assertEqual(stat.S_IMODE(os.lstat(registry).st_mode), 0o600)
        os.chmod(state, 0o775)  # a state directory created by an earlier version under a permissive umask
        self.assertEqual(self.default_run("--metadata-only", "--source", "miraheze"), 0, "\n".join(self.logs))
        self.assertEqual(stat.S_IMODE(os.lstat(state).st_mode), 0o700)

    def test_registry_symlink_is_refused(self) -> None:
        state = self.root / ".cache/fetch_wikis"
        state.mkdir(parents=True, mode=0o700)
        decoy = self.tmp / "decoy.txt"
        decoy.write_text("precious\n", encoding="utf-8")
        (state / "work-dirs.txt").symlink_to(decoy)
        self.assertEqual(self.default_run("--metadata-only", "--source", "miraheze"), 3)
        self.assertEqual(decoy.read_text(encoding="utf-8"), "precious\n")
        self.assertFalse((self.root / "data/sources/wikis.json").exists())

    def test_symlinked_state_dir_is_refused(self) -> None:
        elsewhere = self.tmp / "elsewhere-state"
        elsewhere.mkdir(mode=0o700)
        (self.root / ".cache").mkdir()
        (self.root / ".cache/fetch_wikis").symlink_to(elsewhere, target_is_directory=True)
        self.assertEqual(self.default_run("--metadata-only", "--source", "miraheze"), 3)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_group_writable_work_dir_is_refused(self) -> None:
        shared = self.tmp / "group-work"
        shared.mkdir()
        shared.chmod(0o770)
        code = cli.main(
            ["--root", str(self.root), "--work-dir", str(shared), "--metadata-only"],
            client_factory=self.scenario.client,
            now=lambda: NOW,
            log=self.logs.append,
        )
        self.assertEqual(code, 3)

    def test_lock_symlink_is_refused(self) -> None:
        work = acquire.default_work_dir(self.root)
        work.mkdir(parents=True, mode=0o700)
        decoy = self.tmp / "decoy.txt"
        decoy.write_text("precious\n" * 50, encoding="utf-8")
        (work / "lock").symlink_to(decoy)
        self.assertEqual(self.default_run("--metadata-only", "--source", "miraheze"), 3)
        self.assertEqual(decoy.read_text(encoding="utf-8"), "precious\n" * 50)
        self.assertFalse((self.root / "data/sources/wikis.json").exists())

    def test_symlinked_or_world_writable_work_dir_is_refused(self) -> None:
        target = self.tmp / "elsewhere"
        target.mkdir()
        link = self.tmp / "link-work"
        link.symlink_to(target, target_is_directory=True)
        code = cli.main(
            ["--root", str(self.root), "--work-dir", str(link), "--metadata-only"],
            client_factory=self.scenario.client,
            now=lambda: NOW,
            log=self.logs.append,
        )
        self.assertEqual(code, 3)
        open_dir = self.tmp / "open-work"
        open_dir.mkdir()
        open_dir.chmod(0o777)
        code = cli.main(
            ["--root", str(self.root), "--work-dir", str(open_dir), "--metadata-only"],
            client_factory=self.scenario.client,
            now=lambda: NOW,
            log=self.logs.append,
        )
        self.assertEqual(code, 3)

    def test_hard_linked_journal_or_lock_is_refused(self) -> None:
        """DX6-10: a journal or lock file with a second hard link (planted to make the run write into another file)
        is refused (exit 3), and the linked file is left as it was."""
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        journal = acquire.Journal(self.work / "journal.jsonl", self.root)
        journal.append({"event": "clear_failures", "id": "wikis:miraheze:File:Nothing.png"})
        os.link(journal.path, self.tmp / "second-link")
        before = journal.path.read_bytes()
        code, stderr = self.run_cli_stderr("--source", "miraheze", "--metadata-only")
        self.assertEqual(code, 3)
        self.assertIn(f"{journal.path} has several hard links", stderr)
        self.assertEqual(journal.path.read_bytes(), before)
        journal.path.unlink()
        (self.tmp / "second-link").unlink()
        decoy = self.tmp / "decoy.txt"
        decoy.write_text("precious\n", encoding="utf-8")
        (self.work / "lock").unlink(missing_ok=True)
        os.link(decoy, self.work / "lock")
        code, stderr = self.run_cli_stderr("--source", "miraheze", "--metadata-only")
        self.assertEqual(code, 3)
        self.assertIn(f"{self.work / 'lock'} has several hard links", stderr)
        self.assertEqual(decoy.read_text(encoding="utf-8"), "precious\n")

    def test_journal_of_another_root_is_refused_and_kept(self) -> None:
        other_root = self.tmp / "other-repo"
        other_root.mkdir()
        journal = acquire.Journal(self.work / "journal.jsonl", other_root)
        journal.append({"event": "clear_failures", "id": "wikis:miraheze:File:Nothing.png"})
        before = journal.path.read_bytes()
        code, stderr = self.run_cli_stderr("--metadata-only")
        self.assertEqual(code, 3)
        self.assertIn(f"belongs to the root {str(other_root)!r}", stderr)
        self.assertEqual(journal.path.read_bytes(), before)
        self.assertFalse((self.root / "data/sources/wikis.json").exists())
        self.assertFalse(acquire.Journal(journal.path, self.root).belongs_to_root())

    def test_planted_withdrawal_is_refused(self) -> None:
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        asset = self.asset("miraheze", "File:(XD)Dynamix.png")
        other = self.asset("miraheze", "File:Emi-Raw.png")
        journal = acquire.Journal(self.work / "journal.jsonl", self.root)
        journal.append({"event": "withdraw", "id": asset["id"], "path": other["path"], "reason": "fanart"})
        self.assertEqual(self.run_cli("--source", "miraheze"), 3)
        self.assertTrue((self.root / other["path"]).is_file())
        self.assertTrue((self.root / asset["path"]).is_file())

    def withdraw_unused_event(self) -> dict:
        """An acquiring run that carries out a reviewed withdrawal of File:Unused Event.png; its asset record."""
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        event = self.asset("miraheze", "File:Unused Event.png")
        table = self.scenario.reviews_json()
        entry = next(item for item in table["reviews"] if item["title"] == "File:Unused Event.png")
        entry.update(role="fanart", evidence="visual_inspection: fan-made event poster")
        for key in ("game", "game_evidence", "songs"):
            entry.pop(key)
        table["withdrawals"] = [
            {
                "title": "File:Unused Event.png",
                "sha256": [event["sha256"]],
                "reason": "fanart",
                "evidence": "visual_inspection: fan-made event poster",
            }
        ]
        self.reviews_path.write_text(json.dumps(table), encoding="utf-8")
        self.assertEqual(self.run_cli("--source", "miraheze"), 0, "\n".join(self.logs))
        self.assertNotIn(event["id"], {a["id"] for a in self.manifest()["assets"]})
        return event

    def test_withdrawal_written_before_a_crash_is_not_replayed(self) -> None:
        # The run died after writing its outputs and before clearing the journal: the withdrawal is already done.
        event = self.withdraw_unused_event()
        journal = acquire.Journal(self.work / "journal.jsonl", self.root)
        journal.append({"event": "withdraw", "id": event["id"], "path": event["path"], "reason": "fanart"})
        before = (self.root / "data/sources/wikis.json").read_bytes()
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        self.assertEqual((self.root / "data/sources/wikis.json").read_bytes(), before)
        self.assertFalse(journal.path.exists())
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    def test_withdrawal_of_a_missing_record_whose_file_exists_is_refused(self) -> None:
        event = self.withdraw_unused_event()
        (self.root / event["path"]).write_bytes(b"restored by hand")  # the journal does not describe this root
        journal = acquire.Journal(self.work / "journal.jsonl", self.root)
        journal.append({"event": "withdraw", "id": event["id"], "path": event["path"], "reason": "fanart"})
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 3)
        self.assertTrue((self.root / event["path"]).is_file())  # nothing is deleted on a refused replay
        self.assertTrue(journal.path.exists())

    def test_corrupt_journal_lines(self) -> None:
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        journal = acquire.Journal(self.work / "journal.jsonl", self.root)
        event = {"event": "clear_failures", "id": "wikis:miraheze:File:Nothing.png"}
        journal.append(event)
        with open(journal.path, "a", encoding="utf-8") as stream:
            stream.write('{"event": "clear_fail')  # a torn last line: ignored, and cut before the next append
        self.assertEqual(journal.read(), [event])
        journal.append(event)
        self.assertEqual(journal.read(), [event, event])
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 0, "\n".join(self.logs))
        journal.append(event)
        with open(journal.path, "a", encoding="utf-8") as stream:
            stream.write("not json\n" + json.dumps(event) + "\n")  # a corrupt line before the last
        self.assertEqual(self.run_cli("--source", "miraheze", "--metadata-only"), 3)
        with self.assertRaises(acquire.UnsafeWorkDir):
            journal.read()

    def test_a_short_journal_write_never_loses_an_event_silently(self) -> None:
        """A write that fills the file system stores part of the event and returns the number of bytes stored: append()
        writes the rest or raises, so that no later event follows a lost one."""
        journal = acquire.Journal(self.work / "journal.jsonl", self.root)
        events = [{"event": "clear_failures", "id": f"wikis:miraheze:File:{name}.png"} for name in "ABC"]
        store = os.pwrite

        def short(descriptor: int, data: bytes, offset: int) -> int:
            return store(descriptor, data[:20], offset)

        with mock.patch.object(os, "pwrite", short):
            journal.append(events[0])  # with the header
            journal.append(events[1])
        self.assertEqual(journal.read(), events[:2])
        full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        with mock.patch.object(os, "pwrite", side_effect=[20, full]), self.assertRaises(OSError):
            journal.append(events[2])
        self.assertEqual(journal.read(), events[:2])


class VariantLinkTests(WikiRun):
    """Variant links between the wikis' records of one title follow the records: set while the current records hold
    different bytes, removed when the bytes converge, never on removed or superseded revisions."""

    def test_links_follow_a_reupload(self) -> None:
        client = self.scenario.client()
        url = next(url for url in client.blobs if "Pair_Comeback" in url and "nocookie" in url)
        client.blobs[url] = image_bytes("JPEG", (64, 36), 126)  # Fandom's CDN serves other bytes than Miraheze
        self.assertEqual(self.run_cli(client=client), 0, "\n".join(self.logs))
        old_fandom = self.asset("fandom", "File:Pair Comeback Chart List.jpg")
        mira = self.asset("miraheze", "File:Pair Comeback Chart List.jpg")
        group = "wiki-file:File:Pair_Comeback_Chart_List.jpg"
        self.assertEqual((old_fandom.get("variant_group"), mira.get("variant_group")), (group, group))
        # Fandom re-uploads the title; format=original now returns the bytes Miraheze holds.
        self.scenario.overrides[("fandom", "Pair Comeback Chart List.jpg")] = {
            "timestamp": "2026-09-01T00:00:00Z",
            "sha1": "b" * 40,
        }
        self.assertEqual(self.run_cli(), 0, "\n".join(self.logs))
        assets = {asset["id"]: asset for asset in self.manifest()["assets"]}
        new_fandom = self.asset("fandom", "File:Pair Comeback Chart List.jpg")
        self.assertNotEqual(new_fandom["id"], old_fandom["id"])
        self.assertEqual(new_fandom["sha256"], mira["sha256"])
        superseded = assets[old_fandom["id"]]
        self.assertEqual((superseded["upstream_status"], superseded["superseded_by"]), ("superseded", new_fandom["id"]))
        for record in (superseded, new_fandom, assets[mira["id"]]):  # stale links removed, none on the old revision
            self.assertFalse(set(variants.FIELDS) & set(record), record["id"])
        self.assertEqual(self.verify(), 0, "\n".join(self.logs))

    @staticmethod
    def _record(source_id: str, sha256: str, status: str | None = None, **extra) -> dict:
        record = {
            "id": f"{source_id}:{sha256[:16]}",
            "source_id": source_id,
            "candidate_id": f"{source_id}:File:T.png",
            "sha256": sha256,
            "comparisons": {"sha1_match": True},
        }
        if status:
            record["upstream_status"] = status
        return dict(record, **extra)

    def test_link_rules(self) -> None:
        mira, fandom = config.MIRAHEZE.source_id, config.FANDOM.source_id
        stale = {"variant_group": "wiki-file:File:T.png", "variant_role": "old"}
        # Same bytes on both wikis: stale links are removed.
        same = variants.link([self._record(mira, "a" * 64, **stale), self._record(fandom, "a" * 64, **stale)])
        self.assertTrue(all(not set(variants.FIELDS) & set(record) for record in same))
        # Different bytes on two wikis: both current records are linked.
        linked = variants.link([self._record(mira, "a" * 64), self._record(fandom, "b" * 64)])
        self.assertEqual({record.get("variant_group") for record in linked}, {"wiki-file:File:T.png"})
        # A superseded or removed revision is never linked, and its stale fields go.
        for status in ("superseded", "removed"):
            records = variants.link(
                [
                    self._record(mira, "a" * 64),
                    self._record(fandom, "a" * 64),
                    self._record(fandom, "c" * 64, status, **stale),
                ]
            )
            self.assertTrue(all(not set(variants.FIELDS) & set(record) for record in records), status)
        # Different bytes within one source only are not wiki variants.
        alone = variants.link([self._record(mira, "a" * 64), self._record(mira, "d" * 64)])
        self.assertTrue(all(not set(variants.FIELDS) & set(record) for record in alone))


if __name__ == "__main__":
    unittest.main()
