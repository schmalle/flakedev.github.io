#!/usr/bin/env python3
"""
AmigaGuide -> HTML converter for flakedev.github.io

Parses classic AmigaGuide (.guide) documents and emits static HTML pages that
match the site design (style.css). Handles:

  @node "NAME" "TITLE" ... @endnode   (also unquoted / title-less / uppercase)
  @{b} @{ub} @{u} @{uu} @{i} @{ui}    inline formatting
  @{"label" link "TARGET" line}       cross-references (intra- and inter-file)

Source encoding is ISO-8859-1 (Amiga charset); 0xA0 is used as a layout space.
"""

import html
import os
import re
import sys
from collections import OrderedDict

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Documents")
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guides")

# ---------------------------------------------------------------- parsing ----

NODE_RE = re.compile(
    r'^@node\s+(?:"([^"]*)"|(\S+))(?:\s+"([^"]*)"|\s+(.*))?\s*$', re.IGNORECASE
)
ENDNODE_RE = re.compile(r"^@endnode\b", re.IGNORECASE)
DBDIR_RE = re.compile(r"^@(database|master|author|remark|\$VER|\(c\)|font|wordwrap|index)\b",
                      re.IGNORECASE)
# VW-Viruses.guide has one node opened as bare "@SehrJung" (missing the `node`
# keyword). Treat a lone @Identifier outside any node as a node header.
ORPHAN_NODE_RE = re.compile(r"^@([A-Za-z][\w.!+-]*)\s*$")


def norm(s):
    """Loose key: case- and separator-insensitive."""
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def parse_guide(path):
    """Return (meta, OrderedDict name -> {'title':..., 'body': [lines]})."""
    with open(path, "r", encoding="iso-8859-1", errors="replace") as fh:
        raw = fh.read()

    meta = {}
    nodes = OrderedDict()
    current = None
    buf = []

    for line in raw.split("\n"):
        m = NODE_RE.match(line)
        if m is None and current is None and not DBDIR_RE.match(line) \
                and not ENDNODE_RE.match(line):
            om = ORPHAN_NODE_RE.match(line)
            if om:
                m = NODE_RE.match("@node %s" % om.group(1))
        if m:
            if current is not None:            # unterminated node
                nodes[current]["body"] = buf
            name = (m.group(1) or m.group(2) or "").strip()
            title = (m.group(3) or m.group(4) or "").strip()
            key = name
            n = 2
            while key in nodes:                # duplicate node names exist
                key = "%s_%d" % (name, n)
                n += 1
            nodes[key] = {"name": name, "title": title or name, "body": []}
            current = key
            buf = []
            continue

        if ENDNODE_RE.match(line):
            if current is not None:
                nodes[current]["body"] = buf
            current = None
            buf = []
            continue

        if current is None:
            dm = DBDIR_RE.match(line)
            if dm:
                key = dm.group(1).lower()
                val = line[dm.end():].strip().strip('"')
                meta.setdefault(key, val)
            continue

        buf.append(line)

    if current is not None:
        nodes[current]["body"] = buf

    # trim leading/trailing blank lines per node
    for nd in nodes.values():
        body = nd["body"]
        while body and not body[0].strip():
            body.pop(0)
        while body and not body[-1].strip():
            body.pop()

    return meta, nodes


# ------------------------------------------------------------- rendering ----

TOKEN_RE = re.compile(
    r'@\{(?:'
    r'"(?P<label>[^"]*)"\s+(?P<cmd>link|alink|rx|system|guide)\s+'
    r'(?:"(?P<qtgt>[^"]*)"|(?P<tgt>\S+?))(?:\s+(?P<line>-?\d+))?\s*'
    r'|(?P<style>b|ub|i|ui|u|uu|plain|amigaguide)'
    r')\}',
    re.IGNORECASE,
)

STYLE_TAG = {"b": "b", "i": "i", "u": "u"}       # @{b} -> <b>, closed by @{ub}
STYLE_END = {"ub": "b", "ui": "i", "uu": "u"}


def anchor_for(name):
    """Stable, URL-safe anchor id derived from a node name."""
    a = re.sub(r"[^A-Za-z0-9]+", "-", name.strip()).strip("-").lower()
    return a or "node"


