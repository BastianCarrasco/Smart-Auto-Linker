"""
Caso ideal integrado BIM + Normativa + IoT
==========================================
Construye en Neo4j un caso de demostración "ideal" usando SOLO datos reales
del proyecto, pero asumiendo que las tres fuentes corresponden al mismo
edificio (supuesto autorizado por los profesores guía para la validación):

  - BIM:       muro real del modelo IFC (albañilería, 15,4 cm, Nivel 1)
  - Normativa: artículo real OGUC Art. 5.6.2 (espesores mínimos de muros
               de albañilería)
  - IoT:       sensor real de electricidad (Supabase), asumido instalado
               en el mismo Nivel 1 del edificio

Luego ejecuta la consulta que haría A.R.C.O. a partir del BimID y muestra
el contexto integrado BIM-Normativa-IoT junto con su latencia.

Todos los nodos y relaciones creados quedan marcados con caso_ideal = true
para distinguirlos del grafo generado por el pipeline (match forzado).

Uso:
  python scripts/caso_ideal.py
"""

import json
import logging
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

import config
from chroma_store import ChromaStore
from module2_hybrid_search import HybridSearchEngine
from neo4j_store import Neo4jStore

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("caso_ideal")

# ---------------------------------------------------------------------------
# Selección del caso (datos reales del proyecto)
# ---------------------------------------------------------------------------
WALL_ID    = "0vfI4X7QDAQ8Z4IPIseDNO"   # Muro básico:Muro albañilería:172921
STOREY_ID  = "29TFpHBYXAnw12nix37b4C"   # Nivel 1
ARTICLE_ID = "OGUC-Art5.6.2."           # Espesores mínimos muros de albañilería

# Regla de verificación extraída del Art. 5.6.2 (muros interiores, ladrillo)
ESPESOR_MIN_INTERIOR_M = 0.14
ESPESOR_MIN_EXTERIOR_M = 0.20


