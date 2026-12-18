---
name: publish
description: Publish an HTML page Claude made (plus its images, CSS, JS and data files) to the user's public GitHub Pages site and return its URL. Use when the user says "publish", "/publish", "put this online", or asks for a public link to an HTML page or artifact.
argument-hint: "[path/to/page.html] [--name NAME | --slug SLUG | --new]"
allowed-tools: Bash(python3 ~/code/claude-pages/bin/publish.py:*), Bash(python3 *publish.py*), Read, Write
---

# Publish to GitHub Pages

Publishes one HTML page and its local assets into the `claude-pages` git repo,
in its own folder, then commits, pushes and returns the public URL.

- Repo: `~/code/claude-pages` (GitHub `kazutonishimori/claude-pages`, Pages from `main` /)
- Config: `~/code/claude-pages/claude-pages.config.json`
- Script: `~/code/claude-pages/bin/publish.py` (Python 3.8+, stdlib only)
- Public URL of a page: `https://kazutonishimori.github.io/claude-pages/<folder>/`

## Steps

1. **Find the page.** Use, in this order: a path in `$ARGUMENTS`; the HTML file
   the user names; the HTML file you most recently created or edited in this
   session. If the page exists only in the conversation or as a claude.ai
   artifact, first save it (and any assets it needs) to a working folder as
   `index.html`, keeping relative asset paths intact. If it's unclear which page
   is meant, ask once.

2. **Check new vs. update** (dry run, writes nothing):

   ```bash
   python3 ~/code/claude-pages/bin/publish.py PAGE.html --dry-run [options]
   ```

   The JSON tells you `action` (`new` or `update`), the target `slug`, the
   `reason`, and the `assets` it found. The script decides like this:
   `--slug` given → page carries `<meta name="claude-pages-slug">` from an earlier
   publish → same `--source-id` → same source file path → same `<title>` →
   ≥60% text similarity → otherwise new.

   Options to pass when they apply:
   - `--source-id ID`: a stable id for where the page came from (a claude.ai
     artifact URL or slug, or a Claude project or session id). Pass the same id
     every time you republish that page.
   - `--name "Readable name"`: folder name for a new page (default: its `<title>`).
   - `--slug existing-folder`: the user named the page to update.
   - `--force-new`: the user wants a separate page even though it looks like an update.
   - `--asset PATH`: any file or folder the page loads that the script can't see
     (for example a URL built in JS at runtime). Relative `src`/`href`/`srcset`,
     CSS `url()`/`@import`, and relative JS `import`/`fetch("./…")` are found
     automatically.

   If the dry run picked `update` only because of title or similarity, and the user's
   words suggest a different page, rerun with `--force-new` (or the right
   `--slug`). Otherwise go straight on.

3. **Publish** (same command without `--dry-run`). It copies the page to
   `<slug>/index.html` along with its assets, removes assets an update no longer
   uses, updates `manifest.json` and the site index, commits, pulls with rebase,
   and pushes.

4. **Reply with the URL** from the JSON `url` field, plus one line: new page or
   updated version (and `version` number). GitHub Pages usually takes about a
   minute to serve a push. If the user wants confirmation it is live, rerun the
   publish with `--wait 120`, or check the URL yourself.

## Output

stdout is one JSON object, for example:

```json
{"status": "ok", "action": "update", "slug": "solar-system", "version": 3,
 "url": "https://kazutonishimori.github.io/claude-pages/solar-system/",
 "reason": "same source file published before (...)", "committed": true, "pushed": true}
```

`action: "unchanged"` means the content was identical, so nothing was pushed; the URL
is still valid.

## Errors

- `status: "error"` from git push: the machine running this has no push access
  to `git@github.com-kazutonishimori:…`. Say so and give the user the command to
  run in Terminal on their Mac: `cd ~/code/claude-pages && git push`. The commit is
  already made locally.
- `not a git repo; run setup.sh first`: tell the user to run
  `~/code/claude-pages/setup.sh` once.
- Never put secrets in a published page: everything in the repo is public.
