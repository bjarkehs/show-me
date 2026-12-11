"""Skills in the user's own comments: the request saved with a comment, and the skills installed here.

A comment asks for skills only when the composer marked it. Version 2 (PICKED) lists each skill the user
picked as an inline token, with where its `$name` sits in the saved text; nothing else in the text, pasted
or typed, is ever read as a request. Version 1 (INFERRED) came from an earlier composer that read `$name`
out of the text with the parser below (cases in skill_mentions_cases.json); it is kept so those comments
and their retries still read the same. Agent text, quotes and DECIDE answers are never marked.
"""
import json
import os
import re
import stat
import time

INFERRED = 1
PICKED = 2
MAX_SKILLS = 3  # version 1 only
MAX_NAME = 64
_PART = r"[a-z][a-z0-9_-]*"
NAME = re.compile(rf"{_PART}(?::{_PART})?")
_WS = " \t\n\r\f\v   "
_TAIL = ".,;:!?)"
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_MASK = "\0"


def is_name(name):
    """Whether a comment can ask for this skill by name."""
    return bool(NAME.fullmatch(name)) and len(name) <= MAX_NAME


def _mask(text):
    """The text with code fences and code spans blanked out, keeping every other offset where it was."""
    lines, out, fence = text.split("\n"), [], None
    for line in lines:
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip(_WS):
                fence = None
            out.append(_MASK * len(line))
        elif m and not (m.group(1)[0] == "`" and "`" in line[m.end():]):
            fence = m.group(1)
            out.append(_MASK * len(line))
        else:
            out.append(line)
    s = list("\n".join(out))
    i = 0
    while i < len(s):
        if s[i] != "`":
            i += 1
            continue
        start = i
        while i < len(s) and s[i] == "`":
            i += 1
        if _escaped(s, start):
            i = start + 1  # an escaped backtick is literal; any run after it may still open a span
            continue
        n, j = i - start, i
        while j < len(s):
            if s[j] != "`":
                j += 1
                continue
            k = j
            while k < len(s) and s[k] == "`":
                k += 1
            if k - j == n:
                s[start:k] = _MASK * (k - start)
                i = k
                break
            j = k
    return "".join(_mask_quotes(s))


# Quoted text is someone else's words. An opening quote follows a space or bracket and a closing one is
# followed by one or by punctuation, so apostrophes (don't, users') never pair up.
_QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’"}
_OPEN_AFTER = _WS + "(["
_CLOSE_BEFORE = _WS + _TAIL + "]"


def _mask_quotes(s):
    i = 0
    while i < len(s):
        close = _QUOTES.get(s[i])
        if close is None or i and s[i - 1] not in _OPEN_AFTER or i + 1 >= len(s) or s[i + 1] in _WS:
            i += 1
            continue
        j = i + 1
        while j < len(s) and not (s[j] == "\n" and j + 1 < len(s) and s[j + 1] == "\n"):  # within a paragraph
            if s[j] == close and s[j - 1] not in _WS and (j + 1 == len(s) or s[j + 1] in _CLOSE_BEFORE):
                s[i:j + 1] = _MASK * (j + 1 - i)
                i = j
                break
            j += 1
        i += 1
    return s


def _escaped(s, i):
    n = 0
    while i - n - 1 >= 0 and s[i - n - 1] == "\\":
        n += 1
    return n % 2 == 1


def mentions(text):
    """Every skill named in the text, in order and without repeats; select() applies the cap."""
    s, found, i = _mask(text or ""), [], 0
    while True:
        i = s.find("$", i)
        if i < 0:
            return found
        at, i = i, i + 1
        if _escaped(s, at):
            continue
        before = at
        while before > 0 and s[before - 1] == "\\":
            before -= 1
        if before > 0 and s[before - 1] not in _WS and s[before - 1] != "(":
            continue
        m = NAME.match(s, at + 1)
        if not m:
            continue
        end = m.end()
        while end < len(s) and s[end] in _TAIL:
            end += 1
        # The whole token must be a name: `$object.field` or `$plug:Skill` is never cut down to one.
        if end < len(s) and s[end] not in _WS or len(m.group()) > MAX_NAME:
            continue
        if m.group() not in found:
            found.append(m.group())


