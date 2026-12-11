"""What changed between two saved versions of a page: blocks of reader text and pictures, compared.

A block is the text of one block element (paragraph, heading, list item, cell…), found again in the
browser by its DOM path. Pictures are blocks of their own, known by a hash of their source, so a replaced
picture is a change; the browser compares the pixels. Nothing is stored: results are cached in memory.
"""
import collections
import difflib
import hashlib
import html.parser
import os
import re
import threading
import urllib.parse

BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "dt", "dd", "pre", "blockquote", "figcaption",
         "summary", "div", "section", "article", "header", "footer", "main", "aside", "details", "label", "caption",
         "figure", "nav", "form", "dialog"}
# Button words ("Copy") are controls, not content.
SKIP = {"script", "style", "svg", "button", "noscript", "template", "title", "head", "textarea", "select", "option"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "param"}
HEAD = {"h1", "h2", "h3", "h4", "h5", "h6"}
SECTION = {"h1", "h2", "summary"}
FORMAT = {"b", "i", "em", "strong", "code", "a", "sup", "sub", "small", "mark", "u", "s", "del", "ins", "abbr", "kbd",
          "q", "time"}
PAIR_RATIO = 0.5
INLINE_DATA = re.compile(r"[A-Za-z0-9+/=]{256,}")
CACHE_SIZE = 16


def src_key(src):
    return hashlib.sha1(src.encode()).hexdigest()[:16]


class Blocks(html.parser.HTMLParser):
    def __init__(self, picture=src_key):
        super().__init__(convert_charrefs=True)
        self.picture = picture
        self.stack = []  # (tag, path)
        self.counts = [0]  # element children seen at each depth
        self.skip = 0
        self.blocks = []
        self.cur = {}  # path -> index in blocks
        self.images = 0
        self.boundary = None

    def heading(self):
        return next((b["text"] for b in reversed(self.blocks) if b["tag"] in SECTION), None)

    def handle_starttag(self, tag, attrs):
        self.counts[-1] += 1
        parent = self.stack[-1][1] if self.stack else ""
        path = (parent + ">" if parent else "") + f"{tag}:nth-child({self.counts[-1]})"
        if tag == "img":  # also inside buttons, which often hold enlargeable pictures
            a = dict(attrs)
            key = self.picture(a.get("src") or "")
            self.blocks.append({"path": path, "tag": "img", "text": "\0img " + key, "alt": a.get("alt") or "",
                                "img_index": self.images, "heading": self.heading(), "context": None})
            self.images += 1
            self.cur.pop(self.block()[1], None)  # text after the picture starts a new block
        if tag in VOID:
            if tag == "br":
                self.handle_data(" ")
            return
        self.stack.append((tag, path))
        self.counts.append(0)
        if tag in SKIP:
            self.skip += 1
        self.boundary = tag

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                self.skip -= sum(t in SKIP for t, _ in self.stack[i:])
                del self.stack[i:]
                del self.counts[i + 1:]
                break
        self.boundary = tag

    def block(self):
        for tag, path in reversed(self.stack):
            if tag in BLOCK or tag == "body":
                return tag, path
        return "body", "body"

    def handle_data(self, data):
        if self.skip:
            return
        tag, path = self.block()
        if path not in self.cur:
            if not data.strip():
                return
            self.cur[path] = len(self.blocks)
            context = None
            for b in reversed(self.blocks):
                if b["tag"] in SECTION:
                    break
                if b["tag"] in HEAD:
                    context = b["text"]
                    break
            self.blocks.append({"path": path, "tag": tag, "text": "", "heading": self.heading(), "context": context})
        b = self.blocks[self.cur[path]]
        # Words that only a tag boundary kept apart stay apart ("<b>7/7</b>local").
        left, right = b["text"][-1:], data[:1]
        if self.boundary and left and right and not left.isspace() and not right.isspace() and (
                self.boundary not in FORMAT or (left.isalnum() and right.isalnum())):
            b["text"] += " "
        b["text"] += data
        self.boundary = None


