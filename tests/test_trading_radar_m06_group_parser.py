from trading_radar_report_gate import _m06_find_candidate_group_headings


def test_m06_ignores_watchlist_mentions_in_prose_and_matches_explicit_heading():
    section = """Sektor-Abgleich: 0 Watchlist-/Trigger-Kandidaten.
WATCHLIST: 0 Watchlist-Einträge – Begründung: keine Quelle liefert einen überprüfbaren Trigger.
VERWORFENE KANDIDATEN: keine verworfenen Kandidaten – Begründung: keine Datensätze.
"""
    matches = _m06_find_candidate_group_headings(section)

    assert [label for label, _ in matches] == ["Watchlist", "verworfene Kandidaten"]
    assert matches[0][1].group(0).strip() == "WATCHLIST:"


def test_m06_does_not_treat_unheaded_prose_as_a_watchlist_group():
    section = "0 Watchlist-/Trigger-Kandidaten; keine bestätigten Setups."
    assert _m06_find_candidate_group_headings(section) == []


def test_m06_recognizes_all_three_explicit_candidate_group_headings():
    section = """BESTÄTIGTE SETUPS: keine bestätigten Setups – Begründung: keine technische Bestätigung.
WATCHLIST: 0 Watchlist-Einträge – Begründung: kein überprüfbarer Trigger.
VERWORFENE KANDIDATEN: keine verworfenen Kandidaten – Begründung: keine Datensätze.
"""
    matches = _m06_find_candidate_group_headings(section)
    assert [label for label, _ in matches] == [
        "bestätigte Setups", "Watchlist", "verworfene Kandidaten"
    ]


def test_m06_ignores_group_headings_inside_fenced_examples():
    section = """```text
WATCHLIST: Fake watchlist
BESTÄTIGTE SETUPS: Fake confirmed
VERWORFENE KANDIDATEN: Fake rejected
```
Sektor-Abgleich: keine echten Gruppen.
"""
    assert _m06_find_candidate_group_headings(section) == []


def test_m06_returns_duplicate_explicit_group_headings_for_rejection():
    section = "WATCHLIST: keine Einträge.\nWATCHLIST: zweiter Block.\n"
    matches = _m06_find_candidate_group_headings(section)
    assert [label for label, _ in matches] == ["Watchlist", "Watchlist"]
