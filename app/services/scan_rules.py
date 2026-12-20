"""The Scan page's save rules (frontend_source/src/lib/scan.ts), ported line by line so the server builds the very
drafts and POST /api/medications bodies the page builds from an OCR result. Pure functions; dicts in the TypeScript
shapes; `today` is an ISO 'YYYY-MM-DD' string. tests/scan_parity.json, made from scan.ts by
frontend_source/tests/scan_parity.gen.ts, holds the two equal (tests/test_scan_rules.py and scan.unit.ts).

JavaScript semantics kept on purpose: Math.round rounds halves up; numbers print as String() prints them; Number()
parses text as JS does; a key that is `undefined` in TypeScript is left out of the dict (JSON.stringify drops it),
while `null` stays None; new Date(y, m - 1, d + days) rolls an impossible date over; dates compare as text; \\s and
trim() use JavaScript's whitespace."""

import json
import math
import re
import unicodedata
from decimal import Decimal

from app.services.schedule import PRESET_TIMES

DOSE_FORMS = ("solid_oral", "liquid", "inhaler", "injection", "topical", "other")
TIME_SLOTS = ("morning", "noon", "night", "bedtime")
MEAL_SLOTS = ("before_meals", "after_meals")
SLOTS = TIME_SLOTS + MEAL_SLOTS
MAX_TIMES = 8
# scan.ts's own constant, not config.DOSE_EARLY_MINUTES: the page sends 120 whatever the server's environment says.
DOSE_EARLY_MINUTES = 120

# JavaScript's WhiteSpace and LineTerminator: what trim() removes and what \s matches (Python's differ: they add
# \x1c-\x1f and \x85, and lack \ufeff).
_JS_SPACE = "\t\n\v\f\r \u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B))) + "\u2028\u2029\u202f\u205f\u3000\ufeff"
# JS's \d is ASCII and its $ is the very end (Python's \d takes any digit and its $ allows a final newline).
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CLOCK = re.compile(r"[0-9]{2}:[0-9]{2}")
_NAME_GAPS = re.compile(f"[{re.escape(_JS_SPACE)}.\uff0e\u00b7\u30fb]+")   # . ．·・
# What Number() accepts; Python's float() and int() also take '1_000', 'inf', signs and other scripts' digits.
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_SPACES = re.compile(f"[{re.escape(_JS_SPACE)}]+")
_RADIX = re.compile(r"0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+")

_ABSENT = object()   # TypeScript's undefined: the key is left out


def _trim(text: str) -> str:
    return text.strip(_JS_SPACE)


def _is_iso(value) -> bool:
    return isinstance(value, str) and _ISO_DATE.fullmatch(value) is not None


def _js_number(text: str) -> float:
    """Number(text): JS whitespace trimmed, '' is 0, a decimal literal, Infinity, 0x/0o/0b; anything else NaN."""
    text = _trim(text)
    if text == "":
        return 0.0
    if _DECIMAL.fullmatch(text):
        return float(text)
    if text in ("Infinity", "+Infinity", "-Infinity"):
        return float("-inf") if text[0] == "-" else float("inf")
    if _RADIX.fullmatch(text):
        return float(int(text[2:], {"x": 16, "o": 8, "b": 2}[text[1].lower()]))
    return math.nan


