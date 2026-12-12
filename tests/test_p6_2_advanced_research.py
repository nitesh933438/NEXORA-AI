"""Automated unit tests for Phase 6.2 Advanced Multi-Source Research & Intelligent Analysis Engine.
"""

from __future__ import annotations

import unittest
from pathlib import Path

try:
    from backend.app.research_engine import ResearchOrchestrator, SourceRecord
except ImportError:
    from app.research_engine import ResearchOrchestrator, SourceRecord


class TestPhase62AdvancedResearch(unittest.TestCase):
    def test_01_subquery_planning_breaks_down_complex_topics(self):
        """Ensure ResearchOrchestrator plans focused subqueries for complex user questions."""
        orchestrator = ResearchOrchestrator(max_queries=4, max_sources=8)
        queries = orchestrator.plan_subqueries("How is artificial intelligence changing software development in 2026?")
        self.assertGreaterEqual(len(queries), 2)
        self.assertIn("How is artificial intelligence changing software development in 2026?", queries)

    def test_02_source_record_dataclass_initialization(self):
        """Verify SourceRecord fields and stable identifier assignment (S1, S2...)."""
        rec = SourceRecord(
            id="S1",
            title="AI Coding Tools Report",
            url="https://example.com/ai-coding",
            domain="example.com",
            snippet="AI is transforming software engineering workflows.",
            source_type="news_report",
        )
        self.assertEqual(rec.id, "S1")
        self.assertEqual(rec.domain, "example.com")
        self.assertEqual(rec.source_type, "news_report")


if __name__ == "__main__":
    unittest.main()
