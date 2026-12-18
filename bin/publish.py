#!/usr/bin/env python3
"""
publish.py: publish an HTML page (and the local assets it references) to the
claude-pages GitHub Pages repo, then commit, push and print the public URL.

Usage:
    publish.py PAGE.html [--name NAME] [--slug SLUG] [--source-id ID]
                         [--asset PATH ...] [--message MSG]
                         [--force-new] [--dry-run] [--no-push] [--wait SECONDS]

Decides whether PAGE.html is a new page or an updated version of one already
published, in this order:
  1. --slug given and that folder exists          -> update it
  2. <meta name="claude-pages-slug"> in the page  -> update that page
  3. --source-id seen before (Claude session/project id)
  4. same source file path published before
  5. same <title> as a published page (config: match_on_title)
  6. text similarity >= config similarity_threshold with a published page
  otherwise                                       -> new folder

Prints one JSON object on stdout; the "url" field is the public URL.
Works with Python 3.8+ and only the standard library.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import hashlib
import html as _html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_NAME = "claude-pages.config.json"
MANIFEST_NAME = "manifest.json"
SLUG_META = "claude-pages-slug"

DEFAULT_CONFIG = {
    "branch": "main",
    "update_detection": {"similarity_threshold": 0.6, "match_on_title": True},
    "push": True,
    "wait_for_live_seconds": 0,
    "reserved_names": ["bin", "skills", ".claude", ".git", ".github", "assets"],
}

GENERIC_TITLES = {"", "document", "untitled", "index", "page", "home", "artifact",
                  "claude artifact", "new tab"}


# ----------------------------------------------------------------- helpers

def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def fail(msg: str, code: int = 1, **extra) -> None:
    out = {"status": "error", "error": msg}
    out.update(extra)
    print(json.dumps(out, indent=2))
    log("publish: " + msg)
    sys.exit(code)


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def load_config() -> dict:
    path = Path(os.environ.get("CLAUDE_PAGES_CONFIG", REPO_ROOT / CONFIG_NAME))
    if not path.exists():
        fail("config not found: %s" % path)
    cfg = dict(DEFAULT_CONFIG)
    user = json.loads(path.read_text())
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            merged = dict(cfg[k])
            merged.update(v)
            cfg[k] = merged
        else:
            cfg[k] = v
    if not cfg.get("base_url"):
        cfg["base_url"] = "https://%s.github.io/%s" % (cfg["github_user"], cfg["repo"])
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    return cfg


def load_manifest() -> dict:
    p = REPO_ROOT / MANIFEST_NAME
    if p.exists():
        return json.loads(p.read_text())
    return {"pages": {}}


def save_manifest(m: dict) -> None:
    (REPO_ROOT / MANIFEST_NAME).write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:60].strip("-") or "page"


def extract_title(html_text: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.I | re.S)
    if not m:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", html_text, re.I | re.S)
    if not m:
        return ""
    t = re.sub(r"<[^>]+>", "", m.group(1))
    return re.sub(r"\s+", " ", _html.unescape(t)).strip()


def extract_slug_meta(html_text: str) -> str | None:
    for m in re.finditer(r"<meta\b[^>]*>", html_text, re.I):
        tag = m.group(0)
        if re.search(r"""name\s*=\s*["']%s["']""" % SLUG_META, tag, re.I):
            c = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.I)
            if c:
                return c.group(1).strip()
    return None


def set_slug_meta(html_text: str, slug: str) -> str:
    return set_meta(html_text, SLUG_META, slug)


def set_meta(html_text: str, name: str, value: str) -> str:
    tag = '<meta name="%s" content="%s">' % (name, value)
    pat = re.compile(r"""<meta\b[^>]*name\s*=\s*["']%s["'][^>]*>""" % re.escape(name), re.I)
    if pat.search(html_text):
        return pat.sub(tag, html_text, count=1)
    m = re.search(r"<head\b[^>]*>", html_text, re.I)
    if m:
        return html_text[: m.end()] + "\n" + tag + html_text[m.end():]
    return tag + "\n" + html_text


def visible_text(html_text: str) -> str:
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", html_text, flags=re.I | re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", _html.unescape(t)).strip().lower()


def similarity(a: str, b: str) -> float:
    wa, wb = a.split()[:4000], b.split()[:4000]
    if not wa or not wb:
        return 0.0
    sm = difflib.SequenceMatcher(None, wa, wb, autojunk=False)
    if sm.real_quick_ratio() < 0.3 or sm.quick_ratio() < 0.3:
        return sm.quick_ratio() * 0.5
    return sm.ratio()


# ----------------------------------------------------------- asset discovery

REF_ATTR_RE = re.compile(
    r"""\b(?:src|href|poster|data-src|data-href|xlink:href)\s*=\s*(["'])(.*?)\1""", re.I | re.S)