def select(names, excluded=()):
    return [n for n in names if n not in excluded][:MAX_SKILLS]


def request(text, excluded=()):
    """What a composer-marked comment saves: the syntax version, the skills it asks for, and the names
    the user said are not skills. Exclusions only count for names the text actually mentions."""
    names = mentions(text)
    excluded = [n for n in names if n in set(excluded or ())]
    meta = {"v": INFERRED, "names": select(names, excluded)}
    if excluded:
        meta["not"] = excluded
    return meta


def picked(text, tokens):
    """The version 2 request for this text: each token is {at, name}, `at` counting code points to the
    `$name` it stands for. Raises ValueError unless every token is exactly there, in order, apart."""
    if not isinstance(tokens, list):
        raise ValueError("tokens must be a list")
    clean, end = [], 0
    for t in tokens:
        at, name = (t.get("at"), t.get("name")) if isinstance(t, dict) else (None, None)
        if not (isinstance(at, int) and not isinstance(at, bool) and isinstance(name, str)
                and is_name(name)):
            raise ValueError("each token needs an offset and a skill name")
        if at < end or text[at:at + len(name) + 1] != "$" + name:
            raise ValueError("a token does not match the text")
        end = at + len(name) + 1
        clean.append({"at": at, "name": name})
    return {"v": PICKED, "tokens": clean}


def saved(text, mark):
    """What a composer-marked comment stores, from the composer's mark: {v: 2, tokens} or {v: 1, not}."""
    if isinstance(mark, dict) and mark.get("v") == PICKED:
        return picked(text, mark.get("tokens"))
    if isinstance(mark, dict) and mark.get("v") == INFERRED and isinstance(mark.get("not", []), list):
        return request(text, [n for n in mark.get("not", []) if isinstance(n, str)][:50])
    raise ValueError("unknown skill mark")


def tokens(text, saved_request):
    """A version 2 request's tokens, checked against the text; [] for anything else."""
    try:
        return picked(text, saved_request.get("tokens"))["tokens"] if saved_request.get("v") == PICKED else []
    except (ValueError, AttributeError):
        return []


def check(text, saved):
    """The saved request read against the message it was saved with: (names, problem). Anything that
    does not match exactly yields no names, so a reader never acts on a request it cannot confirm."""
    if isinstance(saved, dict) and saved.get("v") == PICKED:
        try:
            found = picked(text, saved.get("tokens"))["tokens"]
        except ValueError:
            return [], "The skills saved with this comment do not match its text."
        return list(dict.fromkeys(t["name"] for t in found)), None
    names, excluded = (saved.get("names"), saved.get("not", [])) if isinstance(saved, dict) else (None, None)
    valid = lambda v, cap: isinstance(v, list) and len(v) <= cap and all(
        isinstance(n, str) and NAME.fullmatch(n) for n in v)
    if not isinstance(saved, dict) or saved.get("v") != INFERRED or not valid(names, MAX_SKILLS) or not valid(excluded, 50):
        return [], "The skills saved with this comment are unreadable."
    if names != select(mentions(text), excluded):
        return [], "The skills saved with this comment do not match its text."
    return names, None


def _read(path, limit=-1):
    """The text of a regular file, or None. Opening never waits, so a FIFO or device is turned down
    instead of hanging the catalogue."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except (OSError, ValueError):
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, encoding="utf-8", errors="replace", closefd=False) as f:
            return f.read(limit)
    except OSError:
        return None
    finally:
        os.close(fd)


def _json(path):
    """A JSON object from a regular file, or None."""
    try:
        value = json.loads(_read(path) or "")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _about(path):
    """name and description from a SKILL.md's front matter, enough for a picker row."""
    head = _read(path, 8192)
    if head is None:
        return None, ""
    m = re.match(r"---\s*\n(.*?)\n---", head, re.S)
    if not m:
        return None, ""
    name, about, lines = None, "", m.group(1).split("\n")
    for i, line in enumerate(lines):
        if line.startswith("name:"):
            name = line[5:].strip().strip("\"'")
        elif line.startswith("description:"):
            value = line[12:].strip()
            if value[:1] in ("|", ">"):
                block = []
                for more in lines[i + 1:]:
                    if more and not more[0].isspace():
                        break
                    block.append(more.strip())
                value = " ".join(x for x in block if x)
            about = value.strip("\"'")
    return name, " ".join(about.split())[:160]


