"""
Experimentos de Recuperación -- Smart Auto-Linker
====================================================
Corre los 3 experimentos de la Metodología (Tarea 2.4, Capítulo 5) contra el
gold standard real (data/processed/gold_standard.json, 111 pares / 31
objetos BIM distintos), usando el corpus real (95 objetos BIM, 721
artículos normativos, ver Capítulo 9).

Experimento 1 -- Línea base vectorial: HybridSearchEngine con alpha=1.0
  (o directamente ChromaStore.search_normativa, ambos equivalentes cuando
  alpha=1.0 porque el componente BM25 queda con peso 0).
Experimento 2 -- Búsqueda híbrida: HybridSearchEngine con alpha=0.6
  (config.HYBRID_ALPHA, el valor de diseño).
Experimento 3 -- GraphRAG completo: replica la lógica real de
  GraphRAGEngine.retrieve_context() (Módulo 7, Capítulo 9) SIN escribir en
  Neo4j -- los "resultados del grafo" son los mismos candidatos del
  Experimento 2 ya filtrados por SCORE_REQUIERE_MIN (que es exactamente lo
  que module3_knowledge_graph.py persiste como aristas CUMPLE_CON /
  REQUIERE_VERIFICACION), unidos con una pasada adicional de ChromaDB
  (top_k=5, solo vectorial) usando el texto del objeto BIM como consulta,
  igual que hace GraphRAGEngine.retrieve_context() en la implementación real.
  Se documenta esta simplificación (sin Neo4j vivo) en el Capítulo 10.

Métricas: Context Precision@10, Recall@5, Recall@10, MRR -- promediadas
sobre las 31 consultas (una por objeto BIM distinto en el gold standard).
"""
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from chroma_store import ChromaStore, bim_to_text
from module2_hybrid_search import HybridSearchEngine

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLD_STANDARD_JSON = os.path.join(BASE_DIR, "data", "processed", "gold_standard.json")
BIM_CLEAN_JSON = os.path.join(BASE_DIR, "data", "processed", "bim_clean.json")
NORMATIVA_JSON = os.path.join(BASE_DIR, "data", "processed", "normativa_articulos.json")
RESULTS_JSON = os.path.join(BASE_DIR, "data", "processed", "resultados_experimentos.json")

K_RECALL_1 = 5
K_RECALL_2 = 10
K_PRECISION = 10


def reset_chroma_collections(chroma: ChromaStore) -> None:
    """Elimina y recrea las colecciones para indexar limpio (sin residuos
    de corridas anteriores con un corpus distinto)."""
    try:
        chroma._client.delete_collection(config.CHROMA_BIM_COLLECTION)
    except Exception:
        pass
    try:
        chroma._client.delete_collection(config.CHROMA_NORM_COLLECTION)
    except Exception:
        pass
    chroma._bim_col = chroma._client.get_or_create_collection(
        name=config.CHROMA_BIM_COLLECTION, metadata={"hnsw:space": "cosine"},
    )
    chroma._norm_col = chroma._client.get_or_create_collection(
        name=config.CHROMA_NORM_COLLECTION, metadata={"hnsw:space": "cosine"},
    )


def build_queries(gold_pairs: list[dict], bim_objects: list[dict]) -> list[tuple[dict, set[str]]]:
    """Agrupa el gold standard por global_id: cada objeto BIM distinto es
    una consulta, con el conjunto de id_articulo relevantes como verdad."""
    bim_by_id = {o["global_id"]: o for o in bim_objects}
    relevantes_por_obj: dict[str, set[str]] = defaultdict(set)
    for p in gold_pairs:
        relevantes_por_obj[p["global_id"]].add(p["id_articulo"])

    queries = []
    for gid, relevantes in relevantes_por_obj.items():
        obj = bim_by_id.get(gid)
        if obj is None:
            continue
        queries.append((obj, relevantes))
    return queries


def metrics_for_ranking(ranked_ids: list[str], relevantes: set[str]) -> dict:
    """Calcula Context Precision@10, Recall@5, Recall@10 y Reciprocal Rank
    para un ranking de artículos frente al conjunto de relevantes verdadero."""
    top_p = ranked_ids[:K_PRECISION]
    top_r5 = ranked_ids[:K_RECALL_1]
    top_r10 = ranked_ids[:K_RECALL_2]

    precision = (len([a for a in top_p if a in relevantes]) / len(top_p)) if top_p else 0.0
    recall5 = (len(set(top_r5) & relevantes) / len(relevantes)) if relevantes else 0.0
    recall10 = (len(set(top_r10) & relevantes) / len(relevantes)) if relevantes else 0.0

    rr = 0.0
    for rank, art_id in enumerate(ranked_ids, start=1):
        if art_id in relevantes:
            rr = 1.0 / rank
            break

    return {"precision": precision, "recall@5": recall5, "recall@10": recall10, "rr": rr}