def _load_json(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _by_key(items: list[dict], key: str, value: str) -> dict:
    for it in items:
        if it.get(key) == value:
            return it
    raise SystemExit(f"No se encontró {key}={value} en los datos procesados.")


def _pick_sensor(store: Neo4jStore) -> dict:
    """Toma un sensor real de electricidad: primero desde Neo4j, si no desde Supabase."""
    with store._driver.session(database=store._database) as s:
        rec = s.run(
            "MATCH (s:Sensor {tipo: 'electricity'}) "
            "RETURN s ORDER BY s.es_sintetico ASC, s.ultimo_valor DESC, s.sensor_id LIMIT 1"
        ).single()
    if rec:
        return dict(rec["s"])

    from module5_iot_extractor import run as run_iot
    sensors = [x for x in run_iot() if x.get("tipo") == "electricity"]
    if not sensors:
        raise SystemExit("No hay sensores de electricidad disponibles (Neo4j ni Supabase).")
    sensors.sort(key=lambda x: (x.get("es_sintetico", False), -float(x.get("ultimo_valor", 0)), x["sensor_id"]))
    store.upsert_sensor(sensors[0])
    return sensors[0]


def _verificar_espesor(wall: dict) -> tuple[bool, str]:
    props = wall.get("propiedades", {})
    grosor = float(props.get("grosor", 0))
    exterior = bool(props.get("es_exterior", False))
    minimo = ESPESOR_MIN_EXTERIOR_M if exterior else ESPESOR_MIN_INTERIOR_M
    tipo = "exterior" if exterior else "interior"
    ok = grosor >= minimo
    detalle = (
        f"espesor {grosor * 100:.1f} cm {'>=' if ok else '<'} "
        f"{minimo * 100:.0f} cm mínimo (muro {tipo}, OGUC Art. 5.6.2)"
    )
    return ok, detalle


def construir_caso(store: Neo4jStore, wall: dict, storey: dict, article: dict, score: float) -> dict:
    """Escribe el caso ideal en Neo4j (idempotente, MERGE)."""
    store.upsert_bim_object(wall)
    store.upsert_bim_object(storey)
    store.upsert_normativa(article)
    sensor = _pick_sensor(store)

    cumple, detalle = _verificar_espesor(wall)
    relation = "CUMPLE_CON" if cumple else "REQUIERE_VERIFICACION"

    with store._driver.session(database=store._database) as s:
        # Limpia vínculos ideales de corridas anteriores con otro sensor
        s.run(
            """
            MATCH (x:Sensor)-[r:MONITOREA {caso_ideal: true}]->()
            WHERE x.sensor_id <> $sid
            DELETE r
            """,
            sid=sensor["sensor_id"],
        )
        s.run(
            "MATCH (x:Sensor {caso_ideal: true}) WHERE x.sensor_id <> $sid REMOVE x.caso_ideal",
            sid=sensor["sensor_id"],
        )
        s.run(
            "MATCH (b:BimObject) WHERE b.global_id IN $ids SET b.caso_ideal = true",
            ids=[WALL_ID, STOREY_ID],
        )
        s.run(
            "MATCH (n:NormativaArticulo {id_articulo: $aid}) SET n.caso_ideal = true",
            aid=ARTICLE_ID,
        )
        s.run(
            "MATCH (x:Sensor {sensor_id: $sid}) SET x.caso_ideal = true",
            sid=sensor["sensor_id"],
        )
        s.run(
            """
            MATCH (w:BimObject {global_id: $wall}), (p:BimObject {global_id: $storey})
            MERGE (w)-[r:PERTENECE_A]->(p)
            SET r.caso_ideal = true
            """,
            wall=WALL_ID, storey=STOREY_ID,
        )
        s.run(
            f"""
            MATCH (w:BimObject {{global_id: $wall}}), (n:NormativaArticulo {{id_articulo: $aid}})
            MERGE (w)-[r:{relation}]->(n)
            SET r.score              = $score,
                r.verificacion       = $detalle,
                r.fecha_verificacion = datetime(),
                r.caso_ideal         = true
            """,
            wall=WALL_ID, aid=ARTICLE_ID, score=round(score, 4), detalle=detalle,
        )
        s.run(
            """
            MATCH (x:Sensor {sensor_id: $sid}), (p:BimObject {global_id: $storey})
            MERGE (x)-[r:MONITOREA]->(p)
            SET r.metodo_match = 'ideal',
                r.supuesto     = 'Sensor asumido instalado en el mismo nivel del muro',
                r.caso_ideal   = true,
                r.timestamp    = datetime()
            """,
            sid=sensor["sensor_id"], storey=STOREY_ID,
        )
    return {"sensor": sensor, "relation": relation, "detalle": detalle}


CONSULTA_ARCO = """
MATCH (w:BimObject {global_id: $bim_id})
OPTIONAL MATCH (w)-[rn]->(n:NormativaArticulo)
  WHERE rn.caso_ideal = true
OPTIONAL MATCH (w)-[:PERTENECE_A]->(p:BimObject)<-[rm:MONITOREA]-(s:Sensor)
  WHERE rm.caso_ideal = true
RETURN w, p,
       collect(DISTINCT {articulo: n, relacion: type(rn), score: rn.score,
                         verificacion: rn.verificacion}) AS normativa,
       collect(DISTINCT {sensor: s, metodo: rm.metodo_match}) AS sensores
"""


def consulta_arco(store: Neo4jStore, bim_id: str) -> tuple[dict, float]:
    """Consulta por BimID, como la haría A.R.C.O. al apuntar un objeto en VR."""
    with store._driver.session(database=store._database) as s:
        s.run(CONSULTA_ARCO, bim_id=bim_id).consume()  # calentamiento de caché
        t0 = time.perf_counter()
        rec = s.run(CONSULTA_ARCO, bim_id=bim_id).single()
        ms = (time.perf_counter() - t0) * 1000
    return rec, ms


def imprimir_contexto(rec, ms: float) -> None:
    w, p = rec["w"], rec["p"]
    print()
    print("=" * 72)
    print(" CONTEXTO INTEGRADO PARA A.R.C.O.  (consulta por BimID)")
    print("=" * 72)
    print(f" BimID consultado : {w['global_id']}")
    print(f" Latencia consulta: {ms:.1f} ms  (requisito < 200 ms)")
    print()
    print("[BIM]")
    print(f"  Objeto   : {w['nombre']}  ({w['ifc_class']})")
    print(f"  Nivel    : {p['nombre'] if p else w['piso']}")
    print(f"  Material : {w.get('Material estructural') or w.get('material') or 'N/A'}")
    print(f"  Espesor  : {float(w['grosor']) * 100:.1f} cm   Altura: {w['altura']} m")
    print()
    print("[NORMATIVA]")
    for item in rec["normativa"]:
        n = item["articulo"]
        if n is None:
            continue
        print(f"  {n['id_articulo']} ({n['fuente']}) -> {item['relacion']}  score={item['score']}")
        print(f"  Verificación: {item['verificacion']}")
        print(f"  Texto: {n['texto'][:220]}...")
    print()
    print("[IoT]")
    for item in rec["sensores"]:
        s = item["sensor"]
        if s is None:
            continue
        print(f"  Sensor   : {s['sensor_id']}  ({s['tipo']}, {s.get('unidad', '')})")
        origen = "sintético" if s.get("es_sintetico") else "real"
        print(f"  Último valor: {s.get('ultimo_valor')} {s.get('unidad', '')}  @ {s.get('timestamp')} ({origen})")
        print(f"  Match    : {item['metodo']} (monitorea {p['nombre'] if p else 'nivel'})")
    print("=" * 72)


def main() -> None:
    print("Smart Auto-Linker – Caso ideal BIM + Normativa + IoT")
    print("-" * 72)

    bim = _load_json(config.BIM_CLEAN_JSON)
    normativa = _load_json(config.NORMATIVA_JSON)
    wall = _by_key(bim, "global_id", WALL_ID)
    storey = _by_key(bim, "global_id", STOREY_ID)
    article = _by_key(normativa, "id_articulo", ARTICLE_ID)

    print(f"[1/4] Datos reales cargados: {len(bim)} objetos BIM, {len(normativa)} artículos")
    print(f"      Muro   : {wall['nombre']} ({wall['piso']})")
    print(f"      Nivel  : {storey['nombre']}")
    print(f"      Artículo: {article['id_articulo']} – {article['parametro_regulado']}")

    print("[2/4] Búsqueda híbrida (vectorial + BM25) del muro contra la normativa...")
    engine = HybridSearchEngine(chroma_store=ChromaStore())
    engine.index_normativa(normativa)
    results = engine.search_normativa_for_bim(wall, top_k=50, theta=0.0)
    rank = next((r for r in results if r["doc"]["id_articulo"] == ARTICLE_ID), None)
    score = rank["score"] if rank else 0.0
    pos = rank["rank"] if rank else "fuera del top-50"
    print(f"      Score híbrido muro ↔ {ARTICLE_ID}: {score:.4f} (posición {pos})")

    with Neo4jStore() as store:
        print("[3/4] Escribiendo el caso ideal en Neo4j (MERGE idempotente)...")
        info = construir_caso(store, wall, storey, article, score)
        print(f"      Relación BIM→Normativa: {info['relation']} – {info['detalle']}")
        print(f"      Sensor vinculado: {info['sensor']['sensor_id']} → {storey['nombre']}")

        print("[4/4] Consulta A.R.C.O. por BimID...")
        rec, ms = consulta_arco(store, WALL_ID)
        imprimir_contexto(rec, ms)


if __name__ == "__main__":
    main()
