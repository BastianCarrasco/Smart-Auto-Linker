"""
Pipeline Principal – Smart Auto-Linker (Neo4j + ChromaDB edition)
=================================================================
Orquesta los módulos en secuencia:

  Módulo 1: Extracción y limpieza IFC/CSV            (module1_extractor)
  Normativa: Procesamiento PDFs Decreto 49 / OGUC    (normativa_processor)
  Módulo 2: Motor de búsqueda híbrida ChromaDB+BM25  (module2_hybrid_search)
  Módulo 3: Constructor del Grafo de Conocimiento    (module3_knowledge_graph)
  Módulo 4: Motor RAG con LangChain                  (module4_rag_engine)

Stack tecnológico:
  - Neo4j (grafo de conocimiento persistente)
  - ChromaDB (vector store para embeddings)
  - sentence-transformers (embeddings multilingues)
  - rank-bm25 (búsqueda léxica)
  - LangChain (RAG, opcional con LLM)

Uso:
  python pipeline.py                     # Pipeline completo
  python pipeline.py --only-etl          # Solo módulo 1 (extracción)
  python pipeline.py --only-search       # Demo de búsqueda con datos existentes
  python pipeline.py --query "IfcWall"   # Búsqueda directa
  python pipeline.py --migrate           # Aplicar schema Neo4j + verificar ChromaDB
"""

import argparse
import json
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from module1_extractor       import run as run_extractor
from module2_hybrid_search   import HybridSearchEngine, bim_to_text
from module3_knowledge_graph import KnowledgeGraphBuilder
from module4_rag_engine      import GraphRAGEngine
from module5_iot_extractor   import run as run_iot_extractor
from normativa_processor     import process_normativa_dir
from chroma_store            import ChromaStore
from neo4j_store             import Neo4jStore

# ---------------------------------------------------------------------------
# Logging a consola + archivo
# ---------------------------------------------------------------------------

_log_file = os.path.join(config.BASE_DIR, "pipeline.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(_log_file, encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Dataset de demostración (sin archivos IFC/CSV reales)
# ---------------------------------------------------------------------------

def _get_demo_bim_objects() -> list[dict]:
    """10 objetos BIM representativos de una vivienda típica para demostración."""
    return [
        {"global_id": "1xS3BCk291UvhgP2dvNsgp", "ifc_class": "IfcWall",
         "nombre": "Muro exterior norte", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "grosor": 0.20,
                         "altura": 2.50, "es_exterior": True}},
        {"global_id": "2xS3BCk291UvhgP2dvNsgq", "ifc_class": "IfcWall",
         "nombre": "Tabique interior dormitorio", "piso": "Piso 1",
         "propiedades": {"material": "placa yeso-carton", "grosor": 0.10,
                         "altura": 2.40, "es_exterior": False}},
        {"global_id": "3xS3BCk291UvhgP2dvNsgr", "ifc_class": "IfcSlab",
         "nombre": "Losa de fundacion", "piso": "Piso 0",
         "propiedades": {"material": "hormigon armado", "grosor": 0.15,
                         "area": 65.4}},
        {"global_id": "4xS3BCk291UvhgP2dvNsgs", "ifc_class": "IfcSlab",
         "nombre": "Losa entretecho", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "grosor": 0.12,
                         "area": 60.0, "transmitancia_termica": 0.55}},
        {"global_id": "5xS3BCk291UvhgP2dvNsgt", "ifc_class": "IfcSpace",
         "nombre": "Dormitorio Principal", "piso": "Piso 1",
         "propiedades": {"area": 13.5, "altura": 2.40, "material": ""}},
        {"global_id": "6xS3BCk291UvhgP2dvNsgu", "ifc_class": "IfcSpace",
         "nombre": "Bano", "piso": "Piso 1",
         "propiedades": {"area": 4.8, "altura": 2.20, "material": "ceramica"}},
        {"global_id": "7xS3BCk291UvhgP2dvNsgv", "ifc_class": "IfcWindow",
         "nombre": "Ventana dormitorio", "piso": "Piso 1",
         "propiedades": {"area": 1.2, "altura": 1.0, "grosor": 0.05,
                         "material": "aluminio"}},
        {"global_id": "8xS3BCk291UvhgP2dvNsgw", "ifc_class": "IfcDoor",
         "nombre": "Puerta principal", "piso": "Piso 1",
         "propiedades": {"altura": 2.10, "grosor": 0.04, "material": "madera"}},
        {"global_id": "9xS3BCk291UvhgP2dvNsgx", "ifc_class": "IfcColumn",
         "nombre": "Pilar esquina", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "altura": 2.50,
                         "area": 0.09}},
        {"global_id": "AxS3BCk291UvhgP2dvNsgy", "ifc_class": "IfcStair",
         "nombre": "Escalera interior", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "altura": 2.80,
                         "grosor": 0.95}},
    ]


