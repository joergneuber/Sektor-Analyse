from pathlib import Path


def test_current_macro_briefing_is_archived_even_when_report_is_not_final():
    workflow = Path(".github/workflows/main.yml").read_text(encoding="utf-8")
    cleanup = workflow.index("name: Altes Makro-Briefing vor Tageslauf entfernen")
    generation = workflow.index("name: Makro-Datenpaket erstellen")
    artifact = workflow.index("name: Aktuelles Makro-Briefing als Run-Artefakt sichern")
    cache_save = workflow.index("name: Persistenten Makro-Cache explizit speichern")

    assert cleanup < generation < artifact < cache_save
    artifact_block = workflow[artifact:cache_save]
    assert "always()" in artifact_block
    assert "hashFiles('Makro_Briefing(*).txt') != ''" in artifact_block
    assert "trading-radar-makro-briefing-${{ github.run_id }}" in artifact_block
    assert "path: Makro_Briefing(*).txt" in artifact_block
    assert "retention-days: 90" in artifact_block