SRCSET_RE = re.compile(r"""\b(?:srcset|data-srcset)\s*=\s*(["'])(.*?)\1""", re.I | re.S)
CSS_URL_RE = re.compile(r"""url\(\s*(["']?)([^"')]+)\1\s*\)""", re.I)
CSS_IMPORT_RE = re.compile(r"""@import\s+(["'])(.*?)\1""", re.I)
JS_IMPORT_RE = re.compile(
    r"""(?:\bimport\s*(?:[^'"]*?\bfrom\s*)?|\bimport\s*\(\s*|\bfetch\s*\(\s*)(["'])(\.{1,2}/[^"']+)\1""")


def is_local_ref(ref: str) -> bool:
    ref = ref.strip()
    if not ref or ref.startswith(("#", "/", "\\", "{{", "${")):
        return False
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", ref):  # http:, data:, mailto:, javascript:
        return False
    return True


def clean_ref(ref: str) -> str:
    ref = ref.strip().split("#", 1)[0].split("?", 1)[0]
    try:
        from urllib.parse import unquote
        ref = unquote(ref)
    except Exception:
        pass
    return ref


def refs_in_text(text: str, kind: str) -> list:
    refs = []
    if kind == "html":
        refs += [m.group(2) for m in REF_ATTR_RE.finditer(text)]
        for m in SRCSET_RE.finditer(text):
            for part in m.group(2).split(","):
                part = part.strip()
                if part:
                    refs.append(part.split()[0])
        refs += [m.group(2) for m in CSS_URL_RE.finditer(text)]
        refs += [m.group(2) for m in JS_IMPORT_RE.finditer(text)]
    elif kind == "css":
        refs += [m.group(2) for m in CSS_URL_RE.finditer(text)]
        refs += [m.group(2) for m in CSS_IMPORT_RE.finditer(text)]
    elif kind == "js":
        refs += [m.group(2) for m in JS_IMPORT_RE.finditer(text)]
    return refs


def discover_assets(html_path: Path, html_text: str) -> dict:
    """Return {original_ref_string: absolute Path} for local files the page uses,
    following references inside local CSS and JS files too."""
    found = {}
    queue = [(html_path, html_text, "html")]
    seen = {html_path.resolve()}
    while queue:
        base_file, text, kind = queue.pop()
        for raw in refs_in_text(text, kind):
            if not is_local_ref(raw):
                continue
            rel = clean_ref(raw)
            if not rel:
                continue
            target = (base_file.parent / rel).resolve()
            if not target.is_file() or target in seen:
                continue
            seen.add(target)
            if base_file == html_path:
                found[raw] = target
            else:
                found.setdefault("__nested__:" + str(target), target)
            ext = target.suffix.lower()
            if ext in (".css", ".js", ".mjs") and target.stat().st_size < 5_000_000:
                try:
                    queue.append((target, target.read_text(errors="replace"),
                                  "css" if ext == ".css" else "js"))
                except Exception:
                    pass
    return found


def plan_files(html_path: Path, html_text: str, extra_assets: list) -> tuple:
    """Work out every file to write into the page folder.
    Returns (html_text_rewritten, {relative_dest: source Path})."""
    root = html_path.parent.resolve()
    files = {}
    rewrites = {}
    used_ext_names = set()

    def dest_for(src: Path) -> str:
        try:
            return src.relative_to(root).as_posix()
        except ValueError:
            # outside the page's folder: put it under _ext/ and rewrite the ref
            name = src.name
            n = 2
            while name in used_ext_names:
                name = "%s-%d%s" % (src.stem, n, src.suffix)
                n += 1
            used_ext_names.add(name)
            return "_ext/" + name

    for raw, src in discover_assets(html_path, html_text).items():
        dest = dest_for(src)
        files[dest] = src
        if dest.startswith("_ext/") and not raw.startswith("__nested__:"):
            rewrites[raw] = dest

    for a in extra_assets:
        p = Path(a).expanduser().resolve()
        if p.is_dir():
            for f in p.rglob("*"):
                if f.is_file() and ".git" not in f.parts and f.name != ".DS_Store":
                    try:
                        files[f.relative_to(root).as_posix()] = f
                    except ValueError:
                        files[(Path(p.name) / f.relative_to(p)).as_posix()] = f
        elif p.is_file():
            files[dest_for(p)] = p
        else:
            log("warning: asset not found, skipped: %s" % a)

    for raw, dest in rewrites.items():
        html_text = re.sub(r"""(["'(])%s(["')\s,])""" % re.escape(raw),
                           lambda m: m.group(1) + dest + m.group(2), html_text)

    # never let an asset overwrite the page itself
    files.pop("index.html", None)
    return html_text, files


# -------------------------------------------------------------- detection

