"""The weather anywhere in Taiwan, for the GPT-Live agent's get_weather tool (tool_registry.py).

The place the patient named, in Chinese or English (a city, county, district, township or town: 花蓮市, 壽豐鄉,
信義區, Taichung, Xinyi District) is resolved with OpenStreetMap's Nominatim, whose Taiwan data carries the official
Chinese and English names down to every 鄉鎮市區. Open-Meteo's own geocoder was tried first and knows few of the
Chinese names (台中, 澎湖, 壽豐鄉, 信義區 and 新北 gave it nothing on 13 Oct 2026). The forecast then comes from
Open-Meteo for those coordinates, fresh at every call: the check-in replies' weather (context_info.py) is the
configured home place's, refreshed in the background, and is not used here.

A name that fits more than one place (信義區 is in Taipei and in Keelung, 大安區 in Taipei and Taichung) is answered
as `ambiguous` with the candidates, so the Live model asks which; a name that fits a county and its namesake city
(花蓮縣 and 花蓮市, 嘉義縣 and 嘉義市) means the city. Nothing falls back to Taipei: no place is `not_found`, and the
home place is used only when the tool is called without a location, and says so (location_source).

Nominatim's usage policy: one request a second at most and a User-Agent that names the application. Requests are
spaced by NOMINATIM_GAP_SECONDS and resolved places are kept for GEOCODE_CACHE_SECONDS (a place does not move; the
weather is never cached). Only the place name goes to Nominatim, only coordinates go to Open-Meteo.
"""

import logging
import re
import threading
import time
import unicodedata

import requests

from app import config
from app.services.context_info import OPEN_METEO_URL, WEATHER_WORDS

log = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_TIMEOUT = 2.5
WEATHER_TIMEOUT = 3.0          # one Open-Meteo forecast request; TIMEOUTS["get_weather"] covers both
NOMINATIM_GAP_SECONDS = 1.1
USER_AGENT = "MedAiCarePlus/1.0 (care robot weather lookup)"
GEOCODE_CACHE_LIMIT = 300
CANDIDATES = 8                 # places Nominatim is asked for (the first is its best match)
MAX_AMBIGUOUS = 4              # candidates the Live model is offered
RAIN_HOURS = 6                 # rain_probability: the highest chance within the next hours
TAIWAN = {"zh-TW": "台灣", "en": "Taiwan"}
# What people say that is not part of the place's name: Chinese anywhere, English only as whole words (Tainan,
# Pingtung and Xinyi contain "in"; Taitung "at").
TRIM_WORDS = re.compile(r"(的天氣|天氣|的氣溫|氣溫|今天|現在|明天|"
                        r"\b(?:what is|what's|how is|how's|weather in|weather for|weather|forecast|the|in|at|"
                        r"today|now)\b)", re.IGNORECASE)
PLACE_CATEGORIES = ("boundary", "place")                  # Nominatim results that are places, not stations or roads
SUFFIXES = ("市", "縣", "區", "鄉", "鎮", "島")
# A bare Chinese name often names a station or a road first (台中, 嘉義, 玉里 gave only railway stations on 13 Oct
# 2026, 新北 a highway): when no place answers the name as said, it is asked with these suffixes, in this order.
VARIANT_SUFFIXES = ("市", "縣", "區", "鄉", "鎮")
CJK = re.compile(r"[㐀-鿿]")

_geocode_lock = threading.Lock()
_geocode_cache: dict[str, dict] = {}
_last_request_at = 0.0

