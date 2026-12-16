"""Find YouTube videos about a product and save what their viewers say.

    youtube.py search "rab downpour jacket review" [how many, up to 50]
    youtube.py get OUT_DIR VIDEO_ID [VIDEO_ID ...]
    youtube.py speech OUT_DIR VIDEO_ID [VIDEO_ID ...]
    youtube.py build        make the Docker image for `speech` afresh

`search` and `get` use the YouTube Data API, which is meant for programs. The key is in KEY_FILE,
outside the repository, and travels in a header so that it never shows in an address or an error.
The daily allowance is 10 000 units: a search costs 101, a video with its comments usually 2 to 10.
`get` writes OUT_DIR/<id>.md: title, channel, date, description, comments without names. A video
already saved is skipped, so a run that was cut short can simply be repeated.

The API does not give away what is said in other people's videos. `speech` asks for that with yt-dlp in
Docker and writes OUT_DIR/<id>.speech.md. In December 2026 YouTube began to answer it with "confirm
you're not a bot" after about fifteen videos and kept to it the next morning. Then it stops: do not
look for a way round the check (cookies, other clients), and do not turn to the user's Chrome.
"""
import html
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

KEY_FILE = Path.home() / ".config" / "outdoor-deals" / "youtube-key"
API = "https://www.googleapis.com/youtube/v3/"
WATCH = "https://www.youtube.com/watch?v="
THREAD_PAGES = 3  # of a hundred comments each, the most relevant first
IMAGE = "outdoor-deals-youtube"
PAUSE = 60  # seconds between videos in `speech`: it is not known what sets the check off


class Refused(Exception):
    """The API said no; reason is its own short word for why."""

    def __init__(self, reason, message):
        super().__init__("%s: %s" % (reason, message))
        self.reason = reason


def ask(resource, **query):
    try:
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        sys.exit("No key for the YouTube Data API in %s" % KEY_FILE)
    request = urllib.request.Request(API + resource + "?" + urllib.parse.urlencode(query),
                                     headers={"X-Goog-Api-Key": key})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as exc:
        try:
            error = json.load(exc)["error"]
            reason = (error.get("errors") or [{}])[0].get("reason", str(exc.code))
            message = re.sub(r"<[^>]+>", "", error.get("message", ""))
        except (ValueError, KeyError):
            reason, message = str(exc.code), exc.reason
        raise Refused(reason, message)


def length(iso):
    """PT1H2M3S as 1:02:03."""
    hours, minutes, seconds = (int(re.search(r"(\d+)" + unit, iso).group(1)) if re.search(r"\d" + unit, iso)
                               else 0 for unit in "HMS")
    return "%d:%02d:%02d" % (hours, minutes, seconds) if hours else "%d:%02d" % (minutes, seconds)


def details(ids):
    found = ask("videos", part="snippet,contentDetails,statistics", id=",".join(ids))["items"]
    return {video["id"]: video for video in found}


def search(query, count="15"):
    hits = ask("search", part="id", type="video", q=query, maxResults=min(int(count), 50))["items"]
    ids = [hit["id"]["videoId"] for hit in hits]
    known = details(ids) if ids else {}
    for video in (known[i] for i in ids if i in known):
        about = video["snippet"]
        print(" | ".join((video["id"], about["publishedAt"][:10], length(video["contentDetails"].get("duration", "")),
                          "%s comments" % video["statistics"].get("commentCount", "no"),
                          about["channelTitle"], html.unescape(about["title"]))))


def pages(resource, most, **query):
    for _ in range(most):
        answer = ask(resource, maxResults=100, textFormat="plainText", **query)
        yield from answer["items"]
        if "nextPageToken" not in answer:
            return
        query["pageToken"] = answer["nextPageToken"]


def line(comment, indent=""):
    about = comment["snippet"]
    return "%s- (%s) %s" % (indent, about["publishedAt"][:10], " ".join(about["textDisplay"].split()))


def discussion(video, author):
    """Comments with their replies, oldest reply first. The video's author is marked, nobody is named."""
    def said(comment, indent=""):
        own = comment["snippet"].get("authorChannelId", {}).get("value") == author
        return line(comment, indent).replace(") ", ", the author) ", 1) if own else line(comment, indent)

    lines = []
    for thread in pages("commentThreads", THREAD_PAGES, part="snippet,replies", videoId=video, order="relevance"):
        lines.append(said(thread["snippet"]["topLevelComment"]))
        replies = thread.get("replies", {}).get("comments", [])
        if thread["snippet"]["totalReplyCount"] > len(replies):
            # A thread carries only its first few replies.
            replies = list(pages("comments", 1, part="snippet", parentId=thread["id"]))
        lines += [said(reply, "  ") for reply in sorted(replies, key=lambda r: r["snippet"]["publishedAt"])]
    return lines


def get(out, *ids):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for video in ids:
        if (out / (video + ".md")).exists():
            continue
        data = details([video]).get(video)
        if not data:
            print(video, "no such video")
            continue
        about = data["snippet"]
        try:
            comments = discussion(video, about["channelId"])
        except Refused as exc:
            if exc.reason != "commentsDisabled":
                raise
            comments = ["(comments are switched off)"]
        (out / (video + ".md")).write_text("# %s\n\n%s | %s | %s | %s%s\n\n%s\n\n## Comments (%d)\n\n%s\n" % (
            about["title"], about["channelTitle"], about["publishedAt"][:10],
            length(data["contentDetails"].get("duration", "")), WATCH, video,
            about.get("description", ""), len(comments), "\n".join(comments)), encoding="utf-8")
        print(video, about["title"], "| comments", len(comments), flush=True)


def build(*options):
    here = str(Path(__file__).resolve().parent)
    subprocess.run(["docker", "build", *options, "-t", IMAGE, here], check=True)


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


def speech(out, *ids):
    if subprocess.run(["docker", "image", "inspect", IMAGE], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode:
        build()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for video in ids:
        target = out / (video + ".speech.md")
        if target.exists():
            continue
        with tempfile.TemporaryDirectory(dir=str(out.resolve())) as folder:
            # Only the original language: translated tracks are refused (429).
            done = subprocess.run(
                ["docker", "run", "--rm", "-v", "%s:/out" % folder, IMAGE, "--skip-download", "--write-subs",
                 "--write-auto-subs", "--sub-langs", ".*-orig", "--sub-format", "json3",
                 "-o", "/out/%(id)s", WATCH + video],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            said = [line for line in done.stderr.splitlines() if "429" in line or "not a bot" in line]
            if said:
                sys.exit("YouTube refuses at %s: %s" % (video, said[0]))
            track = next(iter(sorted(Path(folder).glob("*.json3"))), None)
            if not track:
                print(video, "no speech:", done.stderr.strip()[-300:])
                continue
            text = spoken(json.loads(track.read_text(encoding="utf-8")))
        target.write_text("%s%s (%s)\n\n%s\n" % (WATCH, video, track.name.split(".")[-2], text), encoding="utf-8")
        print(video, "| words", len(text.split()), flush=True)
        time.sleep(PAUSE)


if __name__ == "__main__":
    command, rest = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    try:
        if command == "build":
            build("--no-cache", "--pull")
        elif command == "search" and rest:
            search(*rest)
        elif command in ("get", "speech") and len(rest) >= 2:
            {"get": get, "speech": speech}[command](*rest)
        else:
            sys.exit(__doc__)
    except Refused as refusal:
        sys.exit("The YouTube Data API refuses: %s" % refusal)
