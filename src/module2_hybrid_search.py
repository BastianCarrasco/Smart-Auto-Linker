"""
Módulo 2 – Motor de Búsqueda Híbrida (ChromaDB + BM25)
=======================================================
Implementa la búsqueda combinada vectorial (ChromaDB/sentence-transformers)
y léxica (BM25 via rank-bm25) sobre el corpus de objetos BIM y artículos normativos.

Fórmula de scoring:
  score(doc, query) = alpha * sim_vectorial(doc, query) + (1 - alpha) * bm25_norm(doc, query)

donde alpha ∈ [0,1] se calibra en config.HYBRID_ALPHA (default: 0.6).

El motor delega la búsqueda vectorial a ChromaStore y construye el índice BM25
en memoria sobre los mismos documentos.
"""

import logging
import os
import sys
from typing import Any

import numpy as np
from rank_bm25 import BM25Okapi

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from chroma_store import ChromaStore, bim_to_text, normativa_to_text

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers de texto (reexportados para compatibilidad con pipeline.py)
# ---------------------------------------------------------------------------

# bim_to_text y normativa_to_text están definidos en chroma_store.py
# y se reexportan aquí para que pipeline.py pueda importarlos desde este módulo.
__all__ = ["HybridSearchEngine", "bim_to_text", "normativa_to_text"]


# ---------------------------------------------------------------------------
# Motor de Búsqueda Híbrida
# ---------------------------------------------------------------------------

