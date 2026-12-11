"""Saved versions of a page: one snapshot folder per publish, kept outside the served root.

A version is the whole page folder as it was when the agent published it, so an old version never
borrows today's files. Copies are APFS clones where the filesystem allows, so they cost almost nothing: a
clone shares its blocks with what it was cloned from, until either one is written to.
"""
import contextlib
import ctypes
import fcntl
import hashlib
import os
import shutil
import uuid

from served_html_store import StoreError

KEEP_RECENT = 20
OPT_OUT = ".htmlserve-ignore"
SKIP_SUFFIXES = (".tgz", ".tar.gz", ".zip", ".log", ".lock", ".pid", ".tmp", ".swp", "~")
HASH_LIMIT = 4 << 20
COMPARE_CHUNK = 1 << 20
CAPTURE_TRIES = 3

try:
    _clonefile = ctypes.CDLL(None, use_errno=True).clonefile
    _clonefile.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
    _clonefile.restype = ctypes.c_int
except (OSError, AttributeError):
    _clonefile = None


def clone(src, dst):
    if _clonefile is None or _clonefile(os.fsencode(src), os.fsencode(dst), 0) != 0:
        shutil.copy2(src, dst)


def same_bytes(a, b):
    # Not filecmp: it remembers answers by size and mtime, which an edit can keep.
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    with open(a, "rb") as x, open(b, "rb") as y:
        while True:
            chunk = x.read(COMPARE_CHUNK)
            if chunk != y.read(COMPARE_CHUNK):
                return False
            if not chunk:
                return True


def capture(real, dst, saved):
    """Copy one page file into a version. A file the last version has too is cloned from there (`saved`), so a page
    that rewrites its files unchanged does not store them again."""
    if saved is not None:
        # Any trouble with the saved copy, and the live file is used instead.
        with contextlib.suppress(OSError):
            if same_bytes(saved, real):
                return clone(saved, dst)
    clone(real, dst)


def hidden(real, base):
    """Whether the live server refuses this path: outside base, or through a dot entry below it."""
    if real != base and not real.startswith(base + os.sep):
        return True
    return any(part.startswith(".") for part in real[len(base):].split(os.sep) if part)


def page_files(source, name):
    """(relative path, real path) of every file a version keeps; a loose page is the one file `name`.

    Dot entries, logs, archives and temp files stay out, and so does any symlink that leaves the page
    or lands in a dot entry inside it.
    """
    if os.path.isfile(source):
        return [(name, source)]
    if not os.path.isdir(source):
        return []
    files = []
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
        for entry in sorted(filenames):
            if entry.startswith(".") or entry.endswith(SKIP_SUFFIXES):
                continue
            path = os.path.join(dirpath, entry)
            real = os.path.realpath(path)
            if hidden(real, source) or not os.path.isfile(real):
                continue
            files.append((os.path.relpath(path, source), real))
    return files


def revision(files):
    """A cheap identity of the page's files from metadata alone: any add, delete, edit or replace changes it."""
    digest = hashlib.sha256()
    for rel, real in files:
        try:
            st = os.stat(real)
        except OSError:
            continue  # gone since the walk; its absence is part of the identity
        # ctime too: a same-size edit that puts the old mtime back still moves it.
        digest.update(f"{rel}\0{st.st_size}\0{st.st_mtime_ns}\0{st.st_ctime_ns}\0{st.st_ino}\n".encode())
    return digest.hexdigest()[:20]


def fingerprint(folder, rels):
    digest = hashlib.sha256()
    for rel in rels:
        path = os.path.join(folder, rel)
        st = os.stat(path)
        digest.update(rel.encode() + b"\0")
        if st.st_size <= HASH_LIMIT:
            with open(path, "rb") as f:
                digest.update(hashlib.sha256(f.read()).digest())
        else:
            # Large media would make every publish slow; size and mtime are enough to notice a change. One rewritten
            # with the same bytes was cloned from the last version, mtime included, so it matches.
            digest.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
    return digest.hexdigest()