def render_body(lines, resolve):
    """lines -> HTML string (monospace-preserved). `resolve` maps a link
    target to an href, or returns None when unresolvable."""
    out = []
    open_tags = []

    for line in lines:
        pos = 0
        text = line
        parts = []
        for m in TOKEN_RE.finditer(text):
            parts.append(html.escape(text[pos:m.start()]))
            pos = m.end()

            style = m.group("style")
            if style:
                s = style.lower()
                if s in STYLE_TAG:
                    tag = STYLE_TAG[s]
                    parts.append("<%s>" % tag)
                    open_tags.append(tag)
                elif s in STYLE_END:
                    tag = STYLE_END[s]
                    if tag in open_tags:
                        # close everything down to (and including) the tag,
                        # then reopen what was still meant to be open
                        reopen = []
                        while open_tags:
                            t = open_tags.pop()
                            parts.append("</%s>" % t)
                            if t == tag:
                                break
                            reopen.append(t)
                        for t in reversed(reopen):
                            parts.append("<%s>" % t)
                            open_tags.append(t)
                elif s == "plain":
                    while open_tags:
                        parts.append("</%s>" % open_tags.pop())
                continue

            label = html.escape(m.group("label") or "")
            cmd = (m.group("cmd") or "").lower()
            target = m.group("qtgt") or m.group("tgt") or ""
            href = resolve(target) if cmd in ("link", "alink", "guide") else None
            if href:
                parts.append('<a href="%s">%s</a>' % (html.escape(href), label))
            else:
                parts.append('<span class="guide-deadlink" title="%s">%s</span>'
                             % (html.escape(target), label))

        parts.append(html.escape(text[pos:]))
        out.append("".join(parts))

    # balance any tag left dangling by malformed markup
    body = "\n".join(out)
    while open_tags:
        body += "</%s>" % open_tags.pop()
    return body


# ------------------------------------------------------------ page shell ----

def nav(active_extra=""):
    return """<header class="topbar">
    <a href="../index.html" class="topbar-brand">
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>
            <polyline points="9 12 11 14 15 10"/>
        </svg>
        MARKUS "FLAKE" SCHMALL
    </a>
    <nav class="topbar-nav">
        <a href="../index.html">Home</a>
        <a href="../about.html">About</a>
        <a href="../blog.html">Blog</a>
        <a href="../amiga.html" class="active">Amiga</a>
        <a href="../cv.html">CV</a>
    </nav>
</header>"""


def sidebar(current):
    items = [
        ("index.html", "All Guides"),
        ("virusworkshop.html", "VirusWorkshop Manual"),
        ("vw-viruses.html", "Virus Encyclopedia"),
        ("heuristik.html", "Heuristic Scanner"),
    ]
    links = []
    for href, label in items:
        cls = "sidebar-link active" if href == current else "sidebar-link"
        links.append(
            '            <a href="%s" class="%s">\n'
            '                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>\n'
            "                %s\n            </a>" % (href, cls, label)
        )
    return """    <aside class="sidebar">
        <div class="sidebar-section">
            <div class="sidebar-label">Documentation</div>
%s
        </div>
        <div class="sidebar-section">
            <div class="sidebar-label">Downloads</div>
            <a href="../trsivw69.lha" class="sidebar-link">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                VirusWorkShop 6.9
            </a>
            <a href="../trsivw68.lha" class="sidebar-link">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                VirusWorkShop 6.8
            </a>
        </div>
        <div class="sidebar-section">
            <div class="sidebar-label">Related</div>
            <a href="../Dissertation.Schmall.pdf" class="sidebar-link">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>
                Dissertation (PDF)
            </a>
        </div>
        <div class="sidebar-section">
            <div class="sidebar-label">Back</div>
            <a href="../amiga.html" class="sidebar-link">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2" ry="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
                Amiga Page
            </a>
        </div>
    </aside>""" % "\n".join(links)


def page(title, description, current, main_html):
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>%s — Markus "Flake" Schmall</title>
    <meta name="description" content="%s">
    <link rel="stylesheet" href="../style.css">
</head>
<body>

%s

<div class="page-wrapper">

%s

    <main class="main guide-main">
%s
    </main>
</div>

<footer class="footer">
    <span>&copy; 2026 Markus "Flake" Schmall</span>
    <a href="https://github.com/schmalle/secman" target="_blank" rel="noopener">SecMan on GitHub</a>
</footer>

</body>
</html>
""" % (html.escape(title), html.escape(description), nav(), sidebar(current), main_html)
