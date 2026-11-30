"""
ChromaStore – Wrapper para ChromaDB
=====================================
Encapsula todas las operaciones sobre ChromaDB:
  - Inicialización del cliente persistente
  - Generación de embeddings con sentence-transformers
  - Indexación de objetos BIM y artículos normativos
  - Búsqueda por similitud semántica

Colecciones:
  bim_objects         – objetos BIM con metadata ifc_class, piso
  normativa_articulos – artículos normativos con metadata fuente, tipo_elemento

Los IDs en ChromaDB son los mismos que en Neo4j (global_id / id_articulo)
para facilitar la sincronización entre las dos bases de datos.
"""

import logging
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

log = logging.getLogger(__name__)

try:
    import chromadb
    from chromadb.config import Settings
    CHROMA_AVAILABLE = True
except ImportError:
    CHROMA_AVAILABLE = False
    log.warning("chromadb no disponible. Instala con: pip install chromadb")

try:
    from sentence_transformers import SentenceTransformer
    ST_AVAILABLE = True
except ImportError:
    ST_AVAILABLE = False
    log.warning("sentence-transformers no disponible. Instala con: pip install sentence-transformers")


# ---------------------------------------------------------------------------
# Helpers de serialización
# ---------------------------------------------------------------------------

def bim_to_text(obj: dict) -> str:
    """
    Serializa un objeto BIM a texto descriptivo para embeddings y BM25.
    Formato: "{IfcClass} de material {material} con grosor {grosor}m en zona {piso} nombre: {nombre}"
    """
    props = obj.get("propiedades", {})
    material = props.get("material", "desconocido")
    grosor   = props.get("grosor", "")
    altura   = props.get("altura", "")
    area     = props.get("area", "")

    parts = [f"{obj.get('ifc_class', '')} de material {material}"]
    if grosor:
        parts.append(f"con grosor {grosor}m")
    if altura:
        parts.append(f"altura {altura}m")
    if area:
        parts.append(f"área {area}m²")
    parts.append(f"en zona {obj.get('piso', 'desconocida')}")
    if obj.get("nombre"):
        parts.append(f"nombre: {obj['nombre']}")
    return " ".join(parts)


def normativa_to_text(art: dict) -> str:
    """Serializa un artículo normativo a texto para embeddings y BM25."""
    parts = []
    if art.get("id_articulo"):
        parts.append(f"Artículo {art['id_articulo']}")
    if art.get("tipo_elemento"):
        parts.append(f"aplica a: {art['tipo_elemento']}")
    if art.get("parametro_regulado"):
        parts.append(f"regula: {art['parametro_regulado']}")
    if art.get("texto"):
        parts.append(art["texto"])
    return " ".join(parts)


# ---------------------------------------------------------------------------
# ChromaStore
# ---------------------------------------------------------------------------

