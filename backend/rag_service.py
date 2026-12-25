"""Embed, store and retrieve only the verified user's context for chat."""

import logging
import os
from hashlib import sha256
from math import isfinite

from dotenv import load_dotenv
from google import genai
from google.genai.types import EmbedContentConfig

from supabase import create_client

load_dotenv()
log = logging.getLogger(__name__)
EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
DIMENSIONS = 768


class RAGService:
    def __init__(self):
        url, service_key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY")
        key = os.getenv("GEMINI_API_KEY")
        self.supabase = create_client(url, service_key) if url and service_key else None
        self.generator = genai.Client(api_key=key) if key else None

    @property
    def enabled(self):
        return self.supabase is not None and self.generator is not None

    def _embed(self, text, task):
        response = self.generator.models.embed_content(
            model=EMBED_MODEL,
            contents=text,
            config=EmbedContentConfig(task_type=task, output_dimensionality=DIMENSIONS),
        )
        values = list(response.embeddings[0].values)
        if (
            len(values) != DIMENSIONS
            or not all(map(isfinite, values))
            or not any(values)
        ):
            raise ValueError("Invalid embedding")
        return values

    def _store(self, user_id, kind, identifier, content, day=None):
        if not self.enabled:
            return False
        try:
            # One atomic write per logical record. A failed embedding leaves the
            # previous version in place. No medication names in conflict keys.
            row = dict(
                user_id=user_id,
                chunk_type=kind,
                chunk_key=identifier,
                chunk_date=day,
                content=content,
                embedding=self._embed(content, "RETRIEVAL_DOCUMENT"),
            )
            self.supabase.table("health_embeddings").upsert(
                row, on_conflict="user_id,chunk_type,chunk_key"
            ).execute()
            return True
        except Exception:
            log.warning("Could not index %s", kind)
            return False

    @staticmethod
    def document(title, fields):
        return "\n".join(
            [title]
            + [
                f"{key.replace('_', ' ')} = {value}"
                for key, value in fields.items()
                if key != "user_id" and value is not None and value != ""
            ]
        )

    def store_daily_log(self, user_id, log, scores):
        day = log["date"]
        content = self.document("Daily check-in", log | scores)
        return self._store(user_id, "daily_log", day, content, day)

    def store_recommendations(self, user_id, baseline_score, recommendations, date):
        lines = [
            f"Simulated scenarios for {date}. Baseline forecast {baseline_score:.2f}.",
            "These are hypothetical model responses. No causal effect is established.",
        ]
        for rec in recommendations:
            lines.append(
                f"{rec['feature']} from {rec['current_value']} to {rec['target_value']} "
                f"changed the forecast by {rec['delta']:+.2f} points."
            )
        if not recommendations:
            lines.append("No positive change in the tested scenarios.")
        return self._store(user_id, "recommendation", date, "\n".join(lines), date)

    def store_medication(self, user_id, medication):
        key = sha256(medication["name"].casefold().strip().encode()).hexdigest()
        return self._store(
            user_id,
            "medication",
            key,
            self.document("User-entered medication", medication),
        )

    def store_profile(self, user_id, profile):
        return self._store(
            user_id, "profile", "profile", self.document("User profile", profile)
        )

    def retrieve(self, user_id, query, top_k=5):
        if not self.enabled:
            return []
        try:
            result = self.supabase.rpc(
                "match_health_embeddings",
                {
                    "query_embedding": self._embed(query, "RETRIEVAL_QUERY"),
                    "match_user_id": user_id,
                    "match_count": min(10, max(1, top_k)),
                },
            ).execute()
            # Refuse a mixed response even if the database is misconfigured.
            if any(row["user_id"] != user_id for row in result.data):
                raise ValueError("Unexpected context owner")
            return [
                {k: row[k] for k in ("chunk_type", "chunk_date", "content")}
                for row in result.data[:top_k]
            ]
        except Exception:
            log.warning("Context retrieval failed")
            return []


rag = RAGService()
