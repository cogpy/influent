#!/usr/bin/env python3
"""
Add or extend the withdrawn-claims banner at the top of files that still carry a withdrawn claim

Key features:
- Scans a repository (default: this one) with the rules of check_withdrawn_claims.py
- Markdown, text, Scheme and YAML files get a banner naming each claim found and its correction
  (the register's "banner" text); an existing banner is extended, never duplicated
- JSON and other formats that cannot carry a banner are listed, not edited
- --refresh ID [ID ...] (or --refresh all): rewrite an existing banner's line for a claim whose
  banner text the register has since changed; only that line changes. Paths on allow_paths are left alone
- Dry run by default; --apply writes
"""
import argparse
import collections
import datetime
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_withdrawn_claims as C  # noqa: E402

MARK = "<!-- withdrawn-claims-banner -->"
REG = "docs/strategic/WITHDRAWN_CLAIMS_REGISTER.json"
PREFIX = {".md": "> ", ".txt": "# ", ".scm": ";; ", ".yml": "# ", ".yaml": "# "}


def style(path):
    p = PREFIX[path.suffix.lower()]
    marker = MARK if p == "> " else p + "withdrawn-claims-banner"
    return p, marker


def update(path, ids, claims, today, write):
    """Return the claim ids this file's banner lacks; add them when write is set."""
    by = {c["id"]: c for c in claims}
    p, marker = style(path)
    with open(path, encoding="utf-8", newline="") as f:  # keep CRLF files CRLF
        text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    bullet = lambda i: f"{p}- corrected (`{i}`): {by[i]['banner']}"  # noqa: E731
    if marker in lines:
        k = lines.index(marker)
        end = k + 1
        while end < len(lines) and lines[end].startswith(p):
            end += 1
        have = "\n".join(lines[k:end])
        new = [i for i in ids if f"(`{i}`)" not in have]
        if new and write:
            lines[end - 1:end - 1] = [bullet(i) for i in new]  # keep the footer last
    else:
        new = list(ids)
        if write:
            start = 0
            if p == "> " and lines and lines[0].strip() == "---":  # YAML front matter stays first
                try:
                    start = lines.index("---", 1) + 1
                except ValueError:
                    start = 0
            block = [marker, f"{p}⛔ **This file contains claims since withdrawn or corrected (flagged {today}).** "
                     "Do not reuse them; use the corrections:"]
            block += [bullet(i) for i in ids]
            block.append(f"{p}Register and sources: `{REG}` (cogpy/ad-res-j7).")
            lines[start:start] = block + [""]
    if new and write:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(nl.join(lines))
    return new


BULLET = re.compile(r"^(?P<p>> |# |;; )- corrected \(`(?P<id>[\w.-]+)`\): ")


def bannered_files(reg):
    """Tracked files that can carry a banner and hold a banner marker, outside allow_paths."""
    suffixes = tuple(PREFIX)
    paths = [p for p in C.tracked_files() if p.lower().endswith(suffixes) and C.path_checked(p, reg)]
    if shutil.which("rg"):
        r = subprocess.run(["rg", "-l", "-F", "--no-messages", "--hidden", "--no-ignore", "withdrawn-claims-banner",
                            "-g", "!.git/", "."], cwd=str(C.ROOT), capture_output=True, text=True)
        hit = {x[2:] if x.startswith("./") else x for x in r.stdout.splitlines()}
        return [p for p in paths if p in hit]
    out = []
    for p in paths:
        try:
            if "withdrawn-claims-banner" in (C.ROOT / p).read_text(encoding="utf-8", errors="replace"):
                out.append(p)
        except OSError:
            continue
    return out


def refresh(path, claims, ids, write):
    """Rewrite banner lines whose text differs from the register's banner for a claim in `ids`."""
    by = {c["id"]: c for c in claims}
    p, marker = style(path)
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    if marker not in lines:
        return []
    k = lines.index(marker)
    changed = []
    i = k + 1
    while i < len(lines) and lines[i].startswith(p):
        m = BULLET.match(lines[i])
        if m and m.group("p") == p and m.group("id") in by and (ids is None or m.group("id") in ids):
            cid = m.group("id")
            want = f"{p}- corrected (`{cid}`): {by[cid]['banner']}"
            if lines[i] != want:
                changed.append(cid)
                lines[i] = want
        i += 1
    if changed and write:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(nl.join(lines))
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="repository to banner (default: this one)")
    ap.add_argument("--apply", action="store_true", help="write the banners (default: dry run)")
    ap.add_argument("--refresh", nargs="+", metavar="ID",
                    help="rewrite existing banner lines for these claim ids (or 'all') to the register's current text")
    a = ap.parse_args()
    if a.root:
        C.ROOT = Path(a.root).resolve()
    reg, claims, allow = C.load_register()
    today = datetime.date.today().isoformat()
    refreshed = 0
    if a.refresh:
        ids = None if a.refresh == ["all"] else set(a.refresh)
        unknown = sorted((ids or set()) - {c["id"] for c in claims})
        if unknown:
            print(f"❌ Not in the register: {', '.join(unknown)}")
            return 1
        for p in bannered_files(reg):
            done = refresh(C.ROOT / p, claims, ids, a.apply)
            if done:
                refreshed += 1
                print(f"{'refreshed' if a.apply else 'would refresh'} {p}: {', '.join(done)}")
    hits = collections.defaultdict(list)
    for path in C.candidate_files(reg, claims):
        if not C.path_checked(path, reg):
            continue
        for p, _no, c, _t in C.violations(path, C.read_lines(path), claims, allow):
            if c["id"] not in hits[p]:
                hits[p].append(c["id"])
    order = [c["id"] for c in claims]
    edited, skipped = 0, []
    for p, ids in sorted(hits.items()):
        ids = sorted(ids, key=order.index)
        if Path(p).suffix.lower() not in PREFIX:
            skipped.append((p, ids))
            continue
        new = update(C.ROOT / p, ids, claims, today, a.apply)
        if new:
            edited += 1
            print(f"{'bannered' if a.apply else 'would banner'} {p}: {', '.join(new)}")
    for p, ids in skipped:
        print(f"⚠️  cannot banner {p}: {', '.join(ids)}")
    print(f"📊 {len(hits)} files carry withdrawn claims; {edited} {'bannered' if a.apply else 'need a banner'}; "
          f"{len(skipped)} not bannerable")
    if a.refresh:
        print(f"📊 {refreshed} banners {'refreshed' if a.apply else 'need a refresh'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
