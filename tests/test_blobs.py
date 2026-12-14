"""The originals kept in the store (self-contained): push copies what is missing there, pull brings back only files whose hash matches."""
from pathlib import Path

from diga import blobs, lib
from tests.test_runner import book  # noqa: F401  (the fixture: one registered book with its PDF)


def test_push_then_pull_restores_the_original_by_its_hash(book, tmp_path):
    store = tmp_path / "store"
    sha = blobs.registered()[0]["sha256"]
    assert blobs.push(str(store), say=lambda *a: None)["copied"] == 1
    assert (store / "blobs" / f"{sha}.pdf").is_file()
    assert blobs.push(str(store), say=lambda *a: None)["copied"] == 0          # never twice, never replaced
    here = lib.home() / "blobs" / f"{sha}.pdf"
    here.unlink()                                                                # a new machine: the library without its originals
    assert blobs.pull(str(store), say=lambda *a: None)["pulled"] == 1 and here.is_file()
    assert blobs.sha256(here) == sha


def test_a_file_with_another_hash_is_not_taken(book, tmp_path):
    store = tmp_path / "store"
    sha = blobs.registered()[0]["sha256"]
    (store / "blobs").mkdir(parents=True)
    (store / "blobs" / f"{sha}.pdf").write_bytes(b"not the book")
    (lib.home() / "blobs" / f"{sha}.pdf").unlink()
    n = blobs.pull(str(store), say=lambda *a: None)
    assert n["bad"] == 1 and n["pulled"] == 0 and not (lib.home() / "blobs" / f"{sha}.pdf").exists()
