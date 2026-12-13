from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from qa_agent.ingestion.publish import publish_entries
from qa_agent.knowledge.chapters import ChapterProfile
from qa_agent.knowledge.loader import load_entries_from_file
from qa_agent.mcp_server.tooling import KnowledgeToolHandler
from qa_agent.retrieval.retriever import Retriever

PACKAGE = Path(__file__).resolve().parents[1]
BUCKET = Path("chapters/mainline.yaml")
SOURCE = "BILIBILI:BV18JAUzyEvj#reply293793480832"


class WendingChapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.handler = KnowledgeToolHandler.from_project_root(PACKAGE)
        cls.service = cls.handler.service
        cls.retriever = Retriever(cls.service.entries)
        cls.entries = load_entries_from_file(PACKAGE / "knowledge_sources" / BUCKET)
        cls.chapters = {entry.structured_data.chapter: entry.structured_data for entry in cls.entries}

    def test_transcription_scope_and_provenance(self):
        png = PACKAGE / "ingestion/raw/rules/bilibili-wending-s13-BV18JAUzyEvj.png"
        self.assertEqual(hashlib.sha256(png.read_bytes()).hexdigest(),
                         "3c73871060cb6c3bf0b9380bbfd7d550a5027557409fb4119b8df6d1e9a7965c")
        counts = [4, 4, 6, 5, 8, 6, 8, 11, 13, 10, 11, 10, 14, 10, 8, 7, 11]
        self.assertEqual([len(entry.structured_data.tasks) for entry in self.entries], counts)
        for n, entry in enumerate(self.entries, 1):
            self.assertEqual(entry.structured_data.chapter, n)
            self.assertEqual(entry.source_ref, f"{SOURCE}/chapter-{n:02d}")
            self.assertEqual(entry.id, f"wending-s13-chapter-{n:02d}")
            self.assertEqual(entry.structured_data.season, "S13")
            for query in (entry.topic, f"第{n}章", f"问鼎赛季第{n}章都有哪些任务和奖励？"):
                with self.subTest(query=query):
                    self.assertEqual(self.service.answer_rule_question(query).evidence[0].entry_id, entry.id)
                    self.assertEqual(self.retriever.retrieve(query)[0].entry.id, entry.id)

    def test_corrections_recompute_subtotals_and_keep_printed_values(self):
        five, eight = self.chapters[5], self.chapters[8]
        self.assertEqual(five.tasks[0].printed_cost, {"木材": 7500, "铁矿": 7500, "石料": 100000})
        self.assertEqual(five.tasks[0].cost, {"木材": 75000, "铁矿": 75000, "石料": 100000})
        self.assertEqual(five.printed_total_cost["木材"], 97100)
        self.assertEqual(five.total_cost, {"木材": 164600, "铁矿": 164600, "石料": 201800})
        self.assertNotIn("铁矿", eight.tasks[5].printed_cost)
        self.assertEqual(eight.tasks[5].cost, {"木材": 48000, "铁矿": 48000, "石料": 64000})
        self.assertEqual(eight.printed_total_cost["铁矿"], 162300)
        self.assertEqual(eight.total_cost, {"木材": 210300, "铁矿": 210300, "石料": 246400})
        for query, phrase in [("第五章君王殿4级消耗", "木材75000、铁矿75000"), ("第8章仓库", "铁矿48000")]:
            answer = self.service.answer_rule_question(query).answer
            self.assertIn(phrase, answer)
            self.assertIn("玩家校正", answer)

    def test_rewards_are_not_double_counted(self):
        self.assertEqual(self.chapters[1].chapter_reward, {"黄金": 100, "铜币": 20000})
        self.assertEqual(self.chapters[1].total_reward["铜币"], 10000)
        self.assertEqual(self.chapters[1].tasks[2].bonus, {"天赋经验": 50})
        self.assertEqual(self.chapters[10].chapter_reward["鸡腿"], 4)
        self.assertEqual(self.chapters[11].total_reward["粮食"], 0)
        self.assertNotIn("粮食", self.chapters[3].total_reward)
        self.assertEqual(self.chapters[13].tasks[12].cost, {"木材": 200000, "铁矿": 200000, "石料": 200000})
        self.assertIn("神枪", self.chapters[13].tasks[12].note)
        self.assertEqual([c.inner_land_level for c in self.chapters.values() if c.inner_land_count],
                         [3, 3, 3, 4, 5, 5, 6, 7, 7, 8])
        self.assertEqual(sum(c.inner_land_count or 0 for c in self.chapters.values()), 20)
        self.assertEqual(sum(t.bonus.get("城外领地上限", 0) for c in self.chapters.values() for t in c.tasks), 42)

    def test_mcp_returns_full_chapter_and_flags(self):
        result = self.handler.call_tool("answer_rule_question", {"question": "第十四章军营20级需要多少资源？",
                                                                 "domain": "chapter"})["structuredContent"]
        self.assertEqual(result["evidence"][0]["source_ref"], SOURCE + "/chapter-14")
        for text in ["内城7级地+2块", "城外领地上限+5", "木材1579000、铁矿1579000、石料1976000",
                     "木材2319500、铁矿2319500、石料2937000", "5开", "待核", "在研究所中解锁资源地"]:
            self.assertIn(text, result["answer"])
        self.assertIn("精训营", self.service.lookup_topic("第15章").answer)
        self.assertIn("第18至20章未列", self.service.lookup_topic("问鼎赛季章节表").answer)
        self.assertIn("5134000", self.service.answer_rule_question("军营15级到20级需要多少资源").answer)
        self.assertIn("第八章", self.service.answer_rule_question("第8章军演通关第1章第6关").answer)

    def test_off_scope_does_not_substitute_another_chapter(self):
        for question in ["第十八章", "问鼎赛季第19章", "第20章奖励", "S1第14章任务", "S2第八章"]:
            with self.subTest(question=question):
                self.assertFalse(self.service.lookup_topic(question).evidence)
                self.assertFalse(self.service.answer_rule_question(question).evidence)
                self.assertFalse(self.retriever.retrieve(question))
        self.assertEqual(self.service.lookup_topic("第十章过章顺序").evidence[0].entry_id,
                         "kdocs-chapter10-upgrade-order")
        self.assertEqual(self.service.answer_rule_question("远征12章科技").evidence[0].entry_id,
                         "kdocs-expedition-tech-chapter12")
        self.assertFalse(self.service.answer_rule_question("军演第1章").evidence)
        self.assertFalse(self.service.lookup_topic("第十四章", domain="combat").evidence)

    def test_corrupt_amounts_or_orphan_corrections_rejected(self):
        for field in ("cost", "printed_cost", "reward"):
            for value in (True, -1, 1.25, 123):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    data = self.chapters[5].model_dump()
                    data["tasks"][0][field]["木材"] = value
                    ChapterProfile.model_validate(data)
        for field in ("inner_land_level", "printed_total_cost"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                ChapterProfile.model_validate(self.chapters[5].model_dump(exclude={field}))

    def test_republish_keeps_profiles_and_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(publish_entries(self.entries, root), {"mainline.yaml": 17})
            self.assertEqual(publish_entries(self.entries, root), {"mainline.yaml": 0})
            self.assertEqual(load_entries_from_file(root / BUCKET), self.entries)
