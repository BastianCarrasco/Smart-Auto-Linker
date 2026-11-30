"""
Módulo 5 – Extractor IoT desde Supabase PostgreSQL
===================================================
Extrae datos de sensores CleverTrack (combustible/maquinaria) y Acembee
(electricidad) desde la BD Supabase y los devuelve como nodos Sensor
normalizados para cargar en Neo4j.

Tablas origen:
  fact_electricity_measurements  – sensores Acembee
  fact_fuel_measurements         – sensores CleverTrack (combustible)
  fact_machine_telemetry         – sensores CleverTrack (maquinaria)

Output por sensor:
  {
    sensor_id:    str,    # único: "{tipo}_{id_original}"
    tipo:         str,    # electricity | fuel | telemetry
    unidad:       str,    # kWh | L | rpm
    ultimo_valor: float,
    timestamp:    str,    # ISO 8601
    nombre:       str,
  }

Nota sobre datos sintéticos:
  Los registros desde 01/11/2025 en adelante son ~30 % sintéticos.
  Se etiquetan en el campo `es_sintetico` según el umbral SYNTHETIC_CUTOFF.
"""

import json
import logging
import os
import sys
from datetime import datetime, timezone, date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

log = logging.getLogger(__name__)

SYNTHETIC_CUTOFF = date(2025, 11, 1)

# Candidatos de columnas por rol, en orden de preferencia
_ID_CANDIDATES  = ["sensor_id", "device_id", "vehicle_id", "machine_id", "meter_id", "id"]
_VAL_CANDIDATES = {
    "electricity": ["value", "energy_kwh", "active_power", "consumption", "kwh", "energy"],
    "fuel":        ["fuel_level", "fuel_liters", "fuel", "liters", "consumption", "value"],
    "telemetry":   ["rpm", "engine_rpm", "speed", "odometer", "value"],
}
_TS_CANDIDATES  = ["timestamp", "ts", "created_at", "time", "datetime", "measured_at"]


# ---------------------------------------------------------------------------
# Conexión
# ---------------------------------------------------------------------------