def blocks(text, picture=src_key):
    """picture(src) names a picture by its content; by default its address stands in for it."""
    # Inline picture data becomes its hash: identity survives and the parser stays fast on big pages.
    text = INLINE_DATA.sub(lambda m: "H" + hashlib.sha1(m.group(0).encode()).hexdigest(), text)
    p = Blocks(picture)
    p.feed(text)
    p.close()
    out = []
    for b in p.blocks:
        if b["tag"] != "img":
            b["text"] = " ".join(b["text"].split())
        if b["text"]:
            out.append(b)
    return out, p.images


def words(a, b):
    """Word ops between two texts: [["eq"|"del"|"ins", text], ...]."""
    A, B = re.findall(r"\S+|\s+", a), re.findall(r"\S+|\s+", b)
    ops = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if op == "equal":
            ops.append(["eq", "".join(A[i1:i2])])
            continue
        if i2 > i1:
            ops.append(["del", "".join(A[i1:i2])])
        if j2 > j1:
            ops.append(["ins", "".join(B[j1:j2])])
    return ops


def pair(olds, news):
    """Pictures pair with pictures in order; text with the most alike old text, if at least half alike."""
    pairs, used = [], set()
    old_images = [k for k, o in enumerate(olds) if o["tag"] == "img"]
    for n in news:
        if n["tag"] == "img":
            k = next((k for k in old_images if k not in used), None)
            if k is not None:
                used.add(k)
            pairs.append({"old": olds[k] if k is not None else None, "new": n, "image": True})
            continue
        best, score = None, PAIR_RATIO
        for k, o in enumerate(olds):
            if k in used or o["tag"] == "img":
                continue
            r = difflib.SequenceMatcher(None, o["text"], n["text"], autojunk=False).ratio()
            if r > score:
                best, score = k, r
        if best is None:
            pairs.append({"old": None, "new": n})
        else:
            used.add(best)
            pairs.append({"old": olds[best], "new": n, "words": words(olds[best]["text"], n["text"])})
    for k, o in enumerate(olds):
        if k not in used:
            pairs.append({"old": o, "new": None, **({"image": True} if o["tag"] == "img" else {})})
    return pairs


def file_pictures(tree):
    """Pictures named by their bytes when they are files of the saved version, so a re-capture saved
    under the same name still counts as replaced."""
    real_tree = os.path.realpath(tree)

    def picture(src):
        part = urllib.parse.urlsplit(src)
        if src and not part.scheme and not part.netloc and part.path and not part.path.startswith("/"):
            path = os.path.realpath(os.path.join(real_tree, urllib.parse.unquote(part.path)))
            if path.startswith(real_tree + os.sep) and os.path.isfile(path):
                with open(path, "rb") as f:
                    return hashlib.sha1(f.read()).hexdigest()[:16]
        return src_key(src)
    return picture


def diff(old_text, new_text, old_picture=src_key, new_picture=src_key):
    (A, old_images), (B, new_images) = blocks(old_text, old_picture), blocks(new_text, new_picture)
    hunks = []
    sm = difflib.SequenceMatcher(None, [b["text"] for b in A], [b["text"] for b in B], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        olds, news = A[i1:i2], B[j1:j2]
        pairs = pair(olds, news)
        kind = ("changed" if any(p["old"] and p["new"] for p in pairs)
                else "added" if not olds else "removed" if not news else "changed")
        first = (news or olds)[0]
        hunks.append({"kind": kind, "heading": first["heading"], "context": first["context"],
                      "before": B[j1 - 1]["path"] if j1 else None, "after": B[j2]["path"] if j2 < len(B) else None,
                      "pairs": pairs})
    return {"old_blocks": len(A), "new_blocks": len(B), "hunks": hunks,
            "images": {"old": old_images, "new": new_images,
                       "changed": sum(1 for h in hunks for p in h["pairs"] if p.get("image"))}}


class Cache:
    """Recent comparisons, keyed by what was compared, so a reload or a second device costs nothing."""

    def __init__(self, size=CACHE_SIZE):
        self.size = size
        self.items = collections.OrderedDict()
        self.lock = threading.Lock()

    def get(self, key, make):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key]
        value = make()
        with self.lock:
            self.items[key] = value
            while len(self.items) > self.size:
                self.items.popitem(last=False)
        return value
