"""
Módulo 4 – Motor RAG con LangChain (GraphRAG)
==============================================
Implementa Retrieval-Augmented Generation combinando:
  - Neo4j:    grafo de conocimiento BIM-Normativa (contexto estructurado)
  - ChromaDB: búsqueda vectorial semántica (contexto no estructurado)
  - LangChain: construcción de prompts y (opcionalmente) llamada a LLM

El LLM es completamente OPCIONAL:
  - Sin API key configurada: el motor devuelve el contexto recuperado
    formateado como respuesta, sin llamar a ningún LLM.
  - Con OPENAI_API_KEY: usa ChatOpenAI (GPT-4o-mini por defecto).
  - Con ANTHROPIC_API_KEY: usa ChatAnthropic (claude-3-haiku por defecto).

Esto permite usar el sistema en modo offline para desarrollo y testing
sin incurrir en costos de API.
"""

import logging
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from neo4j_store import Neo4jStore
from chroma_store import ChromaStore, bim_to_text

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Importaciones opcionales de LangChain
# ---------------------------------------------------------------------------

try:
    from langchain.prompts import PromptTemplate
    LANGCHAIN_AVAILABLE = True
except ImportError:
    LANGCHAIN_AVAILABLE = False
    log.warning("langchain no disponible. El RAG funcionará en modo contexto-only.")

# LLM de OpenAI (opcional)
_openai_llm = None
try:
    if config.OPENAI_API_KEY:
        from langchain_community.chat_models import ChatOpenAI
        _openai_llm = ChatOpenAI(
            model="gpt-4o-mini",
            temperature=0.1,
            openai_api_key=config.OPENAI_API_KEY,
        )
        log.info("LLM OpenAI configurado: gpt-4o-mini")
except Exception as e:
    log.debug(f"OpenAI LLM no configurado: {e}")

# LLM de Anthropic (opcional)
_anthropic_llm = None
try:
    if config.ANTHROPIC_API_KEY and _openai_llm is None:
        from langchain_community.chat_models import ChatAnthropic
        _anthropic_llm = ChatAnthropic(
            model="claude-3-haiku-20240307",
            temperature=0.1,
            anthropic_api_key=config.ANTHROPIC_API_KEY,
        )
        log.info("LLM Anthropic configurado: claude-3-haiku-20240307")
except Exception as e:
    log.debug(f"Anthropic LLM no configurado: {e}")

# LLM activo (el primero disponible, o None)
_active_llm = _openai_llm or _anthropic_llm


# ---------------------------------------------------------------------------
# Template de prompt
# ---------------------------------------------------------------------------

_PROMPT_TEMPLATE = """Eres un asistente técnico especializado en normativa de construcción chilena (Decreto 49, OGUC).
Tu tarea es analizar si un elemento constructivo BIM cumple con los artículos normativos relevantes.

CONTEXTO NORMATIVO RECUPERADO:
{context}

CONSULTA:
{query}

INSTRUCCIONES:
- Basa tu respuesta ÚNICAMENTE en el contexto normativo proporcionado.
- Indica qué artículos son aplicables y por qué.
- Si hay incumplimientos potenciales, señálalos claramente.
- Si el contexto no es suficiente para responder, indícalo.
- Responde en español.

RESPUESTA:"""


def _build_prompt_template() -> Any:
    """Construye el PromptTemplate de LangChain si está disponible."""
    if not LANGCHAIN_AVAILABLE:
        return None
    return PromptTemplate(
        input_variables=["context", "query"],
        template=_PROMPT_TEMPLATE,
    )


# ---------------------------------------------------------------------------
# Motor GraphRAG
# ---------------------------------------------------------------------------

