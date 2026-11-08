"""Adapter Elasticsearch (REST via `requests`, sem SDK para manter a PoC enxuta)."""
import json
from typing import Optional

import requests

from .. import config
from .base import SearchBackend, SearchQuery

INDEX_DEFINITION = {
    "settings": {
        "number_of_shards": 1,
        "number_of_replicas": 0,          # PoC single-node; em produção >= 1 réplica
        "refresh_interval": "1s",         # near real-time: origem da consistência eventual de leitura
        "analysis": {
            "filter": {
                "pt_stop": {"type": "stop", "stopwords": "_portuguese_"},
                "pt_stem": {"type": "stemmer", "language": "light_portuguese"},
            },
            "analyzer": {
                "pt_folded": {"tokenizer": "standard", "filter": ["lowercase", "asciifolding", "pt_stop", "pt_stem"]},
                "folded": {"tokenizer": "standard", "filter": ["lowercase", "asciifolding"]},
            },
            "normalizer": {"kw_folded": {"type": "custom", "filter": ["lowercase", "asciifolding"]}},
        },
    },
    "mappings": {
        "dynamic": "strict",
        "properties": {
            "id": {"type": "long"},
            "title": {
                "type": "text", "analyzer": "pt_folded",
                "fields": {
                    "raw": {"type": "keyword"},
                    "sayt": {"type": "search_as_you_type", "analyzer": "folded"},
                },
            },
            "content": {"type": "text", "analyzer": "pt_folded"},
            "correspondent": {"type": "keyword", "normalizer": "kw_folded",
                              "fields": {"text": {"type": "text", "analyzer": "pt_folded"}}},
            "document_type": {"type": "keyword", "normalizer": "kw_folded"},
            "tags": {"type": "keyword", "normalizer": "kw_folded",
                     "fields": {"text": {"type": "text", "analyzer": "pt_folded"}}},
            "created": {"type": "date"},
            "owner_id": {"type": "integer"},
            "viewer_ids": {"type": "integer"},
            "version": {"type": "long"},
            "deleted": {"type": "boolean"},
            "embedding": {"type": "dense_vector", "dims": config.EMBEDDING_DIMS, "index": True,
                          "similarity": "cosine"},
        },
    },
}

SOURCE_FIELDS = ["id", "title", "correspondent", "document_type", "tags", "created", "version"]


