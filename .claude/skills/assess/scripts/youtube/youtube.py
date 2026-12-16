"""Find YouTube videos about a product and save what is said in them, with the comments.

    youtube.py search "rab downpour jacket review" [how many]
    youtube.py get OUT_DIR VIDEO_ID [VIDEO_ID ...]
    youtube.py build        make the Docker image afresh, when YouTube stops answering

Needs Docker; the image is built on first use from the Dockerfile beside this file.
Only the original language is asked for: translated tracks are soon refused (429).
A video already saved is skipped, so a run that was cut short can simply be repeated.
At a refusal it stops and prints YouTube's own words. "Confirm you're not a bot" is a check, not a
rate limit: do not look for a way round it (cookies, other clients), and do not turn to the user's Chrome.
It came after about fifteen videos in December 2026 and was still on nine hours later.
Writes OUT_DIR/<id>.md: title, channel, date, description, transcript, comments without names.
"""
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

IMAGE = "outdoor-deals-youtube"
WATCH = "https://www.youtube.com/watch?v="
PAUSE = 60  # seconds between videos, out of politeness: it is not known what sets the check off


def build(*options):
    here = str(Path(__file__).resolve().parent)
    subprocess.run(["docker", "build", *options, "-t", IMAGE, here], check=True)


def yt_dlp(*args, folder=None):
    if subprocess.run(["docker", "image", "inspect", IMAGE], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode:
        build()
    mount = ["-v", "%s:/out" % folder] if folder else []
    return subprocess.run(["docker", "run", "--rm", *mount, IMAGE, *args],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)


def search(query, count="15"):
    done = yt_dlp("--flat-playlist", "--print", "%(id)s | %(duration_string)s | %(channel)s | %(title)s",
                  "ytsearch%s:%s" % (count, query))
    print(done.stdout or done.stderr)


def spoken(track):
    """The words of a json3 subtitle track, a paragraph with its time about once a minute."""
    paragraphs, start = [], None
    for event in track.get("events", []):
        text = "".join(seg.get("utf8", "") for seg in event.get("segs", [])).strip()
        if not text:
            continue
        at = event["tStartMs"] // 1000
        if start is None or at - start >= 60:
            start = at
            paragraphs.append("[%d:%02d]" % divmod(at, 60))
        paragraphs[-1] += " " + re.sub(r"\s+", " ", text)
    return "\n\n".join(paragraphs)


def get(out, *ids):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for video in ids:
        if (out / (video + ".md")).exists():
            continue
        with tempfile.TemporaryDirectory(dir=str(out.resolve())) as folder:
            done = yt_dlp("--skip-download", "--write-info-json", "--write-comments", "--write-subs",
                          "--write-auto-subs", "--sub-langs", ".*-orig", "--ignore-errors",
                          "--extractor-args", "youtube:max_comments=200", "--sub-format", "json3",
                          "-o", "/out/%(id)s", WATCH + video, folder=folder)
            if "429" in done.stderr or "not a bot" in done.stderr:
                said = [line for line in done.stderr.splitlines() if "429" in line or "not a bot" in line]
                sys.exit("YouTube refuses at %s: %s" % (video, said[0]))
            info = Path(folder, video + ".info.json")
            if not info.exists():
                print(video, "FAILED:", done.stderr.strip()[-400:])
                continue
            data = json.loads(info.read_text(encoding="utf-8"))
            tracks = {path.name.split(".")[-2]: path for path in Path(folder).glob("*.json3")}
            lang = next(iter(sorted(tracks)), None)
            text = spoken(json.loads(tracks[lang].read_text(encoding="utf-8"))) if lang else "(no subtitles)"
            comments = ["%s- %s" % ("" if c.get("parent") == "root" else "  ", " ".join(c["text"].split()))
                        for c in data.get("comments") or []]
        (out / (video + ".md")).write_text(
            "# %s\n\n%s | %s | %s%s\n\n%s\n\n## Transcript (%s)\n\n%s\n\n## Comments (%d)\n\n%s\n" % (
                data["title"], data.get("channel"), data.get("upload_date"), WATCH, video,
                data.get("description", ""), lang, text, len(comments), "\n".join(comments)),
            encoding="utf-8")
        print(video, data["title"], "| words", len(text.split()), "| comments", len(comments), flush=True)
        time.sleep(PAUSE)


if __name__ == "__main__":
    command, rest = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if command == "build":
        build("--no-cache", "--pull")
    elif command in ("search", "get") and len(rest) >= (1 if command == "search" else 2):
        {"search": search, "get": get}[command](*rest)
    else:
        sys.exit(__doc__)