class GraphRAGEngine:
    """
    Motor RAG que combina Neo4j + ChromaDB + LangChain para responder
    consultas sobre cumplimiento normativo de objetos BIM.

    El LLM es opcional: si no hay API key configurada, el método answer()
    devuelve el contexto recuperado sin generar texto adicional.
    """

    def __init__(
        self,
        neo4j_store: Neo4jStore | None = None,
        chroma_store: ChromaStore | None = None,
    ) -> None:
        """
        Args:
            neo4j_store:  instancia de Neo4jStore (puede ser None si Neo4j no está disponible).
            chroma_store: instancia de ChromaStore.
        """
        self._neo4j  = neo4j_store
        self._chroma = chroma_store if chroma_store is not None else ChromaStore()
        self._prompt = _build_prompt_template()
        self._llm    = _active_llm

        if self._llm:
            log.info("GraphRAGEngine: modo RAG completo (LLM activo).")
        else:
            log.info("GraphRAGEngine: modo contexto-only (sin LLM).")

    # ------------------------------------------------------------------
    # Recuperación de contexto
    # ------------------------------------------------------------------

    def retrieve_context(self, query: str, bim_obj: dict | None = None) -> str:
        """
        Recupera contexto normativo relevante combinando Neo4j y ChromaDB.

        Estrategia:
          1. Si hay bim_obj y Neo4j disponible: obtener artículos vinculados del grafo.
          2. Búsqueda vectorial en ChromaDB para complementar o como fallback.
          3. Combinar resultados, deduplicar por id_articulo, formatear.

        Args:
            query:   consulta en lenguaje natural.
            bim_obj: objeto BIM opcional para búsqueda dirigida en el grafo.

        Returns:
            Contexto formateado como string multilínea.
        """
        context_items: dict[str, dict] = {}  # id_articulo → dict

        # 1. Contexto desde el grafo Neo4j (si hay objeto BIM y Neo4j disponible)
        if bim_obj is not None and self._neo4j is not None:
            global_id = bim_obj.get("global_id", "")
            if global_id:
                try:
                    neo4j_results = self._neo4j.get_normativa_for_bim(global_id)
                    for r in neo4j_results:
                        art_id = r.get("id_articulo", "")
                        if art_id:
                            context_items[art_id] = {
                                "id_articulo":        art_id,
                                "fuente":             r.get("fuente", ""),
                                "tipo_elemento":      r.get("tipo_elemento", ""),
                                "parametro_regulado": r.get("parametro_regulado", ""),
                                "texto":              r.get("texto", ""),
                                "relation":           r.get("relation", ""),
                                "score":              r.get("score", 0.0),
                                "source":             "neo4j",
                            }
                    log.debug(f"Neo4j aportó {len(neo4j_results)} artículos para {global_id}")
                except Exception as e:
                    log.warning(f"retrieve_context: error consultando Neo4j: {e}")

        # 2. Complementar con búsqueda vectorial en ChromaDB
        try:
            chroma_query = query
            if bim_obj is not None:
                chroma_query = f"{bim_to_text(bim_obj)} {query}"

            chroma_results = self._chroma.search_normativa(chroma_query, top_k=5)
            for r in chroma_results:
                art_id = r.get("id", "")
                if art_id and art_id not in context_items:
                    meta = r.get("metadata", {})
                    context_items[art_id] = {
                        "id_articulo":        art_id,
                        "fuente":             meta.get("fuente", ""),
                        "tipo_elemento":      meta.get("tipo_elemento", ""),
                        "parametro_regulado": meta.get("parametro_regulado", ""),
                        "texto":              r.get("document", ""),
                        "score":              r.get("score", 0.0),
                        "source":             "chroma",
                    }
            log.debug(f"ChromaDB aportó {len(chroma_results)} artículos")
        except Exception as e:
            log.warning(f"retrieve_context: error consultando ChromaDB: {e}")

        if not context_items:
            return "No se encontró contexto normativo relevante para esta consulta."

        # 3. Formatear contexto
        return self._format_context(list(context_items.values()), bim_obj)

    def _format_context(self, items: list[dict], bim_obj: dict | None) -> str:
        """Formatea la lista de artículos como string de contexto para el prompt."""
        lines = []

        if bim_obj is not None:
            lines.append(f"OBJETO BIM: {bim_to_text(bim_obj)}")
            lines.append("")

        lines.append(f"ARTÍCULOS NORMATIVOS RELEVANTES ({len(items)} encontrados):")
        lines.append("-" * 60)

        # Ordenar por score descendente
        items_sorted = sorted(items, key=lambda x: x.get("score", 0), reverse=True)

        for item in items_sorted:
            relation_str = f" [{item.get('relation', '')}]" if item.get("relation") else ""
            score_str    = f" (score: {item.get('score', 0):.3f})" if item.get("score") else ""
            lines.append(
                f"\n[{item['id_articulo']}]{relation_str}{score_str}\n"
                f"  Fuente: {item.get('fuente', 'N/A')}\n"
                f"  Elemento: {item.get('tipo_elemento', 'N/A')}\n"
                f"  Parámetro: {item.get('parametro_regulado', 'N/A')}\n"
                f"  Texto: {item.get('texto', '')[:300]}"
            )

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Generación de respuesta (RAG)
    # ------------------------------------------------------------------

    def answer(self, query: str, bim_obj: dict | None = None) -> str:
        """
        Genera una respuesta a la consulta usando el contexto recuperado.

        Si hay un LLM configurado (OPENAI_API_KEY o ANTHROPIC_API_KEY),
        genera texto usando el modelo. De lo contrario, devuelve el contexto
        recuperado formateado directamente.

        Args:
            query:   consulta en lenguaje natural.
            bim_obj: objeto BIM opcional para búsqueda dirigida.

        Returns:
            Respuesta como string.
        """
        context = self.retrieve_context(query, bim_obj)

        # Modo contexto-only (sin LLM)
        if self._llm is None or self._prompt is None:
            return (
                f"[Modo contexto-only – sin LLM configurado]\n\n"
                f"CONSULTA: {query}\n\n"
                f"{context}\n\n"
                f"Para respuestas generadas por LLM, configura OPENAI_API_KEY "
                f"o ANTHROPIC_API_KEY en el archivo .env"
            )

        # Modo RAG completo con LLM
        try:
            prompt_text = self._prompt.format(context=context, query=query)
            response = self._llm.invoke(prompt_text)
            # Extraer texto de la respuesta (compatible con LangChain v0.2+)
            if hasattr(response, "content"):
                return str(response.content)
            return str(response)
        except Exception as e:
            log.error(f"answer: error llamando al LLM: {e}")
            return f"Error al generar respuesta con LLM: {e}\n\nContexto recuperado:\n{context}"

    # ------------------------------------------------------------------
    # Búsqueda en el grafo
    # ------------------------------------------------------------------

    def graph_search(self, global_id: str) -> list[dict]:
        """
        Recorre el grafo Neo4j para un objeto BIM y devuelve todos los
        artículos normativos vinculados con sus relaciones y scores.

        Args:
            global_id: identificador único del BimObject.

        Returns:
            Lista de dicts con: id_articulo, fuente, tipo_elemento,
            parametro_regulado, texto, relation, score.
            Lista vacía si Neo4j no está disponible o el objeto no existe.
        """
        if self._neo4j is None:
            log.warning("graph_search: Neo4j no disponible.")
            return []
        try:
            return self._neo4j.get_normativa_for_bim(global_id)
        except Exception as e:
            log.error(f"graph_search: error consultando Neo4j para {global_id}: {e}")
            return []


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    # Demo sin Neo4j (solo ChromaDB)
    from normativa_processor import _get_mock_articulos
    import tempfile, os

    with tempfile.TemporaryDirectory() as tmpdir:
        mock_norm_path = os.path.join(tmpdir, "normativa.json")
        articulos = _get_mock_articulos(mock_norm_path)

        chroma = ChromaStore(persist_dir=os.path.join(tmpdir, "chroma"))
        chroma.index_normativa(articulos)

        engine = GraphRAGEngine(neo4j_store=None, chroma_store=chroma)

        bim_obj = {
            "global_id": "1xS3BCk291UvhgP2dvNsgp",
            "ifc_class": "IfcWall",
            "nombre": "Muro exterior norte",
            "piso": "Piso 1",
            "propiedades": {"material": "hormigon armado", "grosor": 0.20},
        }

        response = engine.answer("¿Qué normativa aplica a este muro de hormigón?", bim_obj)
        print(response)
