"""
Neo4jStore – Wrapper para Neo4j
================================
Encapsula todas las operaciones sobre la base de datos Neo4j:
  - Gestión del driver (context manager)
  - Aplicación del schema (constraints e índices)
  - Upsert de nodos BimObject y NormativaArticulo
  - Creación de relaciones CUMPLE_CON / REQUIERE_VERIFICACION
  - Consultas de normativa por objeto BIM
  - Estadísticas del grafo

Relaciones admitidas:
  CUMPLE_CON              – score >= SCORE_CUMPLE_MIN  (0.75)
  REQUIERE_VERIFICACION   – score >= SCORE_REQUIERE_MIN (0.45)
"""

import logging
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

log = logging.getLogger(__name__)

try:
    from neo4j import GraphDatabase, exceptions as neo4j_exceptions
    NEO4J_AVAILABLE = True
except ImportError:
    NEO4J_AVAILABLE = False
    log.warning("neo4j driver no disponible. Instala con: pip install neo4j")


# ---------------------------------------------------------------------------
# Tipos de relaciones (deben coincidir con db/schema.cypher)
# ---------------------------------------------------------------------------
REL_CUMPLE_CON            = "CUMPLE_CON"
REL_REQUIERE_VERIFICACION = "REQUIERE_VERIFICACION"