# ---------------------------------------------------------------------------
# Pasos del pipeline
# ---------------------------------------------------------------------------

def step_etl() -> list[dict]:
    """Paso 1: Extracción y limpieza BIM desde IFC/CSV."""
    log.info("=" * 60)
    log.info("PASO 1: Extracción y limpieza IFC/CSV")
    log.info("=" * 60)
    t0 = time.perf_counter()

    bim_objects = run_extractor()
    elapsed = time.perf_counter() - t0

    if not bim_objects:
        log.warning("ETL no produjo datos. Usando dataset de demostración.")
        bim_objects = _get_demo_bim_objects()
        os.makedirs(config.PROCESSED_DIR, exist_ok=True)
        with open(config.BIM_CLEAN_JSON, "w", encoding="utf-8") as f:
            json.dump(bim_objects, f, ensure_ascii=False, indent=2)

    log.info(f"ETL completado: {len(bim_objects)} objetos en {elapsed:.2f}s")
    return bim_objects


def step_iot() -> list[dict]:
    """Paso 1b: Extracción de sensores IoT desde Supabase PostgreSQL."""
    log.info("=" * 60)
    log.info("PASO 1b: Extracción IoT – Supabase (CleverTrack + Acembee)")
    log.info("=" * 60)
    t0 = time.perf_counter()
    sensors = run_iot_extractor()
    elapsed = time.perf_counter() - t0
    log.info(f"IoT completado: {len(sensors)} sensores en {elapsed:.2f}s")
    return sensors


def step_normativa() -> list[dict]:
    """Paso 2: Procesamiento de normativa técnica (PDFs o mock data)."""
    log.info("=" * 60)
    log.info("PASO 2: Procesamiento de normativa técnica")
    log.info("=" * 60)
    t0 = time.perf_counter()

    articulos = process_normativa_dir()
    elapsed   = time.perf_counter() - t0
    log.info(f"Normativa procesada: {len(articulos)} artículos en {elapsed:.2f}s")
    return articulos


def step_indexing(
    bim_objects: list[dict],
    articulos:   list[dict],
) -> tuple[HybridSearchEngine, ChromaStore]:
    """
    Paso 3: Indexación semántica en ChromaDB + construcción de índices BM25.

    Returns:
        (engine, chroma_store) – motor híbrido y store ChromaDB.
    """
    log.info("=" * 60)
    log.info("PASO 3: Indexación semántica (ChromaDB + BM25)")
    log.info("=" * 60)
    t0 = time.perf_counter()

    chroma  = ChromaStore()
    engine  = HybridSearchEngine(chroma_store=chroma)

    engine.index_bim(bim_objects)
    engine.index_normativa(articulos)

    elapsed = time.perf_counter() - t0
    log.info(f"Indexación completada en {elapsed:.2f}s")
    log.info(f"Estadísticas ChromaDB: {chroma.collection_stats()}")
    return engine, chroma


def step_knowledge_graph(
    bim_objects:    list[dict],
    articulos:      list[dict],
    engine:         HybridSearchEngine,
    neo4j_store:    Neo4jStore | None = None,
) -> KnowledgeGraphBuilder:
    """
    Paso 4: Construcción del Grafo de Conocimiento en Neo4j.

    Genera vinculaciones BIM → Normativa usando el motor de búsqueda híbrida
    y las persiste en Neo4j con las relaciones CUMPLE_CON / REQUIERE_VERIFICACION.
    """
    log.info("=" * 60)
    log.info("PASO 4: Construcción del Grafo de Conocimiento (Neo4j)")
    log.info("=" * 60)
    t0 = time.perf_counter()

    log.info(f"Vinculando {len(bim_objects)} objetos BIM con {len(articulos)} artículos normativos...")
    search_results = []
    for obj in bim_objects:
        results = engine.search_normativa_for_bim(obj)
        search_results.append(results)

    builder = KnowledgeGraphBuilder(neo4j_store=neo4j_store)
    builder.populate_from_search_results(bim_objects, articulos, search_results)

    elapsed = time.perf_counter() - t0
    log.info(f"Grafo de Conocimiento completado en {elapsed:.2f}s")
    log.info(f"  {builder.summary()}")
    return builder