class ChromaStore:
    """
    Wrapper sobre ChromaDB con sentence-transformers para embeddings.

    Uso como context manager:
        with ChromaStore() as store:
            store.index_normativa(articulos)
            results = store.search_normativa("grosor muro", top_k=5)

    O manualmente:
        store = ChromaStore()
        store.index_bim(bim_objects)
        results = store.search_bim("losa hormigón", top_k=3)
    """

    def __init__(
        self,
        persist_dir: str = config.CHROMA_PERSIST_DIR,
        model_name: str = config.EMBEDDING_MODEL,
    ) -> None:
        if not CHROMA_AVAILABLE:
            raise ImportError("chromadb no disponible. Ejecuta: pip install chromadb")
        if not ST_AVAILABLE:
            raise ImportError(
                "sentence-transformers no disponible. Ejecuta: pip install sentence-transformers"
            )

        os.makedirs(persist_dir, exist_ok=True)
        log.info(f"Inicializando ChromaDB en: {persist_dir}")
        self._client = chromadb.PersistentClient(path=persist_dir)

        log.info(f"Cargando modelo de embeddings: {model_name}")
        self._model = SentenceTransformer(model_name)

        # Obtener o crear las colecciones (se crean vacías si no existen)
        self._bim_col  = self._client.get_or_create_collection(
            name=config.CHROMA_BIM_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
        self._norm_col = self._client.get_or_create_collection(
            name=config.CHROMA_NORM_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
        log.info(
            f"Colecciones ChromaDB: "
            f"BIM={self._bim_col.count()} docs, "
            f"Normativa={self._norm_col.count()} docs"
        )

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> "ChromaStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        # ChromaDB PersistentClient no necesita cierre explícito
        pass

    # ------------------------------------------------------------------
    # Embeddings
    # ------------------------------------------------------------------

    def _embed(self, texts: list[str]) -> list[list[float]]:
        """
        Genera embeddings para una lista de textos.

        Returns:
            Lista de vectores float (dimensión EMBEDDING_DIM).
        """
        embeddings = self._model.encode(
            texts,
            show_progress_bar=len(texts) > 20,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return embeddings.tolist()

    # ------------------------------------------------------------------
    # Indexación
    # ------------------------------------------------------------------

    def index_bim(self, bim_objects: list[dict]) -> None:
        """
        Indexa objetos BIM en la colección ChromaDB.
        Realiza upsert (actualiza si el global_id ya existe).

        Args:
            bim_objects: lista de objetos BIM con global_id, ifc_class, piso, propiedades.
        """
        if not bim_objects:
            log.warning("index_bim: lista de objetos vacía.")
            return

        log.info(f"Indexando {len(bim_objects)} objetos BIM en ChromaDB...")
        texts      = [bim_to_text(obj) for obj in bim_objects]
        embeddings = self._embed(texts)
        ids        = [obj["global_id"] for obj in bim_objects]
        metadatas  = [
            {
                "ifc_class": obj.get("ifc_class", ""),
                "piso":      obj.get("piso", ""),
                "nombre":    obj.get("nombre", ""),
            }
            for obj in bim_objects
        ]

        # Upsert en lotes de 100 para evitar timeouts
        batch_size = 100
        for i in range(0, len(bim_objects), batch_size):
            self._bim_col.upsert(
                ids        = ids[i:i+batch_size],
                embeddings = embeddings[i:i+batch_size],
                documents  = texts[i:i+batch_size],
                metadatas  = metadatas[i:i+batch_size],
            )

        log.info(f"BIM indexado: {self._bim_col.count()} documentos totales en colección.")

    def index_normativa(self, articulos: list[dict]) -> None:
        """
        Indexa artículos normativos en la colección ChromaDB.
        Realiza upsert (actualiza si el id_articulo ya existe).

        Args:
            articulos: lista de artículos con id_articulo, fuente, tipo_elemento, texto.
        """
        if not articulos:
            log.warning("index_normativa: lista de artículos vacía.")
            return

        log.info(f"Indexando {len(articulos)} artículos normativos en ChromaDB...")
        texts      = [normativa_to_text(art) for art in articulos]
        embeddings = self._embed(texts)
        ids        = [art["id_articulo"] for art in articulos]
        metadatas  = [
            {
                "fuente":             art.get("fuente", ""),
                "tipo_elemento":      art.get("tipo_elemento", ""),
                "parametro_regulado": art.get("parametro_regulado", ""),
                "pagina":             str(art.get("pagina", 0)),
            }
            for art in articulos
        ]

        batch_size = 100
        for i in range(0, len(articulos), batch_size):
            self._norm_col.upsert(
                ids        = ids[i:i+batch_size],
                embeddings = embeddings[i:i+batch_size],
                documents  = texts[i:i+batch_size],
                metadatas  = metadatas[i:i+batch_size],
            )

        log.info(f"Normativa indexada: {self._norm_col.count()} documentos totales en colección.")

    # ------------------------------------------------------------------
    # Búsqueda
    # ------------------------------------------------------------------

    def search_normativa(self, query: str, top_k: int = config.HYBRID_TOP_K) -> list[dict]:
        """
        Búsqueda por similitud semántica en la colección de normativa.

        Args:
            query:  texto de consulta en lenguaje natural.
            top_k:  número máximo de resultados.

        Returns:
            Lista de dicts con: id, document, metadata, score (distancia coseno → similaridad).
        """
        if self._norm_col.count() == 0:
            log.warning("search_normativa: colección normativa vacía.")
            return []

        query_emb = self._embed([query])
        results = self._norm_col.query(
            query_embeddings = query_emb,
            n_results        = min(top_k, self._norm_col.count()),
            include          = ["documents", "metadatas", "distances"],
        )

        return self._format_results(results)

    def search_bim(self, query: str, top_k: int = config.HYBRID_TOP_K) -> list[dict]:
        """
        Búsqueda por similitud semántica en la colección de objetos BIM.

        Args:
            query:  texto de consulta en lenguaje natural.
            top_k:  número máximo de resultados.

        Returns:
            Lista de dicts con: id, document, metadata, score.
        """
        if self._bim_col.count() == 0:
            log.warning("search_bim: colección BIM vacía.")
            return []

        query_emb = self._embed([query])
        results = self._bim_col.query(
            query_embeddings = query_emb,
            n_results        = min(top_k, self._bim_col.count()),
            include          = ["documents", "metadatas", "distances"],
        )

        return self._format_results(results)

    def _format_results(self, chroma_result: dict) -> list[dict]:
        """
        Convierte la respuesta de ChromaDB al formato interno del proyecto.
        Convierte distancia coseno → score de similaridad [0, 1].
        """
        formatted = []
        ids       = chroma_result.get("ids", [[]])[0]
        docs      = chroma_result.get("documents", [[]])[0]
        metas     = chroma_result.get("metadatas", [[]])[0]
        dists     = chroma_result.get("distances", [[]])[0]

        for i, (doc_id, doc, meta, dist) in enumerate(zip(ids, docs, metas, dists)):
            # ChromaDB con espacio coseno devuelve distancia ∈ [0, 2]
            # Convertir a similaridad: sim = 1 - dist/2
            score = max(0.0, round(1.0 - dist / 2.0, 4))
            formatted.append({
                "id":       doc_id,
                "document": doc,
                "metadata": meta,
                "score":    score,
                "rank":     i + 1,
            })

        return formatted

    def collection_stats(self) -> dict:
        """Devuelve el número de documentos en cada colección."""
        return {
            "bim_count":      self._bim_col.count(),
            "normativa_count": self._norm_col.count(),
        }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    print("ChromaStore – test básico")
    store = ChromaStore()
    print(f"Estadísticas: {store.collection_stats()}")

    # Demo rápido con datos de prueba
    sample_norm = [
        {"id_articulo": "D49-Art5.1", "tipo_elemento": "IfcWall",
         "parametro_regulado": "grosor_minimo", "fuente": "Decreto_49",
         "texto": "Los muros de hormigón armado deben tener un grosor mínimo de 0.15m."},
    ]
    store.index_normativa(sample_norm)
    results = store.search_normativa("grosor muro hormigón", top_k=1)
    for r in results:
        print(f"  [{r['rank']}] score={r['score']} | {r['id']}: {r['document'][:80]}")