def _is_integer(value) -> bool:
    """Number.isInteger."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) \
        and math.floor(value) == value


def _num(value):
    """A number as JSON.stringify writes it: a whole float becomes an int (15, never 15.0)."""
    if isinstance(value, float) and math.isfinite(value) and value == math.floor(value) and abs(value) < 2 ** 53:
        return int(value)
    return value


def _js_round(value: float):
    """Math.round: the nearest integer, halves toward +infinity (Python's round() takes halves to even)."""
    if not math.isfinite(value):
        return value
    floor = math.floor(value)
    return floor + 1 if value - floor >= 0.5 else floor


def _round2(value: float):
    return _num(_js_round(value * 100) / 100)


def _js_str(value) -> str:
    """String(value) for the values a scan holds: JS's shortest round-trip form of a number."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, float):
        return str(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    _, digit_tuple, exponent = Decimal(repr(abs(value))).normalize().as_tuple()
    digits = "".join(map(str, digit_tuple))
    k, n = len(digits), len(digits) + exponent   # Number::toString's k digits and point position n
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * -n + digits
    mantissa = digits if k == 1 else digits[0] + "." + digits[1:]
    return f"{sign}{mantissa}e{'+' if n - 1 >= 0 else '-'}{abs(n - 1)}"


def _na(value):
    """Missing ('', blank or 'N/A') is absent; anything else comes back unchanged, untrimmed."""
    if not value or _trim(value) == "" or _trim(value) == "N/A":
        return _ABSENT
    return value


def _or(value, default):
    """`value ?? default` for a value that may be absent."""
    return default if value is _ABSENT or value is None else value


def _days_from_civil(year: int, month: int, day: int) -> int:
    year -= month <= 2
    era = year // 400
    yoe = year - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    return era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468


def _civil_from_days(days: int) -> tuple[int, int, int]:
    days += 719468
    era = days // 146097
    doe = days - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    month = mp + (3 if mp < 10 else -9)
    return yoe + era * 400 + (month <= 2), month, doy - (153 * mp + 2) // 5 + 1


def _add_days(iso: str, days) -> str:
    """addDays: new Date(y, m - 1, d + days) in JS, which rolls an impossible date over (2026-02-30 is 2 March),
    truncates a fractional day, and reads years 0-99 as 1900-1999. Not limited to Python's years 1-9999."""
    year, month, day = (int(part) for part in iso.split("-"))
    if 0 <= year <= 99:
        year += 1900
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    y, m, d = _civil_from_days(_days_from_civil(year, month, 1) + math.trunc(day + days) - 1)
    return f"{y}-{m:02d}-{d:02d}"


def medicines_of(result: dict) -> list[dict]:
    medications = result.get("medications")
    return medications if isinstance(medications, list) and len(medications) > 0 else [result]


def _times_per_day_of(draft: dict) -> int:
    return sum(1 for slot in TIME_SLOTS if draft["slots"].get(slot)) + len(draft["customTimes"])


def course_start(result: dict, today: str) -> str:
    for date in (result.get("date_dispensed"), result.get("visit_date")):
        if date and _is_iso(date):
            return date
    return today


def use_before_of(med: dict, result: dict) -> str:
    if _is_iso(med.get("med_use_before")):
        return med["med_use_before"]
    use_before = result.get("use_before")
    return use_before if _is_iso(use_before) else ""


def blocking_use_before(med: dict, result: dict) -> str:
    if _is_iso(med.get("med_use_before")):
        return med["med_use_before"]
    medicines = medicines_of(result)
    stored = result.get("medicine_count")
    count = stored if _is_integer(stored) and stored >= 1 else len(medicines)
    only_medicine = result.get("document_type") == "medicine_bag" and count == 1 and med is medicines[0]
    use_before = result.get("use_before")
    return use_before if _is_iso(use_before) and only_medicine else ""


def last_day_for(start: str, days, use_before=None) -> str:
    if days and days > 0:
        return _add_days(start, days - 1)
    return use_before if use_before and _is_iso(use_before) else ""


def _count_text(count: int) -> str:
    return _js_str(count) if count > 0 else ""


def _printed_maximum(med: dict):
    return _or(med.get("max_per_day"), med.get("times_per_day"))


def draft_from(med: dict, result: dict, today: str) -> dict:
    schedule = med.get("schedule_time") or {}
    slots = {slot: schedule.get(slot) is True for slot in SLOTS}
    custom_times = [time for time in (schedule.get("custom_times") or [])
                    if isinstance(time, str) and _CLOCK.fullmatch(time)]
    days = med.get("days")
    dose_form = med.get("dose_form") if med.get("dose_form") in DOSE_FORMS else "solid_oral"
    # An absent `stock` (an older server) falls back to the printed count, for tablets only; `stock: null` does not.
    if "stock" in med:
        stock = med["stock"]
    else:
        stock = med.get("pill_count") if dose_form == "solid_oral" else None
    as_needed = med.get("as_needed") is True
    last_day = last_day_for(course_start(result, today), days, use_before_of(med, result))
    maximum = _printed_maximum(med)
    if as_needed:
        times_per_day = _count_text(_times_per_day_of({"slots": slots, "customTimes": custom_times}))
    else:
        times_per_day = _js_str(med["times_per_day"]) if med.get("times_per_day") else ""
    return {
        "include": not (last_day != "" and last_day < today),
        "name": _or(_na(med.get("med_name")), ""),
        "dosage": _or(_na(med.get("dosage")), ""),
        "doseForm": dose_form,
        "stock": _js_str(stock) if stock is not None else "",
        "unitsPerDose": _js_str(_or(med.get("units_per_dose"), 1)),
        "timesPerDay": times_per_day,
        "maxDaily": _js_str(maximum) if as_needed and maximum else "",
        "days": _js_str(days) if days else "",
        "lastDay": last_day,
        "slots": slots,
        "customTimes": custom_times,
        "asNeeded": as_needed,
        "source": med,
        "status": "idle",
    }


def _name_key(name: str) -> str:
    return _NAME_GAPS.sub("", unicodedata.normalize("NFKC", name).upper())


def same_name(a: str, b: str) -> bool:
    return _name_key(a) != "" and _name_key(a) == _name_key(b)


def _strength_key(text: str) -> str:
    """Strengths keep their dots (2.5mg is not 25mg); only case and JS whitespace go."""
    return _SPACES.sub("", unicodedata.normalize("NFKC", text).upper())


def same_strength(a, b) -> str:
    first, second = _na(a), _na(b)
    if first is _ABSENT and second is _ABSENT:
        return "same"
    if first is _ABSENT or second is _ABSENT:
        return "unknown"
    return "same" if _strength_key(first) == _strength_key(second) else "different"


def _is_number(value) -> bool:
    """typeof value === 'number' (a bool is not a number in JS)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _object(value) -> dict:
    """What `value?.key` reads in JS: a dict's keys; anything else (null, a text, a list) has none."""
    return value if isinstance(value, dict) else {}


def _refuse_constant(name: str):
    raise ValueError(name)


def _json_object(value):
    """A JSON column as text (asyncpg's JSONB) or as a dict: that dict, else None. Like JSON.parse, NaN and Infinity
    are refused."""
    if isinstance(value, str):
        try:
            value = json.loads(value, parse_constant=_refuse_constant)
        except (ValueError, RecursionError):
            return None
    return value if isinstance(value, dict) else None


def _finite_or(value, default):
    """A finite number (a Decimal from a NUMERIC column becomes a float), printed as JSON.stringify prints it."""
    if isinstance(value, Decimal):
        value = float(value) if value.is_finite() else None
    if _is_number(value) and (isinstance(value, int) or math.isfinite(value)):
        return _num(value)
    return default


def active_medicine_of(row) -> dict:
    source = row if isinstance(row, dict) else dict(row) if hasattr(row, "keys") else {}
    schedule = _json_object(source.get("schedule_time"))
    if schedule is not None:
        times = schedule.get("custom_times")
        schedule = {**schedule, "custom_times": [time for time in times if isinstance(time, str)
                                                 and _CLOCK.fullmatch(time)] if isinstance(times, list) else []}
    dosage, use_before, dose_form = source.get("dosage"), source.get("use_before"), source.get("dose_form")
    return {
        "id": source.get("id"),
        "name": source.get("name"),
        "dosage": dosage if isinstance(dosage, str) else None,
        "dose_form": dose_form if isinstance(dose_form, str) and dose_form in DOSE_FORMS else None,
        "units_per_dose": _finite_or(source.get("units_per_dose"), None),
        "schedule_time": schedule,
        "use_before": use_before if isinstance(use_before, str) else None,
        "pills_remaining": _finite_or(source.get("pills_remaining"), 0),
        "prescription_meta": _json_object(source.get("prescription_meta")),
        "min_interval_minutes": _finite_or(source.get("min_interval_minutes"), None),
        "max_daily_doses": _finite_or(source.get("max_daily_doses"), None),
    }


def _clock_times(schedule: dict) -> list[str]:
    """when-taken.ts clockTimes."""
    return sorted({PRESET_TIMES[slot] for slot in TIME_SLOTS if schedule.get(slot) is True}
                  | set(_or(schedule.get("custom_times"), [])))


def _slot_of(time: str) -> str | None:
    """The part of the day a clock time falls in (day-plan.ts partOfHour), None where the form has no button."""
    hour = int(time[:2])
    return None if hour < 5 else "morning" if hour < 11 else "noon" if hour < 14 else None if hour < 17 \
        else "night" if hour < 21 else "bedtime"


def _minutes(time: str) -> int:
    return int(time[:2]) * 60 + int(time[3:5])


def at_own_times(bag: dict, stored: dict) -> dict:
    """when-taken.ts atOwnTimes: the bag's dose times at the clock times the patient has set. A bag names a part of the
    day, and 08:00 is only what the app makes of it."""
    times = bag
    for slot in TIME_SLOTS:
        usual = PRESET_TIMES[slot]
        own = min((time for time in _clock_times(stored) if _slot_of(time) == slot),
                  key=lambda time: abs(_minutes(time) - _minutes(usual)), default=None)
        if bag.get(slot) is True and own is not None and own not in _clock_times(bag):
            times = {**times, slot: False,
                     "custom_times": sorted([time for time in times["custom_times"] if time != usual] + [own])}
    return times


def same_way(draft: dict, medicine: dict) -> str:
    schedule = _object(medicine.get("schedule_time"))
    meta = _object(medicine.get("prescription_meta"))
    strength = same_strength(draft["dosage"], _or(medicine.get("dosage"), ""))
    units = _js_number(draft["unitsPerDose"]) if draft["unitsPerDose"] else 1
    weekdays = schedule.get("weekdays")
    some_days = isinstance(weekdays, list) and not all(
        any(_is_number(day) and day == wanted for day in weekdays) for wanted in range(1, 8))
    own_times = at_own_times({**draft["slots"], "custom_times": draft["customTimes"]}, schedule)
    limits = dose_limits(draft)
    other_limit = any(_is_number(limits.get(key)) and limits[key] != medicine.get(key)
                      for key in ("max_daily_doses", "min_interval_minutes"))
    changed = draft["doseForm"] != _or(medicine.get("dose_form"), "solid_oral") \
        or units != _or(medicine.get("units_per_dose"), 1) \
        or draft["asNeeded"] != (meta.get("as_needed") is True) \
        or any(draft["slots"].get(slot) != (schedule.get(slot) is True) for slot in MEAL_SLOTS) \
        or _clock_times(own_times) != _clock_times(schedule) \
        or some_days \
        or strength == "different" \
        or other_limit
    if changed:
        return "changed"
    return "unknown" if strength == "unknown" else "same"


def course_end_of(medicine: dict) -> str:
    use_before = medicine.get("use_before")
    return use_before if _is_iso(use_before) and use_before == _object(medicine.get("prescription_meta")).get(
        "course_end") else ""


def _whole_days(text: str):
    days = _js_number(text)
    return days if _trim(text) != "" and _is_integer(days) and 1 <= days <= 365 else None


def _last_day_from_days(medicine: dict, today: str) -> bool:
    use_before = medicine.get("use_before")
    old = use_before if _is_iso(use_before) else ""
    return course_end_of(medicine) != "" or (old != "" and old < today)


def renewal_for(draft: dict, medicine: dict, result: dict, today: str) -> dict:
    stock = _js_number(draft["stock"])
    end = course_end_of(medicine)
    days = _whole_days(draft["days"])
    new_last_day = use_before_of(draft["source"], result)
    from_days = False
    if _last_day_from_days(medicine, today):
        if days is not None:
            start = course_start(result, today)
            first = _add_days(end, 1) if end != "" and _add_days(end, 1) > start else start
            new_last_day = _add_days(first, days - 1)
            from_days = True
        elif end != "":
            new_last_day = ""
    times = {**{slot: draft["slots"][slot] for slot in TIME_SLOTS}, "custom_times": draft["customTimes"]}
    own_times = at_own_times(times, _object(medicine.get("schedule_time")))
    return {
        "medId": medicine["id"],
        "addPills": _num(stock) if math.isfinite(stock) and stock > 0 else 0,
        "oldPills": medicine["pills_remaining"],
        "oldLastDay": _or(medicine.get("use_before"), ""),
        "newLastDay": new_last_day,
        "fromDays": from_days,
        **({"ownTimes": own_times} if own_times is not times else {}),
    }


def _read(draft: dict) -> bool:
    """Whether the card's strength was read (na(dosage) !== undefined)."""
    return _na(draft["dosage"]) is not _ABSENT


def sort_drafts(drafts: list[dict], medicines: list[dict], result: dict, today: str) -> list[dict]:
    known = [active_medicine_of(medicine) for medicine in medicines]
    sorted_drafts = []
    for index, draft in enumerate(drafts):
        if draft.get("status") == "saved":
            sorted_drafts.append(draft)
            continue
        # Printed twice: a read strength when an earlier line has the same read strength; an unread one when an
        # earlier line of the name exists or a later one has a read strength (the read lines are the ones kept).
        earlier_lines = [earlier for earlier in drafts[:index] if same_name(earlier["name"], draft["name"])]
        if _read(draft):
            repeated = any(_read(earlier) and same_strength(earlier["dosage"], draft["dosage"]) == "same"
                           for earlier in earlier_lines)
        else:
            repeated = len(earlier_lines) > 0 or any(same_name(later["name"], draft["name"]) and _read(later)
                                                     for later in drafts[index + 1:])
        matches = [medicine for medicine in known if same_name(medicine["name"], draft["name"])]
        renewal = None
        if repeated:
            kind = "repeated"
        elif not matches:
            kind = "new"
        elif len(matches) > 1:
            kind = "renew_check"
            target = next((medicine for medicine in matches if medicine["id"] == draft.get("targetId")), None)
            renewal = renewal_for(draft, target, result, today) if target is not None else None
        else:
            medicine = matches[0]
            paper_date = result.get("date_dispensed")
            medicine_date = _object(medicine["prescription_meta"]).get("date_dispensed")
            both_dates = _is_iso(paper_date) and _is_iso(medicine_date)
            if both_dates and paper_date <= medicine_date:
                kind = "same_bag"
            else:
                renewal = renewal_for(draft, medicine, result, today)
                plain = both_dates and paper_date > medicine_date \
                    and same_way(draft, medicine) == "same" \
                    and renewal["addPills"] > 0 \
                    and card_problem({**draft, "kind": "renew"}, today) is None \
                    and not (_last_day_from_days(medicine, today) and renewal["newLastDay"] == "")
                kind = "renew" if plain else "renew_check"
        block = None
        if kind not in ("repeated", "same_bag"):
            use_before = blocking_use_before(draft["source"], result)
            # A renewal without a new last day keeps the medicine's old one.
            kept = renewal["oldLastDay"] if renewal and _is_iso(renewal["oldLastDay"]) else ""
            last_day = draft["lastDay"] if kind == "new" else (renewal["newLastDay"] if renewal else "") or kept
            if use_before != "" and use_before < today:
                block = "expired"
            elif last_day != "" and last_day < today:
                block = "ended"
        unconsented = kind in ("renew", "renew_check") and (
            draft.get("kind") != kind or _object(draft.get("renewal")).get("medId") != _object(renewal).get("medId"))
        include = False if kind in ("repeated", "same_bag") or block is not None or unconsented \
            else draft["include"]
        sorted_drafts.append({**draft, "kind": kind, "block": block,
                              "matchIds": [medicine["id"] for medicine in matches], "renewal": renewal,
                              "include": include})
    return sorted_drafts


def draft_problem(draft: dict, today: str | None = None) -> str | None:
    if not _trim(draft["name"]):
        return "name"
    stock = 0 if _trim(draft["stock"]) == "" else _js_number(draft["stock"])
    if not math.isfinite(stock) or stock < 0 or stock >= 1_000_000:
        return "stock"
    units = 1 if _trim(draft["unitsPerDose"]) == "" else _js_number(draft["unitsPerDose"])
    if not math.isfinite(units) or units <= 0 or units >= 100:
        return "unitsPerDose"
    if stock < units:
        return "stockLow"
    if draft["asNeeded"] and _trim(draft["maxDaily"]) != "":
        most = _js_number(draft["maxDaily"])
        if not _is_integer(most) or most < 1 or most > 24:
            return "maxDaily"
    if _trim(draft["days"]) != "":
        days = _js_number(draft["days"])
        if not _is_integer(days) or days < 1 or days > 365:
            return "days"
    if _times_per_day_of(draft) > MAX_TIMES:
        return "tooManyTimes"
    if draft["lastDay"] != "" and not _is_iso(draft["lastDay"]):
        return "lastDay"
    if today and draft["lastDay"] != "" and draft["lastDay"] < today:
        return "lastDayPast"
    return None


def card_problem(draft: dict, today: str) -> str | None:
    renewal = draft.get("kind") in ("renew", "renew_check")
    return draft_problem({**draft, "lastDay": ""} if renewal else draft, today)


def dose_limits(draft: dict) -> dict:
    med = draft["source"]
    interval = med.get("interval_hours")
    if draft["asNeeded"]:
        most = _js_number(draft["maxDaily"])
        return {
            "max_daily_doses": _num(min(24, max(1, most)))
            if _trim(draft["maxDaily"]) != "" and _is_integer(most) else None,
            "min_interval_minutes": _num(min(2880, max(30, interval * 60))) if interval else None,
        }
    limits = {}
    max_per_day = med.get("max_per_day")
    if max_per_day and max_per_day > _times_per_day_of(draft):
        limits["max_daily_doses"] = _num(min(24, max_per_day))
    if interval and interval > 24:
        limits["min_interval_minutes"] = _num(min(2880, max(30, interval * 60 - DOSE_EARLY_MINUTES)))
    return limits


def medication_payload(draft: dict, result: dict) -> dict:
    med = draft["source"]
    stock = 0 if _trim(draft["stock"]) == "" else _round2(_js_number(draft["stock"]))
    units = 1 if _trim(draft["unitsPerDose"]) == "" else _round2(_js_number(draft["unitsPerDose"]))
    slots = draft["slots"]
    has_schedule = _times_per_day_of(draft) > 0 or any(slots.get(slot) for slot in MEAL_SLOTS)
    days = None if _trim(draft["days"]) == "" else _num(_js_number(draft["days"]))
    times_per_day = _times_per_day_of(draft) or med.get("times_per_day")
    printed_use_before = use_before_of(med, result) or _ABSENT
    last_day = draft["lastDay"]
    meta = {
        "course_end": last_day if last_day and (last_day != printed_use_before
                                                or _whole_days(draft["days"]) is not None) else _ABSENT,
        "printed_use_before": printed_use_before,
        "fill_by": _na(result.get("fill_by")),
        "as_needed": draft["asNeeded"] or _ABSENT,
        "clinical_uses": _na(med.get("clinical_uses")),
        "manufacturer": _na(med.get("manufacturer")),
        "hospital": _na(result.get("hospital")),
        "pharmacy": _na(result.get("pharmacy")),
        "prescription_no": _na(result.get("prescription_no")),
        "physician": _na(result.get("physician")),
        "pharmacist": _na(result.get("pharmacist")),
        "patient_name": _na(result.get("patient_name")),
        "date_dispensed": _na(result.get("date_dispensed")),
        "visit_date": _na(result.get("visit_date")),
        "quantity": _na(med.get("quantity")),
        "amount_each_intake": _na(med.get("amount_each_intake")),
        "frequency_text": _na(med.get("frequency_text")),
        "times_per_day": _num(times_per_day),
        "days": days,
        "form": med.get("form", _ABSENT),
        "total_intake_calc": _na(med.get("total_intake")),
        "intake_time_label": _na(med.get("intake_time_label")),
    }
    return {
        "name": _trim(draft["name"]),
        "dosage": _trim(draft["dosage"]) or None,
        "total_pills": _num(_js_round(stock)),
        "pills_remaining": stock,
        "instructions": _or(_na(med.get("instructions")), None),
        "warning": _or(_na(med.get("warning")), None),
        "pill_description": _or(_na(med.get("pill_description")), None),
        "use_before": last_day or None,
        "is_active": True,
        "dose_form": draft["doseForm"],
        "units_per_dose": units,
        "schedule_time": {**{slot: slots[slot] for slot in SLOTS}, "custom_times": draft["customTimes"]}
        if has_schedule else None,
        **dose_limits(draft),
        "prescription_meta": {key: value for key, value in meta.items() if value is not _ABSENT},
    }


def renewal_payload(draft: dict, result: dict) -> dict:
    """The new last day is a course end only when it was worked out from the days, never a printed date; the dose times are
    at the patient's own clock times."""
    renewal = draft.get("renewal")
    body = medication_payload({**draft, "lastDay": renewal["newLastDay"] if renewal else ""}, result)
    meta = {key: value for key, value in body["prescription_meta"].items() if key != "course_end"}
    if renewal and renewal.get("fromDays"):
        meta["course_end"] = renewal["newLastDay"]
    if renewal and renewal.get("ownTimes") and body["schedule_time"]:
        body = {**body, "schedule_time": {**body["schedule_time"], **renewal["ownTimes"]}}
    return {**body, "prescription_meta": meta}
