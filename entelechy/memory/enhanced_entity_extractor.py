"""Enhanced entity extraction with Chinese support and LLM fallback.

Improves upon the regex-based GraphMemory extraction with:
- Chinese entity patterns (人名/机构/地名/术语)
- Domain-specific terminology detection
- LLM-based extraction fallback for complex cases
- Confidence calibration and deduplication
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class ExtractedEntity:
    """An extracted entity with provenance."""
    name: str
    type: str  # person, organization, location, concept, regulation, technology, product
    confidence: float
    start: int = -1        # Character offset in source text
    end: int = -1
    source: str = "regex"  # regex, llm, dictionary

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "confidence": self.confidence,
            "start": self.start,
            "end": self.end,
            "source": self.source,
        }


class EnhancedEntityExtractor:
    """Multi-strategy entity extraction with Chinese support.

    Strategies (in order of priority):
    1. Regex patterns (fast, no LLM cost)
    2. Dictionary lookup (domain terms)
    3. LLM extraction (slow, high quality)

    Usage:
        extractor = EnhancedEntityExtractor()
        entities = extractor.extract("张三在阿里巴巴工作了三年")
        # → [ExtractedEntity(name="张三", type="person"), ExtractedEntity(name="阿里巴巴", type="organization")]
    """

    # ── Chinese Patterns ─────────────────────────────────────

    # Chinese person names: 2-3 character surnames + given names
    CN_PERSON_SURNAMES = (
        "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
        "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐"
        "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
        "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁"
        "杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
        "虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚程"
        "嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗"
        "山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶"
        "郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴郁胥能苍双闻莘党翟谭贡"
        "劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充"
        "慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳"
        "沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相"
    )

    CN_PERSON_PATTERN = re.compile(
        rf"[{CN_PERSON_SURNAMES}][\u4e00-\u9fff]{{1,2}}"
    )

    # Trailing particles that indicate the match was too greedy
    CN_PARTICLES = set("在的了吗了呢着过是把被给让叫为与而但就还又很也都还没会能要想可应该已正将又于从向到跟比")

    CN_ORG_SUFFIXES = (
        "公司|集团|银行|大学|研究院|研究所|医院|部门|委员会|局|厅|处|院|中心|基金会|协会|联盟"
    )
    CN_ORG_PATTERN = re.compile(
        rf"([\u4e00-\u9fff]{{2,8}}(?:{CN_ORG_SUFFIXES}))"
    )

    CN_LOCATION_PATTERN = re.compile(
        r"(?:在|去|到|来自|位于)([\u4e00-\u9fff]{2,6}(?:省|市|区|县|镇|村|路|街|道|州|盟|旗|自治))"
    )
    CN_LOCATION_STANDALONE = re.compile(
        r"([\u4e00-\u9fff]{2,4}(?:省|市|区|县|镇|州|盟|旗))"
    )

    CN_TECHNOLOGY_PATTERN = re.compile(
        r"([\u4e00-\u9fff]*(?:模型|算法|框架|架构|协议|标准|引擎|平台|系统|网络|数据库|中间件))"
    )
    CN_PRODUCT_PATTERN = re.compile(
        r"([\u4e00-\u9fff]*(?:Pro|Max|Ultra|Lite|Mini|Plus|Enterprise|Studio)[\u4e00-\u9fff]*)",
        re.IGNORECASE,
    )

    # ── English Patterns (enhanced from base) ────────────────

    EN_PERSON_PATTERN = re.compile(
        r"(?:Mr\.|Ms\.|Mrs\.|Dr\.|Professor|Prof\.)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)"
    )
    EN_ORG_PATTERN = re.compile(
        r"([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)*\s+(?:Inc\.|Ltd\.|Corp\.|Company|Organization|Group|University|Institute|Lab|Foundation))"
    )
    EN_LOCATION_PATTERN = re.compile(
        r"(?:in\s+|at\s+|from\s+)([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)"
    )
    EN_TECHNOLOGY_PATTERN = re.compile(
        r"\b(PyTorch|TensorFlow|Keras|React|Vue|Angular|Docker|Kubernetes|"
        r"PostgreSQL|MySQL|MongoDB|Redis|Elasticsearch|Kafka|RabbitMQ|"
        r"GPT-4|Claude|Gemini|LLaMA|Mistral|DeepSeek|Qwen|"
        r"FastAPI|Flask|Django|Spring|Express|Next\.js)\b"
    )

    # ── Dictionary ────────────────────────────────────────────

    DEFAULT_DICTIONARY: dict[str, tuple[str, float]] = {
        # Organizations
        "阿里巴巴": ("organization", 0.9),
        "腾讯": ("organization", 0.9),
        "百度": ("organization", 0.9),
        "字节跳动": ("organization", 0.9),
        "华为": ("organization", 0.9),
        "小米": ("organization", 0.85),
        "京东": ("organization", 0.85),
        "美团": ("organization", 0.85),
        "OpenAI": ("organization", 0.95),
        "Google": ("organization", 0.95),
        "Microsoft": ("organization", 0.95),
        "Amazon": ("organization", 0.9),
        "Apple": ("organization", 0.9),
        "Meta": ("organization", 0.9),
        # Technologies
        "深度学习": ("technology", 0.85),
        "机器学习": ("technology", 0.85),
        "自然语言处理": ("technology", 0.85),
        "计算机视觉": ("technology", 0.85),
        "大语言模型": ("technology", 0.9),
        "强化学习": ("technology", 0.85),
        "联邦学习": ("technology", 0.8),
        "知识图谱": ("technology", 0.8),
        "RAG": ("technology", 0.85),
        "LangChain": ("technology", 0.8),
    }

    def __init__(
        self,
        custom_dictionary: dict[str, tuple[str, float]] | None = None,
        use_llm: bool = False,
        llm_adapter: Any = None,
    ) -> None:
        self._dictionary = dict(self.DEFAULT_DICTIONARY)
        if custom_dictionary:
            self._dictionary.update(custom_dictionary)
        self._use_llm = use_llm
        self._llm = llm_adapter

    def extract(self, text: str) -> list[ExtractedEntity]:
        """Extract entities from text using all strategies.

        Returns deduplicated, confidence-sorted entities.
        """
        all_entities: list[ExtractedEntity] = []

        # Strategy 1: Dictionary lookup
        dict_entities = self._extract_dictionary(text)
        all_entities.extend(dict_entities)

        # Strategy 2: Regex patterns
        regex_entities = self._extract_regex(text)
        all_entities.extend(regex_entities)

        # Deduplicate: same name+type → keep highest confidence
        seen: dict[str, ExtractedEntity] = {}
        for entity in all_entities:
            key = f"{entity.name}|{entity.type}"
            if key not in seen or entity.confidence > seen[key].confidence:
                seen[key] = entity

        # Sort by confidence descending
        result = sorted(seen.values(), key=lambda e: e.confidence, reverse=True)
        return result

    async def extract_with_llm(self, text: str) -> list[ExtractedEntity]:
        """Extract entities using regex first, then LLM for uncertain text.

        LLM is only used if:
        - use_llm=True
        - Regex extraction found < 2 entities
        - Text length > 50 chars (worth the cost)
        """
        # First try regex
        entities = self.extract(text)

        if (not self._use_llm or self._llm is None
                or len(entities) >= 2 or len(text) < 50):
            return entities

        # LLM fallback
        try:
            llm_entities = await self._extract_llm(text)
            # Merge with regex results (LLM results override on conflict)
            seen = {f"{e.name}|{e.type}": e for e in entities}
            for e in llm_entities:
                key = f"{e.name}|{e.type}"
                e.source = "llm"
                seen[key] = e  # LLM overrides
            return sorted(seen.values(), key=lambda e: e.confidence, reverse=True)
        except Exception as exc:
            logger.warning("LLM entity extraction failed: %s", exc)
            return entities

    def _extract_dictionary(self, text: str) -> list[ExtractedEntity]:
        """Extract entities by dictionary lookup."""
        entities = []
        for term, (etype, confidence) in self._dictionary.items():
            start = text.find(term)
            while start != -1:
                entities.append(ExtractedEntity(
                    name=term,
                    type=etype,
                    confidence=confidence,
                    start=start,
                    end=start + len(term),
                    source="dictionary",
                ))
                start = text.find(term, start + 1)
        return entities

    def _extract_regex(self, text: str) -> list[ExtractedEntity]:
        """Extract entities using regex patterns."""
        entities: list[ExtractedEntity] = []

        # Chinese entities
        for m in self.CN_PERSON_PATTERN.finditer(text):
            name = m.group()
            # Trim trailing particles (e.g. "张三在" → "张三")
            while len(name) > 2 and name[-1] in self.CN_PARTICLES:
                name = name[:-1]
            if len(name) >= 2:
                entities.append(ExtractedEntity(
                    name=name, type="person", confidence=0.6,
                    start=m.start(), end=m.start() + len(name), source="regex",
                ))

        for m in self.CN_ORG_PATTERN.finditer(text):
            entities.append(ExtractedEntity(
                name=m.group(1), type="organization", confidence=0.75,
                start=m.start(1), end=m.end(1), source="regex",
            ))

        for m in self.CN_LOCATION_PATTERN.finditer(text):
            entities.append(ExtractedEntity(
                name=m.group(1), type="location", confidence=0.7,
                start=m.start(1), end=m.end(1), source="regex",
            ))

        for m in self.CN_LOCATION_STANDALONE.finditer(text):
            name = m.group(1)
            if name not in {e.name for e in entities}:
                entities.append(ExtractedEntity(
                    name=name, type="location", confidence=0.6,
                    start=m.start(1), end=m.end(1), source="regex",
                ))

        for m in self.CN_TECHNOLOGY_PATTERN.finditer(text):
            entities.append(ExtractedEntity(
                name=m.group(1), type="technology", confidence=0.7,
                start=m.start(1), end=m.end(1), source="regex",
            ))

        # English entities
        for m in self.EN_PERSON_PATTERN.finditer(text):
            entities.append(ExtractedEntity(
                name=m.group(1), type="person", confidence=0.7,
                start=m.start(1), end=m.end(1), source="regex",
            ))

        for m in self.EN_ORG_PATTERN.finditer(text):
            entities.append(ExtractedEntity(
                name=m.group(1), type="organization", confidence=0.7,
                start=m.start(1), end=m.end(1), source="regex",
            ))

        for m in self.EN_LOCATION_PATTERN.finditer(text):
            name = m.group(1)
            # Filter common false positives
            if name not in {"The", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"}:
                entities.append(ExtractedEntity(
                    name=name, type="location", confidence=0.5,
                    start=m.start(1), end=m.end(1), source="regex",
                ))

        for m in self.EN_TECHNOLOGY_PATTERN.finditer(text):
            entities.append(ExtractedEntity(
                name=m.group(1), type="technology", confidence=0.9,
                start=m.start(1), end=m.end(1), source="regex",
            ))

        return entities

    async def _extract_llm(self, text: str) -> list[ExtractedEntity]:
        """Extract entities using LLM (slow, high quality)."""
        if self._llm is None:
            return []

        from entelechy.models.llm_adapter import Message
        prompt = f"""Extract named entities from the following text. Return a JSON array of objects with keys:
- "name": entity name (preserve original language)
- "type": one of person, organization, location, technology, product, regulation, concept
- "confidence": 0.0-1.0

Text:
{text[:2000]}

Return only the JSON array:"""

        messages = [Message(role="user", content=prompt)]
        response = await self._llm.chat_async(messages)
        content = response.content or ""

        try:
            start = content.find("[")
            end = content.rfind("]") + 1
            if start >= 0 and end > start:
                data = json.loads(content[start:end])
                entities = []
                for item in data:
                    if isinstance(item, dict) and "name" in item:
                        entities.append(ExtractedEntity(
                            name=item["name"],
                            type=item.get("type", "concept"),
                            confidence=float(item.get("confidence", 0.5)),
                            source="llm",
                        ))
                return entities
        except (json.JSONDecodeError, ValueError):
            pass
        return []
