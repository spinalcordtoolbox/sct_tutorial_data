"""
Extract SCT commands from text files or from the live course deck.

To compare the course deck against the script (e.g. after each deck edit):

    pip install python-pptx
    python .github/workflows/scripts/extract_sct.py --deck --compare single_subject/batch_single_subject.sh

`--deck` defaults to the course deck. It also takes another deck ID or URL
(the deck must be shared as "Anyone with the link can view"), or a
downloaded `.pptx` file for offline runs. Only the slides' text boxes are
read, not the speaker notes. Accepted differences are listed, with their
reasons, in `known_differences.txt`.
"""
import argparse
import difflib
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

COURSE_DECK_ID = "1QOtSp75yDt19VFF4k3vksUA28yUMWqfkcBnsnMuNkek"
KNOWN_DIFFERENCES = Path(__file__).resolve().parent / "known_differences.txt"
PPTX_TYPE ="application/vnd.openxmlformats-officedocument.presentationml.presentation"


def read_text_files(paths):
    for path in paths:
        with open(path, "r", encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                yield f"{path}:{n}", line


def download_deck(deck, dest):
    m = re.search(r"/presentation/d/([A-Za-z0-9_-]+)", deck)
    deck_id = m.group(1) if m else deck
    url = f"https://docs.google.com/presentation/d/{deck_id}/export/pptx"
    with urllib.request.urlopen(url, timeout=600) as resp:
        if resp.headers.get_content_type() != PPTX_TYPE:
            sys.exit(f"Could not download {url} (got {resp.headers.get_content_type()} from {resp.geturl()}). "
                     "Share the deck as \"Anyone with the link can view\", or pass a downloaded .pptx file.")
        Path(dest).write_bytes(resp.read())


def iter_shapes(shapes):
    for shape in shapes:
        if shape.shape_type == 6:  # MSO_SHAPE_TYPE.GROUP
            yield from iter_shapes(shape.shapes)
        else:
            yield shape


def read_deck(deck):
    from pptx import Presentation  # only needed for the deck
    with tempfile.TemporaryDirectory() as tmp:
        pptx_path = deck
        if not deck.endswith(".pptx"):
            pptx_path = Path(tmp, "deck.pptx")
            download_deck(deck, pptx_path)
        slides = Presentation(str(pptx_path)).slides
    for n, slide in enumerate(slides, 1):
        for shape in iter_shapes(slide.shapes):
            if shape.has_text_frame:
                for line in shape.text_frame.text.replace("\v", "\n").split("\n"):
                    yield f"slide {n}", line


def extract_sct_commands(lines):
    results = []

    for loc, line in lines:
        stripped = line.lstrip()
        if stripped.startswith("# sct_"):
            stripped = stripped[2:]
        # Find relavent SCT commands to compare
        if (stripped.startswith("sct_")
                # sct commands must have command + arg + value (3)
                # this excludes slide subtitles like "sct_slide ..."
                and len(stripped.split(" ")) >= 3
                # and a file or folder argument; this excludes slide titles
                # like "sct_process_segmentation -plot-normative 1"
                and any(re.search(r"[./~$]", arg) for arg in stripped.split()[1:])
                # exclude lines with <> which are likely placeholders
                and not ("<" in stripped and ">" in stripped)
                # exclude sct_download_data (data already present)
                and not stripped.startswith("sct_download_data")
                # exclude sct_run_batch (handled in .yml workflow)
                and not stripped.startswith("sct_run_batch")):
            results.append((loc, stripped.rstrip()))

    return results


def compare(script_cmds, deck_cmds, known=()):
    """Print a diff of the unique commands (`-` script only, `+` deck only), with where each one appears.

    Differences listed in `known` are accepted, and not printed.
    """
    where = {}
    for sign, cmds in (("-", script_cmds), ("+", deck_cmds)):
        for loc, cmd in cmds:
            where.setdefault((sign, cmd), []).append(loc.rsplit(" ", 1)[-1].rsplit(":", 1)[-1])
    diff = [line for line in difflib.unified_diff(sorted({c for _, c in script_cmds}),
                                                  sorted({c for _, c in deck_cmds}), lineterm="", n=0)
            if line[:1] in "-+" and line[:3] not in ("---", "+++")]
    accepted = [line for line in diff if line in known]
    diff = [line for line in diff if line not in known]
    for line in diff:
        label = "line" if line[0] == "-" else "slide"
        print(f"{line}    ({label} {', '.join(where[line[0], line[1:]])})")
    for line in sorted(set(known) - set(accepted)):
        print(f"Accepted difference no longer seen (remove it from {KNOWN_DIFFERENCES.name}): {line}")
    print(f"{len(diff)} differences, {len(accepted)} accepted ({len(script_cmds)} commands in the script, "
          f"{len(deck_cmds)} on the slides)", file=sys.stderr)
    return 1 if diff else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract SCT commands "
                                                 "from TXT files or the course deck.")
    parser.add_argument("files", nargs="*", help="Input text files")
    parser.add_argument("--deck", nargs="?", const=COURSE_DECK_ID,
                        help="Read the slides of a Google Slides deck (ID or URL; the course deck if no value), "
                             "or of a .pptx file")
    parser.add_argument("--compare", metavar="SCRIPT",
                        help="Print the commands that differ between SCRIPT and the deck (needs --deck)")
    parser.add_argument("-o", "--output", help="Optional output file")
    args = parser.parse_args()
    if bool(args.files) == bool(args.deck) or (args.compare and not args.deck):
        parser.error("pass either text files, or --deck (with or without --compare)")

    results = extract_sct_commands(read_deck(args.deck) if args.deck else read_text_files(args.files))
    if args.compare:
        known = [line.rstrip() for line in KNOWN_DIFFERENCES.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")]
        sys.exit(compare(extract_sct_commands(read_text_files([args.compare])), results, known))
    if args.output:
        Path(args.output).write_text("\n".join(cmd for _, cmd in results), encoding="utf-8")
    else:
        print("\n".join(cmd for _, cmd in results))
