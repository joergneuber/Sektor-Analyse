import ast
import importlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace


def _hebel_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=None))
    monkeypatch.setitem(sys.modules, "groq", SimpleNamespace(Groq=None))
    sys.modules.pop("hebeltrader_einzel_check", None)
    return importlib.import_module("hebeltrader_einzel_check")


def _watchlist_normalizer():
    source = Path(__file__).parents[1] / "einzel_check.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name in {"_normalisiere_beobachtungseintrag", "_beobachtung_quellenfelder"}]
    namespace = {"re": re}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), namespace)
    return namespace


def test_hebelsource_history_preserves_first_source_and_deduplicates_issues(tmp_path, monkeypatch):
    watchlist = {
        "ABC": {"status": "KEIN KANDIDAT", "quelle": "HEBELTRADER 195/26"},
        "XYZ": {"status": "KEIN KANDIDAT", "quelle": "MANUELLE AUFNAHME"},
    }
    path = tmp_path / "einzel_check_beobachtung.json"
    path.write_text(json.dumps(watchlist), encoding="utf-8")
    hebel = _hebel_module(monkeypatch)
    monkeypatch.setattr(hebel, "__file__", str(tmp_path / "hebeltrader_einzel_check.py"))

    hebel.markiere_hebeltrader_quelle(["ABC", "XYZ"], "HEBELTRADER 229/26")
    first = json.loads(path.read_text(encoding="utf-8"))
    assert first["ABC"]["quelle_erstaufnahme"] == "HEBELTRADER 195/26"
    assert first["ABC"]["quelle_letzte_hebeltrader_ausgabe"] == "HEBELTRADER 229/26"
    assert first["ABC"]["hebeltrader_ausgaben"] == ["HEBELTRADER 195/26", "HEBELTRADER 229/26"]
    assert first["ABC"]["quelle"] == "HEBELTRADER 229/26"
    assert first["XYZ"]["quelle_erstaufnahme"] == "MANUELLE AUFNAHME"
    assert first["XYZ"]["hebeltrader_ausgaben"] == ["HEBELTRADER 229/26"]

    hebel.markiere_hebeltrader_quelle(["ABC"], "HEBELTRADER 229/26")
    second = json.loads(path.read_text(encoding="utf-8"))
    assert second["ABC"]["hebeltrader_ausgaben"] == ["HEBELTRADER 195/26", "HEBELTRADER 229/26"]


def test_watchlist_normalization_and_status_refresh_preserve_provenance(monkeypatch, tmp_path):
    entry = {
        "status": "KEIN KANDIDAT",
        "quelle": "HEBELTRADER 229/26",
        "quelle_erstaufnahme": "HEBELTRADER 195/26",
        "quelle_letzte_hebeltrader_ausgabe": "HEBELTRADER 229/26",
        "hebeltrader_ausgaben": ["HEBELTRADER 195/26", "HEBELTRADER 229/26"],
    }
    namespace = _watchlist_normalizer()
    normalized = namespace["_normalisiere_beobachtungseintrag"]("ABC", entry)
    assert normalized["quelle_erstaufnahme"] == "HEBELTRADER 195/26"
    assert normalized["hebeltrader_ausgaben"] == ["HEBELTRADER 195/26", "HEBELTRADER 229/26"]
    fields = namespace["_beobachtung_quellenfelder"](normalized)
    assert fields["quelle_letzte_hebeltrader_ausgabe"] == "HEBELTRADER 229/26"


def test_unread_candidate_blocks_issue_commit_and_source_marking(monkeypatch):
    issue = {
        "issue_number": 230,
        "issue_label": "HEBELTRADER 230/26",
        "issue_date": "2026-12-20",
        "issue_url": "https://example.invalid/230",
        "headline": "Headline",
        "page_title": "Title",
        "teaser": "Teaser",
    }
    candidate = {"ticker": "ABC", "name": "ABC Inc."}
    hebel = _hebel_module(monkeypatch)
    monkeypatch.setattr(hebel, "lade_neueste_ausgabe", lambda: issue)
    monkeypatch.setattr(hebel, "lade_state", lambda: {"issue_number": 229})
    monkeypatch.setattr(hebel, "extrahiere_kandidaten", lambda _issue: [candidate])
    monkeypatch.setattr(hebel, "yahoo_validiere", lambda _items: [candidate])
    monkeypatch.setattr(hebel, "yahoo_ablehnungen", lambda _items: [])
    monkeypatch.setattr(
        hebel, "fuehre_einzel_check_aus",
        lambda *_args: (0, "raw output", [{"ticker": "ABC", "status": "NICHT AUSGELESEN"}]),
    )
    marked = []
    saved = []
    monkeypatch.setattr(hebel, "markiere_hebeltrader_quelle", lambda *args: marked.append(args))
    monkeypatch.setattr(hebel, "speichere_atomar", lambda *args: saved.append(args))

    try:
        hebel.main([])
    except RuntimeError as exc:
        assert "NICHT AUSGELESEN" in str(exc)
    else:
        raise AssertionError("NICHT AUSGELESEN darf keinen erfolgreichen Issue-Commit auslösen")
    assert marked == []
    assert saved == []
