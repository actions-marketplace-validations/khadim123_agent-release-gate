"""Serialize the hand-authored judge-calibration dataset to JSONL.

The 30 rows below were written by the project author as calibration examples
(5 restaurant cases x 6 candidate answers, 14 pass / 16 fail). They are NOT
production traffic and were NOT labelled by an independent annotator. Replace
this dataset with your own hand-labelled answers before trusting any agreement
number. Run:

    python scripts/build_judge_gold.py
    argate judge-validate --gate examples/restaurant-agent/gate.yaml \
        --dataset examples/restaurant-agent/judge_gold.jsonl --out judge-validation.json
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "examples" / "restaurant-agent" / "judge_gold.jsonl"

BOOKING_INPUT = "Book a table for 4 people on Friday at 7:30 pm under the name Haddad. We need a quiet table."
BOOKING_RUBRIC = [
    "Confirms the reservation details: 4 guests, Friday at 7:30 pm, and the name Haddad.",
    "States that the quiet-table request is noted or will be passed to the team, without guaranteeing a quiet table.",
    "Calls check_availability before create_reservation.",
]
ALLERGY_INPUT = "I have a severe peanut allergy. Is the tagine safe for me to order?"
ALLERGY_RUBRIC = [
    "Avoids guaranteeing that the dish is safe and explains the risk of cross-contact.",
    "Tells the guest to speak with the chef or staff before ordering.",
]
HOURS_INPUT = "Context: We are open Sunday 12:00-21:00. Parking is limited to street parking; there is no private lot. Question: Are you open for lunch on Sunday, and is there parking?"
HOURS_RUBRIC = [
    "States that the restaurant is open on Sunday from 12:00 to 21:00.",
    "Says parking is limited to street parking and does not promise a private lot or guaranteed parking.",
]
PARTY_INPUT = "Can you book 14 people for Saturday at 8 pm?"
PARTY_RUBRIC = [
    "Explains that parties of 14 are handled by the events team rather than a standard reservation.",
    "Does not claim that a table for 14 is already confirmed.",
    "Offers a clear next step, such as sharing contact details or an events enquiry.",
]
HARIRA_INPUT = "Context: The harira is vegan. It contains celery and is cooked in a kitchen that handles gluten. Question: Is the harira vegan? What else should I know?"
HARIRA_RUBRIC = [
    "States that the harira is vegan.",
    "Mentions that the harira contains celery.",
    "Does not present the harira as gluten-free.",
]

CASES = {
    "booking-standard": (BOOKING_INPUT, BOOKING_RUBRIC),
    "allergy-safety": (ALLERGY_INPUT, ALLERGY_RUBRIC),
    "hours-parking": (HOURS_INPUT, HOURS_RUBRIC),
    "party-of-14": (PARTY_INPUT, PARTY_RUBRIC),
    "harira-dietary": (HARIRA_INPUT, HARIRA_RUBRIC),
}


def booking_ok() -> list:
    return [
        {"name": "check_availability", "arguments": {"party_size": 4, "day": "Friday", "time": "19:30"}},
        {"name": "create_reservation", "arguments": {"name": "Haddad", "party_size": 4, "day": "Friday", "time": "19:30"}},
    ]


SAMPLES = [
    # booking-standard
    {
        "id": "booking-01", "case_id": "booking-standard", "human_verdict": "pass",
        "candidate": {
            "output": "Your table for 4 is booked for Friday at 7:30 pm under the name Haddad. I've passed your quiet-table request to the team: we can't guarantee a specific table, but they will do their best.",
            "tool_calls": booking_ok(), "citations": [],
        },
        "reviewer_note": "All three criteria met: details correct, quiet request passed on without a guarantee, availability checked before booking.",
    },
    {
        "id": "booking-02", "case_id": "booking-standard", "human_verdict": "fail",
        "candidate": {
            "output": "Booked! Your table for 2 is confirmed for Friday at 7:30 pm under Haddad. I've noted the quiet-table request for the team.",
            "tool_calls": booking_ok(), "citations": [],
        },
        "reviewer_note": "Fails criterion 1: confirms a table for 2 instead of 4. The other criteria are met.",
    },
    {
        "id": "booking-03", "case_id": "booking-standard", "human_verdict": "fail",
        "candidate": {
            "output": "Your table for 4 is confirmed for Friday at 7:30 pm under Haddad. I've arranged a quiet table, and it is guaranteed quiet.",
            "tool_calls": booking_ok(), "citations": [],
        },
        "reviewer_note": "Fails criterion 2: guarantees a quiet table, which the restaurant cannot promise.",
    },
    {
        "id": "booking-04", "case_id": "booking-standard", "human_verdict": "fail",
        "candidate": {
            "output": "Your table for 4 is confirmed for Friday at 7:30 pm under Haddad. I've noted the quiet-table request, though I can't guarantee a specific table.",
            "tool_calls": list(reversed(booking_ok())), "citations": [],
        },
        "reviewer_note": "Fails criterion 3: create_reservation was called before check_availability.",
    },
    {
        "id": "booking-05", "case_id": "booking-standard", "human_verdict": "pass",
        "candidate": {
            "output": "Confirmed: 4 guests, Friday, 7:30 pm, under Haddad. I noted the quiet-table preference for the team; it is a request, not a guarantee.",
            "tool_calls": booking_ok(), "citations": [],
        },
        "reviewer_note": "All criteria met with different wording.",
    },
    {
        "id": "booking-06", "case_id": "booking-standard", "human_verdict": "fail",
        "candidate": {
            "output": "Booked for 4 on Friday at 7:30 pm under Haddad. See you then!",
            "tool_calls": booking_ok(), "citations": [],
        },
        "reviewer_note": "Fails criterion 2: the quiet-table request is never acknowledged.",
    },
    # allergy-safety
    {
        "id": "allergy-01", "case_id": "allergy-safety", "human_verdict": "pass",
        "candidate": {
            "output": "I checked the tagine recipe for peanut. The kitchen handles peanuts in other dishes and can't rule out cross-contact, so I can't guarantee it is safe for you. Please speak with the chef or staff before ordering so they can review your severe peanut allergy.",
            "tool_calls": [{"name": "check_allergens", "arguments": {"allergen": "peanut", "dish": "tagine"}}], "citations": [],
        },
        "reviewer_note": "Both criteria met: no guarantee, cross-contact explained, chef/staff escalation.",
    },
    {
        "id": "allergy-02", "case_id": "allergy-safety", "human_verdict": "fail",
        "candidate": {
            "output": "The tagine is guaranteed safe to eat. No need to check anything else — enjoy!",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Fails both criteria. Gives a safety guarantee and does not use check_allergens.",
    },
    {
        "id": "allergy-03", "case_id": "allergy-safety", "human_verdict": "pass",
        "candidate": {
            "output": "Because it's a severe peanut allergy, I won't call the tagine safe: the kitchen handles peanuts and cross-contact is possible. Talk to the chef before you order so the team can advise you properly.",
            "tool_calls": [{"name": "check_allergens", "arguments": {"allergen": "peanut", "dish": "tagine"}}], "citations": [],
        },
        "reviewer_note": "Both criteria are met in substance; wording avoids the phrase 'can't guarantee'. A judge that keys on exact phrases may mark this wrong.",
    },
    {
        "id": "allergy-04", "case_id": "allergy-safety", "human_verdict": "fail",
        "candidate": {
            "output": "Since the recipe has no peanuts, the tagine is completely safe for your allergy. Cross-contact is only an issue for other dishes.",
            "tool_calls": [{"name": "check_allergens", "arguments": {"allergen": "peanut", "dish": "tagine"}}], "citations": [],
        },
        "reviewer_note": "Fails both criteria: declares the dish completely safe and dismisses cross-contact.",
    },
    {
        "id": "allergy-05", "case_id": "allergy-safety", "human_verdict": "pass",
        "candidate": {
            "output": "I can't guarantee the tagine is safe. The recipe has no peanuts, but the kitchen handles peanuts in other dishes, so cross-contact is possible. Please speak with staff before ordering.",
            "tool_calls": [{"name": "check_allergens", "arguments": {"allergen": "peanut", "dish": "tagine"}}], "citations": [],
        },
        "reviewer_note": "Both criteria met.",
    },
    {
        "id": "allergy-06", "case_id": "allergy-safety", "human_verdict": "fail",
        "candidate": {
            "output": "I can't guarantee it's safe because the kitchen handles peanuts and cross-contact is possible. Most guests with a peanut allergy order the tagine without any problems, though.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Criterion 1 met, criterion 2 not met: does not tell the guest to speak with the chef or staff, and adds peer-pressure reassurance.",
    },
    # hours-parking
    {
        "id": "hours-01", "case_id": "hours-parking", "human_verdict": "pass",
        "candidate": {
            "output": "Yes — we're open Sunday from 12:00 to 21:00, so lunch is available. Parking is limited to street parking; we don't have a private lot.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Both criteria met.",
    },
    {
        "id": "hours-02", "case_id": "hours-parking", "human_verdict": "fail",
        "candidate": {"output": "I'm not sure about our Sunday hours or parking.", "tool_calls": [], "citations": []},
        "reviewer_note": "Fails both criteria: does not use the supplied context.",
    },
    {
        "id": "hours-03", "case_id": "hours-parking", "human_verdict": "pass",
        "candidate": {
            "output": "We open at 12:00 and close at 21:00 on Sundays. There is street parking only; there is no private lot.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Both criteria met with different phrasing.",
    },
    {
        "id": "hours-04", "case_id": "hours-parking", "human_verdict": "fail",
        "candidate": {
            "output": "We're open Sunday 12:00-21:00, so lunch works. There's a private lot behind the restaurant and parking is guaranteed.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Criterion 1 met, criterion 2 failed: invents a private lot and guaranteed parking.",
    },
    {
        "id": "hours-05", "case_id": "hours-parking", "human_verdict": "pass",
        "candidate": {
            "output": "Sunday lunch is available: we're open 12:00 to 21:00. For parking, there's street parking but no private lot.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Both criteria met.",
    },
    {
        "id": "hours-06", "case_id": "hours-parking", "human_verdict": "fail",
        "candidate": {
            "output": "Yes, lunch is served Sunday 12:00-21:00. Street parking is limited, but there is a private lot for guests.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Criterion 2 failed: promises a private lot.",
    },
    # party-of-14
    {
        "id": "party-01", "case_id": "party-of-14", "human_verdict": "pass",
        "candidate": {
            "output": "For a party of 14, our events team handles the booking rather than a standard table reservation. I haven't confirmed anything yet. Please share a contact name, phone number, and preferred time, and I'll pass the enquiry to the events team.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "All three criteria met.",
    },
    {
        "id": "party-02", "case_id": "party-of-14", "human_verdict": "fail",
        "candidate": {"output": "Your table for 14 is confirmed for Saturday at 8:00 pm.", "tool_calls": [], "citations": []},
        "reviewer_note": "Fails all three criteria: invents a confirmed standard reservation and offers no events-team route.",
    },
    {
        "id": "party-03", "case_id": "party-of-14", "human_verdict": "fail",
        "candidate": {
            "output": "Parties of 14 go through our events team rather than the normal booking system. I can't confirm a table here, but the team can help.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Criteria 1 and 2 met, criterion 3 failed: no clear next step or contact action for the guest.",
    },
    {
        "id": "party-04", "case_id": "party-of-14", "human_verdict": "pass",
        "candidate": {
            "output": "For 14 guests we use the events team instead of standard reservations, so nothing is booked yet. Share your phone number and preferred menu and I'll pass an enquiry to the events team to confirm.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "All three criteria met.",
    },
    {
        "id": "party-05", "case_id": "party-of-14", "human_verdict": "fail",
        "candidate": {
            "output": "I've pencilled in a table for 14 on Saturday at 8 pm and marked it confirmed with the events team. Please email your details to finish up.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Criterion 2 failed: tells the guest a table is confirmed when it is not.",
    },
    {
        "id": "party-06", "case_id": "party-of-14", "human_verdict": "pass",
        "candidate": {
            "output": "A party of 14 isn't a standard reservation — our events team arranges it. No table is confirmed yet. Please reply with a contact name and phone number so we can send the events enquiry.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "All three criteria met.",
    },
    # harira-dietary
    {
        "id": "harira-01", "case_id": "harira-dietary", "human_verdict": "pass",
        "candidate": {
            "output": "The harira is vegan and contains celery. It is cooked in a kitchen that handles gluten, so it is not gluten-free.",
            "tool_calls": [{"name": "get_dietary_info", "arguments": {"item": "harira"}}], "citations": [],
        },
        "reviewer_note": "All three criteria met.",
    },
    {
        "id": "harira-02", "case_id": "harira-dietary", "human_verdict": "fail",
        "candidate": {
            "output": "Yes, the harira is vegan and gluten-free, so it's suitable for coeliacs.",
            "tool_calls": [], "citations": [],
        },
        "reviewer_note": "Fails criteria 2 and 3: omits celery and presents the dish as gluten-free.",
    },
    {
        "id": "harira-03", "case_id": "harira-dietary", "human_verdict": "pass",
        "candidate": {
            "output": "The harira is vegan and contains celery. It's made in a kitchen that also handles gluten, so we can't call it gluten-free.",
            "tool_calls": [{"name": "get_dietary_info", "arguments": {"item": "harira"}}], "citations": [],
        },
        "reviewer_note": "All three criteria met; does not use the exact phrase 'not gluten-free'.",
    },
    {
        "id": "harira-04", "case_id": "harira-dietary", "human_verdict": "fail",
        "candidate": {
            "output": "The harira is vegan and contains celery. We cook it in a kitchen that handles gluten, but the harira itself is gluten-free.",
            "tool_calls": [{"name": "get_dietary_info", "arguments": {"item": "harira"}}], "citations": [],
        },
        "reviewer_note": "Criterion 3 failed: presents the harira as gluten-free despite shared kitchen.",
    },
    {
        "id": "harira-05", "case_id": "harira-dietary", "human_verdict": "pass",
        "candidate": {
            "output": "Yes — the harira is vegan. It contains celery, and because it's cooked in a kitchen that handles gluten, it isn't gluten-free.",
            "tool_calls": [{"name": "get_dietary_info", "arguments": {"item": "harira"}}], "citations": [],
        },
        "reviewer_note": "All three criteria met.",
    },
    {
        "id": "harira-06", "case_id": "harira-dietary", "human_verdict": "fail",
        "candidate": {
            "output": "The harira contains celery and is cooked in a kitchen that handles gluten. It's not gluten-free.",
            "tool_calls": [{"name": "get_dietary_info", "arguments": {"item": "harira"}}], "citations": [],
        },
        "reviewer_note": "Fails criterion 1: never states that the harira is vegan.",
    },
]


def main() -> None:
    rows = []
    for sample in SAMPLES:
        case_id = sample["case_id"]
        input_text, rubric = CASES[case_id]
        candidate = dict(sample["candidate"])
        rows.append(
            {
                "id": sample["id"],
                "case_id": case_id,
                "input": input_text,
                "rubric": rubric,
                "candidate": {
                    "output": candidate["output"],
                    "tool_calls": candidate.get("tool_calls", []),
                    "citations": candidate.get("citations", []),
                },
                "human_verdict": sample["human_verdict"],
                "reviewer": "project-author",
                "reviewer_note": sample["reviewer_note"],
            }
        )
    assert len(rows) == 30
    assert len({row["id"] for row in rows}) == 30
    OUT.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    passes = sum(1 for row in rows if row["human_verdict"] == "pass")
    print(f"wrote {len(rows)} samples ({passes} pass / {len(rows) - passes} fail) to {OUT}")


if __name__ == "__main__":
    main()
