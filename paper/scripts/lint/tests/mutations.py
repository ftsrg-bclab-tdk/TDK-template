#!/usr/bin/env python3
"""Mutation tests for the TDK template's lint: break one thing, expect the rule to say so.

  python3 scripts/lint/tests/mutations.py [<built-dir>] [--only NAME]

<built-dir> is the template after a final build (`make final`), by default the checkout this
file is in. For each mutation: copy the build, put this checkout's scripts/ in, apply the edit,
run the one rule that should catch it, and check that the expected text is in that rule's output
and not in the output of the unmutated copy. The rule must have run: its exit is 0 or 1 and its
summary line is printed (with --json: the output is one JSON document holding its result), so a
negative case ("!text") cannot pass on a lint that crashed. A case may name another exit ("exit":
2), other lint arguments ("args"), extra environment ("env"), or the skip message that marks a
missing tool ("may_skip"), in which case the case is reported as skipped. Exits non-zero when a
rule misses its mutation.

The template's CI runs it after the final build. It calls texlua directly when it is on the
PATH (the CI container), and otherwise runs it in the docker image LINT_IMAGE (default
danteev/texlive:latest, the CI's image). These cases test the template's own skeleton; a
student's paper keeps the file but never runs it.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[3]
IMAGE = os.environ.get("LINT_IMAGE", "danteev/texlive:latest")


def sub(rel, old, new, count=1):
    def f(d):
        p = d / rel
        s = p.read_text()
        if old not in s:
            raise SystemExit(f"mutation anchor not found in {rel}: {old[:60]!r}")
        p.write_text(s.replace(old, new, count))
    return f


def drop_line(rel, needle):
    def f(d):
        p = d / rel
        lines = p.read_text().splitlines(keepends=True)
        keep = [l for l in lines if needle not in l]
        if len(keep) == len(lines):
            raise SystemExit(f"mutation anchor not found in {rel}: {needle!r}")
        p.write_text("".join(keep))
    return f


def append(rel, text):
    def f(d):
        p = d / rel
        p.write_text(p.read_text() + "\n" + text + "\n")
    return f


def write(rel, text):
    def f(d):
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n")
    return f


def rename(old, new):
    def f(d):
        (d / old).rename(d / new)
        t = d / "draft.tex"
        t.write_text(t.read_text().replace("{" + old[:-4] + "}", "{" + new[:-4] + "}"))
    return f


def second_evaluation(d):
    """The guarantee's rows move out of 05-evaluation into a second evaluation chapter."""
    drop_line("content/05-evaluation.tex", "\\ref{g:example} &")(d)
    (d / "content/05-more.tex").write_text("\\chapter{More results}\\label{ch:evaluation:more}\n\\Cref{g:example} holds in every run.\n")
    sub("draft.tex", "\\include{content/05-evaluation}\n", "\\include{content/05-evaluation}\n\\include{content/05-more}\n")(d)


def shared_conclusion(d):
    """The conclusion moves into the evaluation's file, which has no threats to validity heading."""
    sub("content/05-evaluation.tex", "\\section{Threats to validity}\\label{sec:validity}", "")(d)
    append("content/05-evaluation.tex", (d / "content/07-conclusion.tex").read_text())(d)
    sub("draft.tex", "\\include{content/07-conclusion}\n", "")(d)


def track(rel):
    """A git checkout that tracks a build output."""
    def f(d):
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        subprocess.run(["git", "-C", str(d), "add", "-f", "--", rel, "draft.tex"], check=True)
    return f


def replace_line(rel, needle, new):
    """The line holding needle becomes new."""
    def f(d):
        p = d / rel
        lines = p.read_text().splitlines(keepends=True)
        hit = [i for i, l in enumerate(lines) if needle in l]
        if not hit:
            raise SystemExit(f"mutation anchor not found in {rel}: {needle!r}")
        lines[hit[0]] = new + "\n"
        p.write_text("".join(lines))
    return f