# Centers for Taiwan's cities and counties. These common names are reliable enough to avoid a network geocoder;
# district, township and town names continue through Nominatim. Coordinates are sent only to Open-Meteo.
_ADMIN_PLACES = {
    "臺北市": (25.0375, 121.5637, "Taipei"), "新北市": (25.0169, 121.4628, "New Taipei City"),
    "桃園市": (24.9937, 121.3009, "Taoyuan City"), "新竹市": (24.8138, 120.9675, "Hsinchu City"),
    "新竹縣": (24.8387, 121.0177, "Hsinchu County"), "苗栗縣": (24.5602, 120.8214, "Miaoli County"),
    "臺中市": (24.1477, 120.6736, "Taichung"), "彰化縣": (24.0757, 120.5444, "Changhua County"),
    "南投縣": (23.9157, 120.6845, "Nantou County"), "雲林縣": (23.7092, 120.4313, "Yunlin County"),
    "嘉義市": (23.4801, 120.4491, "Chiayi City"), "嘉義縣": (23.4589, 120.2939, "Chiayi County"),
    "臺南市": (22.9999, 120.2269, "Tainan"), "高雄市": (22.6273, 120.3014, "Kaohsiung"),
    "屏東縣": (22.5519, 120.5487, "Pingtung County"), "宜蘭縣": (24.7021, 121.7378, "Yilan County"),
    "花蓮縣": (23.9872, 121.6015, "Hualien County"), "臺東縣": (22.7583, 121.1444, "Taitung County"),
    "基隆市": (25.1276, 121.7392, "Keelung"), "澎湖縣": (23.5711, 119.5793, "Penghu County"),
    "金門縣": (24.4493, 118.3767, "Kinmen County"), "連江縣": (26.1605, 119.9510, "Lienchiang County"),
}
_ADMIN_ALIASES = {
    "台北": "臺北市", "臺北": "臺北市", "台北市": "臺北市", "臺北市": "臺北市",
    "新北": "新北市", "新北市": "新北市", "桃園": "桃園市", "桃園市": "桃園市",
    "新竹": "新竹市", "新竹市": "新竹市", "新竹縣": "新竹縣", "苗栗": "苗栗縣", "苗栗縣": "苗栗縣",
    "台中": "臺中市", "臺中": "臺中市", "台中市": "臺中市", "臺中市": "臺中市",
    "彰化": "彰化縣", "彰化縣": "彰化縣", "南投": "南投縣", "南投縣": "南投縣",
    "雲林": "雲林縣", "雲林縣": "雲林縣", "嘉義": "嘉義市", "嘉義市": "嘉義市", "嘉義縣": "嘉義縣",
    "台南": "臺南市", "臺南": "臺南市", "台南市": "臺南市", "臺南市": "臺南市",
    "高雄": "高雄市", "高雄市": "高雄市", "屏東": "屏東縣", "屏東縣": "屏東縣",
    "宜蘭": "宜蘭縣", "宜蘭縣": "宜蘭縣", "花蓮": "花蓮市", "花蓮市": "花蓮市",
    "花蓮縣": "花蓮縣", "台東": "臺東縣", "臺東": "臺東縣", "台東縣": "臺東縣",
    "臺東縣": "臺東縣", "基隆": "基隆市", "基隆市": "基隆市", "澎湖": "澎湖縣", "澎湖縣": "澎湖縣",
    "金門": "金門縣", "金門縣": "金門縣", "連江": "連江縣", "連江縣": "連江縣",
    "馬祖": "連江縣",
}
_ADMIN_ALIASES.update({
    "taipei": "臺北市", "taipei city": "臺北市", "new taipei": "新北市", "new taipei city": "新北市",
    "taoyuan": "桃園市", "taoyuan city": "桃園市", "hsinchu": "新竹市", "hsinchu city": "新竹市",
    "hsinchu county": "新竹縣", "miaoli": "苗栗縣", "miaoli county": "苗栗縣", "taichung": "臺中市",
    "changhua": "彰化縣", "nantou": "南投縣", "yunlin": "雲林縣", "chiayi": "嘉義市",
    "chiayi city": "嘉義市", "chiayi county": "嘉義縣", "tainan": "臺南市", "kaohsiung": "高雄市",
    "pingtung": "屏東縣", "yilan": "宜蘭縣", "hualien": "花蓮市", "hualien city": "花蓮市",
    "hualien county": "花蓮縣", "taitung": "臺東縣", "taitung county": "臺東縣", "keelung": "基隆市",
    "penghu": "澎湖縣", "kinmen": "金門縣", "lienchiang": "連江縣", "matsu": "連江縣",
})


