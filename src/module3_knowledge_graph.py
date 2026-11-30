"""
Módulo 3 – Constructor del Grafo de Conocimiento BIM-Normativa (Neo4j)
=======================================================================
Construye el grafo de conocimiento persistido en Neo4j a partir de los
resultados de la búsqueda híbrida (Módulo 2).

Nodos:
  BimObject         – elementos constructivos extraídos del IFC/CSV
  NormativaArticulo – artículos del Decreto 49 / OGUC

Relaciones:
  CUMPLE_CON              – score >= SCORE_CUMPLE_MIN  (0.75)
  REQUIERE_VERIFICACION   – score >= SCORE_REQUIERE_MIN (0.45)

A diferencia del proyecto original (que usaba NetworkX en memoria),
esta versión escribe directamente en Neo4j para persistencia real.
"""

import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from neo4j_store import Neo4jStore, REL_CUMPLE_CON, REL_REQUIERE_VERIFICACION

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes de scoring (exportadas para uso en pipeline.py)
# ---------------------------------------------------------------------------
SCORE_CUMPLE_MIN   = config.SCORE_CUMPLE_MIN    # 0.75
SCORE_REQUIERE_MIN = config.SCORE_REQUIERE_MIN  # 0.45


class KnowledgeGraphBuilder:
    """
    Constructor del grafo de conocimiento BIM-Normativa sobre Neo4j.

    Coordina el upsert masivo de nodos y la creación de relaciones
    semánticas a partir de los resultados del motor de búsqueda híbrida.

    Uso típico:
        with Neo4jStore() as store:
            builder = KnowledgeGraphBuilder(neo4j_store=store)
            builder.populate_from_search_results(bim_objects, articulos, search_results)
            print(builder.summary())
    """

    def __init__(self, neo4j_store: Neo4jStore | None = None) -> None:
        """
        Args:
            neo4j_store: instancia de Neo4jStore; si None, se crea una nueva
                         (el caller es responsable de cerrarla).
        """
        self._store        = neo4j_store
        self._owns_store   = neo4j_store is None
        self._link_count   = 0
        self._bim_count    = 0
        self._norm_count   = 0

        if self._owns_store:
            try:
                self._store = Neo4jStore()
            except Exception as e:
                log.warning(f"No se pudo conectar a Neo4j: {e}. El grafo será solo estadístico.")
                self._store = None

    def close(self) -> None:
        """Cierra el Neo4jStore si fue creado internamente."""
        if self._owns_store and self._store is not None:
            self._store.close()
            self._store = None

    # ------------------------------------------------------------------
    # Población del grafo
    # ------------------------------------------------------------------

    def populate_from_search_results(
        self,
        bim_objects:    list[dict],
        articulos:      list[dict],
        search_results: list[list[dict]],
    ) -> None:
        """
        Llena el grafo Neo4j a partir de los resultados del motor de búsqueda.

        Proceso:
          1. Upsert de todos los nodos BimObject.
          2. Upsert de todos los nodos NormativaArticulo.
          3. Para cada vinculación con score >= SCORE_REQUIERE_MIN:
               - score >= SCORE_CUMPLE_MIN   → relación CUMPLE_CON
               - score >= SCORE_REQUIERE_MIN → relación REQUIERE_VERIFICACION

        Args:
            bim_objects:    lista de objetos BIM limpios.
            articulos:      lista de artículos normativos.
            search_results: lista paralela a bim_objects; cada elemento es la
                            lista de resultados search_normativa_for_bim() para ese BIM.
        """
        self._bim_count  = len(bim_objects)
        self._norm_count = len(articulos)
        self._link_count = 0

        if self._store is None:
            log.warning("Sin conexión Neo4j. populate_from_search_results solo actualizará contadores.")
            for results in search_results:
                for r in results:
                    if r["score"] >= SCORE_REQUIERE_MIN:
                        self._link_count += 1
            return

        log.info(f"Upserting {len(bim_objects)} nodos BimObject en Neo4j...")
        for obj in bim_objects:
            try:
                self._store.upsert_bim_object(obj)
            except Exception as e:
                log.error(f"Error upsert BimObject {obj.get('global_id')}: {e}")

        log.info(f"Upserting {len(articulos)} nodos NormativaArticulo en Neo4j...")
        for art in articulos:
            try:
                self._store.upsert_normativa(art)
            except Exception as e:
                log.error(f"Error upsert NormativaArticulo {art.get('id_articulo')}: {e}")

        log.info("Creando relaciones BIM → Normativa en Neo4j...")
        for obj, results in zip(bim_objects, search_results):
            global_id = obj["global_id"]
            for r in results:
                score       = r["score"]
                id_articulo = r["doc"]["id_articulo"]

                if score >= SCORE_CUMPLE_MIN:
                    relation = REL_CUMPLE_CON
                elif score >= SCORE_REQUIERE_MIN:
                    relation = REL_REQUIERE_VERIFICACION
                else:
                    continue

                try:
                    self._store.upsert_link(global_id, id_articulo, relation, score)
                    self._link_count += 1
                except Exception as e:
                    log.error(f"Error upsert link {global_id} → {id_articulo}: {e}")

        log.info(
            f"Grafo construido: {self._bim_count} BimObjects, "
            f"{self._norm_count} NormativaArticulos, "
            f"{self._link_count} relaciones."
        )

    # ------------------------------------------------------------------
    # Sensores IoT (match forzado BIM ↔ Sensor)
    # ------------------------------------------------------------------

    def populate_sensors(
        self,
        sensors:     list[dict],
        bim_objects: list[dict],
    ) -> None:
        """
        Upsert de nodos Sensor en Neo4j y creación de relaciones MONITOREA.

        Match forzado (los sensores no son del mismo edificio que el BIM):
          - electricity → se asigna a todos los IfcSpace del modelo
          - fuel        → se asigna a todos los IfcBuildingStorey
          - telemetry   → se asigna a todos los IfcBuildingStorey
          Si no hay objetos del tipo objetivo, se asigna al primer BimObject.

        Args:
            sensors:     lista de nodos Sensor del módulo 5.
            bim_objects: lista de objetos BIM del módulo 1.
        """
        if not sensors:
            log.info("populate_sensors: sin sensores IoT, se omite el paso.")
            return

        # Índice BIM por tipo IFC para el match forzado
        by_type: dict[str, list[str]] = {}
        for obj in bim_objects:
            ifc = obj.get("ifc_class", "")
            by_type.setdefault(ifc, []).append(obj["global_id"])

        targets = {
            "electricity": by_type.get("IfcSpace",          []) or (
                           [bim_objects[0]["global_id"]] if bim_objects else []),
            "fuel":        by_type.get("IfcBuildingStorey",  []) or (
                           [bim_objects[0]["global_id"]] if bim_objects else []),
            "telemetry":   by_type.get("IfcBuildingStorey",  []) or (
                           [bim_objects[0]["global_id"]] if bim_objects else []),
        }

        if self._store is None:
            log.warning("populate_sensors: sin conexión Neo4j, solo contadores.")
            return

        log.info(f"Upserting {len(sensors)} nodos Sensor en Neo4j...")
        for s in sensors:
            try:
                self._store.upsert_sensor(s)
            except Exception as e:
                log.error(f"Error upsert Sensor {s.get('sensor_id')}: {e}")

        log.info("Creando relaciones MONITOREA (Sensor → BimObject)...")
        rel_count = 0
        for s in sensors:
            tipo = s.get("tipo", "electricity")
            for gid in targets.get(tipo, []):
                try:
                    self._store.upsert_monitorea(s["sensor_id"], gid)
                    rel_count += 1
                except Exception as e:
                    log.error(
                        f"Error MONITOREA {s['sensor_id']} → {gid}: {e}"
                    )

        log.info(
            f"Sensores IoT integrados: {len(sensors)} Sensor, "
            f"{rel_count} relaciones MONITOREA (match forzado)."
        )

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------

    def get_normativa_for_bim(self, global_id: str) -> list[dict]:
        """
        Devuelve los artículos normativos vinculados a un objeto BIM.

        Args:
            global_id: identificador único del BimObject.

        Returns:
            Lista de dicts con: id_articulo, fuente, tipo_elemento,
            parametro_regulado, texto, relation, score.
        """
        if self._store is None:
            log.warning("get_normativa_for_bim: sin conexión Neo4j.")
            return []
        return self._store.get_normativa_for_bim(global_id)

    # ------------------------------------------------------------------
    # Resumen
    # ------------------------------------------------------------------

    def summary(self) -> str:
        """
        Devuelve un string con estadísticas del grafo.
        Si Neo4j está disponible, consulta las cifras reales;
        de lo contrario usa los contadores internos.
        """
        if self._store is not None:
            try:
                stats = self._store.stats()
                return (
                    f"Neo4j: {stats.get('bim_nodes', 0)} BimObjects, "
                    f"{stats.get('normativa_nodes', 0)} NormativaArticulos, "
                    f"{stats.get('cumple_edges', 0)} CUMPLE_CON, "
                    f"{stats.get('requiere_edges', 0)} REQUIERE_VERIFICACION"
                )
            except Exception as e:
                log.warning(f"No se pudo consultar estadísticas de Neo4j: {e}")

        return (
            f"(en memoria) {self._bim_count} BimObjects, "
            f"{self._norm_count} NormativaArticulos, "
            f"{self._link_count} vinculaciones"
        )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    bim_objs = [
        {"global_id": "A1B2C3", "ifc_class": "IfcWall", "nombre": "Muro exterior",
         "piso": "Piso 1", "propiedades": {"material": "hormigon armado", "grosor": 0.20}},
    ]
    arts = [
        {"id_articulo": "D49-Art5.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcWall", "parametro_regulado": "grosor_minimo",
         "texto": "Los muros de carga de hormigón armado deben tener grosor mínimo de 0.15m.",
         "pagina": 12, "capitulo": "Título II"},
    ]
    search_results = [[{"doc": arts[0], "score": 0.87}]]

    builder = KnowledgeGraphBuilder()
    builder.populate_from_search_results(bim_objs, arts, search_results)
    print(builder.summary())
    print(builder.get_normativa_for_bim("A1B2C3"))
    builder.close()
