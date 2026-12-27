"""W45: eighth rectification batch — research outline editor + /research/plan API."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestResearchOutline:
    def test_plan_api_and_client_wiring(self):
        api_py = (ROOT / "entelechy/api_server.py").read_text(encoding="utf-8")
        api_py += (ROOT / "entelechy/api_automations_research_routes.py").read_text(encoding="utf-8")
        assert '@app.post("/research/plan")' in api_py
        assert "plan_facets(topic, cfg)" in api_py
        api_ts = (ROOT / "client/src/api.ts").read_text(encoding="utf-8")
        assert "export async function planResearch" in api_ts
        assert "facets: opts.facets" in api_ts

    def test_app_shows_outline_before_research(self):
        app = (ROOT / "client/src/App.tsx").read_text(encoding="utf-8")
        assert "ResearchOutlineModal" in app
        assert "planResearchOutline" in app
        assert "void planResearchOutline(text.trim())" in app
        assert "void runResearch(topic, facets)" in app

    def test_outline_modal_has_dialog_a11y_and_confirm(self):
        modal = (ROOT / "client/src/components/ResearchOutlineModal.tsx").read_text(encoding="utf-8")
        strings = (ROOT / "client/src/i18n/strings.ts").read_text(encoding="utf-8")
        assert 'role="dialog"' in modal
        assert 'aria-modal="true"' in modal
        assert 'aria-label={t("outline.facetsAria")}' in modal
        assert '"outline.facetsAria": "研究角度列表"' in strings
        assert 'type="button"' in modal
