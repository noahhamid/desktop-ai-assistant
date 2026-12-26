"""Find one YouTube video to play, using Google's official YouTube Data API.

Needs YOUTUBE_API_KEY in .env. Without it the app opens the search page.
Video titles are untrusted text: they are only shown, never obeyed.
"""

import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

import actions

API = "https://www.googleapis.com/youtube/v3/search"
WATCH = "https://www.youtube.com/watch?v="
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def find(query: str) -> tuple:
    """Return ((video_id, title), "") or (None, why not)."""
    key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not key:
        return None, "To play videos directly, add YOUTUBE_API_KEY to .env."
    params = urllib.parse.urlencode({
        "part": "snippet", "type": "video", "maxResults": 1,
        "safeSearch": "moderate", "q": query[:100]})
    # The key goes in a header so it never appears in an address.
    request = urllib.request.Request(f"{API}?{params}", headers={"X-goog-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            items = json.load(response).get("items", [])
        if not items:
            return None, "I couldn't find a matching video."
        video_id = items[0]["id"]["videoId"]
        title = html.unescape(str(items[0]["snippet"]["title"]))
        if not _VIDEO_ID.fullmatch(video_id):
            raise ValueError("bad video id")
    except urllib.error.HTTPError as error:
        actions.log.warning("youtube: HTTP %s", error.code)
        return None, ("YouTube refused the request. Check YOUTUBE_API_KEY, or today's "
                      "free search limit may be used up.")
    except Exception as error:  # noqa: BLE001
        actions.log.warning("youtube: %s", type(error).__name__)
        return None, "I couldn't reach YouTube to pick a video."
    return (video_id, " ".join(title.split())[:150]), ""


def play(video_id: str, title: str) -> str:
    result = actions.open_website(WATCH + video_id)
    return f"I opened this video: {title}" if result.startswith("I opened") else result