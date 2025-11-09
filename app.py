from flask import Flask, Response, request
import os, re, urllib.request
from urllib.error import URLError

# ========= Config via environment variables =========
OUTLOOK_ICS = os.environ.get("OUTLOOK_ICS", "")         # your Outlook .ics URL
DEFAULT_FLOATING = os.environ.get("DEFAULT_FLOATING", "")  # e.g. "Europe/Brussels"

# ========= Helpers =========
CLDR_WINDOWS_ZONES = "https://raw.githubusercontent.com/unicode-org/cldr/master/common/supplemental/windowsZones.xml"

def fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")

def unfold_ics(text: str) -> str:
    text = text.replace("\r\n", "\n")
    # join folded lines (newline + space/tab)
    return re.sub(r"\n[ \t]", "", text)

def refold_ics(text: str) -> str:
    out_lines = []
    for line in text.split("\n"):
        while len(line) > 75:
            out_lines.append(line[:75])
            line = " " + line[75:]
        out_lines.append(line)
    return "\n".join(out_lines)

def strip_vtimezone_blocks(ics_unfolded: str) -> str:
    lines = ics_unfolded.split("\n")
    out = []
    inside = False
    for L in lines:
        if L.startswith("BEGIN:VTIMEZONE"):
            inside = True
            continue
        if inside and L.startswith("END:VTIMEZONE"):
            inside = False
            continue
        if not inside:
            out.append(L)
    return "\n".join(out)

def load_windows_to_iana_map() -> dict:
    # Try loading CLDR mapping; minimal fallbacks included
    fallback = {
        "W. Europe Standard Time": "Europe/Berlin",
        "Romance Standard Time": "Europe/Paris",
        "Central Europe Standard Time": "Europe/Budapest",
        "Central European Standard Time": "Europe/Warsaw",
        "GMT Standard Time": "Europe/London",
        "Greenwich Standard Time": "Africa/Abidjan",
        "UTC": "Etc/UTC",
        "Eastern Standard Time": "America/New_York",
        "Central Standard Time": "America/Chicago",
        "Mountain Standard Time": "America/Denver",
        "Pacific Standard Time": "America/Los_Angeles",
        "India Standard Time": "Asia/Kolkata",
        "China Standard Time": "Asia/Shanghai",
        "Tokyo Standard Time": "Asia/Tokyo",
        "AUS Eastern Standard Time": "Australia/Sydney",
        "E. Europe Standard Time": "Europe/Chisinau",
        "FLE Standard Time": "Europe/Kyiv",
        "Turkey Standard Time": "Europe/Istanbul",
        "Israel Standard Time": "Asia/Jerusalem",
        "Morocco Standard Time": "Africa/Casablanca",
        "Egypt Standard Time": "Africa/Cairo",
    }
    try:
        xml = fetch(CLDR_WINDOWS_ZONES)
    except URLError:
        return fallback
    mapping = {}
    for m in re.finditer(
        r'<mapZone\s+other="([^"]+)"\s+territory="001"\s+type="([^"]+)"\s*/>',
        xml
    ):
        windows = m.group(1)
        iana = m.group(2).split(" ")[0]
        mapping[windows] = iana
    for k, v in fallback.items():
        mapping.setdefault(k, v)
    return mapping

WIN2IANA = load_windows_to_iana_map()

def replace_tzids(ics_unfolded: str, win2iana: dict) -> (str, set):
    tzids_used = set()

    def map_windows(name: str) -> str:
        return win2iana.get(name, name)

    def repl_param(m):
        win = m.group(1)
        iana = map_windows(win)
        tzids_used.add(iana)
        return f";TZID={iana}:"

    def repl_prop(m):
        win = m.group(1)
        iana = map_windows(win)
        tzids_used.add(iana)
        return f"TZID:{iana}"

    text = re.sub(r";TZID=([^:\r\n]+):", repl_param, ics_unfolded)
    text = re.sub(r"(?m)^TZID:([^\r\n]+)$", repl_prop, text)
    return text, tzids_used

def fix_floating_times(ics_unfolded: str, default_tz: str | None) -> str:
    if not default_tz:
        return ics_unfolded
    def pin(prop: str, txt: str) -> str:
        pattern = rf"(?m)^({prop})(?!(;TZID=|;VALUE=DATE:)):(\d{{8}}T\d{{6}})$"
        def repl(m):
            ts = m.group(3)
            return f"{prop};TZID={default_tz}:{ts}"
        return re.sub(pattern, repl, txt)
    text = ics_unfolded
    for prop in ("DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE", "RDATE"):
        text = pin(prop, text)
    return text

# ========= Flask app =========
app = Flask(__name__)

@app.get("/")
def root():
    return "ICS TZ proxy is running", 200

@app.get("/calendar.ics")
def calendar():
    src = request.args.get("src", OUTLOOK_ICS).strip()
    if not src:
        return "Missing src param or OUTLOOK_ICS env", 400
    try:
        raw = fetch(src)
    except URLError as e:
        return f"Fetch error: {e}", 502

    txt = unfold_ics(raw)
    txt = strip_vtimezone_blocks(txt)
    txt, _used = replace_tzids(txt, WIN2IANA)
    if DEFAULT_FLOATING:
        txt = fix_floating_times(txt, DEFAULT_FLOATING)
    txt = refold_ics(txt).replace("\n", "\r\n")

    return Response(txt, mimetype="text/calendar; charset=utf-8")
