"""The Scan page's save rules in Python (services/scan_rules.py), held equal to frontend_source/src/lib/scan.ts by
the golden file tests/scan_parity.json. scan.unit.ts checks the same file against scan.ts; after a change to scan.ts,
regenerate it with `cd frontend_source && node --experimental-strip-types tests/scan_parity.gen.ts`."""

import ast
import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.services import scan_rules

GOLDEN = json.loads((Path(__file__).parent / "scan_parity.json").read_text(encoding="utf-8"))["cases"]


def as_json(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def without_source(drafts):
    return as_json([{k: v for k, v in draft.items() if k != "source"} for draft in drafts])


def sorted_drafts(case):
    today, result = case["today"], case["result"]
    return scan_rules.sort_drafts([scan_rules.draft_from(med, result, today) for med in scan_rules.medicines_of(result)],
                                  case["active_medicines"], result, today)


def renewals(drafts, result):
    return [scan_rules.renewal_payload(draft, result)
            if draft["kind"] in ("renew", "renew_check") and draft["renewal"] else None for draft in drafts]


@pytest.mark.parametrize("case", GOLDEN, ids=[case["name"] for case in GOLDEN])
def test_golden_cases_match_scan_ts(case):
    today, result = case["today"], case["result"]
    drafts = sorted_drafts(case)
    expected = case["expected"]
    assert without_source(drafts) == expected["drafts"]
    assert [scan_rules.card_problem(draft, today) for draft in drafts] == expected["problems"]
    assert as_json([scan_rules.medication_payload(draft, result) for draft in drafts]) == expected["payloads"]
    assert as_json(renewals(drafts, result)) == expected["renewals"]
    edits = case.get("edits") or []
    edited = [{**draft, **(edits[index] if index < len(edits) else {})} for index, draft in enumerate(drafts)]
    assert without_source(scan_rules.sort_drafts(edited, case["active_medicines"], result, today)) \
        == expected["resorted"]


def test_golden_payloads_print_numbers_as_js_does():
    """15 is 15 in the JSON, never 15.0, as JSON.stringify writes it."""
    def dumped(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)

    for case in GOLDEN:
        result = case["result"]
        drafts = sorted_drafts(case)
        for draft, expected in zip(drafts, case["expected"]["payloads"]):
            assert dumped(scan_rules.medication_payload(draft, result)) == dumped(expected)
        assert dumped(renewals(drafts, result)) == dumped(case["expected"]["renewals"])
        assert dumped([draft["renewal"] for draft in drafts]) \
            == dumped([draft["renewal"] for draft in case["expected"]["drafts"]])


def test_stored_rows_are_made_safe_as_the_server_gives_them():
    """asyncpg gives JSONB as text and NUMERIC as Decimal; JSON.parse refuses NaN and Infinity, so json.loads must."""
    class Row:   # a mapping that is not a dict, like asyncpg.Record
        def __init__(self, data):
            self.data = data

        def keys(self):
            return self.data.keys()

        def __getitem__(self, key):
            return self.data[key]

    medicine = scan_rules.active_medicine_of(Row({
        "id": 5, "name": "Vitacobal Capsules 0", "dosage": None, "dose_form": "solid_oral",
        "units_per_dose": Decimal("1.33"), "use_before": "2026-10-07", "pills_remaining": Decimal("6"),
        "schedule_time": '{"morning": true, "custom_times": [9, "10:00", "6:00"]}',
        "prescription_meta": '{"date_dispensed": "2026-09-28", "as_needed": NaN}'}))
    assert medicine["units_per_dose"] == 1.33 and isinstance(medicine["units_per_dose"], float)
    assert medicine["pills_remaining"] == 6 and json.dumps(medicine["pills_remaining"]) == "6"
    assert medicine["schedule_time"] == {"morning": True, "custom_times": ["10:00"]}
    assert medicine["prescription_meta"] is None        # NaN is not JSON: JSON.parse throws
    assert scan_rules.active_medicine_of({"id": 1, "name": "X", "units_per_dose": True, "pills_remaining": "6",
                                          "dosage": 5, "schedule_time": "[1]", "min_interval_minutes": "240",
                                          "max_daily_doses": True}) == {
        "id": 1, "name": "X", "dosage": None, "dose_form": None, "units_per_dose": None, "schedule_time": None,
        "use_before": None, "pills_remaining": 0, "prescription_meta": None, "min_interval_minutes": None,
        "max_daily_doses": None}
    limits = scan_rules.active_medicine_of(Row({"min_interval_minutes": 240, "max_daily_doses": 3}))
    assert (limits["min_interval_minutes"], limits["max_daily_doses"]) == (240, 3)


# ── the final fix wave: R1 and R2 (the same cases in scan.unit.ts) ──

TODAY = "2026-10-04"
SIX = ("morning", "noon", "night", "bedtime", "before_meals", "after_meals")


def _slots(*on):
    return {slot: slot in on for slot in SIX}


def _medicine(**changes):
    med = {"med_name": "VITACOBAL CAPSULES 0", "dosage": "N/A", "quantity": "15 錠", "pill_count": 15,
           "times_per_day": 3, "interval_hours": None, "days": 5, "amount_each_intake": "N/A", "units_per_dose": 1,
           "dose_form": "solid_oral", "as_needed": False, "schedule_time": _slots("morning", "noon", "night"),
           "stock": 15}
    med.update(changes)
    return med


def _paper(*meds):
    return {"date_dispensed": "2026-10-03", "visit_date": "2026-10-03", "use_before": "N/A",
            "document_type": "pharmacy_receipt", "medications": list(meds)}


def _in_list(**changes):
    medicine = {"id": 5, "name": "Vitacobal Capsules 0", "dosage": None, "dose_form": "solid_oral",
                "units_per_dose": 1, "schedule_time": _slots("morning", "noon", "night"), "use_before": "2026-10-07",
                "pills_remaining": 6, "prescription_meta": {"date_dispensed": "2026-09-28", "course_end": "2026-10-07"},
                "min_interval_minutes": None, "max_daily_doses": None}
    medicine.update(changes)
    return medicine


def _sorted(result, medicines):
    return scan_rules.sort_drafts([scan_rules.draft_from(med, result, TODAY) for med in scan_rules.medicines_of(result)],
                                  medicines, result, TODAY)


def test_r1_one_name_with_the_strength_read_on_one_line_only_counts_as_printed_twice():
    result = _paper(_medicine(dosage="5mg"), _medicine())
    first, second = _sorted(result, [])
    assert (first["kind"], second["kind"]) == ("new", "repeated") and second["include"] is False
    typed = scan_rules.sort_drafts([first, {**second, "dosage": "10mg"}], [], result, TODAY)
    assert [draft["kind"] for draft in typed] == ["new", "new"]
    two = _sorted(_paper(_medicine(dosage="5mg"), _medicine(dosage="10mg")), [])
    assert [draft["kind"] for draft in two] == ["new", "new"]


@pytest.mark.parametrize("strengths, kinds", [
    (("5mg", ""), ("new", "repeated")),
    (("", "5mg"), ("repeated", "new")),
    (("", ""), ("new", "repeated")),
    (("5mg", "", "10mg"), ("new", "repeated", "new")),
    (("", "5mg", "10mg"), ("repeated", "new", "new")),
    (("5mg", "10mg", ""), ("new", "new", "repeated")),
    (("5mg", "5mg"), ("new", "repeated")),
    (("5mg", "10mg"), ("new", "new")),
])
def test_r1_corrected_an_unread_strength_never_makes_a_read_one_repeated(strengths, kinds):
    # "" is a strength the reader did not read; no medicine of the name in the list.
    result = _paper(*(_medicine(dosage=dosage or "N/A") for dosage in strengths))
    assert tuple(draft["kind"] for draft in _sorted(result, [])) == kinds


def test_r2_a_limit_the_paper_states_belongs_to_the_way_of_taking():
    range_paper = _paper(_medicine(times_per_day=3, max_per_day=4))
    [draft] = _sorted(range_paper, [_in_list()])
    assert scan_rules.same_way(draft, _in_list()) == "changed" and draft["kind"] == "renew_check"
    assert _sorted(range_paper, [_in_list(max_daily_doses=4)])[0]["kind"] == "renew"
    every_other_day = _paper(_medicine(times_per_day=None, interval_hours=48, schedule_time=_slots("morning")))
    assert _sorted(every_other_day, [_in_list(schedule_time=_slots("morning"))])[0]["kind"] == "renew_check"
    assert _sorted(every_other_day, [_in_list(schedule_time=_slots("morning"), min_interval_minutes=2760)])[0][
        "kind"] == "renew"
    # The columns as asyncpg gives them (INTEGER): the stored limit is the same number.
    assert _sorted(range_paper, [_in_list(max_daily_doses=Decimal("4"))])[0]["kind"] == "renew"
    assert _sorted(_paper(_medicine()), [_in_list(min_interval_minutes=240, max_daily_doses=3)])[0]["kind"] == "renew"


def test_js_rounding():
    assert scan_rules._js_round(2.5) == 3                  # Python's round(2.5) is 2
    assert scan_rules._js_round(-2.5) == -2
    assert scan_rules._js_round(0.49999999999999994) == 0  # floor(x + 0.5) would give 1
    assert scan_rules._round2(1.005) == 1                  # Math.round(1.005*100)/100: 1.005*100 is 100.49999999999999
    assert scan_rules._round2(0.125) == 0.13               # round(12.5) would give 12


def test_numbers_print_as_js_string_does():
    cases = [(15, "15"), (15.0, "15"), (2.5, "2.5"), (1.005, "1.005"), (0.000001, "0.000001"), (1e-7, "1e-7"),
             (1e21, "1e+21"), (1.5e22, "1.5e+22"), (123456789012345680000.0, "123456789012345680000"), (-0.0, "0"),
             (-2.5, "-2.5"), (True, "true"), ("x", "x")]
    for value, text in cases:
        assert scan_rules._js_str(value) == text


def test_strings_become_numbers_as_js_number_does():
    assert scan_rules._js_number(" 12 ") == 12
    assert scan_rules._js_number("") == 0
    assert scan_rules._js_number("1e3") == 1000
    assert scan_rules._js_number(".5") == 0.5
    assert scan_rules._js_number("0x10") == 16
    assert scan_rules._js_number("-Infinity") == float("-inf")
    for text in ("1_000", "abc", "1,5", "inf", "nan", "١٢"):
        assert scan_rules._js_number(text) != scan_rules._js_number(text)   # NaN, where float() would accept some


def test_absent_stock_differs_from_null():
    result = {"date_dispensed": "2026-10-03", "use_before": "N/A"}
    tablet = {"med_name": "A", "pill_count": 15, "dose_form": "solid_oral", "days": 5,
              "schedule_time": {"morning": True}}
    assert scan_rules.draft_from(tablet, result, "2026-10-04")["stock"] == "15"
    assert scan_rules.draft_from({**tablet, "stock": None}, result, "2026-10-04")["stock"] == ""
    assert scan_rules.draft_from({**tablet, "dose_form": "liquid"}, result, "2026-10-04")["stock"] == ""


def test_impossible_date_rolls_over_like_js():
    assert scan_rules._add_days("2026-02-30", 0) == "2026-03-02"
    assert scan_rules._add_days("2026-13-01", 0) == "2027-01-01"
    assert scan_rules._add_days("2026-12-30", 4) == "2027-01-03"
    assert scan_rules._add_days("2026-10-03", 0.5) == "2026-10-03"   # JS truncates the day
    assert scan_rules._add_days("9999-12-31", 1) == "10000-01-01"    # past Python's date range
    assert scan_rules._add_days("0050-01-01", 0) == "1950-01-01"     # new Date(50, 0, 1) is in 1950
    assert scan_rules.last_day_for("2026-09-28", 5, None) == "2026-10-02"
    assert scan_rules.last_day_for("2026-09-28", None, "2027-03-31") == "2027-03-31"
    assert scan_rules.last_day_for("2026-09-28", 0, "N/A") == ""


def test_dates_are_ascii_and_whole():
    """JS's \\d is ASCII and its $ is the end; Python's \\d takes other digits and its $ allows a final newline."""
    assert scan_rules.course_start({"date_dispensed": "２０２６-10-03", "visit_date": "2026-10-03\n"}, "T") == "T"
    assert scan_rules.course_start({"date_dispensed": "N/A", "visit_date": "2026-10-03"}, "T") == "2026-10-03"


def test_same_name_uses_js_whitespace():
    assert scan_rules.same_name("Gastro F.C. tablets", "GASTRO FC TABLETS")
    assert scan_rules.same_name("ＧＡＳＴＲＯ\u3000ＦＣ", "gastro f.c.")
    assert scan_rules.same_name("VITA\ufeffCOBAL", "vitacobal")             # \ufeff is \s in JS, not in Python
    assert not scan_rules.same_name("VITA\x1cCOBAL", "vitacobal")           # \x1c is \s in Python, not in JS
    assert not scan_rules.same_name("", "")
    assert not scan_rules.same_name(" . ", "")


def test_medicines_of_falls_back_to_the_top_level():
    result = {"med_name": "TOP", "medications": []}
    assert scan_rules.medicines_of(result) == [result]
    assert scan_rules.medicines_of({**result, "medications": [{"med_name": "A"}]}) == [{"med_name": "A"}]


def test_dose_forms_have_one_owner():
    """No second literal vocabulary, regardless of name, order or container type."""
    root = Path(__file__).resolve().parents[1]
    owner = root / "app/services/scan_rules.py"
    forms = set(scan_rules.DOSE_FORMS)
    duplicates = []
    for path in sorted((root / "app").rglob("*.py")):
        if path == owner:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                continue
            if (len(node.elts) == len(forms)
                    and all(isinstance(item, ast.Constant) and isinstance(item.value, str)
                            for item in node.elts)
                    and {item.value for item in node.elts} == forms):
                duplicates.append(f"{path.relative_to(root)}:{node.lineno}")
    assert not duplicates, "Import scan_rules.DOSE_FORMS instead: " + ", ".join(duplicates)
