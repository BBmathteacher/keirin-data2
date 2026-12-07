"""Time slot (period) of a meeting day.

An explicit label in the meeting information of the racecard (モーニング, ナイター, ミッドナイト) is
used first (instruction of 2026-12-07). Without one, the scheduled start of the first race (JST)
decides, provisional rule: first race before 13:00 -> "day" (モーニング・デイ),
13:00 to before 20:00 -> "night" (ナイター), 20:00 or later -> "midnight" (ミッドナイト).
The 07:30 JST run collects "day"; the 12:00 JST run collects "night" and "midnight".
"""
from datetime import datetime, time
import re
import unicodedata
from zoneinfo import ZoneInfo

TOKYO = ZoneInfo("Asia/Tokyo")
SLOTS = {"": None, "day": {"day"}, "night": {"night", "midnight"}}


def classify(first_start):
    """Period for a first-race start: datetime (aware) or "HH:MM" JST text. None when unknown."""
    if isinstance(first_start, str):
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", first_start.strip())
        if not match:
            return None
        clock = time(int(match.group(1)), int(match.group(2)))
    elif isinstance(first_start, datetime) and first_start.utcoffset() is not None:
        clock = first_start.astimezone(TOKYO).time()
    else:
        return None
    if clock < time(13):
        return "day"
    return "night" if clock < time(20) else "midnight"


LABELS = (("ミッドナイト", "midnight"), ("ナイター", "night"), ("モーニング", "day"))


def explicit(page):
    """Period from an explicit label in the meeting information of a parsed racecard, else None.
    Only meeting-information blocks are read, so site navigation and campaign links never count."""
    texts = [unicodedata.normalize("NFKC", node.get_text(" ")) for node in
             page.select("[class*=raceinfo], [class*=kaisai-detail], [class*=kaisai_detail]")]
    found = {period for label, period in LABELS for text in texts if label in text}
    return found.pop() if len(found) == 1 else None


def in_slot(period, slot):
    """True when a venue of this period is collected in the slot. Unknown periods are always collected."""
    allowed = SLOTS[slot]
    return allowed is None or period is None or period in allowed