def normalize(text: str) -> str:
    """The place as asked, cleaned for the geocoder: full-width characters narrowed, surrounding words such as
    天氣 or 'weather in' dropped, spaces collapsed."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = TRIM_WORDS.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" ,，。?？!！")


def _base_name(name: str) -> str:
    return name[:-1] if len(name) > 1 and name.endswith(SUFFIXES) else name


def _fold(text: str) -> str:
    """For comparing names: 臺 and 台 alike, letters lowercase, no spaces or apostrophes."""
    return re.sub(r"[\s'’]", "", str(text or "").replace("臺", "台")).lower()


_ADMIN_LOOKUP = {_fold(alias): canonical for alias, canonical in _ADMIN_ALIASES.items()}


def _related(candidate: dict, asked: str) -> bool:
    """Whether the place answers the name asked, so a near match (佳義 for 嘉義, 白玉里 for 玉里) is never taken.
    A Chinese place name must begin with the name asked (臺中市 for 台中, 馬祖列島 for 馬祖) or end the name asked
    (信義區 for 台北信義區); an English one may contain it or be contained (Hualien City for Hualien). A place with no
    English name is trusted for a Latin question (its ranking is Nominatim's)."""
    wanted = _fold(asked)
    name, name_en = _fold(candidate["name"]), _fold(candidate.get("name_en"))
    if name and (name.startswith(wanted) or wanted.endswith(name)):
        return True
    if name_en and (name_en in wanted or wanted in name_en):
        return True
    return not CJK.search(asked) and not candidate.get("name_en")


def _exact(candidate: dict, asked: str) -> bool:
    wanted = _fold(asked)
    return wanted in (_fold(candidate["name"]), _fold(candidate.get("name_en")))


def _parent(address: dict) -> str:
    """The county or city a place belongs to, as Nominatim's address gives it; "" for a county or city itself."""
    for key in ("county", "city", "state"):
        value = address.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _candidate(entry: dict) -> dict | None:
    if not isinstance(entry, dict) or entry.get("category") not in PLACE_CATEGORIES:
        return None
    name = str(entry.get("name") or "").strip()
    try:
        lat, lon = float(entry["lat"]), float(entry["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not name:
        return None
    address = entry.get("address") if isinstance(entry.get("address"), dict) else {}
    names = entry.get("namedetails") if isinstance(entry.get("namedetails"), dict) else {}
    parent = _parent(address)
    if parent == name:
        parent = ""
    return {"name": name, "name_en": str(names.get("name:en") or "").strip() or None, "parent": parent,
            "kind": str(entry.get("addresstype") or entry.get("type") or ""),
            "admin": entry.get("category") == "boundary", "latitude": lat, "longitude": lon}


def choose(entries: list, asked: str) -> dict:
    """The place meant among Nominatim's answers for `asked` (its order is by importance): only places that answer
    the name (never a near match), administrative areas before other places, one entry per name and parent, the one
    named exactly before the others (Taipei: 臺北市, not 新北市), and a county and its namesake city mean the city.
    One left: {"status": "ok", "place"}; several: {"status": "ambiguous", "candidates"}; none: {"status":
    "not_found"}."""
    candidates = [c for c in (_candidate(entry) for entry in entries) if c is not None and _related(c, asked)]
    if any(c["admin"] for c in candidates):
        candidates = [c for c in candidates if c["admin"]]
    distinct: list[dict] = []
    for candidate in candidates:
        if not any(c["name"] == candidate["name"] and c["parent"] == candidate["parent"] for c in distinct):
            distinct.append(candidate)
    if len(distinct) > 1:
        exact = [c for c in distinct if _exact(c, asked)]
        if len(exact) == 1:
            distinct = exact
    if len(distinct) > 1:
        names, bases = {c["name"] for c in distinct}, {_base_name(c["name"]) for c in distinct}
        if len(names) > 1 and len(bases) == 1:   # 花蓮縣 and 花蓮市, 嘉義縣 and 嘉義市: the city, where people are
            cities = [c for c in distinct if c["name"].endswith("市")]
            distinct = cities[:1] if cities else distinct[:1]
    if len(distinct) > 1:
        whole = [c for c in distinct if not c["parent"]]   # Taoyuan: the city, not 桃園區 in it or 桃源區 in 高雄市
        if len(whole) == 1:
            distinct = whole
        # the same name in two places (信義區 in 臺北市 and 基隆市) stays ambiguous
    if not distinct:
        return {"status": "not_found"}
    if len(distinct) > 1:
        return {"status": "ambiguous",
                "candidates": [{"name": c["name"], "parent": c["parent"], "kind": c["kind"]}
                               for c in distinct[:MAX_AMBIGUOUS]]}
    return {"status": "ok", "place": distinct[0]}


def _nominatim(query: str) -> list:
    global _last_request_at
    with _geocode_lock:
        wait = _last_request_at + NOMINATIM_GAP_SECONDS - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        request_timeout = max(0.1, NOMINATIM_TIMEOUT - max(wait, 0.0))
        try:
            response = requests.get(NOMINATIM_URL, timeout=request_timeout, headers={"User-Agent": USER_AGENT},
                                    params={"q": query, "countrycodes": "tw", "format": "jsonv2",
                                            "addressdetails": 1, "namedetails": 1, "accept-language": "zh-TW,en",
                                            "limit": CANDIDATES})
        finally:
            _last_request_at = time.monotonic()
    response.raise_for_status()
    body = response.json()
    return body if isinstance(body, list) else []


def geocode(place: str) -> dict:
    """Resolve a place in Taiwan using the built-in admin table or one Nominatim request; cache answers in memory."""
    query = normalize(place)
    if not query:
        return {"status": "not_found"}
    key = _fold(query)
    cached = _geocode_cache.get(key)
    if cached is not None:
        return cached
    canonical = _ADMIN_LOOKUP.get(key)
    if canonical:
        name = canonical
        if key in {_fold("馬祖"), _fold("matsu")}:
            name, parent = "馬祖列島", "連江縣"
            place_data = (26.37, 120.50, "Matsu")
        elif canonical == "花蓮市":
            place_data = (23.9872, 121.6015, "Hualien City")
            parent = "花蓮縣"
        else:
            place_data = _ADMIN_PLACES[canonical]
            parent = ""
        result = {"status": "ok", "place": {"name": name, "name_en": place_data[2], "parent": parent,
                                               "kind": "city" if name.endswith("市") else "county",
                                               "admin": True, "latitude": place_data[0], "longitude": place_data[1]}}
        _geocode_cache[key] = result
        return result
    try:
        entries = _nominatim(query)
    except Exception as error:
        log.warning("weather lookup: the geocoder did not answer for %r (%s)", query, type(error).__name__)
        return {"status": "geocoder_unavailable", "error": type(error).__name__}
    result = choose(entries, query)
    if result["status"] == "ok":
        if len(_geocode_cache) >= GEOCODE_CACHE_LIMIT:
            _geocode_cache.clear()
        _geocode_cache[key] = result
    return result


def _words(code, language: str) -> str | None:
    words = WEATHER_WORDS.get(code)
    return None if words is None else words[0 if language == "zh-TW" else 1]


def _round(value):
    return None if value is None else int(round(float(value)))


def parse_forecast(body: dict, language: str) -> dict:
    """The tool's weather fields from Open-Meteo's answer: now (temperature, feel, condition, humidity), today's
    high, low and rain chance, tomorrow's, and when the current values were observed."""
    current = body.get("current") or {}
    daily = body.get("daily") or {}
    hourly = body.get("hourly") or {}

    def day(key: str, i: int):
        values = daily.get(key) or []
        return values[i] if i < len(values) else None

    rain = None
    times, chances = hourly.get("time") or [], hourly.get("precipitation_probability") or []
    observed = current.get("time")
    if isinstance(observed, str) and times:
        upcoming = [chance for stamp, chance in zip(times, chances) if stamp >= observed[:13] and chance is not None]
        if upcoming:
            rain = max(upcoming[:RAIN_HOURS])
    if rain is None:
        rain = day("precipitation_probability_max", 0)
    result = {"temperature_c": _round(current.get("temperature_2m")),
              "feels_like_c": _round(current.get("apparent_temperature")),
              "condition": _words(current.get("weather_code"), language),
              "condition_en": _words(current.get("weather_code"), "en"),
              "humidity": _round(current.get("relative_humidity_2m")),
              "rain_probability": _round(rain),
              "high_c": _round(day("temperature_2m_max", 0)), "low_c": _round(day("temperature_2m_min", 0)),
              "observation_time": observed,
              "tomorrow": {"high_c": _round(day("temperature_2m_max", 1)), "low_c": _round(day("temperature_2m_min", 1)),
                           "rain_probability": _round(day("precipitation_probability_max", 1)),
                           "condition": _words(day("weather_code", 1), language)}}
    if result["temperature_c"] is None and result["high_c"] is None:
        raise ValueError("no forecast in Open-Meteo's answer")
    return result


def fetch_forecast(latitude: float, longitude: float, language: str) -> dict:
    """One fresh Open-Meteo forecast for the coordinates (no key; only the coordinates are sent)."""
    response = requests.get(OPEN_METEO_URL, timeout=WEATHER_TIMEOUT, params={
        "latitude": round(float(latitude), 4), "longitude": round(float(longitude), 4),
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code",
        "hourly": "precipitation_probability",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": config.MEDCARE_TIMEZONE, "forecast_days": 2})
    response.raise_for_status()
    return parse_forecast(response.json(), language)


def describe(place: dict, language: str) -> str:
    """The place for the reply: 花蓮市, 花蓮縣, 台灣 / Hualien City, 花蓮縣, Taiwan."""
    name = place["name"]
    if language != "zh-TW" and place.get("name_en"):
        name = place["name_en"]
    parts = [name]
    if place.get("parent"):
        parts.append(place["parent"])
    parts.append(TAIWAN.get(language, TAIWAN["en"]))
    return ", ".join(parts)


def lookup(location: str | None, language: str = "zh-TW") -> dict:
    """The weather for `location` (any place in Taiwan), fetched now. Without a location, the home place from the
    server's settings (WEATHER_PLACE and its coordinates), said so in location_source; with none configured,
    {"status": "no_location"}. Statuses: ok, ambiguous (candidates), not_found, no_location, geocoder_unavailable,
    weather_unavailable."""
    if location is None or not normalize(location):
        if not (config.WEATHER_LATITUDE and config.WEATHER_LONGITUDE):
            return {"available": False, "reason": "place_not_found"}
        try:
            latitude, longitude = float(config.WEATHER_LATITUDE), float(config.WEATHER_LONGITUDE)
        except ValueError:
            return {"available": False, "reason": "place_not_found"}
        place = {"name": config.WEATHER_PLACE or "home", "name_en": None, "parent": "", "latitude": latitude,
                 "longitude": longitude}
        source = "home_setting"
    else:
        found = geocode(location)
        if found["status"] != "ok":
            if found["status"] == "ambiguous":
                return {**found, "asked": normalize(location)}
            if found["status"] == "not_found":
                return {"available": False, "reason": "place_not_found"}
            return {"available": False, "reason": "weather_timeout"}
        place, source = found["place"], "geocoded"
    try:
        weather = fetch_forecast(place["latitude"], place["longitude"], language)
    except Exception as error:
        log.warning("weather lookup: no forecast for %s (%s)", place["name"], type(error).__name__)
        return {"available": False, "reason": "weather_timeout"}
    return {"status": "ok", "location": describe(place, language), "location_source": source,
            "latitude": round(place["latitude"], 3), "longitude": round(place["longitude"], 3), **weather}