def words(n):
    """n words of prose the template does not contain."""
    base = ("Every operator of a shared ledger must convince an auditor that revoked credentials stop "
            "working within seconds without learning who holds them or how often they are used").split()
    return " ".join((base * (n // len(base) + 1))[:n]) + "."


def own_items(rel, prefix, only=None):
    """The items of a tagged list in the author's own words: the TODO goes from their names."""
    def f(d):
        p = d / rel
        out = []
        for l in p.read_text().splitlines(keepends=True):
            if f"\\label{{{prefix}:" in l and (only is None or only in l):
                l = l.replace("TODO ", "")
            out.append(l)
        p.write_text("".join(out))
    return f


def both(*edits):
    def f(d):
        for e in edits:
            e(d)
    return f


def tag_line(rel, n, comment):
    """Line n of the file gets a comment, for a lint-ignore where the build log points."""
    def f(d):
        p = d / rel
        lines = p.read_text().splitlines(keepends=True)
        lines[n - 1] = lines[n - 1].rstrip("\n") + " % " + comment + "\n"
        p.write_text("".join(lines))
    return f


PDF_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def rc4(key, data):
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(), 0, 0
    for c in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(c ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def pdf_with(rel, lines, fonts=("Helvetica", "Courier"), locked=False):
    """A one-page PDF of the given (y, text) lines in 12 pt Helvetica at x = 72, or (y, text, size,
    x) runs, or (y, text, size, x, 2) runs in Courier, as a listing's run is, for the PDF rules,
    which read what pdftotext and pdftohtml see: a built PDF cannot be mutated in place. fonts are
    the page's fonts /F1, /F2, ..., none of them embedded: a base font name each, or "Type3" for a
    Type 3 font of one glyph, a filled square for the letter a. locked encrypts it (RC4, 40 bits, an
    empty user password) with copying forbidden, which pdftohtml refuses unless told -nodrm."""
    def f(d):
        body = "".join(f"BT /F{font} {size} Tf {x} {y} Td ({t.replace('(', '').replace(')', '')}) Tj ET\n" for y, t, size, x, font in ((*l, 12, 72, 1)[:5] if len(l) == 2 else (*l, 1)[:5] if len(l) == 4 else l for l in lines))
        res = " ".join(f"/F{i} {4 + i} 0 R" for i in range(1, len(fonts) + 1))
        objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << {res} >> >> >>",
                f"<< /Length {len(body)} >>\nstream\n{body}endstream"]
        extra = []
        for n in fonts:
            if n == "Type3":
                glyph = "1000 0 0 0 750 750 d1 0 0 750 750 re f\n"
                extra.append(f"<< /Length {len(glyph)} >>\nstream\n{glyph}endstream")
                objs.append(f"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 750 750] /FontMatrix [0.001 0 0 0.001 0 0] /CharProcs << /a {4 + len(fonts) + len(extra)} 0 R >> "
                            "/Encoding << /Type /Encoding /Differences [97 /a] >> /FirstChar 97 /LastChar 97 /Widths [1000] /Resources << >> >>")
            else:
                objs.append(f"<< /Type /Font /Subtype /Type1 /BaseFont /{n} >>")
        objs += extra
        trailer = ""
        if locked:
            perms, fid = -20, b"0123456789abcdef"  # print, modify and annotate, but not copy
            owner = rc4(hashlib.md5(b"owner" + PDF_PAD[:27]).digest()[:5], PDF_PAD)
            key = hashlib.md5(PDF_PAD + owner + perms.to_bytes(4, "little", signed=True) + fid).digest()[:5]
            for i, o in enumerate(objs, 1):
                if "\nstream\n" in o:
                    head, data = o.split("\nstream\n", 1)
                    data = data[:-len("endstream")].encode("latin-1")
                    okey = hashlib.md5(key + i.to_bytes(3, "little") + b"\0\0").digest()[:10]
                    objs[i - 1] = f"{head}\nstream\n{rc4(okey, data).decode('latin-1')}endstream"
            objs.append(f"<< /Filter /Standard /V 1 /R 2 /O <{owner.hex()}> /U <{rc4(key, PDF_PAD).hex()}> /P {perms} >>")
            trailer = f" /Encrypt {len(objs)} 0 R /ID [<{fid.hex()}> <{fid.hex()}>]"
        out, offsets = "%PDF-1.4\n", []
        for i, o in enumerate(objs, 1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n{o}\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
        out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R{trailer} >>\nstartxref\n{xref}\n%%EOF\n"
        (d / rel).write_bytes(out.encode("latin-1"))
    return f


def pitched(deltas):
    """Full-width lines down one page, each the given distance below the last."""
    lines, y = [], 780
    for dt in [0] + deltas:
        y -= dt
        lines.append((y, "The holder presents the credential and the verifier checks the status."))
    return lines


GAP = r"""\begin{table}[!ht]
  \centering
  \caption{The closest approaches against the requirements, with evidence for each status reported by this work.}
  \label{tab:related}
  \begin{tabularx}{\linewidth}{l X c c c}
    \toprule
    & \textbf{Requirement} & \makecell{\textbf{Ledger audit}\\\cite{lamport1978time}} & \makecell{\textbf{Status lists}\\\cite{w3c2025vcdm}} & \textbf{This work} \\
    \midrule
    \ref{req:first}  & Fast revocation & \gapyes & \gappartial & \gapyes\,(\cref{rq:correct}) \\
    \ref{req:second} & Unlinkable checks & \gapno & \gapyes & \gapyes\,(\cref{sec:scalability}) \\
    \ref{req:third}  & Auditable history & \gappartial & \gapno & \gapyes\,(\cref{sec:robustness}) \\
    \bottomrule
  \end{tabularx}
\end{table}"""


def three_reqs(d):
    """Three requirements in the introduction, where the skeleton has one."""
    sub("content/01-introduction.tex", "  \\item\\label{req:first} \\textbf{TODO Short name.} A property the running example needs, stated so it can be checked.\n",
        "  \\item\\label{req:first} \\textbf{TODO Short name.} A property the running example needs, stated so it can be checked.\n"
        "  \\item\\label{req:second} \\textbf{TODO Second.} Another property of the running example.\n"
        "  \\item\\label{req:third} \\textbf{TODO Third.} A third property of the running example.\n")(d)


def filled_gap(d):
    """Three requirements, and the gap matrix in the author's own words, arguing a gap."""
    three_reqs(d)
    p = d / "content/06-related-work.tex"
    s = p.read_text()
    at = s.index("\\label{tab:related}")
    a = s.rindex("\\begin{table}", 0, at)
    b = s.index("\\end{table}", at) + len("\\end{table}")
    p.write_text(s[:a] + GAP + s[b:])


NAMED = sub("draft.tex", "\\newcommand{\\exname}{TODO name of the running example}", "\\newcommand{\\exname}{the shared ledger}")
OWN_BOX = replace_line("content/01-introduction.tex", "TODO Two or three sentences: the actors", words(20))


BG = "content/02-background.tex"
EVAL = "content/05-evaluation.tex"
CONTEXT = "\\guidetodo{Context}{guide:chapters:context}"
SETUP = "\\guidetodo{Setup}{guide:chapters:setup}"
YEAR = datetime.date.today().year  # the template's \tdkev is \the\year
ZENODO = sub("bib/references.bib", "10.5281/zenodo.TODO", "10.5281/zenodo.1234567", 2)


CITED = f"The model is the one of~\\cite{{student{YEAR}companion}}."  # the sentence tdk_entry(YEAR) adds


# the template asks for the development repository in the implementation chapter's overview
OWN_REPO = sub("content/04-implementation.tex", "\\url{https://github.com/TODO}", f"\\url{{https://github.com/someone/tdk{YEAR % 100:02d}-code}}")


def tdk_entry(year, venue="Tudom{\\'a}nyos Di{\\'a}kk{\\\"o}ri Konferencia, BME VIK", url=None):
    """A bibliography entry for a TDK paper, cited from the background chapter."""
    link = f",\n  url = {{{url}}}" if url else ""
    return both(append("bib/references.bib", f"@misc{{student{year}companion,\n  author = {{Di{{\\'a}}k, D{{\\'o}}ra}},\n  title = {{A Companion Topic}},\n  howpublished = {{{venue}}},\n  year = {{{year}}}{link}\n}}"),
                append(BG, f"The model is the one of~\\cite{{student{year}companion}}."))


MUTATIONS = [
    # (name, rule, edit, text the rule must print)
    ("gap matrix rows short", "essentials", both(filled_gap, drop_line("content/06-related-work.tex", "\\ref{req:third}  & Auditable")), "req:third has no row in the gap matrix"),
    ("a gap matrix row twice", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\ref{req:second} & Unlinkable", "\\ref{req:first} & Unlinkable")), "req:first has two rows"),
    ("this work without a result pointer", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{sec:scalability})", "\\gapyes")), "points at no evaluation result"),
    ("an essential figure moved to an appendix", "essentials", both(sub("content/03-approach.tex", "\\label{fig:architecture}", "\\label{fig:architecture-old}"),
        append("content/10-appendices.tex", "\\begin{figure}\\caption{The approach end to end.}\\label{fig:architecture}\\end{figure}")), "fig:architecture is outside the main text"),
    ("guarantee not in the correctness table", "essentials", both(own_items("content/03-approach.tex", "g"), drop_line("content/05-evaluation.tex", "\\ref{g:example} &")), "g:example is not checked in the evaluation"),
    ("contribution not restated", "essentials", own_items("content/01-introduction.tex", "c"), "c:method is not restated"),
    ("a headline number the evaluation lacks", "numbers", append("content/01-introduction.tex", "The ledger confirms a payment in 73 seconds."), "number 73 does not occur"),
    ("a number of the running example is no result", "numbers", sub("content/01-introduction.tex", "TODO Two or three sentences: the actors", "A payment sent after 73 minutes"), "!number 73"),
    ("a slip in the prose", "lacheck", append(BG, "The rows go to the DB. Then the proof runs."), "lacheck: missing"),
    ("a double space is left to typography", "lacheck", append(BG, "Some text  ~here."), "!double space"),
    ("a missing tie is reported once, by typography", "chktex", append(BG, "As shown \\cite{lamport1978time}, it holds."), "!Non-breaking space"),
    ("a listing with an odd dollar sign", "lacheck", append(BG, "\\begin{lstlisting}[caption={Rule.}, label={lst:rule}]\nrule R: [ In($N) ] --> [ ]\n\\end{lstlisting}"), "!unmatched"),
    ("a float referenced only with autoref", "figures", both(append(BG, "\\begin{figure}[!ht]\\centering\\caption{A figure that shows the flow.}\\label{fig:auto}\\end{figure}"), append(BG, "See \\autoref{fig:auto}.")), "fig:auto is referenced only with \\autoref"),
    ("a table wider than the text asks for tabularx", "overfull", lambda d: (d / "final.log").write_text((d / "final.log").read_text() + "\nOverfull \\hbox (25.0pt too wide) in alignment at lines 10--20\n []\n"), "tabularx"),
    ("an axis label without a unit", "axes", append(EVAL, "% lint fixture\n\\begin{axis}[xlabel={Nodes}, ylabel={Latency}]\n\\end{axis}"), "ylabel without a unit in brackets: Latency"),
    ("an axis label that says it counts", "axes", append(EVAL, "% lint fixture\n\\begin{axis}[xlabel={Number of nodes}, ylabel={\\# of proof steps}]\n\\end{axis}"), "!without a unit"),
    ("a bare plural is not yet a count", "axes", append(EVAL, "% lint fixture\n\\begin{axis}[xlabel={Number of nodes}, ylabel={Proof steps}]\n\\end{axis}"), "Number of proof steps"),
    ("a contribution without a pointer", "essentials", both(own_items("content/01-introduction.tex", "c"), sub("content/01-introduction.tex", " (\\cref{ch:approach}).\n\\end{contributions}", ".\n\\end{contributions}")), "c:method points to no chapter"),
    ("a contribution pointing to a section", "essentials", both(own_items("content/01-introduction.tex", "c"), sub("content/01-introduction.tex", "(\\cref{ch:approach}).\n\\end{contributions}", "(\\cref{sec:validity}).\n\\end{contributions}")), "!c:method points to no chapter"),
    ("a restated contribution", "essentials", both(own_items("content/01-introduction.tex", "c"), append("content/07-conclusion.tex", "\\Cref{c:method} holds in every run.")), "!c:method is not restated"),
    ("this work reports a failed requirement", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapno\\,(\\cref{rq:correct})")), "related ◔●◔"),
    ("this work reports a partially met requirement", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gappartial\\,(\\cref{rq:correct})")), "related ◔●◔"),
    ("another approach meets everything", "essentials", both(filled_gap, sub("content/06-related-work.tex", "Unlinkable checks & \\gapno", "Unlinkable checks & \\gapyes"),
        sub("content/06-related-work.tex", "Auditable history & \\gappartial", "Auditable history & \\gapyes")), "related ◔●◔"),
    ("a filled gap matrix is used", "essentials", filled_gap, "related ◔●◔"),
    ("a float without its label is missing", "essentials", drop_line("content/06-related-work.tex", "\\label{fig:positioning}"), "○ Positioning figure"),
    ("text below the threshold is started", "essentials", replace_line("content/01-introduction.tex", CONTEXT, words(15)), "◑ Context\n    help: 14 own words"),
    ("text above the threshold is written and enough", "essentials", replace_line("content/01-introduction.tex", CONTEXT, words(50)), "intro ●◔◔◔◔◔◔◔"),
    ("a skeleton list beside the student's own heading", "essentials", append("content/03-approach.tex", "\\section{Soundness assumptions}\nThe prover is honest."), 'has a heading "Soundness assumptions"'),
    ("limitations written as prose under their heading", "essentials", lambda d: (lambda p: p.write_text(re.sub(r"\\begin\{limitations\}.*?\\end\{limitations\}", lambda m: "The model omits network delays and assumes honest clocks.", p.read_text(), flags=re.S)))(d / "content/07-conclusion.tex"), 'written as prose under'),
    ("a limitations heading in another chapter is not the list", "essentials", both(lambda d: (lambda p: p.write_text(re.sub(r"\\begin\{limitations\}.*?\\end\{limitations\}", "", p.read_text(), flags=re.S)))(d / "content/07-conclusion.tex"), append(BG, "\\section{Capabilities and limitations of the prover}\nThe prover cannot model time.")), "!written as prose under"),
    ("a positioning table is accepted silently", "essentials", lambda d: (lambda p: p.write_text(p.read_text().replace("\\begin{figure}[!ht]\n  \\centering\n  \\missingfigure[figheight=2cm]{Positioning figure: \\cref{fig:positioning}}\n  \\caption{TODO positioning figure.}\n  \\label{fig:positioning}", "\\begin{table}[!ht]\n  \\centering\n  \\caption{Arithmetization against the question asked; this work fills the empty cell.}\n  \\label{tab:positioning}\n  \\begin{tabular}{ll}\\toprule a & b \\\\ \\bottomrule\\end{tabular}").replace("\\end{figure}", "\\end{table}", 1).replace("\\cref{fig:positioning}", "\\cref{tab:positioning}")))(d / "content/06-related-work.tex"), "!Positioning figure", {"fresh": True}),
    ("some items own is started", "essentials", both(three_reqs, own_items("content/01-introduction.tex", "req", only="req:first")), "◑ Requirements\n    help: 1 of 3 items written"),
    ("an own figure with a TODO caption is started", "essentials", replace_line("content/03-approach.tex", "\\missingfigure[figheight=2cm]{Architecture:",
        "  \\begin{tikzpicture}\\node[draw] (h) {Holder}; \\node[draw, right=of h] {Registry};\\end{tikzpicture}"), "◑ Architecture figure\n    help: the caption is still a TODO"),
    ("a cost section is the scalability section", "essentials", sub("content/05-evaluation.tex", "\\section{Scalability (RQ2)}\\label{sec:scalability}", "\\section{Cost (RQ2)}"), "add \\label{sec:scalability}"),
    ("a section found by its heading", "essentials", sub("content/05-evaluation.tex", "\\section{Threats to validity}\\label{sec:validity}", "\\section{Threats to validity}"), "add \\label{sec:validity}"),
    # an evaluation that ends in "Discussion and limitations" holds its threats to validity there; the conclusion's limitations list is another role's
    ("threats to validity found under a limitations heading", "essentials", sub("content/05-evaluation.tex", "\\section{Threats to validity}\\label{sec:validity}", "\\section{Discussion and limitations}"), "Threats to validity found by its heading"),
    # an evaluation and a conclusion in one file: the conclusion's "Limitations and future work" carries sec:future, so it is that row's, and the safe fix leaves it alone
    ("the conclusion's limitations in a shared file are not the threats to validity", "essentials", shared_conclusion, "add a section \\section{Threats to validity}\\label{sec:validity} to the evaluation"),
    # a topic with no adversary states its fault or hazard classes, and the threats row reads them as its prose; "Default" is no fault
    ("fault classes stand in for the threats", "essentials", sub("content/03-approach.tex", "\\begin{threats}\n  \\item\\label{thr:example} \\textbf{TODO Malicious participant.} A participant who \\dots\n\\end{threats}", "\\paragraph{Fault model.}\nA replica may crash and restart, and a link may drop or reorder messages."), 'written as prose under "Fault model."'),
    ("hazard classes stand in for the threats", "essentials", sub("content/03-approach.tex", "\\begin{threats}\n  \\item\\label{thr:example} \\textbf{TODO Malicious participant.} A participant who \\dots\n\\end{threats}", "\\paragraph{Hazards.}\nA sensor may report a stale reading, and the actuator may stick open."), 'written as prose under "Hazards."'),
    # a design heading that names fault tolerance is no fault class, neither as the list's prose nor as the heading to move items from
    ("fault-tolerant replication is no fault class", "essentials", sub("content/03-approach.tex", "\\begin{threats}\n  \\item\\label{thr:example} \\textbf{TODO Malicious participant.} A participant who \\dots\n\\end{threats}", "\\section{Fault-tolerant replication}\nEach replica applies the same log, so any two answer the same query alike."), "add a threats list"),
    ("Byzantine fault tolerance is no fault class", "essentials", sub("content/03-approach.tex", "\\begin{threats}\n  \\item\\label{thr:example} \\textbf{TODO Malicious participant.} A participant who \\dots\n\\end{threats}", "\\section{Byzantine fault tolerance}\nEach replica applies the same log, so any two answer the same query alike."), "add a threats list"),
    ("a fault tolerance heading is no place to move threats from", "essentials", append("content/03-approach.tex", "\\section{Byzantine fault tolerance}\nEach replica applies the same log, so any two answer the same query alike."), "!has a heading \"Byzantine"),
    ("a default is no fault class", "essentials", sub("content/03-approach.tex", "\\begin{threats}\n  \\item\\label{thr:example} \\textbf{TODO Malicious participant.} A participant who \\dots\n\\end{threats}", "\\paragraph{Default settings.}\nThe verifier keeps the issuer list it was started with."), "!written as prose under"),
    ("a written setup without the artifact's DOI", "essentials", replace_line(EVAL, SETUP, words(120)), "◕ Setup and artifact\n    help: cite the archived artifact"),
    ("a written setup with the artifact's DOI", "essentials", both(replace_line(EVAL, SETUP, words(120) + " The code is archived~\\cite{artifact}."), ZENODO), "evaluation ◔◔●◔◔◔◔"),
    ("a paper's DOI is not the artifact", "essentials", both(replace_line(EVAL, SETUP, words(120) + " Clocks follow~\\cite{lamport1978time}."), ZENODO), "◕ Setup and artifact\n    help: cite the archived artifact"),
    ("both abstracts written", "essentials", both(replace_line("content/00-abstract.tex", "[1 Field", words(120)), sub("content/00-abstract.tex", "TODO\n\n\\vfill\n\\selectenglish", words(120) + "\n\n\\vfill\n\\selectenglish")), "front ●"),
    ("a paragraph label is par:", "labels", append(BG, "\\paragraph{Extra.}\\label{par:extra} Some text."), "!par:extra"),
    ("figure never referenced", "figures", append(BG, "\\begin{figure}\\centering x\\caption{An orphan figure for the test.}\\label{fig:orphan}\\end{figure}"), "fig:orphan is never referenced"),
    ("figure-layout wrapped", "figure-layout", append(BG, r"\begin{wrapfigure}{r}{.3\linewidth}x\end{wrapfigure}"), "wrapfigure needs manual layout review"),
    ("figure-layout starred", "figure-layout", append(BG, r"\begin{figure*}x\end{figure*}"), "figure* needs manual layout review"),
    ("figure-layout sideways", "figure-layout", append(BG, r"\begin{sidewaysfigure}x\end{sidewaysfigure}"), "sidewaysfigure needs manual layout review"),
    ("figure-layout comment ignored", "figure-layout", append(BG, r"% \begin{wrapfigure}x\end{wrapfigure}"), "!wrapfigure needs manual layout review"),
    ("figure-layout literal ignored", "figure-layout", append(BG, "\\begin{verbatim}\n\\begin{wrapfigure}x\\end{wrapfigure}\n\\end{verbatim}"), "!wrapfigure needs manual layout review"),
    ("figure-layout reviewed", "figure-layout", append(BG, "% lint-ignore: figure-layout checked final PDF; labels readable and gaps needed for arrows\n\\begin{wrapfigure}{r}{.3\\linewidth}x\\end{wrapfigure}"), "!wrapfigure needs manual layout review"),
    ("typed reference", "crefs", append(BG, "As Figure~\\ref{fig:overview} shows, it works."), "typed reference"),
    ("a reference typed as a number", "crefs", append(BG, "As Lemma 4 shows, it works."), "typed as a number"),
    ("a table typed as a number", "crefs", append(BG, "See Table 3.2."), "typed as a number"),
    ("a section typed as a number", "crefs", append(BG, "The proof is in Sections 3.5.2.4 and 3.5.3."), "typed as a number"),
    ("an abbreviation typed as a number", "crefs", append(BG, "As Fig.~2 shows, it works."), "typed as a number"),
    ("a lettered item typed as a number", "crefs", append(BG, "As Lemma 4(c) shows, it works."), "typed as a number"),
    ("a typed number in a todo is a note", "crefs", append(BG, "\\atodo[inline]{As Lemma 4 shows, see Table 3.2.}\n\\todo{Section 3.5.2.4}"), "!typed as a number"),
    ("a typed number in a comment is nothing", "crefs", append(BG, "% As Lemma 4 shows, see Table 3.2."), "!typed as a number"),
    ("a typed number in a listing is the program's text", "crefs", append(BG, "\\begin{lstlisting}\nAs Lemma 4 shows, see Table 3.2.\n\\end{lstlisting}"), "!typed as a number"),
    ("a typed number in a marker is a note", "crefs", append(BG, "\\tbd{Lemma 4} and \\citeneeded[Table 3.2]."), "!typed as a number"),
    ("a number in a citation key is not a reference", "crefs", append(BG, "The model is the one of~\\cite{section 4}."), "!typed as a number"),
    ("lint-ignore silences a typed number", "crefs", append(BG, "As Lemma 4 shows, it works. % lint-ignore: crefs test"), "!typed as a number"),
    ("a number that is not the label's", "crefs", append(BG, "Table 5th and the section 3x4 are not references."), "!typed as a number"),
    ("a tag typed by hand", "crefs", append(BG, "It relies on AS1."), "typed by hand"),
    ("a misspelled tag in a list of references", "crefs", append(BG, "\\cref{asm:example}, A3"), "typed by hand"),
    ("a misspelled tag before the references", "crefs", append(BG, "Relies on A3 and \\cref{asm:example}."), "typed by hand"),
    ("a tag typed by hand in a todo is a note", "crefs", append(BG, "\\atodo[inline]{It relies on AS1, \\cref{asm:example}, A3.}\n\\todo{AS1}"), "!typed by hand"),
    ("a tag typed by hand in a comment is nothing", "crefs", append(BG, "% It relies on AS1, \\cref{asm:example}, A3."), "!typed by hand"),
    ("a tag typed by hand in a listing is the program's text", "crefs", append(BG, "\\begin{lstlisting}\nIt relies on AS1, \\cref{asm:example}, A3.\n\\end{lstlisting}"), "!typed by hand"),
    ("a reference to a tagged item alone", "crefs", append(BG, "It relies on \\cref{asm:example}."), "!typed by hand"),
    ("a reference list of tagged items", "crefs", append(BG, "It relies on \\cref{asm:example,g:example} and \\cref{thr:example}."), "!typed by hand"),
    ("a token beside a reference to something else", "crefs", append(BG, "\\cref{sec:scalability}, SHA256"), "!typed by hand"),
    ("lint-ignore silences a typed tag", "crefs", append(BG, "It relies on AS1. % lint-ignore: crefs test"), "!typed by hand"),
    ("autoref", "crefs", append(BG, "As \\autoref{fig:overview} shows, it works."), "\\autoref"),
    ("a sentence opened by \\cref on its own line", "crefs", append(BG, "It works.\n\\cref{fig:overview} shows it."), "start of a sentence"),
    ("a wrapped line opened by \\cref mid-sentence", "crefs", append(BG, "The result is shown in\n\\cref{fig:overview} for every run."), "!start of a sentence"),
    ("lint-ignore silences one finding", "crefs", append(BG, "As Figure~\\ref{fig:overview} shows. % lint-ignore: crefs test"), "!typed reference"),
    ("acronym typed by hand", "acronyms", append(BG, "We use ZKP here."), "ZKP typed by hand"),
    ("two-letter abbreviation typed by hand", "acronyms", append(BG, "Every VC is signed."), "VC typed by hand"),
    ("plural abbreviation typed by hand", "acronyms", append(BG, "Both VCs are signed."), "VC typed by hand"),
    ("a longer word is not the abbreviation", "acronyms", append(BG, "The VCS keeps the history."), "!VC typed by hand"),
    ("definitions with math: one notice per file", "acronyms", append(BG, "\\begin{definition}\nLet $x$ be a key.\nLet $y$ be its hash.\n\\end{definition}"), "2 lines of definitions with math"),
    ("part of a product name is not an abbreviation", "acronyms", append(BG, "The prover runs on Ubuntu 22.04 LTS inside WSL."), "!LTS is not in the glossary"),
    ("all-caps word not declared", "acronyms", append(BG, "The QWXZ protocol runs."), "QWXZ is not in the glossary"),
    ("logic operators and the README are words", "acronyms", append(BG, "A query is an AND of ORs; NOT negates it, as the README says."), "!is not in the glossary"),
    ("a comment environment is not prose", "acronyms", append(BG, "\\begin{comment}\nEvery VC is signed.\n\\end{comment}"), "!VC typed by hand"),
    ("glossary key undeclared", "acronyms", append(BG, "We use \\gls{nosuchkey} here."), "nosuchkey is not declared"),
    # the common glossary, include/glossary-common.tex
    ("common abbreviation typed by hand", "acronyms", append(BG, "Every DID resolves."), "DID typed by hand\n    help: write \\gls{did}"),
    ("common key needs no declaration", "acronyms", append(BG, "Every \\gls{did} resolves."), "!did is not declared"),
    ("unused common entries are silent", "acronyms", append(BG, "Nothing to see."), "!bpmn is declared but never used"),
    ("own entry under a common short form", "acronyms", append("content/glossary.tex", "\\newabbreviation{dids}{DID}{decentralized identifier}"), "DID is also the common glossary's did"),
    ("own entry replaces the common one", "acronyms", both(append("content/glossary.tex", "\\newabbreviation{did}{DID}{decentralised identifier}"), append(BG, "Every \\gls{did} resolves.")), "!DID is also the common glossary"),
    ("common glossary deleted", "frame", lambda d: (d / "include/glossary-common.tex").unlink(), "missing from the template: include/glossary-common.tex"),
    ("a paper glossary with no entries yet", "frame", lambda d: (d / "content/glossary.tex").write_text("% no entries yet\n"), "!no glossary file"),
    ("approach role missing", "frame", sub("content/03-approach.tex", "\\label{ch:approach}", "\\label{ch:method}"), "no approach chapter"),
    ("file not NN-name", "frame", rename("content/02-background.tex", "content/background.tex"), "NN-name.tex"),
    ("a figure body input from figures/", "frame", both(write("figures/lead-body.tex", "\\node {x};"), append(BG, "\\begin{tikzpicture}\\input{figures/lead-body}\\end{tikzpicture}")), "!NN-name.tex"),
    ("a chapter piece input from content/", "chapters", both(write("content/bg-part.tex", "More background."), append(BG, "\\input{content/bg-part}")), "pulls part of the chapter"),
    ("a table body input from tables/", "chapters", both(write("tables/results.tex", "\\begin{tabular}{l}x\\end{tabular}"), append(BG, "\\input{tables/results}")), "!pulls part of the chapter"),
    ("bib entry without title", "bib", drop_line("bib/references.bib", "{Time, Clocks, and the Ordering"), "lamport1978time: no title"),
    ("a Zotero entry this paper does not cite is not its problem", "bib", append("bib/zotero.bib", "@misc{groupentry,\n  url = {https://example.org},\n}"), "!groupentry"),
    ("a Zotero entry this paper cites is", "bib", both(append("bib/zotero.bib", "@misc{groupentry,\n  url = {https://example.org},\n}"), append(BG, "See~\\cite{groupentry}.")), "groupentry: no title"),
    ("\\nocite{*} prints the whole Zotero library", "bib", both(append("bib/zotero.bib", "@misc{groupentry,\n  url = {https://example.org},\n}"), append(BG, "\\nocite{*}")), "groupentry: no title"),
    ("a hand-written entry is checked uncited too", "bib", append("bib/references.bib", "@misc{ownentry,\n  url = {https://example.org},\n}"), "ownentry: no title"),
    ("cited key missing", "bib", append(BG, "See~\\cite{nosuchref}."), "nosuchref is in no .bib file"),
    # a web source is a page, not a paper that has a link: a published paper or an archived preprint needs no access date
    ("a web page without its access date", "bib", append("bib/references.bib", "@misc{somepage,\n  author = {{Some Owner}},\n  title = {Some Page},\n  year = {2026},\n  url = {https://example.org/page}\n}"), "somepage: a web source needs its access date"),
    ("an ePrint preprint needs no access date", "bib", append("bib/references.bib", "@misc{someeprint,\n  author = {Doe, Jane},\n  title = {Some Preprint},\n  howpublished = {Cryptology ePrint Archive, Paper 2020/1},\n  year = {2020},\n  url = {https://eprint.iacr.org/2020/1}\n}"), "!someeprint: a web source"),
    ("a published paper with a link needs no access date", "bib", append("bib/references.bib", "@inproceedings{somepaper,\n  author = {Doe, Jane},\n  title = {Some Paper},\n  booktitle = {Some Conference},\n  year = {2020},\n  url = {https://example.org/paper.pdf}\n}"), "!somepaper: a web source"),
    # a hyphenated modifier before its noun is the open noun's own form; the same compound as a noun in two spellings is not
    ("data set is written dataset", "terms", append(BG, "The data set holds the logs."), "'data set' (1): the term is 'dataset'"),
    ("a compound as a noun in two spellings", "terms", append(BG, "We grow the read-set. The read set shrinks."), "read-set (1) also appears as 'read set' (1)"),
    ("a hyphenated modifier next to its open noun", "terms", append(BG, "The private-input recovery reads the private input."), "!private-input"),
    ("a chain of hyphens is one word", "terms", append(BG, "A state-of-the-art tool is the state of play."), "!state-of"),
    ("unicode lstinline", "code", append(BG, "The rule \\lstinline{∀x} holds."), "ASCII"),
    ("label prefix wrong", "labels", append(BG, "\\begin{table}\\caption{A table for the test.}\\label{fig:wrong}\\end{table}"), "expected prefix tab:"),
    ("running example missing from a chapter", "essentials", both(NAMED, OWN_BOX, lambda d: (d / BG).write_text(re.sub(r"\\begin\{runningexample\}.*?\\end\{runningexample\}", "", (d / BG).read_text(), flags=re.S))), "no example box in 02-background"),
    ("own example box not used", "essentials", sub("draft.tex", "\\newcommand{\\lintexamplebox}{runningexample}", "\\newcommand{\\lintexamplebox}{cvd}"), "○ Running example"),
    ("own example box counts", "essentials", both(NAMED, OWN_BOX, sub("draft.tex", "\\newcommand{\\lintexamplebox}{runningexample}", "\\newcommand{\\lintexamplebox}{cvd}"),
        lambda d: [(f).write_text(f.read_text().replace("{runningexample}", "{cvd}")) for f in (d / "content").glob("0[1-7]-*.tex")]), "intro ◔◔●◔◔◔◔◔"),
    ("hyphen range", "typography", append(BG, "This holds for pages 12-18 of the book."), "with a hyphen"),
    ("a citation on its own line of a header cell", "typography", append(BG, "\\textbf{Indy}\\newline\\cite{lamport1978time} & x"), "!\\cite without a tie"),
    ("a sentence twice in a row", "typography", append(BG, "The earlier run used an older interface of the registry.\nThe earlier run used an older interface of the registry. It reports nothing."), "the same sentence twice in a row"),
    ("a short sentence twice is left alone", "typography", append(BG, "It holds. It holds."), "!the same sentence twice"),
    ("a name is not a range", "typography", append(BG, "The curve BLS12-381 on an i7-9750H."), "!range 12-381"),
    ("appendix theorem", "appendix-core", append("content/10-appendices.tex", r"\begin{theorem} A result.\end{theorem}"), "core element theorem is in an appendix"),
    ("appendix definition", "appendix-core", append("content/10-appendices.tex", r"\begin{definition} A concept.\end{definition}"), "core element definition is in an appendix"),
    ("appendix requirements", "appendix-core", append("content/10-appendices.tex", r"\begin{requirements}\item A requirement.\end{requirements}"), "core element requirements is in an appendix"),
    ("appendix starred lemma", "appendix-core", append("content/10-appendices.tex", r"\begin{lemma*} A result.\end{lemma*}"), "core element lemma* is in an appendix"),
    ("appendix commented theorem", "appendix-core", append("content/10-appendices.tex", r"% \begin{theorem} A result.\end{theorem}"), "!core element"),
    ("appendix note theorem", "appendix-core", append("content/10-appendices.tex", r"\todo{\begin{theorem} A result.\end{theorem}}"), "!core element"),
    ("appendix supporting proof", "appendix-core", append("content/10-appendices.tex", r"\begin{proof} Supporting detail.\end{proof}"), "!core element"),
    ("main text theorem", "appendix-core", append(BG, r"\begin{theorem} A result.\end{theorem}"), "!core element"),
    ("a three-part compound is one word", "terms", append(BG, "An atomic test-and-set makes the test and the set one step, peer-to-peer."), "!test-and"),
    ("a number before a compound", "terms", append(BG, "The 95th-percentile latency and the 95th percentile agree."), "!th-percentile"),
    ("two chapters in one file", "chapters", append(BG, "\\chapter{Second}\nMore text."), "a second chapter in one file"),
    ("a file nothing includes", "orphans", lambda d: (d / "content/notes.tex").write_text("Some notes the author forgot to include in a chapter.\n"), "included nowhere"),
    ("own prose ends a stub", "stubs", append(BG, " ".join(["Own words of the author, written for this chapter."] * 25)), "!content/02-background.tex"),
    ("faculty placeholder text", "stock", append(BG, "A bevezető tartalmazza a diplomaterv-kiírás elemzését."), "placeholder text is still here"),
    ("a character the font lacks", "build", append("final.log", "Missing character: There is no ✓ (U+2713) in font TeX Gyre Termes/OT:script=latn;language=dflt;!"), "✓ (U+2713) is missing from the font"),
    ("a chapter after the conclusion", "spine", lambda d: ((d / "content/08-extra.tex").write_text("\\chapter{Future Work}\nText.\n"),
        sub("draft.tex", "\\include{content/07-conclusion}\n", "\\include{content/07-conclusion}\n\\include{content/08-extra}\n")(d)), "after the conclusion"),
    ("amssymb in the own preamble", "preamble", append("include/macros.tex", "\\usepackage{amssymb}"), "amssymb next to unicode-math"),
    ("a template theorem defined again", "preamble", append("include/macros.tex", "\\newtheorem{lemma}{Lemma}"), "defines the lemma environment"),
    ("an option clash", "preamble", append("include/macros.tex", "\\usepackage[noend]{algpseudocode}"), "option clash"),
    ("Hungarian prose", "language", append(BG, "Ez a fejezet azt mutatja be, hogy a módszer hogyan működik és mit ad."), "Hungarian prose"),
    ("a headline number missing from the evaluation", "numbers", append("content/01-introduction.tex", "A guarded update costs 4711 gas."), "number 4711 does not occur"),
    ("a number inside a name is no result", "numbers", append("content/01-introduction.tex", "It uses BLS12-381 pairings, SHA-256, Ed25519 and Aries RFC~0104."), "!does not occur"),
    ("a numbered label", "labels", append(BG, "\\section{Extra}\\label{sec:3.4}"), "encodes a number"),
    ("an appendix chapter labelled app:", "labels", append(BG, "\\appendix\n\\chapter{Proofs}\\label{app:proofs}\n\\section{Lemmas}\\label{app:proofs:lemmas}"), "!label app:proofs"),
    ("a body section labelled app:", "labels", append(BG, "\\section{Extra}\\label{app:extra}"), "label app:extra inside sec"),
    ("a tightened paragraph skip", "squeeze", append("include/macros.tex", "\\setlength{\\parskip}{0pt}"), "a changed \\parskip"),
    ("a raised tolerance", "squeeze", append("include/macros.tex", "\\tolerance=1800"), "a raised \\tolerance"),
    ("a patched chapter head", "squeeze", append("include/macros.tex", "\\makeatletter\\patchcmd{\\@makechapterhead}{\\vspace*{50\\p@}}{\\vspace*{10\\p@}}{}{}\\makeatother"), "a patched \\@makechapterhead"),
    ("negative space in a chapter", "squeeze", append(BG, "\\vspace{-2em}"), "negative \\vspace"),
    ("a narrower table is not a squeeze", "squeeze", append(BG, "{\\setlength{\\tabcolsep}{3pt}}"), "!tabcolsep"),
    ("one section under a heading", "outline", sub("content/02-background.tex", "\\section{", "\\subsection{Only one}\n\\section{"), "a lone \\subsection"),
    ("one paragraph under a heading", "outline", append(BG, "\\section{Alone}\n\\paragraph{Only}Text.\n\\section{Next}Text.\n\\section{Last}Text."), "a lone \\paragraph: a section divided"),
    ("a chapter read by its place", "roles", sub("content/03-approach.tex", "\\chapter{Approach}\\label{ch:approach}", "\\chapter{System model}"), "reads as the approach"),
    ("a role no chapter has", "roles", sub("content/04-implementation.tex", "\\label{ch:implementation}", "\\label{ch:approach:build}"), "no implementation chapter"),
    ("AI use declared on the English form with blank rows", "aidecl", sub("content/09-ai-declaration.tex", "\\aibox\\enspace I used", "\\aiboxmarked\\enspace I used"), "every row is still the blank"),
    ("a chapter label that names no role", "roles", sub("content/04-implementation.tex", "\\label{ch:implementation}", "\\label{ch:impl}"), "names no role"),
    ("a chapter without a label", "roles", sub(BG, "\\chapter{Background}\\label{ch:background}", "\\chapter{Background}"), "no role label"),
    ("a named role label counts", "frame", sub("content/03-approach.tex", "\\label{ch:approach}", "\\label{ch:approach:method}"), "!no approach chapter"),
    ("a role spans two chapters", "essentials", both(own_items("content/03-approach.tex", "g"), second_evaluation), "!g:example is not checked"),
    ("tracked build output", "repo-hygiene", track("final.pdf"), "final.pdf: FAIL build output is tracked"),
    ("a tracked minted data file", "repo-hygiene", both(lambda d: (d / "_2EF71E68.data.minted").write_text("{}\n"), track("_2EF71E68.data.minted")), "_2EF71E68.data.minted: FAIL build output is tracked"),
    ("a typed TBD", "markers", append(BG, "The proving time is TBD for now."), "a typed TBD"),
    # sample keys match whole: a paper's own w3c2025vcdm2 is not the template's sample
    ("a key that extends a sample key", "placeholders", both(sub("content/06-related-work.tex", "{lamport1978time}", "{lamport1978time2}"), sub("content/06-related-work.tex", "{w3c2025vcdm}", "{w3c2025vcdm2}")), "!content/06-related-work.tex:32: warn sample citation"),
    ("the word placeholder in prose", "placeholders", append(BG, "A sorry is a placeholder for a missing proof."), "!1 placeholder figure"),
    ("a placeholder figure", "placeholders", append(BG, "\\begin{figure}\\centering Placeholder\\caption{A figure.}\\end{figure}"), "1 placeholder figure"),
    ("a typed citation marker", "markers", append(BG, "This is well known [CITE: the survey]."), "a typed [CITE"),
    ("a gap marker left at the submit phase", "markers", append(BG, "Proving takes \\tbd{the proving time}."), "is still here"),
    ("a TBD inside a todo is not typed into the text", "markers", append(BG, "Text.\\todo{TBD later}"), "!a typed TBD"),
    # a TDK paper of the same year is a companion paper: never cited or linked
    ("a TDK paper of this year cited", "companion", tdk_entry(YEAR), "is a TDK paper of"),
    ("a TDK paper of an earlier year cited", "companion", tdk_entry(YEAR - 1, venue="Scientific Students' Association Report"), "!is a TDK paper of"),
    ("a TDK paper of this year cited across a line break", "companion", both(tdk_entry(YEAR),
        sub(BG, f"~\\cite{{student{YEAR}companion}}", f"~\\citep[Section 2]\n  {{student{YEAR}companion}}")), f"student{YEAR}companion is a TDK paper of"),
    ("a TDK paper of this year in a comment environment", "companion", both(tdk_entry(YEAR),
        sub(BG, CITED, f"\\begin{{comment}}\n{CITED}\n\\end{{comment}}")), "!is a TDK paper of"),
    ("a TDK paper of this year in a todo note", "companion", both(tdk_entry(YEAR),
        sub(BG, CITED, f"Text.\\todo{{Read~\\cite{{student{YEAR}companion}} again.}}")), "!is a TDK paper of"),
    ("a cited entry links an Overleaf project", "companion", tdk_entry(YEAR, venue="Manuscript", url="https://www.overleaf.com/read/abcdefghijkl"), "points at an Overleaf project"),
    ("an Overleaf link in the text", "companion", append(BG, "The draft is at \\url{https://www.overleaf.com/read/abcdefghijkl}."), "links an Overleaf project"),
    ("Overleaf's documentation is no draft", "companion", append(BG, "See \\url{https://www.overleaf.com/learn/latex/Bibliography_management_with_natbib}."), "!Overleaf"),
    ("a same-year TDK repository linked", "companion", append(BG, f"The code is at \\url{{https://github.com/someone/tdk{YEAR % 100:02d}-code}}."), "links the repository of a"),
    ("this paper's own repository, linked in the implementation chapter", "companion", OWN_REPO, "!companion paper"),
    ("this paper's own repository, cited in the implementation chapter", "companion", both(append("bib/references.bib", f"@misc{{owncode, title = {{The Code}}, year = {{{YEAR}}}, url = {{https://github.com/someone/tdk{YEAR % 100:02d}-code}}}}"),
        sub("content/04-implementation.tex", "\\url{https://github.com/TODO}", "\\cite{owncode}")), "!companion paper"),
    ("another same-year repository next to this paper's own", "companion", both(OWN_REPO, append(BG, f"The model is at \\url{{https://github.com/someone/tdk{YEAR % 100:02d}-model}}.")), "links the repository of a"),
    ("the thesis profile skips the companion rule", "companion", tdk_entry(YEAR), "skipped", {"args": "--doc final --phase submit --profile thesis", "exit": 0, "fresh": True}),
    ("a companion paper cited", "companion", append(BG, "A companion paper~\\cite{lamport1978time} verifies the protocol."), "attached to a companion paper"),
    ("a companion paper linked", "companion", append(BG, "The protocol is verified in \\href{https://example.org/paper.pdf}{a companion paper}."), "attached to a companion paper"),
    ("a companion paper named, its tool cited", "companion", append(BG, "A companion paper verifies the protocol in Tamarin~\\cite{lamport1978time}."), "!attached to a companion paper"),
    ("this paper's Zenodo artifact, its release named after the TDK", "companion", both(append("bib/references.bib", f"@misc{{ownartifact,\n  author = {{Di{{\\'a}}k, D{{\\'o}}ra}},\n  title = {{Models and scripts of this paper}},\n  howpublished = {{Zenodo, release {{TDK-Scalability}}}},\n  year = {{{YEAR}}},\n  doi = {{10.5281/zenodo.1234567}}\n}}"),
        append(BG, "The models are archived~\\cite{ownartifact}.")), "!is a TDK paper of"),
    # the citation reader: spaces and line breaks where TeX allows them, nothing from notes
    ("cited key missing after a space", "bib", append(BG, "See~\\cite {nosuchref}."), "nosuchref is in no .bib file"),
    ("cited key missing after a line break", "bib", append(BG, "See~\\cite\n{nosuchref}."), "nosuchref is in no .bib file"),
    ("a sample source cited for itself", "placeholders", both(sub("content/06-related-work.tex", "\\\\\\cite{lamport1978time}", ""), sub("content/06-related-work.tex", "\\\\\\cite{w3c2025vcdm}", ""),
        append(BG, "Clocks follow~\\cite{lamport1978time}.")), "!sample citation"),
    ("cited key missing on the next line", "bib", append(BG, "See~\\cite{lamport1978time,\n  nosuchref}."), "nosuchref is in no .bib file"),
    ("cited key missing after an optional argument and a space", "bib", append(BG, "See~\\citep[Section 2] {nosuchref}."), "nosuchref is in no .bib file"),
    ("a citation in a comment environment is not read", "bib", append(BG, "\\begin{comment}\nSee~\\cite{nosuchref}.\n\\end{comment}"), "!nosuchref"),
    ("a citation in a picture is read", "bib", append(BG, "\\begin{tikzpicture}\\node {Prior work~\\cite{nosuchref}};\\end{tikzpicture}"), "nosuchref is in no .bib file"),
    ("a citation in a code listing is not read", "bib", append(BG, "\\begin{lstlisting}\n\\cite{nosuchref}\n\\end{lstlisting}"), "!nosuchref"),
    ("an access date in a note after a link", "bib", append("bib/references.bib", "@misc{noteurl,\n  author = {{W3C}},\n  title = {A page},\n  year = {2025},\n  url = {https://example.org/},\n  note = {Source: \\url{https://example.org/src}; accessed 2026-10-09}\n}"), "!noteurl: a web source needs its access date"),
    ("a web source without an access date", "bib", append("bib/references.bib", "@misc{noteurl,\n  author = {{W3C}},\n  title = {A page},\n  year = {2025},\n  url = {https://example.org/},\n  note = {Source: \\url{https://example.org/src}}\n}"), "noteurl: a web source needs its access date"),
    ("a web source with editors", "bib", append("bib/references.bib", "@misc{edited,\n  editor = {Ann Editor},\n  title = {A specification},\n  year = {2025},\n  url = {https://example.org/},\n  urldate = {2026-10-09}\n}"), "!edited: a web source names the page's owner"),
    # the phase is one of the lifecycle's seven, wherever it comes from; final is no alias of submit
    ("an old phase name is no alias", "markers", append(BG, "Proving takes \\tbd{the proving time}."), "unknown phase 'final'", {"args": "--doc final --phase final", "exit": 2, "fresh": True}),
    ("the first four phases share a level", "markers", append(BG, "Proving takes \\tbd{the proving time}."), "!is still here", {"args": "--doc final --phase research", "fresh": True}),
    ("an unknown phase stops the lint", "markers", append(BG, "Proving takes \\tbd{the proving time}."), "unknown phase 'fnial'", {"args": "--doc final --phase fnial", "exit": 2, "fresh": True}),
    ("an unknown phase in draft.tex stops the lint", "markers", sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand{\\lintphase}{fnial}"), "from \\lintphase in draft.tex", {"args": "--doc final", "exit": 2}),
    ("an unknown phase on the Checks page", "markers", sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand{\\lintphase}{fnial}"), "The lint did not run", {"args": "overleaf --tex", "exit": 2}),
    # a rule that cannot run says skipped, and --json carries every rule's result
    ("the word placeholder in prose is not counted", "burndown", append(BG, "The prover replaces hashes with placeholders."), '!placeholders\\":1', {"args": "--doc final --phase submit --json"}),
    ("an offline Zenodo check is skipped, not passed", "zenodo", lambda d: None, "zenodo        check   skipped", {"fresh": True}),
    ("an offline portal check is skipped, not passed", "portal", lambda d: None, "portal        check   skipped", {"fresh": True}),
    ("an offline link check is skipped, not passed", "links", lambda d: None, "links         advice  skipped", {"fresh": True}),
    ("a PDF rule without a PDF is skipped", "pdf-margins", lambda d: None, "skipped", {"args": "--doc nosuchdoc --phase submit", "fresh": True}),
    ("json carries the findings of every rule", "bib", append(BG, "See~\\cite{nosuchref}."), '"msg":"cited key nosuchref is in no .bib file","rule":"bib"', {"args": "all --doc final --phase submit --json", "exit": 1}),
    # fixes never edit literal text: code listings, inline verbatim, links, maths
    ("a tilde used for about", "typography", append(BG, "Each record costs ~5,600 cycles."), "prints a space, not 'about'"),
    ("a tie before a number is a tie", "typography", append(BG, "See Table~3 and page~12."), "!prints a space, not 'about'"),
    ("a code listing's Figure~\\ref is the program's text", "crefs", append(BG, "\\begin{lstlisting}\nFigure~\\ref{fig:overview}\n\\end{lstlisting}"), "!typed reference"),
    ("inline verbatim is the program's text", "crefs", append(BG, "The macro \\verb|Figure~\\ref{fig:overview}| is typed as text."), "!typed reference"),
    ("a quote inside verbatim is not rewritten", "typography", append(BG, 'The string \\verb|"abc"| is a literal; "quoted" text follows.'), '!\\verb|\\enquote{abc}|'),
    ("a quote outside verbatim is rewritten", "typography", append(BG, 'The string \\verb|"abc"| is a literal; "quoted" text follows.'), '\\enquote{quoted} text follows'),
    ("a range inside maths is a formula", "typography", append(BG, "The bound $12-18$ holds."), "!with a hyphen"),
    ("that that is grammar, not a doubled word", "typography", append(BG, "The protocol that that process uses is sound."), "!doubled word"),
    ("a doubled word", "typography", append(BG, "The protocol the the process uses is sound."), "doubled word: the the"),
    # the phase declaration is read as TeX reads it
    ("a phase declared across two lines is read", "markers", both(append(BG, "Proving takes \\tbd{the proving time}."), sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand{\\lintphase}\n  {submit}")), "is still here", {"args": "--doc final"}),
    ("a starred declaration is read", "markers", both(append(BG, "Proving takes \\tbd{the proving time}."), sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand*{\\lintphase}{submit}")), "is still here", {"args": "--doc final"}),
    ("a typo across two lines stops the lint", "markers", sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand{\\lintphase}\n  {fnial}"), "unknown phase 'fnial'", {"args": "--doc final", "exit": 2}),
    # links are read as citations are: across line breaks, in the printed text only
    ("an Overleaf link across a line break", "companion", append(BG, "The draft is at \\url\n{https://www.overleaf.com/read/abcdefghijkl}."), "links an Overleaf project"),
    ("an Overleaf link in a comment environment is not read", "companion", append(BG, "\\begin{comment}\n\\url{https://www.overleaf.com/read/abcdefghijkl}\n\\end{comment}"), "!Overleaf"),
    ("an Overleaf link in a todo note is not read", "companion", append(BG, "Text.\\todo{Read \\url{https://www.overleaf.com/read/abcdefghijkl}.}"), "!Overleaf"),
    ("a companion paper in emphasis, cited", "companion", append(BG, "A \\emph{companion paper}~\\cite{lamport1978time} verifies it."), "attached to a companion paper"),
    ("a citation in a todo whose text follows a space", "companion", both(tdk_entry(YEAR), sub(BG, CITED, f"Text.\\todo[inline] {{Read~\\cite{{student{YEAR}companion}} again.}}")), "!is a TDK paper of"),
    # the artifact is an artifact's entry with the DOI in its doi or url field
    ("a publication's Zenodo DOI is not the artifact", "essentials", both(replace_line(EVAL, SETUP, words(120) + " A survey discusses clocks~\\cite{unrelated}."),
        append("bib/references.bib", "@article{unrelated,\n  author = {Other, Author},\n  title = {A survey},\n  journal = {Reports},\n  year = {2025},\n  doi = {10.5281/zenodo.1234567}\n}")), "◕ Setup and artifact\n    help: unrelated is an @article entry with a Zenodo DOI"),
    ("a Zenodo DOI only in a note is not the artifact", "essentials", both(replace_line(EVAL, SETUP, words(120) + " We discuss~\\cite{unrelated}."),
        append("bib/references.bib", "@misc{unrelated,\n  author = {Other, Author},\n  title = {A survey},\n  year = {2025},\n  note = {The archive was once 10.5281/zenodo.1234567}\n}")), "◕ Setup and artifact\n    help: cite the archived artifact"),
    # the gap matrix: every row is a declared requirement, and this work's cells point at results that exist
    ("a gap matrix row that names no requirement", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\ref{req:third}  & Auditable", "\\ref{req:fourth} & Extra & \\gapno & \\gapno & \\gapyes\\,(\\cref{rq:correct}) \\\\\n    \\ref{req:third}  & Auditable")), "req:fourth is a row of the gap matrix but no requirement carries that label"),
    ("this work points at a chapter, not a result", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{sec:scalability})", "\\gapyes\\,(\\cref{ch:background})")), "ch:background is not an evaluation result"),
    ("this work points at a label that does not exist", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{sec:scalability})", "\\gapyes\\,(\\cref{fig:does-not-exist})")), "fig:does-not-exist, which no label defines"),
    ("a pointer with a space after \\cref counts", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{sec:scalability})", "\\gapyes\\,(\\cref {sec:scalability})")), "related ◔●◔"),
    ("a failed requirement still needs evidence", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapno")), "points at no evaluation result"),
    ("a partial result in another cell is not this work's evidence", "essentials", both(filled_gap,
        sub("content/06-related-work.tex", "Fast revocation & \\gapyes", "Fast revocation & \\gapyes\\,(\\cref{rq:correct})"),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct}) \\\\", "\\gappartial \\\\")), "points at no evaluation result"),
    ("a partial result cannot point at a missing label", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gappartial\\,(\\cref{fig:missing-result})")), "fig:missing-result, which no label defines"),
    ("a failed result cannot point at background", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapno\\,(\\cref{ch:background})")), "ch:background is not an evaluation result"),
    ("this work needs a declared status", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "unknown\\,(\\cref{rq:correct})")), "this work's cell needs one status"),
    ("this work cannot report two statuses", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\gapno\\,(\\cref{rq:correct})")), "this work's cell needs one status"),
    ("an N/A result needs a justification", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna")), "N/A cell needs a reason"),
    ("not applicable alone does not justify N/A", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna{} not applicable")), "N/A cell needs a reason"),
    ("an N/A result can explain its scope in the cell", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna{} No revocation operation exists in the offline model")), "related ◔●◔"),
    ("an N/A result can point at a limitation", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna\\,(\\cref{lim:example})")), "related ◔●◔"),
    ("an N/A result can point at the approach's scope", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\paragraph{Out of scope.}\\label{par:out-of-scope} The model has no revocation operation."),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna\\,(\\cref{par:out-of-scope})")), "related ◔●◔"),
    ("an N/A result cannot point at a missing limitation", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna\\,(\\cref{lim:missing})")), "lim:missing, which no label defines"),
    ("an evaluation pointer alone does not justify N/A", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapna\\,(\\cref{rq:correct})")), "N/A cell needs a reason"),
    # The guide's matrix points directly at a theorem in the approach, outside evaluation.
    ("the guide's direct theorem evidence outside evaluation", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\begin{theorem}[Bounded staleness]\\label{thm:stale}\nAn accepted credential was not revoked more than the allowed delay before its check.\n\\end{theorem}"),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{thm:stale})")), "related ◔●◔"),
    ("a lemma outside evaluation is evidence", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{lem:helper})")), "related ◔●◔"),
    ("a theorem's environment determines evidence, not its prefix", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\begin{corollary}\n\\label{sec:bounded-result} Every accepted witness satisfies the bound.\n\\end{corollary}"),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{sec:bounded-result})")), "related ◔●◔"),
    ("a theorem prefix alone is not evidence", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\paragraph{An unproved assertion.}\\label{thm:unproved} This heading is not a theorem."),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{thm:unproved})")), "thm:unproved is not an evaluation result"),
    ("a missing theorem is not evidence", "essentials", both(filled_gap, sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{thm:missing})")), "thm:missing, which no label defines"),
    ("a label after a theorem closes is not theorem evidence", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\begin{theorem} A bounded result. \\end{theorem}\\label{thm:after}"),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{thm:after})")), "thm:after is not an evaluation result"),
    ("a theorem in a note is not evidence", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\todo{\\begin{theorem}\\label{thm:note} A proposed result.\\end{theorem}}"),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{thm:note})")), "thm:note, which no label defines in the printed paper"),
    ("a definition with a theorem label is not result evidence", "essentials", both(filled_gap,
        append("content/03-approach.tex", "\\begin{definition}\\label{thm:definition} A witness is bounded when its age is below the limit.\\end{definition}"),
        sub("content/06-related-work.tex", "\\gapyes\\,(\\cref{rq:correct})", "\\gapyes\\,(\\cref{thm:definition})")), "thm:definition is not an evaluation result"),
    # a rule whose own code fails did not run: exit 2, status error, never ok
    ("a crashed rule stops the lint with exit 2", "sources", sub("scripts/lint/rules-source.lua", 'local bbl = C.readfile(C.bpath(C.opts.doc .. ".bbl"))', 'error("injected by the mutation suite") local bbl = C.readfile(C.bpath(C.opts.doc .. ".bbl"))'), "the rule itself failed", {"args": "--doc final --phase submit", "exit": 2}),
    ("a crashed rule is not ok in the JSON", "sources", sub("scripts/lint/rules-source.lua", 'local bbl = C.readfile(C.bpath(C.opts.doc .. ".bbl"))', 'error("injected by the mutation suite") local bbl = C.readfile(C.bpath(C.opts.doc .. ".bbl"))'), '"ok":false', {"args": "--doc final --phase submit --json", "exit": 2}),
    ("a misspelt title", "spelling", sub("draft.tex", "\\newcommand{\\vikcim}{TODO Title of the paper}", "\\newcommand{\\vikcim}{Revocation and revovation of credentials}"), "revovation"),
    # code is the program's text: no typography slip in \texttt, \lstinline or a verbatim block, and no
    # marker or abbreviation in a verbatim block, an \iffalse region or \verb
    ("a table row's last cell on its own line is not a line break", "typography", append(BG, "\\begin{tabular}{ll}\n  a &\n  the last cell of the row \\\\\n\\end{tabular}"), "!manual line break"),
    ("a space before a colon in \\texttt is code", "typography", append(BG, "The kernel \\texttt{x : Nat} is typed."), "!space before punctuation"),
    ("a space before a colon in \\lstinline is code", "typography", append(BG, "The signature \\lstinline{f : A -> B} is typed."), "!space before punctuation"),
    ("a range in a verbatim block is the program's text", "typography", append(BG, "\\begin{verbatim}\npages 3-4\n\\end{verbatim}"), "!with a hyphen"),
    ("a space before the full stop that ends the line", "typography", append(BG, "The kernel ."), "space before punctuation"),
    ("a TBD in a verbatim block is the program's text", "markers", append(BG, "\\begin{verbatim}\nTBD\n\\end{verbatim}"), "!a typed TBD"),
    ("a TBD in a fancyvrb Verbatim block is the program's text", "markers", append(BG, "\\begin{Verbatim}\nTBD\n\\end{Verbatim}"), "!a typed TBD"),
    ("an XXX under \\iffalse never prints", "markers", append(BG, "\\iffalse\nXXX hidden\n\\fi"), "!a typed XXX"),
    ("a TBD in inline verbatim is the program's text", "markers", append(BG, "The value \\verb|TBD| is literal."), "!a typed TBD"),
    ("an abbreviation in a verbatim block is the program's text", "acronyms", append(BG, "\\begin{verbatim}\nZKP\n\\end{verbatim}"), "!ZKP typed by hand"),
    ("an abbreviation under \\iffalse never prints", "acronyms", append(BG, "\\iffalse\nEvery ZKP is short.\n\\fi"), "!ZKP typed by hand"),
    # glossaries-extra accepts \newacronym next to \newabbreviation
    ("an entry declared with \\newacronym", "acronyms", both(append("content/glossary.tex", "\\newacronym{mpc}{MPC}{multi-party computation}"), append(BG, "We use \\gls{mpc} here.")), "!mpc is not declared"),
    ("a \\newacronym short form typed by hand", "acronyms", both(append("content/glossary.tex", "\\newacronym{mpc}{MPC}{multi-party computation}"), append(BG, "Every MPC run ends.")), "MPC typed by hand"),
    # the job summary: the plain run writes it; --tex (every XeLaTeX pass) and --json do not
    ("the plain run writes the job summary", "markers", lambda d: None, "| Group | Status | Check | Rule | Findings |", {"args": "all --doc final --phase submit", "env": {"GITHUB_STEP_SUMMARY": "/dev/stdout"}, "fresh": True}),
    ("the Checks page run leaves the job summary alone", "markers", lambda d: None, "!| Group | Status |", {"args": "overleaf --tex --doc final", "env": {"GITHUB_STEP_SUMMARY": "/dev/stdout"}, "fresh": True}),
    ("the JSON run leaves the job summary alone", "markers", lambda d: None, "!| Group | Status |", {"args": "all --doc final --phase submit --json", "env": {"GITHUB_STEP_SUMMARY": "/dev/stdout"}, "exit": 1, "fresh": True}),
    # the main text's first page comes from the .toc's first numbered chapter, whatever its title;
    # without a .toc the outline's titles still find it
    ("the main text is counted without a .toc", "pdf-pages", lambda d: (d / "final.toc").unlink(), "main text is", {"fresh": True}),
    # the PDF rules on a PDF of known text (pdf_with): a placeholder is a whole word, and no PDF is a skip
    ("a placeholder word printed in the PDF", "pdf-parts", pdf_with("tiny.pdf", [(700, "The proving time is TBD for now.")]), "TBD is printed in the PDF", {"args": "--doc tiny --phase submit"}),
    ("a roman numeral is not the XXX placeholder", "pdf-parts", pdf_with("tiny.pdf", [(700, "XXXVI. OTDK, Vol. TBDX")]), "!is printed in the PDF", {"args": "--doc tiny --phase submit"}),
    ("an overall share its justification contradicts", "aidecl", both(
        sub("content/09-ai-declaration.tex", "with respect to the substantive part of the work)}} & --", "with respect to the substantive part of the work)}} & 30\\%"),
        sub("content/09-ai-declaration.tex", "overall value:} TODO", "overall value:} About 35\\% of the work came from the model.")), "the overall share is 30%, its justification says 35%"),
    ("a missing AI declaration fails", "pdf-parts", pdf_with("tiny.pdf", [(700, "Abstract Kivonat Contents Budapest University of Technology")]), "missing from the PDF: generat", {"args": "--doc tiny --phase submit"}),
    ("an assistant's citation marker printed in the PDF", "pdf-parts", pdf_with("tiny.pdf", [(700, "Reference number: 83303. :contentReference[oaicite:0]index=0.")]), "citation marker (oaicite) is printed in the PDF", {"args": "--doc tiny --phase submit"}),
    ("an AI declaration headed in English is present", "pdf-parts", pdf_with("tiny.pdf", [(700, "Declaration on the Use of Generative Artificial Intelligence")]), "!missing from the PDF: generat", {"args": "--doc tiny --phase submit"}),
    ("a gap marker printed in the final build fails", "pdf-parts", pdf_with("tiny.pdf", [(700, "Proving takes [missing] on a laptop.")]), "[missing] is printed in the PDF", {"args": "--doc tiny --phase submit"}),
    ("a todo printed in the final build fails", "pdf-parts", pdf_with("tiny.pdf", [(700, "TODO: the proving time")]), "1 TODO still printed in the PDF", {"args": "--doc tiny --phase submit"}),
    ("a todo printed in the draft is a notice", "pdf-parts", pdf_with("draft.pdf", [(700, "TODO: the proving time")]), "the draft shows them", {"args": "--doc draft --phase submit"}),
    # a Type 3 font, as a figure export brings, prints in the cases seen: a warning that names the export setting, not a failure
    ("a Type 3 font is a warning", "pdf-file", pdf_with("tiny.pdf", [(700, "Some text."), (650, "aaa", 12, 72, 3)], ("Helvetica", "Courier", "Type3")), " warn 1 Type 3 font", {"args": "--doc tiny --phase submit"}),
    # pdf_with's page declares Helvetica and Courier, neither embedded, and draws only the first: a figure export declares fonts it never draws
    ("a font that draws text and is not embedded fails", "pdf-file", pdf_with("tiny.pdf", [(700, "Some text.")]), "FAIL font not embedded: Helvetica", {"args": "--doc tiny --phase submit"}),
    # pdffonts prints a name with its spaces, and the name is read by the header's columns
    ("a font name with spaces that draws text and is not embedded fails", "pdf-file", pdf_with("tiny.pdf", [(700, "Some text.")], ("Times#20New#20Roman", "Courier")), "FAIL font not embedded: Times New Roman", {"args": "--doc tiny --phase submit"}),
    # a PDF that forbids copying its text is read all the same, so its fonts are known to draw text or not
    ("a copy-locked PDF still reports its fonts that are not embedded", "pdf-file", pdf_with("tiny.pdf", [(700, "Some text.")], locked=True), "FAIL font not embedded: Helvetica", {"args": "--doc tiny --phase submit"}),
    ("a font declared but never drawn is not a finding", "pdf-file", pdf_with("tiny.pdf", [(700, "Some text.")]), "!font not embedded: Courier", {"args": "--doc tiny --phase submit"}),
    # the title and the author metadata are two errors, so one finding for Helvetica's two font objects is three
    ("a font name in several font objects is one finding", "pdf-file", pdf_with("tiny.pdf", [(700, "Some text."), (680, "More text.", 12, 72, 2)], ("Helvetica", "Helvetica", "Courier")), "3 error(s)", {"args": "--doc tiny --phase submit"}),
    # the body font's family, read from the PDF: serifs off the usual list are serifs, and cm-super's sans is still not one
    ("Junicode is a serif", "pdf-font", pdf_with("tiny.pdf", pitched([14] * 12), ("Junicode",)), "body font is Junicode, a serif", {"args": "--doc tiny --phase submit", "exit": 0}),
    ("cm-super's roman is a serif", "pdf-font", pdf_with("tiny.pdf", pitched([14] * 12), ("SFRM1200",)), "body font is SFRM1200, a serif", {"args": "--doc tiny --phase submit", "exit": 0}),
    ("cm-super's sans is not a serif", "pdf-font", pdf_with("tiny.pdf", pitched([14] * 12), ("SFSS1200",)), "body font SFSS1200 is not a serif", {"args": "--doc tiny --phase submit", "exit": 1}),
    # a Word table of contents is headed "Table of contents" or "Tartalom"; the bare word on its own line, as "Tartalom" opens many a sentence
    ("a table of contents headed in Word's English", "pdf-parts", pdf_with("tiny.pdf", [(700, "Table of contents")]), "!no table of contents", {"args": "--doc tiny --phase submit"}),
    ("a table of contents headed in Word's Hungarian", "pdf-parts", pdf_with("tiny.pdf", [(700, "Tartalom"), (680, "1 Bevezetes ............ 3")]), "!no table of contents", {"args": "--doc tiny --phase submit"}),
    # a column headed Tartalom stands alone on its line too: its rows end in no page number
    ("a table column headed Tartalom is no table of contents", "pdf-parts", pdf_with("tiny.pdf", [(700, "Tartalom"), (680, "A kulcs es a lejarat ideje")]), "no table of contents", {"args": "--doc tiny --phase submit"}),
    ("the word Tartalom in a sentence is no table of contents", "pdf-parts", pdf_with("tiny.pdf", [(700, "Tartalom alapu szures")]), "no table of contents", {"args": "--doc tiny --phase submit"}),
    ("pdf-parts without a PDF is skipped", "pdf-parts", lambda d: None, "skipped", {"args": "--doc nosuchdoc --phase submit", "fresh": True}),
    # a math script is set small by design and touches its base; a figure label stands alone
    ("a math subscript is not small text", "pdf-smalltext", pdf_with("tiny.pdf", [(700, "w", 10, 72), (698, "t+1", 6, 80)]), "!below 10 pt", {"args": "--doc tiny --phase submit", "exit": 0}),
    ("a figure label below 10 pt still warns", "pdf-smalltext", pdf_with("tiny.pdf", [(700, "w", 10, 72), (500, "0.5", 9, 300)]), "1 text runs below 10 pt", {"args": "--doc tiny --phase submit", "exit": 0}),
    # the line pitch is the most common one (14 here: 8 of 14, 7 of 20, 6 of 26, whose median is 20), and too few lines are a warning
    ("the line pitch is the most common pitch, not the median", "pdf-spacing", pdf_with("tiny.pdf", pitched([14, 14, 20, 26, 14, 20, 26, 14, 14, 20, 26, 14, 20, 26, 14, 20, 26, 14, 20, 26, 20])), "pitch=14.0pt", {"args": "--doc tiny --phase submit", "exit": 0}),
    # a page number low on the page is not text in the margin, in roman numerals too (the abstracts' i, ii)
    ("a roman page number is not text in the bottom margin", "pdf-margins", pdf_with("tiny.pdf", pitched([14] * 12) + [(10, "ii")]), "!on page 1;", {"args": "--doc tiny --phase submit"}),
    # a page number above the page's last tenth (an off-template page geometry) is not the text's edge either: text ending 42 mm up fails even with a number at 32 mm
    # a lone number in the lower fifth that is not the page's lowest run, such as a table's last cell, is text: here it overflows the right margin
    ("a number above the page number is text", "pdf-margins", pdf_with("tiny.pdf", pitched([14] * 12) + [(150, "123456", 12, 520), (40, "3")]), "right margin is 12.3", {"args": "--doc tiny --phase submit"}),
    ("a page number well above the page edge does not hide a wide bottom margin", "pdf-margins", pdf_with("tiny.pdf", pitched([14] * 47) + [(92, "27")]), "bottom margin is at least 4", {"args": "--doc tiny --phase submit", "exit": 1}),
    # a listing's last run starts past the text column: text at submit, where no margin note is left, and taken for a note in a draft
    ("a listing run past the column is text at submit", "pdf-margins", pdf_with("tiny.pdf", pitched([14] * 12) + [(400, "values and th", 12, 470, 2)]), "right margin is 10.9", {"args": "--doc tiny --phase submit"}),
    ("a run past the column is a margin note in a draft", "pdf-margins", pdf_with("tiny.pdf", pitched([14] * 12) + [(400, "values and th", 12, 470, 2)]), "!right margin is 10.9", {"args": "--doc tiny --phase polish"}),
    ("too few lines to measure the pitch is a warning", "pdf-spacing", pdf_with("tiny.pdf", pitched([20, 20, 20, 20, 20])), "only 5 line pitches to measure", {"args": "--doc tiny --phase submit", "exit": 0}),
    # an overfull box is placed at the source lines the log names, so a lint-ignore there silences it; under a point it is invisible
    ("an overfull box at its source lines", "overfull", append("final.log", "(./content/02-background.tex\nOverfull \\hbox (12.5pt too wide) in paragraph at lines 7--9\n[]\\TU/TeXGyreTermes(0)/m/n/12 Some text\n)"), "content/02-background.tex:7: FAIL overfull by 12.5pt at lines 7-9"),
    ("an overfull box silenced where it is", "overfull", both(append("final.log", "(./content/02-background.tex\nOverfull \\hbox (12.5pt too wide) in paragraph at lines 7--9\n[]\\TU/TeXGyreTermes(0)/m/n/12 Some text\n)"),
        tag_line(BG, 7, "lint-ignore: overfull the long identifier stays")), "!overfull by"),
    ("an overfull box under a point is invisible", "overfull", append("final.log", "(./content/02-background.tex\nOverfull \\hbox (0.4pt too wide) in paragraph at lines 7--9\n[]\\TU/TeXGyreTermes(0)/m/n/12 Some text\n)"), "!overfull by"),
    # the phase declaration is trimmed wherever it is read
    ("the date raises a declared phase", "markers", append(BG, "Proving takes \\tbd{the proving time}."), "is still here", {"args": "--doc final", "env": {"LINT_DATE": "2026-10-31"}}),
    ("--phase is taken as given whatever the date", "markers", append(BG, "Proving takes \\tbd{the proving time}."), "!is still here", {"args": "--doc final --phase plan", "env": {"LINT_DATE": "2026-10-31"}}),
    ("a phase with spaces around it is the phase", "markers", both(append(BG, "Proving takes \\tbd{the proving time}."), sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand{\\lintphase}{ submit }")), "is still here", {"args": "--doc final"}),
    ("a phase with spaces around it keeps the frame", "frame", sub("draft.tex", "\\newcommand{\\lintphase}{plan}", "\\newcommand{\\lintphase}{ draft }"), "!no \\lintphase", {"args": "--doc final"}),
]


ARGS = "--doc final --phase submit"


def lint(d, rule, args=ARGS, env=None):
    """The rule's output and exit. args starting with a subcommand (overleaf, all) replace the rule.
    The cases read the lint's plain output, so GitHub's variables are kept from it: under
    GITHUB_ACTIONS the lint prints workflow commands instead, with the help on the annotation."""
    cmd = args if args.split()[0] in ("overleaf", "all", "source") else f"{rule} {args}"
    # a date before October, so the calendar does not raise a declared phase; a case may set its own
    env = {"LINT_DATE": "2026-06-01", **(env or {})}
    plain = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    plain.update(env or {})
    if shutil.which("texlua"):
        r = subprocess.run(["sh", "-c", f"LINT_OFFLINE=1 texlua scripts/lint.lua {cmd} 2>&1"], cwd=d, text=True, capture_output=True, env=plain)
    else:
        envargs = [x for k, v in (env or {}).items() for x in ("-e", f"{k}={v}")]
        r = subprocess.run(["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", *envargs, "-v", f"{d}:/w", "-w", "/w", IMAGE,
                            "sh", "-c", f"LINT_OFFLINE=1 texlua scripts/lint.lua {cmd} 2>&1"],
                           text=True, capture_output=True)
    return r.stdout, r.returncode


def ran(out, code, rule, opts):
    """None when the lint ran as the case expects, else what went wrong."""
    want = opts.get("exit")
    if want is not None and code != want:
        return f"exit {code}, expected {want}"
    if want is None and code not in (0, 1):
        return f"exit {code}: the lint did not run"
    if want == 2:
        return None
    if "the rule itself failed" in out:
        return "the rule itself failed"
    if "--tex" in opts.get("args", ""):
        return None if "\\section*{Other checks}" in out else "no Checks page"
    if "--json" in opts.get("args", ""):
        try:
            rules = json.loads(out)["rules"]
        except (ValueError, KeyError):
            return "the output is not one JSON document"
        return None if any(r["rule"] == rule for r in rules) else "no JSON result for the rule"
    if not re.search(rf"^(?:ok  |FAIL|    ) {re.escape(rule)} +(?:check|advice|count) ", out, re.M):
        return "no summary line for the rule"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("built", type=Path, nargs="?", default=TEMPLATE)
    ap.add_argument("--only")
    a = ap.parse_args()
    if not (a.built / "final.aux").exists():
        sys.exit(f"error: {a.built} has no final build (run make final first)")
    work = Path(tempfile.mkdtemp(prefix="lint-mut-"))
    base = work / "base"
    shutil.copytree(a.built, base, ignore=shutil.ignore_patterns(".git", "_minted-*", "svg-inkscape", "review-bundle", "skim"))
    shutil.rmtree(base / "scripts"); shutil.copytree(TEMPLATE / "scripts", base / "scripts")
    baseline = {}
    missed = 0
    for name, rule, edit, expect, *rest in MUTATIONS:
        opts = rest[0] if rest else {}
        if a.only and a.only != name:
            continue
        args = opts.get("args", ARGS)
        negate = expect.startswith("!")
        if not opts.get("fresh"):
            if (rule, args) not in baseline:
                baseline[rule, args] = lint(base, rule, args, opts.get("env"))
            out, code = baseline[rule, args]
            why = ran(out, code, rule, {k: v for k, v in opts.items() if k != "exit"}) if opts.get("exit") != 2 else None
            if why:
                missed += 1
                print(f"BROKE {rule:13s} {name}: the unmutated template: {why}")
                continue
            if not negate and expect in out:
                print(f"SKIP  {name}: the unmutated template already prints {expect!r}")
                continue
        d = work / re.sub(r"\W+", "-", name)
        shutil.copytree(base, d)
        try:
            edit(d)
        except (SystemExit, Exception) as e:  # the template moved under the mutation: report it, run the rest
            missed += 1
            print(f"STALE {rule:13s} {name}: {e}")
            shutil.rmtree(d)
            continue
        out, code = lint(d, rule, args, opts.get("env"))
        # a case that needs a tool this image lacks (aspell) is reported as skipped, not as a miss
        if opts.get("may_skip") and opts["may_skip"] in out:
            print(f"SKIP  {rule:13s} {name}: {opts['may_skip']} here")
            shutil.rmtree(d)
            continue
        why = ran(out, code, rule, {k: v for k, v in opts.items() if k != "may_skip"})
        ok = why is None and ((expect[1:] not in out) if negate else (expect in out))
        missed += not ok
        print(f"{'ok  ' if ok else 'MISS'}  {rule:13s} {name}")
        if not ok:
            print(f"      {why or 'expected ' + repr(expect)}; exit {code}; the rule printed:\n" + "\n".join("        " + l for l in out.splitlines()[-8:]))
        shutil.rmtree(d)
    shutil.rmtree(work)
    print(f"{missed} missed")
    sys.exit(1 if missed else 0)


if __name__ == "__main__":
    main()