class HybridSearchEngine:
    """
    Motor de búsqueda híbrida que combina ChromaDB (búsqueda vectorial)
    con BM25 (búsqueda léxica) para mejorar la precisión y el recall.

    Mantiene índices BM25 en memoria sincronizados con la colección ChromaDB.
    El parámetro alpha controla el balance entre los dos componentes:
      alpha=1.0 → solo vectorial
      alpha=0.0 → solo BM25
      alpha=0.6 → balance recomendado (default)
    """

    def __init__(
        self,
        chroma_store: ChromaStore | None = None,
        alpha: float = config.HYBRID_ALPHA,
        top_k: int = config.HYBRID_TOP_K,
        theta: float = config.HYBRID_THETA,
    ) -> None:
        """
        Args:
            chroma_store: instancia de ChromaStore; si None, se crea una nueva.
            alpha:        peso del componente vectorial en la fusión de scores.
            top_k:        número de candidatos iniciales de ChromaDB.
            theta:        umbral mínimo de score final para incluir un resultado.
        """
        self._chroma = chroma_store if chroma_store is not None else ChromaStore()
        self.alpha   = alpha
        self.top_k   = top_k
        self.theta   = theta

        # Índices BM25 en memoria (reconstruidos al indexar)
        self._bim_docs:   list[dict] = []
        self._bim_texts:  list[str]  = []
        self._bim_bm25:   BM25Okapi | None = None

        self._norm_docs:  list[dict] = []
        self._norm_texts: list[str]  = []
        self._norm_bm25:  BM25Okapi | None = None

    # ------------------------------------------------------------------
    # Indexación
    # ------------------------------------------------------------------

    def index_bim(self, bim_objects: list[dict]) -> None:
        """
        Indexa objetos BIM en ChromaDB y construye el índice BM25 en memoria.

        Args:
            bim_objects: lista de objetos BIM con global_id, ifc_class, piso, propiedades.
        """
        if not bim_objects:
            log.warning("index_bim: lista vacía.")
            return

        log.info(f"HybridSearchEngine: indexando {len(bim_objects)} objetos BIM...")
        self._chroma.index_bim(bim_objects)

        self._bim_docs  = bim_objects
        self._bim_texts = [bim_to_text(obj) for obj in bim_objects]
        tokenized       = [t.lower().split() for t in self._bim_texts]
        self._bim_bm25  = BM25Okapi(tokenized)
        log.info("Índice BM25 BIM construido.")

    def index_normativa(self, articulos: list[dict]) -> None:
        """
        Indexa artículos normativos en ChromaDB y construye el índice BM25 en memoria.

        Args:
            articulos: lista de artículos con id_articulo, tipo_elemento, texto.
        """
        if not articulos:
            log.warning("index_normativa: lista vacía.")
            return

        log.info(f"HybridSearchEngine: indexando {len(articulos)} artículos normativos...")
        self._chroma.index_normativa(articulos)

        self._norm_docs  = articulos
        self._norm_texts = [normativa_to_text(art) for art in articulos]
        tokenized        = [t.lower().split() for t in self._norm_texts]
        self._norm_bm25  = BM25Okapi(tokenized)
        log.info("Índice BM25 Normativa construido.")

    # ------------------------------------------------------------------
    # Búsqueda
    # ------------------------------------------------------------------

    def search_normativa_for_bim(
        self,
        bim_obj: dict,
        top_k: int | None = None,
        alpha: float | None = None,
        theta: float | None = None,
    ) -> list[dict]:
        """
        Dado un objeto BIM, busca los artículos normativos más relevantes
        usando la búsqueda híbrida (vector + BM25).

        Este es el método core del Smart Auto-Linker.

        Args:
            bim_obj: objeto BIM con global_id, ifc_class, propiedades.
            top_k:   número de candidatos (override de self.top_k).
            alpha:   peso vectorial (override de self.alpha).
            theta:   umbral mínimo (override de self.theta).

        Returns:
            Lista de dicts [{doc, score, rank}] ordenada por score desc.
        """
        query = bim_to_text(bim_obj)
        return self.search_normativa(query, top_k=top_k, alpha=alpha, theta=theta)

    def search_normativa(
        self,
        query: str,
        top_k: int | None = None,
        alpha: float | None = None,
        theta: float | None = None,
    ) -> list[dict]:
        """
        Búsqueda libre en el corpus normativo con fusión híbrida.

        Args:
            query: texto de consulta en lenguaje natural.
            top_k: número de candidatos ChromaDB (None → self.top_k).
            alpha: peso vectorial (None → self.alpha).
            theta: umbral mínimo (None → self.theta).

        Returns:
            Lista de dicts [{doc, score, rank}] ordenada por score desc.
        """
        k = top_k if top_k is not None else self.top_k
        a = alpha  if alpha  is not None else self.alpha
        t = theta  if theta  is not None else self.theta

        if not self._norm_docs:
            log.warning("search_normativa: índice normativa vacío. Llama a index_normativa() primero.")
            return []

        return self._hybrid_search(
            query         = query,
            chroma_search = lambda q, n: self._chroma.search_normativa(q, top_k=n),
            bm25_index    = self._norm_bm25,
            all_docs      = self._norm_docs,
            id_field      = "id_articulo",
            k             = k,
            alpha         = a,
            theta         = t,
        )

    def search_bim(
        self,
        query: str,
        top_k: int | None = None,
        alpha: float | None = None,
        theta: float | None = None,
    ) -> list[dict]:
        """
        Búsqueda libre en el corpus de objetos BIM con fusión híbrida.

        Returns:
            Lista de dicts [{doc, score, rank}] ordenada por score desc.
        """
        k = top_k if top_k is not None else self.top_k
        a = alpha  if alpha  is not None else self.alpha
        t = theta  if theta  is not None else self.theta

        if not self._bim_docs:
            log.warning("search_bim: índice BIM vacío. Llama a index_bim() primero.")
            return []

        return self._hybrid_search(
            query         = query,
            chroma_search = lambda q, n: self._chroma.search_bim(q, top_k=n),
            bm25_index    = self._bim_bm25,
            all_docs      = self._bim_docs,
            id_field      = "global_id",
            k             = k,
            alpha         = a,
            theta         = t,
        )

    # ------------------------------------------------------------------
    # Fusión híbrida interna
    # ------------------------------------------------------------------

    def _hybrid_search(
        self,
        query: str,
        chroma_search,
        bm25_index: BM25Okapi | None,
        all_docs: list[dict],
        id_field: str,
        k: int,
        alpha: float,
        theta: float,
    ) -> list[dict]:
        """
        Implementa la fusión híbrida sobre un corpus genérico.

        1. Obtiene candidatos vectoriales de ChromaDB con sus scores.
        2. Calcula scores BM25 normalizados sobre el corpus completo.
        3. Fusiona: score_final = alpha * vec_score + (1 - alpha) * bm25_norm.
        4. Filtra por theta y ordena por score descendente.
        """
        # Componente vectorial (ChromaDB)
        vec_results = chroma_search(query, k)
        vec_scores: dict[str, float] = {r["id"]: r["score"] for r in vec_results}

        # Componente léxico BM25
        bm25_scores_raw = np.zeros(len(all_docs))
        if bm25_index is not None:
            bm25_scores_raw = bm25_index.get_scores(query.lower().split())
        bm25_max = float(bm25_scores_raw.max()) if bm25_scores_raw.max() > 0 else 1.0
        bm25_norm = bm25_scores_raw / bm25_max

        # Construir índice id → posición para buscar BM25 por ID
        id_to_idx: dict[str, int] = {
            doc[id_field]: i for i, doc in enumerate(all_docs)
        }

        # Fusión sobre candidatos vectoriales
        candidates = []
        for doc_id, vec_score in vec_scores.items():
            idx = id_to_idx.get(doc_id)
            if idx is None:
                continue
            bm25_score = float(bm25_norm[idx])
            hybrid     = alpha * vec_score + (1.0 - alpha) * bm25_score
            if hybrid >= theta:
                candidates.append({
                    "doc":   all_docs[idx],
                    "score": round(hybrid, 4),
                })

        candidates.sort(key=lambda x: x["score"], reverse=True)
        for rank, c in enumerate(candidates, 1):
            c["rank"] = rank

        return candidates

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def stats(self) -> dict:
        """Devuelve estadísticas de los índices."""
        chroma_stats = self._chroma.collection_stats()
        return {
            "bim_docs_in_memory":     len(self._bim_docs),
            "norm_docs_in_memory":    len(self._norm_docs),
            "bim_docs_in_chroma":     chroma_stats.get("bim_count", 0),
            "norm_docs_in_chroma":    chroma_stats.get("normativa_count", 0),
            "alpha": self.alpha,
            "theta": self.theta,
            "top_k": self.top_k,
        }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    engine = HybridSearchEngine()

    sample_bim = [
        {"global_id": "A1B2C3", "ifc_class": "IfcWall", "nombre": "Muro exterior",
         "piso": "Piso 1", "propiedades": {"material": "hormigon armado", "grosor": 0.20}},
        {"global_id": "D4E5F6", "ifc_class": "IfcSlab", "nombre": "Losa entretecho",
         "piso": "Piso 1", "propiedades": {"material": "hormigon armado", "grosor": 0.12}},
    ]
    sample_norm = [
        {"id_articulo": "D49-Art5.1", "tipo_elemento": "IfcWall",
         "parametro_regulado": "grosor_minimo", "fuente": "Decreto_49",
         "texto": "Los muros de hormigón armado deben tener grosor mínimo de 0.15m."},
        {"id_articulo": "D49-Art6.1", "tipo_elemento": "IfcSlab",
         "parametro_regulado": "espesor_minimo", "fuente": "Decreto_49",
         "texto": "Las losas de hormigón deben tener espesor mínimo de 0.12m."},
    ]

    engine.index_bim(sample_bim)
    engine.index_normativa(sample_norm)

    results = engine.search_normativa_for_bim(sample_bim[0])
    print(f"\nNormativa para: {bim_to_text(sample_bim[0])}")
    for r in results:
        print(f"  [{r['rank']}] score={r['score']} | {r['doc']['id_articulo']}: {r['doc']['texto'][:80]}")

    print(f"\nEstadísticas: {engine.stats()}")