class ElasticBackend(SearchBackend):
    name = "elasticsearch"

    def __init__(self, url: str = config.ES_URL, alias: str = config.ES_ALIAS, index: str = config.ES_INDEX):
        self.url, self.alias, self.index = url.rstrip("/"), alias, index
        self.http = requests.Session()

    # ------------------------------------------------------------------ infra
    def _req(self, method, path, body=None, ndjson=None, ok=(200, 201)):
        headers = {"Content-Type": "application/x-ndjson" if ndjson else "application/json"}
        data = ndjson if ndjson is not None else (json.dumps(body) if body is not None else None)
        r = self.http.request(method, f"{self.url}{path}", data=data, headers=headers, timeout=30)
        if r.status_code not in ok:
            raise RuntimeError(f"ES {method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.text else {}

    def setup(self, reset: bool = False) -> None:
        if reset:
            self._req("DELETE", f"/{self.index}", ok=(200, 404))
        exists = self.http.head(f"{self.url}/{self.index}").status_code == 200
        if not exists:
            body = dict(INDEX_DEFINITION, aliases={self.alias: {"is_write_index": True}})
            self._req("PUT", f"/{self.index}", body)

    def refresh(self) -> None:
        self._req("POST", f"/{self.alias}/_refresh")

    # ------------------------------------------------------------------ escrita
    def upsert(self, docs: list) -> dict:
        lines = []
        for d in docs:
            # version_type=external: o ES só aceita a escrita se version > versão atual -> descarta
            # eventos duplicados/atrasados sem precisar de locks (idempotência).
            lines.append(json.dumps({"index": {"_index": self.alias, "_id": d["id"],
                                               "version": d["version"], "version_type": "external"}}))
            body = {k: d.get(k) for k in INDEX_DEFINITION["mappings"]["properties"]}
            body["deleted"] = bool(d.get("deleted", False))
            lines.append(json.dumps(body, ensure_ascii=False))
        res = self._req("POST", "/_bulk", ndjson="\n".join(lines) + "\n")
        stale = sum(1 for it in res["items"] if it["index"]["status"] == 409)
        errors = [it for it in res["items"] if it["index"]["status"] not in (200, 201, 409)]
        if errors:
            raise RuntimeError(f"Falhas no bulk: {errors[:2]}")
        return {"applied": len(docs) - stale, "stale": stale}

    def purge(self, ids: list) -> None:
        for i in ids:
            self._req("DELETE", f"/{self.alias}/_doc/{i}", ok=(200, 404))
        if ids:
            self.refresh()

    # ------------------------------------------------------------------ leitura
    @staticmethod
    def _filters(q: SearchQuery) -> list:
        f = [{"bool": {"must_not": {"term": {"deleted": True}}}}]
        if q.tags:
            f += [{"term": {"tags": t}} for t in q.tags]  # AND entre tags (semântica do Paperless)
        if q.correspondent:
            f.append({"term": {"correspondent": q.correspondent}})
        if q.document_type:
            f.append({"term": {"document_type": q.document_type}})
        if q.created_from or q.created_to:
            rng = {}
            if q.created_from:
                rng["gte"] = q.created_from
            if q.created_to:
                rng["lte"] = q.created_to
            f.append({"range": {"created": rng}})
        if q.user_id is not None:  # filtro de permissão (IAM do monólito): dono OU visualizador
            f.append({"bool": {"should": [{"term": {"owner_id": q.user_id}},
                                          {"term": {"viewer_ids": q.user_id}}],
                               "minimum_should_match": 1}})
        return f

    @staticmethod
    def _hit(h):
        s = h["_source"]
        hl = h.get("highlight", {})
        return {**{k: s.get(k) for k in SOURCE_FIELDS}, "score": round(h["_score"] or 0, 4),
                "highlight": " … ".join(hl.get("content", []) or hl.get("title", [])) or None}

    def fulltext(self, query: SearchQuery, limit: int, offset: int) -> tuple:
        if query.q:
            must = {"multi_match": {
                "query": query.q,
                "fields": ["title^3", "content", "correspondent.text^2", "tags.text^2"],
                "fuzziness": "AUTO",            # tolera erros de digitação / OCR
                "minimum_should_match": "75%",
            }}
        else:
            must = {"match_all": {}}
        body = {
            "from": offset, "size": limit, "track_total_hits": True,
            "_source": SOURCE_FIELDS,
            "query": {"bool": {"must": must, "filter": self._filters(query)}},
            "highlight": {"fields": {"content": {"fragment_size": 120, "number_of_fragments": 1},
                                     "title": {}},
                          # highlight sem fuzziness: destacar todas as expansões fuzzy custava ~10x
                          # a latência da consulta (medido na PoC: ~280 ms -> ~25 ms)
                          "highlight_query": {"multi_match": {"query": query.q or "*",
                                                              "fields": ["title", "content"]}},
                          "pre_tags": ["<em>"], "post_tags": ["</em>"]},
        }
        if not query.q:
            body["sort"] = [{"created": "desc"}]
        res = self._req("POST", f"/{self.alias}/_search", body)
        return res["hits"]["total"]["value"], [self._hit(h) for h in res["hits"]["hits"]]

    def semantic(self, query: SearchQuery, vector: list, k: int) -> list:
        body = {
            "size": k, "_source": SOURCE_FIELDS,
            "knn": {"field": "embedding", "query_vector": vector, "k": k,
                    "num_candidates": max(100, k * 2), "filter": self._filters(query)},
        }
        res = self._req("POST", f"/{self.alias}/_search", body)
        return [self._hit(h) for h in res["hits"]["hits"]]

    def suggest(self, prefix: str, user_id: Optional[int], limit: int) -> list:
        body = {
            "size": limit, "_source": ["id", "title"],
            "query": {"bool": {
                "should": [
                    {"multi_match": {"query": prefix, "type": "bool_prefix", "boost": 2.0,
                                     "fields": ["title.sayt", "title.sayt._2gram", "title.sayt._3gram"]}},
                    {"match": {"title": {"query": prefix, "fuzziness": "AUTO"}}},
                ],
                "minimum_should_match": 1,
                "filter": self._filters(SearchQuery(user_id=user_id)),
            }},
            "collapse": {"field": "title.raw"},  # sem sugestões duplicadas
        }
        res = self._req("POST", f"/{self.alias}/_search", body)
        return [{"text": h["_source"]["title"], "document_id": h["_source"]["id"],
                 "score": round(h["_score"], 4)} for h in res["hits"]["hits"]]

    def versions(self) -> dict:
        res = self._req("POST", f"/{self.alias}/_search",
                        {"size": 10000, "_source": ["version", "deleted"], "query": {"match_all": {}}})
        return {int(h["_id"]): (h["_source"]["version"], h["_source"].get("deleted", False))
                for h in res["hits"]["hits"]}

    def get(self, doc_id: int) -> Optional[dict]:
        r = self.http.get(f"{self.url}/{self.alias}/_doc/{doc_id}")
        if r.status_code == 404:
            return None
        src = r.json()["_source"]
        src.pop("embedding", None)
        return src