def detect(cfg: dict, manifest: dict, html_text: str, src_path: Path, args) -> tuple:
    """Return (slug or None, reason)."""
    pages = manifest.get("pages", {})
    if args.force_new:
        return None, "forced new page (--force-new)"
    if args.slug:
        s = slugify(args.slug)
        if s in pages or (REPO_ROOT / s).is_dir():
            return s, "slug given (--slug %s)" % s
        return None, "slug given but not yet published; creating it"

    meta = extract_slug_meta(html_text)
    if meta and meta in pages:
        return meta, "page carries <meta name=%s content=%s>" % (SLUG_META, meta)

    if args.source_id:
        for s, e in pages.items():
            if args.source_id in e.get("source_ids", []):
                return s, "same source id (%s)" % args.source_id

    sp = str(src_path.resolve())
    for s, e in pages.items():
        if sp in e.get("source_paths", []):
            return s, "same source file published before (%s)" % sp

    title = extract_title(html_text)
    if cfg["update_detection"].get("match_on_title") and title.lower() not in GENERIC_TITLES:
        for s, e in pages.items():
            if e.get("title", "").strip().lower() == title.lower():
                return s, "same page title (%r)" % title

    threshold = float(cfg["update_detection"].get("similarity_threshold", 0.6))
    if threshold < 1:
        mine = visible_text(html_text)
        best, best_score = None, 0.0
        for s in pages:
            idx = REPO_ROOT / s / "index.html"
            if not idx.exists():
                continue
            score = similarity(mine, visible_text(idx.read_text(errors="replace")))
            if score > best_score:
                best, best_score = s, score
        if best and best_score >= threshold:
            return best, "content %.0f%% similar to %s" % (best_score * 100, best)

    return None, "no matching published page"


def new_slug(cfg: dict, manifest: dict, html_text: str, src_path: Path, args) -> str:
    base = slugify(args.slug or args.name or extract_title(html_text)
                   or (src_path.stem if src_path.stem.lower() != "index" else src_path.parent.name))
    reserved = set(cfg.get("reserved_names", []))
    slug, n = base, 2
    while slug in reserved or slug in manifest["pages"] or (REPO_ROOT / slug).exists():
        slug = "%s-%d" % (base, n)
        n += 1
    return slug


# -------------------------------------------------------------------- git

def git(*a, check=True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(REPO_ROOT)] + list(a),
                       capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError("git %s failed:\n%s%s" % (" ".join(a), r.stdout, r.stderr))
    return r


def git_publish(cfg: dict, paths: list, message: str, push: bool) -> dict:
    git("add", "-A", "--", *paths)
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return {"committed": False, "pushed": False}
    git("commit", "-q", "-m", message)
    commit = git("rev-parse", "--short", "HEAD").stdout.strip()
    pushed = False
    if push:
        branch = cfg["branch"]
        if git("ls-remote", "--exit-code", "--heads", "origin", branch, check=False).returncode == 0:
            git("pull", "-q", "--rebase", "--autostash", "origin", branch)
        git("push", "-q", "-u", "origin", branch)
        pushed = True
    return {"committed": True, "pushed": pushed, "commit": commit}


def wait_live(url: str, marker: str, seconds: int) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=10) as r:
                if marker in r.read().decode("utf-8", "replace"):
                    return True
        except Exception:
            pass
        time.sleep(5)
    return False


# ------------------------------------------------------------- site index

def write_site_index(cfg: dict, manifest: dict) -> None:
    rows = []
    items = sorted(manifest["pages"].items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)
    for slug, e in items:
        rows.append(
            '<li><a href="./%s/">%s</a><span>%s &middot; v%d</span></li>' % (
                _html.escape(slug), _html.escape(e.get("title") or slug),
                _html.escape(e.get("updated", "")[:10]), e.get("versions", 1)))
    page = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Claude pages</title>