# ---------------------------------------------------------------------------
# Demo de búsqueda
# ---------------------------------------------------------------------------

def demo_search(
    engine:      HybridSearchEngine,
    builder:     KnowledgeGraphBuilder,
    rag_engine:  GraphRAGEngine,
    bim_objects: list[dict],
) -> None:
    """Ejecuta 3 consultas de demostración sobre el sistema."""
    log.info("=" * 60)
    log.info("DEMO: Consultas de prueba")
    log.info("=" * 60)

    # Consulta 1: Normativa para un objeto BIM específico (motor híbrido)
    if bim_objects:
        obj = bim_objects[0]
        print(f"\n[Consulta 1] Normativa para: {bim_to_text(obj)}")
        results = engine.search_normativa_for_bim(obj, top_k=3)
        for r in results:
            print(
                f"  [{r['rank']}] score={r['score']:.4f} | "
                f"{r['doc']['id_articulo']}: {r['doc']['texto'][:100]}..."
            )

    # Consulta 2: Búsqueda libre sobre normativa
    query = "grosor mínimo de muros de hormigón"
    print(f"\n[Consulta 2] Búsqueda normativa: '{query}'")
    results = engine.search_normativa(query, top_k=3)
    for r in results:
        print(
            f"  [{r['rank']}] score={r['score']:.4f} | "
            f"{r['doc']['id_articulo']}: {r['doc']['texto'][:100]}..."
        )

    # Consulta 3: Grafo de conocimiento + RAG
    if bim_objects:
        obj = bim_objects[0]
        gid = obj["global_id"]
        print(f"\n[Consulta 3] Grafo Neo4j: artículos vinculados al objeto '{gid}':")
        norm_links = builder.get_normativa_for_bim(gid)
        for link in norm_links[:3]:
            print(f"  [{link.get('relation', 'N/A')}] score={link.get('score', 0):.4f} | {link.get('id_articulo')}")

        print(f"\n[Consulta 4] RAG para: {bim_to_text(obj)}")
        rag_response = rag_engine.answer(
            "¿Este elemento cumple con los requisitos normativos mínimos?",
            bim_obj=obj,
        )
        print(rag_response[:500] + ("..." if len(rag_response) > 500 else ""))


# ---------------------------------------------------------------------------
# Pipeline completo
# ---------------------------------------------------------------------------

def run_full_pipeline() -> None:
    """Ejecuta el pipeline completo de extremo a extremo."""
    start = time.perf_counter()
    log.info("Smart Auto-Linker – Pipeline ETL Semántico BIM-Normativa (Neo4j edition)")
    log.info(f"Directorio de trabajo: {config.BASE_DIR}")
    log.info(f"Neo4j URI: {config.NEO4J_URI}")
    log.info(f"ChromaDB: {config.CHROMA_PERSIST_DIR}")

    # Pasos 1-1b: ETL BIM + IoT
    bim_objects = step_etl()
    sensors     = step_iot()
    articulos   = step_normativa()

    # Paso 3: Indexación (ChromaDB + BM25)
    engine, chroma = step_indexing(bim_objects, articulos)

    # Paso 4: Grafo de conocimiento (Neo4j)
    neo4j_store: Neo4jStore | None = None
    try:
        if config.NEO4J_PASSWORD:
            neo4j_store = Neo4jStore()
        else:
            log.warning("NEO4J_PASSWORD no configurado. El grafo no se persistirá en Neo4j.")
    except Exception as e:
        log.warning(f"No se pudo conectar a Neo4j: {e}. El pipeline continuará sin Neo4j.")

    builder = step_knowledge_graph(bim_objects, articulos, engine, neo4j_store)
    builder.populate_sensors(sensors, bim_objects)

    # Paso 5: Motor RAG
    rag_engine = GraphRAGEngine(neo4j_store=neo4j_store, chroma_store=chroma)

    # Demo
    demo_search(engine, builder, rag_engine, bim_objects)

    # Cierre
    if neo4j_store is not None:
        neo4j_store.close()

    total = time.perf_counter() - start
    log.info(f"\nPipeline completo en {total:.2f}s")
    log.info(f"  BIM objects: {len(bim_objects)}")
    log.info(f"  Artículos:   {len(articulos)}")
    log.info(f"  Grafo:       {builder.summary()}")
    builder.close()


