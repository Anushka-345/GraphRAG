import hashlib
import json
import re
from pathlib import PurePath

from financial_graphrag.config import Settings
from financial_graphrag.ingestion.parsers import (
    DocumentParseError,
    parse_document,
)
from financial_graphrag.models import (
    DocumentChunk,
    ExtractedEntity,
    FinancialFact,
    IngestResponse,
    ParsedSegment,
)
from financial_graphrag.storage.neo4j import Neo4jStore


class IngestionService:
    def __init__(self, settings: Settings, store: Neo4jStore, llm_client):
        self.settings = settings
        self.store = store
        self.llm_client = llm_client

    def ingest(self, filename: str, content: bytes, owner_id: str) -> IngestResponse:
        safe_name = PurePath(filename.replace("\\", "/")).name
        if not safe_name or safe_name in {".", ".."}:
            raise DocumentParseError("A valid filename is required.")
        if len(content) > self.settings.max_upload_bytes:
            raise DocumentParseError(
                f"Upload exceeds the configured {self.settings.max_upload_mb} MiB limit."
            )
        content_hash = hashlib.sha256(content).hexdigest()
        document_id = hashlib.sha256(f"{owner_id}:{content_hash}".encode("utf-8")).hexdigest()
        media_type, segments = parse_document(
            safe_name,
            content,
            document_id,
            self.settings.max_pdf_pages,
            self.settings.max_table_rows,
        )
        chunks = [
            chunk
            for segment in segments
            for chunk in self._chunks_for_segment(segment, safe_name, document_id)
        ]
        if not chunks:
            raise DocumentParseError("The document did not contain any indexable content.")

        if self.settings.llm_configured:
            vectors = self.llm_client.embed_texts([chunk.text for chunk in chunks])
            if len(vectors) != len(chunks):
                raise RuntimeError("Embedding provider returned an unexpected number of vectors.")
            for chunk, vector in zip(chunks, vectors, strict=True):
                if len(vector) != self.settings.vector_dimensions:
                    raise RuntimeError(
                        "Embedding dimension does not match VECTOR_DIMENSIONS; "
                        "use a compatible model or rebuild the Neo4j vector index."
                    )
                chunk.embedding = vector

        self.store.insert_document(
            document_id=document_id,
            owner_id=owner_id,
            source_name=safe_name,
            media_type=media_type,
            chunks=chunks,
        )
        facts = {fact.id: fact for chunk in chunks for fact in chunk.facts}
        entities = {entity.key: entity for chunk in chunks for entity in chunk.entities}
        return IngestResponse(
            document_id=document_id,
            source_name=safe_name,
            chunks_created=len(chunks),
            facts_extracted=len(facts),
            entities_extracted=len(entities),
            embedding_mode="enabled" if self.settings.llm_configured else "disabled",
        )

    def _chunks_for_segment(
        self, segment: ParsedSegment, source_name: str, document_id: str
    ) -> list[DocumentChunk]:
        texts = self._split_text(segment.text)
        facts = self._facts_from_segment(segment, source_name, document_id)
        entities = self._entities_from_segment(segment, facts)
        chunks: list[DocumentChunk] = []
        for index, text in enumerate(texts):
            stable = (
                f"{document_id}:{segment.page_number}:{segment.sheet_name}:"
                f"{segment.row_number}:{index}:{text}"
            )
            chunks.append(
                DocumentChunk(
                    id=hashlib.sha256(stable.encode("utf-8")).hexdigest(),
                    document_id=document_id,
                    text=text,
                    source_name=source_name,
                    page_number=segment.page_number,
                    sheet_name=segment.sheet_name,
                    row_number=segment.row_number,
                    facts=facts,
                    entities=entities,
                )
            )
        return chunks

    def _split_text(self, text: str) -> list[str]:
        size = self.settings.chunk_size
        overlap = self.settings.chunk_overlap
        result = []
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            excerpt = text[start:end].strip()
            if excerpt:
                result.append(excerpt)
            if end == len(text):
                break
            start = end - overlap
        return result

    @staticmethod
    def _facts_from_segment(
        segment: ParsedSegment, source_name: str, document_id: str
    ) -> list[FinancialFact]:
        raw = segment.table_values.get("__facts_json__")
        if not raw:
            return []
        parsed = json.loads(raw)
        result = []
        for item in parsed:
            item["source_name"] = source_name
            item["document_id"] = document_id
            result.append(FinancialFact.model_validate(item))
        return result

    @staticmethod
    def _entities_from_segment(
        segment: ParsedSegment, facts: list[FinancialFact]
    ) -> list[ExtractedEntity]:
        entities: dict[str, ExtractedEntity] = {}
        values = {key.lower(): value.strip() for key, value in segment.table_values.items()}
        values = {
            re.sub(r"[^a-z0-9]+", "_", key).strip("_"): value for key, value in values.items()
        }
        for key in ("ticker", "symbol"):
            name = values.get(key, "").upper()
            if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", name):
                entity = ExtractedEntity(
                    key=f"ticker:{name.lower()}", name=name, entity_type="ticker"
                )
                entities[entity.key] = entity
        company = next(
            (values[key] for key in ("company", "company_name", "issuer") if values.get(key)),
            None,
        )
        if company:
            slug = re.sub(r"[^a-z0-9._-]+", "-", company[:120].lower()).strip("-")[:100]
            if slug and re.fullmatch(r"[a-z0-9._-]{1,100}", slug):
                entity = ExtractedEntity(
                    key=f"company:{slug}", name=company[:120], entity_type="company"
                )
                entities[entity.key] = entity
        for fact in facts:
            metric = fact.metric.lower()
            entity = ExtractedEntity(key=f"metric:{metric}", name=fact.metric, entity_type="metric")
            entities[entity.key] = entity
            if fact.period:
                slug = re.sub(r"[^a-z0-9._-]+", "-", fact.period.lower()).strip("-")
                if slug and re.fullmatch(r"[a-z0-9._-]{1,100}", slug):
                    entity = ExtractedEntity(
                        key=f"date:{slug}", name=fact.period, entity_type="date"
                    )
                    entities[entity.key] = entity
        return list(entities.values())