<style>
body{font:16px/1.5 system-ui,-apple-system,sans-serif;max-width:720px;margin:48px auto;padding:0 20px;color:#1f1f1f}
h1{font-size:22px;margin-bottom:24px}ul{list-style:none;padding:0}
li{display:flex;justify-content:space-between;gap:16px;padding:10px 0;border-bottom:1px solid #eee}
a{color:#1a56db;text-decoration:none}a:hover{text-decoration:underline}span{color:#777;font-size:14px;white-space:nowrap}
@media (prefers-color-scheme:dark){body{background:#151515;color:#e8e8e8}li{border-color:#2a2a2a}a{color:#8ab4ff}}
</style></head><body>
<h1>Claude pages</h1>
<ul>
%s
</ul>
</body></html>
""" % "\n".join(rows)
    (REPO_ROOT / "index.html").write_text(page)


# ------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description="Publish an HTML page to GitHub Pages.")
    ap.add_argument("html", help="path to the HTML file to publish")
    ap.add_argument("--name", help="human name for a new page (used for its folder)")
    ap.add_argument("--slug", help="publish to this folder (update it if it exists)")
    ap.add_argument("--source-id", help="stable id of the Claude session/project/artifact")
    ap.add_argument("--asset", action="append", default=[],
                    help="extra file or folder to include (repeatable)")
    ap.add_argument("--message", help="commit message")
    ap.add_argument("--force-new", action="store_true", help="always create a new page")
    ap.add_argument("--dry-run", action="store_true", help="only report what would happen")
    ap.add_argument("--no-push", action="store_true", help="commit but do not push")
    ap.add_argument("--wait", type=int, default=None,
                    help="seconds to wait for the page to go live (default from config)")
    args = ap.parse_args()

    cfg = load_config()
    src = Path(args.html).expanduser()
    if not src.is_file():
        fail("HTML file not found: %s" % src)
    if not (REPO_ROOT / ".git").exists():
        fail("%s is not a git repo; run setup.sh first" % REPO_ROOT)

    html_text = src.read_text(errors="replace")
    manifest = load_manifest()
    manifest.setdefault("pages", {})

    slug, reason = detect(cfg, manifest, html_text, src, args)
    action = "update" if slug else "new"
    if not slug:
        slug = new_slug(cfg, manifest, html_text, src, args)
    url = "%s/%s/" % (cfg["base_url"], slug)

    out_html, files = plan_files(src, html_text, args.asset)
    out_html = set_slug_meta(out_html, slug)
    # drop a version marker carried over from an earlier published copy
    out_html = re.sub(r"""\n?<meta\b[^>]*name\s*=\s*["']claude-pages-version["'][^>]*>""",
                      "", out_html, flags=re.I)

    if args.dry_run:
        print(json.dumps({"status": "dry-run", "action": action, "slug": slug, "url": url,
                          "reason": reason, "assets": sorted(files)}, indent=2))
        return

    dest = REPO_ROOT / slug
    entry = manifest["pages"].get(slug, {})
    old_files = set(entry.get("files", []))
    new_files = set(files) | {"index.html"}

    # content fingerprint of the whole page (html + every asset)
    h = hashlib.sha256(out_html.encode("utf-8"))
    for rel in sorted(files):
        h.update(rel.encode())
        h.update(files[rel].read_bytes())
    fingerprint = h.hexdigest()

    if action == "update" and entry.get("sha256") == fingerprint and dest.joinpath("index.html").exists():
        print(json.dumps({"status": "ok", "action": "unchanged", "slug": slug, "url": url,
                          "reason": reason + "; content identical, nothing to publish"}, indent=2))
        log(url)
        return

    out_html = set_meta(out_html, "claude-pages-version", fingerprint[:12])

    dest.mkdir(parents=True, exist_ok=True)
    for rel in old_files - new_files:  # drop assets the new version no longer uses
        p = dest / rel
        if p.is_file():
            p.unlink()
            parent = p.parent
            while parent != dest and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
    (dest / "index.html").write_text(out_html)
    for rel, s in files.items():
        t = dest / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, t)

    ts = now_iso()
    entry.setdefault("created", ts)
    entry["updated"] = ts
    entry["title"] = extract_title(out_html) or entry.get("title") or slug
    entry["versions"] = entry.get("versions", 0) + 1
    entry["files"] = sorted(new_files)
    entry["sha256"] = fingerprint
    sp = str(src.resolve())
    entry["source_paths"] = sorted(set(entry.get("source_paths", [])) | {sp})
    if args.source_id:
        entry["source_ids"] = sorted(set(entry.get("source_ids", [])) | {args.source_id})
    manifest["pages"][slug] = entry
    save_manifest(manifest)
    write_site_index(cfg, manifest)

    msg = args.message or "%s: %s (v%d)" % ("Add" if action == "new" else "Update",
                                            slug, entry["versions"])
    push = cfg.get("push", True) and not args.no_push
    try:
        g = git_publish(cfg, [slug, MANIFEST_NAME, "index.html"], msg, push)
    except RuntimeError as e:
        fail(str(e), action=action, slug=slug, url=url)

    wait = cfg.get("wait_for_live_seconds", 0) if args.wait is None else args.wait
    live = None
    if push and wait and g.get("pushed"):
        log("waiting up to %ds for GitHub Pages to serve the new version..." % wait)
        live = wait_live(url, fingerprint[:12], wait)

    result = {"status": "ok", "action": action, "slug": slug, "url": url, "reason": reason,
              "version": entry["versions"], "files": entry["files"]}
    result.update(g)
    if live is not None:
        result["live"] = live
    print(json.dumps(result, indent=2))
    log(url)


if __name__ == "__main__":
    main()