def run_migrate() -> None:
    """Aplica el schema Neo4j y verifica que ChromaDB esté operativo."""
    log.info("Aplicando schema Neo4j...")
    try:
        with Neo4jStore() as store:
            store.run_schema()
            stats = store.stats()
            log.info(f"Neo4j operativo. Estadísticas: {stats}")
    except Exception as e:
        log.error(f"Error conectando a Neo4j: {e}")
        log.info(
            "Verifica que Neo4j esté corriendo y que NEO4J_PASSWORD esté configurado en .env"
        )

    log.info("Verificando ChromaDB...")
    try:
        chroma = ChromaStore()
        stats  = chroma.collection_stats()
        log.info(f"ChromaDB operativo. Colecciones: {stats}")
    except Exception as e:
        log.error(f"Error iniciando ChromaDB: {e}")


def load_and_query(query: str) -> None:
    """Ejecuta una búsqueda directa sobre los índices existentes."""
    log.info(f"Búsqueda directa: '{query}'")

    try:
        chroma  = ChromaStore()
        engine  = HybridSearchEngine(chroma_store=chroma)

        # Reconstruir índices BM25 desde datos guardados si existen
        if os.path.exists(config.NORMATIVA_JSON):
            with open(config.NORMATIVA_JSON, encoding="utf-8") as f:
                articulos = json.load(f)
            if articulos:
                from chroma_store import normativa_to_text
                from rank_bm25 import BM25Okapi
                engine._norm_docs  = articulos
                engine._norm_texts = [normativa_to_text(a) for a in articulos]
                tokenized          = [t.lower().split() for t in engine._norm_texts]
                engine._norm_bm25  = BM25Okapi(tokenized)

        results = engine.search_normativa(query, top_k=5)
        print(f"\nResultados para: '{query}'")
        print("-" * 60)
        if not results:
            print("Sin resultados. Ejecuta el pipeline primero: python pipeline.py")
            return
        for r in results:
            print(f"[{r['rank']}] score={r['score']:.4f}")
            print(f"  Artículo: {r['doc'].get('id_articulo')} ({r['doc'].get('fuente')})")
            print(f"  Elemento: {r['doc'].get('tipo_elemento')} | Parámetro: {r['doc'].get('parametro_regulado')}")
            print(f"  Texto: {r['doc'].get('texto', '')[:150]}...")
            print()
    except Exception as e:
        log.error(f"Error en búsqueda directa: {e}")
        print(f"Error: {e}")
        print("Ejecuta el pipeline primero: python pipeline.py")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Smart Auto-Linker – Pipeline ETL Semántico BIM-Normativa (Neo4j+ChromaDB)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos de uso:
  python pipeline.py                         # Pipeline completo
  python pipeline.py --migrate               # Aplicar schema Neo4j + verificar ChromaDB
  python pipeline.py --only-etl             # Solo extracción IFC/CSV
  python pipeline.py --only-search          # Demo de búsqueda (usa datos indexados)
  python pipeline.py --query "grosor muro"  # Búsqueda directa

Configuración necesaria (archivo .env en la raíz del proyecto):
  NEO4J_URI=bolt://localhost:7687
  NEO4J_USER=neo4j
  NEO4J_PASSWORD=tu_password_aqui

Opcional (para respuestas con LLM):
  OPENAI_API_KEY=sk-...
  ANTHROPIC_API_KEY=sk-ant-...
        """,
    )
    parser.add_argument("--only-etl",    action="store_true", help="Ejecutar solo el módulo ETL")
    parser.add_argument("--only-search", action="store_true", help="Demo de búsqueda con datos indexados")
    parser.add_argument("--migrate",     action="store_true", help="Aplicar schema Neo4j + verificar ChromaDB")
    parser.add_argument("--query",       type=str, default=None, help="Búsqueda directa")
    args = parser.parse_args()

    if args.migrate:
        run_migrate()

    elif args.query:
        load_and_query(args.query)

    elif args.only_etl:
        step_etl()

    elif args.only_search:
        bim_objects = _get_demo_bim_objects()
        articulos   = process_normativa_dir()
        engine, chroma = step_indexing(bim_objects, articulos)
        builder = KnowledgeGraphBuilder()
        rag_engine = GraphRAGEngine(chroma_store=chroma)
        demo_search(engine, builder, rag_engine, bim_objects)
        builder.close()

    else:
        # Sin argumentos: mostrar ayuda y ejecutar pipeline completo
        print("Smart Auto-Linker – Neo4j + ChromaDB edition")
        print("=" * 60)
        print("Ejecutando pipeline completo. Usa --help para ver opciones.")
        print("=" * 60)
        run_full_pipeline()