def _connect():
    try:
        import psycopg2
    except ImportError:
        raise ImportError(
            "Dependencia faltante: pip install psycopg2-binary"
        )
    return psycopg2.connect(
        host=config.IOT_SUPABASE_HOST,
        port=config.IOT_SUPABASE_PORT,
        dbname=config.IOT_SUPABASE_DB,
        user=config.IOT_SUPABASE_USER,
        password=config.IOT_SUPABASE_PASS,
        connect_timeout=15,
        sslmode="require",
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ts_iso(ts) -> str:
    if ts is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.isoformat()
    return str(ts)


def _is_synthetic(ts) -> bool:
    if ts is None:
        return False
    d = ts.date() if isinstance(ts, datetime) else None
    return d is not None and d >= SYNTHETIC_CUTOFF


def _find_col(cols: list[str], candidates: list[str]) -> str | None:
    lower = {c.lower(): c for c in cols}
    for c in candidates:
        if c.lower() in lower:
            return lower[c.lower()]
    return None


def _get_columns(cur, table: str) -> list[str]:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table,),
    )
    return [r[0] for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Extracción por tabla
# ---------------------------------------------------------------------------

def _extract_table(
    cur,
    table: str,
    tipo: str,
    id_col: str,
    val_col: str,
    ts_col: str,
    unidad: str,
) -> list[dict]:
    sensors = []
    try:
        cur.execute(
            f'SELECT DISTINCT "{id_col}" FROM "{table}" ORDER BY "{id_col}" LIMIT 500'
        )
        ids = [row[0] for row in cur.fetchall() if row[0] is not None]

        for sid in ids:
            cur.execute(
                f"""
                SELECT "{val_col}", "{ts_col}"
                FROM   "{table}"
                WHERE  "{id_col}" = %s
                  AND  "{val_col}" IS NOT NULL
                ORDER BY "{ts_col}" DESC
                LIMIT 1
                """,
                (sid,),
            )
            row = cur.fetchone()
            if not row:
                continue
            value, ts = row
            sensors.append({
                "sensor_id":    f"{tipo}_{sid}",
                "tipo":         tipo,
                "unidad":       unidad,
                "ultimo_valor": float(value) if value is not None else 0.0,
                "timestamp":    _ts_iso(ts),
                "nombre":       f"Sensor {tipo} #{sid}",
                "es_sintetico": _is_synthetic(ts),
            })

        log.info(f"  {table}: {len(sensors)} sensores extraídos")
    except Exception as e:
        log.error(f"Error extrayendo {table}: {e}")
    return sensors


# ---------------------------------------------------------------------------
# Modo sin conexión
# ---------------------------------------------------------------------------

def _load_snapshot() -> list[dict]:
    """Carga los sensores desde el snapshot JSON cuando no hay credenciales Supabase."""
    path = config.IOT_SNAPSHOT_JSON
    if not os.path.exists(path):
        log.warning("Sin credenciales Supabase ni snapshot IoT. El pipeline continuará sin IoT.")
        return []
    with open(path, encoding="utf-8") as f:
        sensors = json.load(f)
    log.info(
        f"Sin credenciales Supabase: usando snapshot IoT ({len(sensors)} sensores, "
        f"{sum(1 for s in sensors if s.get('es_sintetico'))} sintéticos)."
    )
    return sensors


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run() -> list[dict]:
    """
    Extrae todos los sensores IoT desde Supabase.

    Returns:
        Lista de nodos Sensor normalizados.
        Lista vacía si la conexión falla (el pipeline continúa sin IoT).
    """
    log.info("=" * 60)
    log.info("MÓDULO 5: Extractor IoT – Supabase PostgreSQL")
    log.info("=" * 60)

    if not (config.IOT_SUPABASE_HOST and config.IOT_SUPABASE_USER and config.IOT_SUPABASE_PASS):
        return _load_snapshot()

    log.info(f"Host: {config.IOT_SUPABASE_HOST}:{config.IOT_SUPABASE_PORT}")

    sensors: list[dict] = []

    try:
        conn = _connect()
        cur  = conn.cursor()
        log.info("Conexión Supabase exitosa.")

        tables = {
            "fact_electricity_measurements": "electricity",
            "fact_fuel_measurements":        "fuel",
            "fact_machine_telemetry":        "telemetry",
        }
        units = {"electricity": "kWh", "fuel": "L", "telemetry": "rpm"}

        for table, tipo in tables.items():
            cols = _get_columns(cur, table)
            if not cols:
                log.warning(f"  Tabla {table} no encontrada o sin columnas visibles.")
                continue

            log.info(f"  {table} columnas: {cols}")

            id_col  = _find_col(cols, _ID_CANDIDATES)
            val_col = _find_col(cols, _VAL_CANDIDATES[tipo])
            ts_col  = _find_col(cols, _TS_CANDIDATES)

            if not all([id_col, val_col, ts_col]):
                log.warning(
                    f"  {table}: no se detectaron columnas clave "
                    f"(id={id_col}, val={val_col}, ts={ts_col}). "
                    "Ajusta _ID_CANDIDATES / _VAL_CANDIDATES en module5."
                )
                continue

            log.info(f"  {table}: usando id={id_col}, val={val_col}, ts={ts_col}")
            sensors += _extract_table(cur, table, tipo, id_col, val_col, ts_col, units[tipo])

        cur.close()
        conn.close()

    except Exception as e:
        log.error(f"IoT Extractor falló: {e}")
        log.warning("El pipeline continuará sin datos IoT.")
        return []

    log.info(
        f"IoT Extractor completado: {len(sensors)} sensores "
        f"({sum(1 for s in sensors if s.get('es_sintetico'))} sintéticos)"
    )
    return sensors


def inspect_schema() -> None:
    """Imprime el schema completo de las 3 tablas IoT. Útil para depuración."""
    try:
        conn = _connect()
        cur  = conn.cursor()
        for table in ["fact_electricity_measurements", "fact_fuel_measurements", "fact_machine_telemetry"]:
            cols = _get_columns(cur, table)
            print(f"\n{table}:")
            for c in cols:
                print(f"  {c}")
            cur.execute(f'SELECT * FROM "{table}" LIMIT 2')
            rows = cur.fetchall()
            if rows:
                print(f"  Ejemplo: {rows[0]}")
        cur.close()
        conn.close()
    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    import sys
    if "--inspect" in sys.argv:
        inspect_schema()
    else:
        result = run()
        print(f"\n{len(result)} sensores extraídos")
        for s in result[:5]:
            print(f"  {s}")