def _children(folder):
    try:
        return [os.path.join(folder, e) for e in sorted(os.listdir(folder)) if not e.startswith(".")]
    except OSError:
        return []


def _inside(root, path):
    """Whether path, once symlinks are followed, is root or below it."""
    root, path = os.path.realpath(root), os.path.realpath(path)
    return path == root or path.startswith(root + os.sep)


def _plugin_skills(root):
    """Skill folders of a Claude plugin installed at root: those its manifest lists, or else those in skills/."""
    listed = (_json(os.path.join(root, ".claude-plugin", "plugin.json")) or {}).get("skills")
    listed = [listed] if isinstance(listed, str) else listed if isinstance(listed, list) else None
    # Nothing outside the plugin is read, whatever its manifest says.
    folders = [os.path.normpath(os.path.join(root, e)) for e in listed or ["skills"] if isinstance(e, str) and "\0" not in e]
    for folder in [f for f in folders if _inside(root, f)]:
        for skill in [folder] if os.path.isfile(os.path.join(folder, "SKILL.md")) else _children(folder):
            # A skill folder, or its SKILL.md, can still be a link out of the plugin.
            if _inside(root, skill) and _inside(root, os.path.join(skill, "SKILL.md")):
                yield skill


def _claude_plugins(home):
    """(install root, skill prefix) for each Claude plugin that is installed and enabled."""
    installed = (_json(os.path.join(home, ".claude", "plugins", "installed_plugins.json")) or {}).get("plugins")
    enabled = (_json(os.path.join(home, ".claude", "settings.json")) or {}).get("enabledPlugins")
    if not isinstance(installed, dict) or not isinstance(enabled, dict):
        return
    for key, installs in installed.items():
        if enabled.get(key) is not True or not isinstance(installs, list) or not installs:
            continue
        path = installs[-1].get("installPath") if isinstance(installs[-1], dict) else None
        if isinstance(path, str):
            yield path, key.partition("@")[0] + ":"


def _skill_folders(home):
    """(skill folder, provider, plugin prefix) for the places agents here load skills from. Codex plugins are
    left out: what Codex loads from them depends on its account, and a name not listed can be picked as typed."""
    for folder, provider in ((os.path.join(home, ".claude", "skills"), "claude"),
                             (os.path.join(home, ".agents", "skills"), "codex"),
                             (os.path.join(home, ".codex", "skills"), "codex"),
                             (os.path.join(home, ".codex", "skills", ".system"), "codex")):
        for skill in _children(folder):
            yield skill, provider, ""
    for root, prefix in _claude_plugins(home):
        for skill in _plugin_skills(root):
            yield skill, "claude", prefix


def catalogue(home):
    """Skills installed on this machine: {name: {"providers": [...], "about": "..."}}.

    Best effort: a repo's own skills and anything else an agent finds at run time are invisible here,
    which is why a name missing from it never blocks a comment.
    """
    found = {}
    for folder, provider, prefix in _skill_folders(home):
        path = os.path.join(folder, "SKILL.md")
        if os.path.isfile(path):
            name, about = _about(path)
            name = prefix + (name or os.path.basename(folder))
            # A plugin's prefix can take a name that fits on its own past what a comment can ask for.
            if not is_name(name):
                continue
            skill = found.setdefault(name, {"providers": [], "about": about})
            if provider not in skill["providers"]:
                skill["providers"].append(provider)
            skill["about"] = skill["about"] or about
    return found


class Catalogue:
    """catalogue(home), rescanned at most every `ttl` seconds."""

    def __init__(self, home, ttl=30):
        self.home, self.ttl, self.at, self.skills = home, ttl, None, {}

    def get(self):
        now = time.monotonic()
        if self.at is None or now - self.at > self.ttl:
            self.skills, self.at = catalogue(self.home), now
        return self.skills
