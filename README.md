# claude-pages

HTML pages published from Claude, served by GitHub Pages at
**https://kazutonishimori.github.io/claude-pages/**

Each page lives in its own folder (`<slug>/index.html` plus its assets) and is
served at `https://kazutonishimori.github.io/claude-pages/<slug>/`.

## Files

| Path | What it is |
| --- | --- |
| `claude-pages.config.json` | GitHub user, repo, branch, remote, public base URL, update-detection settings |
| `bin/publish.py` | The publisher: detects new vs. update, copies assets, commits, pushes, prints the URL |
| `skills/publish/SKILL.md` | The `/publish` shortcut for Claude (setup.sh links it to `~/.claude/skills/publish`) |
| `manifest.json` | Record of every published page (title, versions, source paths/ids, files, hash) |
| `index.html` | Auto-generated list of all pages |
| `setup.sh` | One-time setup (git init, push, enable Pages, install the shortcut) |

## Use

In Claude Code: `/publish` (or "publish this page"). Claude runs the script and
replies with the public URL.

By hand:

```bash
python3 ~/code/claude-pages/bin/publish.py path/to/page.html            # auto new/update
python3 ~/code/claude-pages/bin/publish.py page.html --dry-run          # show the decision only
python3 ~/code/claude-pages/bin/publish.py page.html --name "Trip plan" # name a new page
python3 ~/code/claude-pages/bin/publish.py page.html --slug trip-plan   # update a given page
python3 ~/code/claude-pages/bin/publish.py page.html --force-new        # always a new folder
python3 ~/code/claude-pages/bin/publish.py page.html --asset data/      # include extra files
python3 ~/code/claude-pages/bin/publish.py page.html --wait 120         # wait until it's live
```

## New page or update?

Checked in order; first match wins:

1. `--slug` names an existing folder
2. the page has `<meta name="claude-pages-slug">` (added to every published copy)
3. same `--source-id` as an earlier publish
4. same source file path as an earlier publish
5. same `<title>` (turn off with `update_detection.match_on_title: false`)
6. visible text ≥ `update_detection.similarity_threshold` (default 0.6) similar to a published page

Otherwise a new folder is created from `--name` or the page `<title>`.

Everything in this repo is public. Don't publish secrets.