def promedio(lista_metricas: list[dict]) -> dict:
    n = len(lista_metricas)
    return {
        "context_precision": round(sum(m["precision"] for m in lista_metricas) / n, 4),
        "recall@5": round(sum(m["recall@5"] for m in lista_metricas) / n, 4),
        "recall@10": round(sum(m["recall@10"] for m in lista_metricas) / n, 4),
        "mrr": round(sum(m["rr"] for m in lista_metricas) / n, 4),
        "n_consultas": n,
    }


def main() -> None:
    with open(GOLD_STANDARD_JSON, encoding="utf-8") as f:
        gold_pairs = json.load(f)
    with open(BIM_CLEAN_JSON, encoding="utf-8") as f:
        bim_objects = json.load(f)
    with open(NORMATIVA_JSON, encoding="utf-8") as f:
        articulos = json.load(f)

    queries = build_queries(gold_pairs, bim_objects)
    print(f"Gold standard: {len(gold_pairs)} pares -> {len(queries)} consultas (objetos BIM distintos)")
    print(f"Corpus: {len(bim_objects)} objetos BIM, {len(articulos)} articulos normativos")

    print("\nIndexando corpus en ChromaDB (limpio)...")
    chroma = ChromaStore()
    reset_chroma_collections(chroma)
    chroma.index_bim(bim_objects)
    chroma.index_normativa(articulos)
    print(f"Estadisticas ChromaDB: {chroma.collection_stats()}")

    engine = HybridSearchEngine(chroma_store=chroma)
    engine.index_bim(bim_objects)
    engine.index_normativa(articulos)

    resultados_por_consulta = {"exp1": [], "exp2": [], "exp3": []}

    for obj, relevantes in queries:
        query_text = bim_to_text(obj)

        # --- Experimento 1: linea base vectorial (alpha=1.0 -> solo ChromaDB) ---
        r1 = engine.search_normativa_for_bim(obj, alpha=1.0, top_k=K_PRECISION, theta=0.0)
        ranked1 = [c["doc"]["id_articulo"] for c in r1]
        resultados_por_consulta["exp1"].append(metrics_for_ranking(ranked1, relevantes))

        # --- Experimento 2: hibrido (alpha=0.6, config.HYBRID_ALPHA) ---
        r2 = engine.search_normativa_for_bim(obj, alpha=config.HYBRID_ALPHA, top_k=K_PRECISION, theta=0.0)
        ranked2 = [c["doc"]["id_articulo"] for c in r2]
        resultados_por_consulta["exp2"].append(metrics_for_ranking(ranked2, relevantes))

        # --- Experimento 3: GraphRAG completo (grafo + pasada vectorial extra) ---
        # "Aristas del grafo": mismo ranking hibrido pero filtrado por el umbral
        # real que usa module3_knowledge_graph.py para crear CUMPLE_CON /
        # REQUIERE_VERIFICACION (SCORE_REQUIERE_MIN = 0.45).
        r2_full = engine.search_normativa_for_bim(obj, alpha=config.HYBRID_ALPHA, top_k=config.HYBRID_TOP_K, theta=0.0)
        graph_ids = [c["doc"]["id_articulo"] for c in r2_full if c["score"] >= config.SCORE_REQUIERE_MIN]

        # Pasada vectorial adicional (igual a GraphRAGEngine.retrieve_context()):
        chroma_extra = chroma.search_normativa(query_text, top_k=5)
        extra_ids = [r["id"] for r in chroma_extra]

        ranked3 = list(dict.fromkeys(graph_ids + extra_ids))  # union preservando orden, sin duplicados
        resultados_por_consulta["exp3"].append(metrics_for_ranking(ranked3, relevantes))

    resumen = {
        "Linea base (solo vectorial)": promedio(resultados_por_consulta["exp1"]),
        "Hibrido (vectorial + BM25)": promedio(resultados_por_consulta["exp2"]),
        "GraphRAG completo": promedio(resultados_por_consulta["exp3"]),
    }

    print("\n=== RESULTADOS ===")
    for nombre, m in resumen.items():
        print(f"{nombre}: Context Precision={m['context_precision']} | Recall@5={m['recall@5']} | Recall@10={m['recall@10']} | MRR={m['mrr']}")

    with open(RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(resumen, f, ensure_ascii=False, indent=2)
    print(f"\nGuardado en: {RESULTS_JSON}")


if __name__ == "__main__":
    main()