class Neo4jStore:
    """
    Wrapper sobre el driver neo4j que expone operaciones de alto nivel
    para el modelo BIM-Normativa.

    Uso como context manager:
        with Neo4jStore() as store:
            store.upsert_bim_object(obj)

    O manualmente:
        store = Neo4jStore()
        store.upsert_bim_object(obj)
        store.close()
    """

    def __init__(
        self,
        uri: str = config.NEO4J_URI,
        user: str = config.NEO4J_USER,
        password: str = config.NEO4J_PASSWORD,
        database: str = config.NEO4J_DATABASE,
    ) -> None:
        if not NEO4J_AVAILABLE:
            raise ImportError("neo4j driver no disponible. Ejecuta: pip install neo4j")
        if not password:
            log.warning(
                "NEO4J_PASSWORD no configurado. Configura la variable de entorno "
                "o crea un archivo .env con NEO4J_PASSWORD=tu_password."
            )
        self._driver = GraphDatabase.driver(uri, auth=(user, password))
        self._database = database
        log.info(f"Neo4jStore conectado a {uri} (db: {database})")

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> "Neo4jStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        """Cierra el driver de Neo4j."""
        if self._driver:
            self._driver.close()
            log.info("Neo4jStore: driver cerrado.")

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def run_schema(self) -> None:
        """
        Ejecuta las constraints e índices definidos en db/schema.cypher.
        Las sentencias se extraen del archivo Cypher y se ejecutan una a una,
        ignorando comentarios y líneas vacías.
        """
        schema_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "db", "schema.cypher"
        )

        if not os.path.exists(schema_path):
            log.warning(f"Schema file no encontrado: {schema_path}")
            self._run_inline_schema()
            return

        with open(schema_path, encoding="utf-8") as f:
            content = f.read()

        # Extraer sentencias (entre ; inclusive)
        statements = [s.strip() for s in content.split(";") if s.strip()]
        # Filtrar líneas que son solo comentarios
        executable = []
        for stmt in statements:
            lines = [l for l in stmt.split("\n") if l.strip() and not l.strip().startswith("//")]
            if lines:
                executable.append("\n".join(lines))

        log.info(f"Ejecutando {len(executable)} sentencias de schema...")
        with self._driver.session(database=self._database) as session:
            for stmt in executable:
                try:
                    session.run(stmt)
                except Exception as e:
                    # Las sentencias IF NOT EXISTS son idempotentes; ignorar duplicados
                    log.debug(f"Schema stmt ignorada (posiblemente ya existe): {e}")

        log.info("Schema Neo4j aplicado correctamente.")

    def _run_inline_schema(self) -> None:
        """Crea constraints mínimos directamente sin leer el archivo .cypher."""
        stmts = [
            "CREATE CONSTRAINT bim_global_id IF NOT EXISTS FOR (b:BimObject) REQUIRE b.global_id IS UNIQUE",
            "CREATE CONSTRAINT normativa_id_articulo IF NOT EXISTS FOR (n:NormativaArticulo) REQUIRE n.id_articulo IS UNIQUE",
            "CREATE INDEX bim_ifc_class IF NOT EXISTS FOR (b:BimObject) ON (b.ifc_class)",
            "CREATE INDEX bim_piso IF NOT EXISTS FOR (b:BimObject) ON (b.piso)",
            "CREATE INDEX normativa_fuente IF NOT EXISTS FOR (n:NormativaArticulo) ON (n.fuente)",
            "CREATE INDEX normativa_tipo_elemento IF NOT EXISTS FOR (n:NormativaArticulo) ON (n.tipo_elemento)",
        ]
        with self._driver.session(database=self._database) as session:
            for stmt in stmts:
                try:
                    session.run(stmt)
                except Exception as e:
                    log.debug(f"Schema inline ignorada: {e}")
        log.info("Schema inline aplicado.")

    # ------------------------------------------------------------------
    # Upsert de nodos
    # ------------------------------------------------------------------

    def upsert_bim_object(self, obj: dict) -> None:
        """
        Crea o actualiza un nodo BimObject en Neo4j.

        El nodo se identifica por global_id (constraint único).
        Se almacenan: ifc_class, nombre, piso, y las propiedades planas del dict.
        """
        props = obj.get("propiedades", {})
        # Aplanar propiedades simples (excluir dicts anidados)
        flat_props: dict[str, Any] = {
            k: v for k, v in props.items()
            if isinstance(v, (str, int, float, bool))
        }

        cypher = """
        MERGE (b:BimObject {global_id: $global_id})
        SET b.ifc_class = $ifc_class,
            b.nombre    = $nombre,
            b.piso      = $piso,
            b.material  = $material,
            b.grosor    = $grosor,
            b.altura    = $altura,
            b.area      = $area
        """
        params = {
            "global_id": obj["global_id"],
            "ifc_class": obj.get("ifc_class", ""),
            "nombre":    obj.get("nombre", ""),
            "piso":      obj.get("piso", ""),
            "material":  flat_props.get("material", ""),
            "grosor":    flat_props.get("grosor", None),
            "altura":    flat_props.get("altura", None),
            "area":      flat_props.get("area", None),
        }

        # Agregar propiedades extra como SET dinámico
        # Los nombres de parámetros Cypher no admiten espacios ni caracteres especiales,
        # por eso se sanitiza el nombre de parámetro (p_N) mantiendo la clave original con backticks.
        extra_keys = [k for k in flat_props if k not in ("material", "grosor", "altura", "area")]
        if extra_keys:
            set_parts = []
            for i, k in enumerate(extra_keys):
                param_name = f"ep{i}"
                set_parts.append(f"b.`{k}` = ${param_name}")
                params[param_name] = flat_props[k]
            cypher += ", " + ", ".join(set_parts)

        with self._driver.session(database=self._database) as session:
            session.run(cypher, **params)

    def upsert_normativa(self, art: dict) -> None:
        """
        Crea o actualiza un nodo NormativaArticulo en Neo4j.
        El nodo se identifica por id_articulo (constraint único).
        """
        cypher = """
        MERGE (n:NormativaArticulo {id_articulo: $id_articulo})
        SET n.fuente             = $fuente,
            n.tipo_elemento      = $tipo_elemento,
            n.parametro_regulado = $parametro_regulado,
            n.texto              = $texto,
            n.pagina             = $pagina,
            n.capitulo           = $capitulo
        """
        with self._driver.session(database=self._database) as session:
            session.run(
                cypher,
                id_articulo        = art["id_articulo"],
                fuente             = art.get("fuente", ""),
                tipo_elemento      = art.get("tipo_elemento", ""),
                parametro_regulado = art.get("parametro_regulado", ""),
                texto              = art.get("texto", "")[:2000],  # truncar textos muy largos
                pagina             = art.get("pagina", 0),
                capitulo           = art.get("capitulo", ""),
            )

    # ------------------------------------------------------------------
    # Upsert de relaciones
    # ------------------------------------------------------------------

    def upsert_link(
        self,
        global_id: str,
        id_articulo: str,
        relation: str,
        score: float,
    ) -> None:
        """
        Crea o actualiza una relación BimObject → NormativaArticulo.

        Args:
            global_id:   global_id del BimObject de origen.
            id_articulo: id_articulo del NormativaArticulo de destino.
            relation:    'CUMPLE_CON' o 'REQUIERE_VERIFICACION'.
            score:       puntuación de relevancia [0, 1].

        Raises:
            ValueError: si relation no es una de las admitidas.
        """
        valid_relations = {REL_CUMPLE_CON, REL_REQUIERE_VERIFICACION}
        rel_upper = relation.upper()
        if rel_upper not in valid_relations:
            raise ValueError(
                f"Relación '{relation}' no válida. Use: {valid_relations}"
            )

        cypher = f"""
        MATCH (b:BimObject {{global_id: $global_id}})
        MATCH (n:NormativaArticulo {{id_articulo: $id_articulo}})
        MERGE (b)-[r:{rel_upper}]->(n)
        SET r.score     = $score,
            r.timestamp = datetime()
        """
        with self._driver.session(database=self._database) as session:
            session.run(
                cypher,
                global_id   = global_id,
                id_articulo = id_articulo,
                score       = round(float(score), 4),
            )

    def upsert_sensor(self, sensor: dict) -> None:
        """Crea o actualiza un nodo Sensor en Neo4j."""
        cypher = """
        MERGE (s:Sensor {sensor_id: $sensor_id})
        SET s.tipo         = $tipo,
            s.unidad       = $unidad,
            s.ultimo_valor = $ultimo_valor,
            s.timestamp    = $timestamp,
            s.nombre       = $nombre,
            s.es_sintetico = $es_sintetico
        """
        with self._driver.session(database=self._database) as session:
            session.run(
                cypher,
                sensor_id    = sensor["sensor_id"],
                tipo         = sensor.get("tipo", ""),
                unidad       = sensor.get("unidad", ""),
                ultimo_valor = float(sensor.get("ultimo_valor", 0.0)),
                timestamp    = sensor.get("timestamp", ""),
                nombre       = sensor.get("nombre", ""),
                es_sintetico = bool(sensor.get("es_sintetico", False)),
            )

    def upsert_monitorea(self, sensor_id: str, global_id: str) -> None:
        """Crea o actualiza la relación MONITOREA (Sensor → BimObject)."""
        cypher = """
        MATCH (s:Sensor    {sensor_id: $sensor_id})
        MATCH (b:BimObject {global_id: $global_id})
        MERGE (s)-[r:MONITOREA]->(b)
        SET r.metodo_match = 'forzado',
            r.timestamp    = datetime()
        """
        with self._driver.session(database=self._database) as session:
            session.run(cypher, sensor_id=sensor_id, global_id=global_id)

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------

    def get_normativa_for_bim(self, global_id: str) -> list[dict]:
        """
        Devuelve todos los artículos normativos vinculados al objeto BIM,
        junto con el tipo de relación y el score.

        Returns:
            Lista de dicts con: id_articulo, fuente, tipo_elemento,
            parametro_regulado, texto, relation, score.
        """
        cypher = """
        MATCH (b:BimObject {global_id: $global_id})-[r]->(n:NormativaArticulo)
        WHERE type(r) IN ['CUMPLE_CON', 'REQUIERE_VERIFICACION']
        RETURN n.id_articulo        AS id_articulo,
               n.fuente             AS fuente,
               n.tipo_elemento      AS tipo_elemento,
               n.parametro_regulado AS parametro_regulado,
               n.texto              AS texto,
               type(r)              AS relation,
               r.score              AS score
        ORDER BY r.score DESC
        """
        with self._driver.session(database=self._database) as session:
            result = session.run(cypher, global_id=global_id)
            return [dict(record) for record in result]

    def stats(self) -> dict:
        """
        Devuelve estadísticas del grafo.

        Returns:
            Dict con: bim_nodes, normativa_nodes, cumple_con_edges,
            requiere_verificacion_edges, total_edges.
        """
        cypher = """
        OPTIONAL MATCH (b:BimObject)
        WITH count(b) AS bim_nodes
        OPTIONAL MATCH (n:NormativaArticulo)
        WITH bim_nodes, count(n) AS normativa_nodes
        OPTIONAL MATCH ()-[r1:CUMPLE_CON]->()
        WITH bim_nodes, normativa_nodes, count(r1) AS cumple_edges
        OPTIONAL MATCH ()-[r2:REQUIERE_VERIFICACION]->()
        RETURN bim_nodes, normativa_nodes, cumple_edges,
               count(r2) AS requiere_edges,
               cumple_edges + count(r2) AS total_edges
        """
        with self._driver.session(database=self._database) as session:
            result = session.run(cypher)
            record = result.single()
            if record:
                return dict(record)
            return {
                "bim_nodes": 0,
                "normativa_nodes": 0,
                "cumple_edges": 0,
                "requiere_edges": 0,
                "total_edges": 0,
            }

    def clear_all(self) -> None:
        """
        Elimina TODOS los nodos y relaciones del grafo.
        USAR CON CUIDADO – solo en entornos de desarrollo/testing.
        """
        log.warning("Neo4jStore.clear_all(): eliminando todos los datos del grafo.")
        with self._driver.session(database=self._database) as session:
            session.run("MATCH (n) DETACH DELETE n")
        log.info("Grafo limpiado.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    print("Neo4jStore – test de conexión")
    print(f"URI: {config.NEO4J_URI} | User: {config.NEO4J_USER}")
    print("Asegúrate de que Neo4j está corriendo y NEO4J_PASSWORD está configurado.")
    try:
        with Neo4jStore() as store:
            stats = store.stats()
            print(f"Estadísticas del grafo: {stats}")
    except Exception as e:
        print(f"Error de conexión: {e}")