class Versions:
    def __init__(self, store, root):
        self.store = store
        self.root = root
        self.dir = os.path.join(os.path.dirname(os.path.abspath(store.path)), "versions")

    def source(self, slug):
        """The page's real path, or None when the live server would not serve it either."""
        root = os.path.realpath(self.root)
        if not slug or slug.startswith(".") or "/" in slug or "\\" in slug:
            return None
        real = os.path.realpath(os.path.join(root, slug))
        if real == root or not os.path.exists(real) or hidden(real, root):
            return None
        top = real[len(root) + 1:].split(os.sep)[0]
        if os.path.exists(os.path.join(root, top, OPT_OUT)) or os.path.exists(os.path.join(real, OPT_OUT)):
            return None
        return real

    def path(self, slug, n):
        return os.path.join(self.dir, slug, str(n))

    def revision(self, slug):
        source = self.source(slug)
        return revision(page_files(source, slug)) if source else None

    def publish(self, slug, label=None, expect=None):
        """Save the page as a new version unless it matches the latest one. Returns (version, created).

        With expect (a revision the caller showed), the save is refused once the page is no longer that.
        """
        source = self.source(slug)
        if source is None:
            raise StoreError("not_found", f"No page {slug} to save.", 404)
        latest = self.store.latest_version(slug)
        for _ in range(CAPTURE_TRIES):
            files = page_files(source, slug)
            if not files:
                raise StoreError("not_found", f"No page {slug} to save.", 404)
            rev = revision(files)
            if expect is not None and rev != expect:
                raise StoreError("changed", f"{slug} changed since it was shown.", 409)
            if latest and latest["revision"] == rev:
                return self._unchanged(slug, latest["n"], label)
            with self._staging(slug) as staging:
                kept, size = [], 0
                for rel, real in files:
                    dst = os.path.join(staging, rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    try:
                        capture(real, dst, latest and os.path.join(self.path(slug, latest["n"]), rel))
                    except FileNotFoundError:
                        continue  # removed mid-capture; the check below notices
                    kept.append(rel)
                    size += os.path.getsize(dst)
                # The copy is one state of the page only if nothing moved while it was taken.
                if revision(page_files(source, slug)) != rev:
                    continue
                fp = fingerprint(staging, kept)
                if latest and latest["fingerprint"] == fp:
                    self.store.set_revision(slug, latest["n"], rev)  # same bytes, new metadata
                    return self._unchanged(slug, latest["n"], label)
                row, created = self.store.add_version(slug, fp, rev, len(kept), size, label,
                                                      place=lambda n: self._place(staging, slug, n))
            if not created:
                return self._unchanged(slug, row["n"], label)
            self.prune(slug)
            return self.store.version(slug, row["n"]), True
        raise StoreError("busy", f"{slug} kept changing while it was saved; try again.", 409)

    def _unchanged(self, slug, n, label):
        if label:
            self.store.label_version(slug, n, label)
        self.prune(slug)  # also clears what a crashed publisher left, even when nothing changed
        return self.store.version(slug, n), False

    @contextlib.contextmanager
    def _staging(self, slug):
        folder = os.path.join(self.dir, slug)
        os.makedirs(folder, exist_ok=True)
        staging = os.path.join(folder, ".staging-" + uuid.uuid4().hex)
        # The lock says a live publisher owns the folder; the OS drops it when the publisher dies.
        with open(staging + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                os.mkdir(staging)
                yield staging
            finally:
                shutil.rmtree(staging, ignore_errors=True)
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(staging + ".lock")

    @staticmethod
    def _abandoned(staging):
        try:
            lock = open(staging + ".lock", "rb")
        except FileNotFoundError:
            return True  # its publisher got as far as cleaning up
        with lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True

    def _place(self, staging, slug, n):
        target = self.path(slug, n)
        # A folder without a row is left over from a crash between the move and the commit.
        shutil.rmtree(target, ignore_errors=True)
        os.rename(staging, target)

    def current(self, slug, expect=None):
        """The version that matches the live page, saving one first if the page has changed."""
        return self.publish(slug, expect=expect)[0]

    def prune(self, slug):
        folder = os.path.join(self.dir, slug)

        def remove(kept):
            # Also sweeps folders whose row is gone and staging that a dead publisher left behind.
            try:
                entries = os.listdir(folder)
            except FileNotFoundError:
                return
            for entry in entries:
                path = os.path.join(folder, entry)
                if entry.isdigit():
                    if int(entry) not in kept:
                        shutil.rmtree(path, ignore_errors=True)
                elif entry.startswith(".staging-"):
                    staging = path.removesuffix(".lock")
                    if self._abandoned(staging):
                        shutil.rmtree(staging, ignore_errors=True)
                        with contextlib.suppress(FileNotFoundError):
                            os.unlink(staging + ".lock")
        return self.store.prune_versions(slug, KEEP_RECENT, remove)
