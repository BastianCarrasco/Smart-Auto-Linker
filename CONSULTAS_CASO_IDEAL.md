# Consultas — Caso ideal BIM + Normativa + IoT

Consultas Cypher para probar el caso ideal en **Neo4j Desktop → Query**, sobre la base configurada
en `NEO4J_DATABASE` del archivo `.env` (por defecto `neo4j`).

## 0. Preparación

1. En Neo4j Desktop, iniciar la instancia local (estado **RUNNING**) y haber corrido el pipeline
   (`python src\pipeline.py`), según el `README.md`.
2. Crear o actualizar el caso ideal desde la raíz del repo:

   ```powershell
   python scripts\caso_ideal.py
   ```

   El script es idempotente (MERGE): se puede correr las veces que sea necesario. Todo lo que crea
   queda marcado con `caso_ideal = true` y no altera el grafo generado por el pipeline.

3. En Query, seleccionar la base configurada en `NEO4J_DATABASE` (por ejemplo `:use neo4j`).

### Datos del caso ideal

| Fuente | Dato real | Supuesto ideal |
|---|---|---|
| BIM | Muro `0vfI4X7QDAQ8Z4IPIseDNO`, albañilería de ladrillo cerámico macizo, 15,4 cm, Nivel 1 | — |
| Normativa | OGUC Art. 5.6.2: espesor mínimo de muros de albañilería, 14 cm interiores y 20 cm exteriores | — |
| IoT | Sensor `electricity_3` (Acembee, kWh) | Instalado en el Nivel 1, el mismo nivel del muro |

Estructura esperada:

```
(:Sensor)-[:MONITOREA]->(Nivel 1:BimObject)<-[:PERTENECE_A]-(Muro:BimObject)-[:CUMPLE_CON]->(:NormativaArticulo)
```

---

## 1. Estilo del grafo (una sola vez)

Hace que las aristas muestren el **tipo de relación** y que los nodos muestren un identificador legible.
Para volver al estilo por defecto: `:style reset`.

```
:style
node {
  diameter: 65px;
  color: #A5ABB6;
  border-color: #9AA1AC;
  border-width: 2px;
  text-color-internal: #FFFFFF;
  font-size: 11px;
}
relationship {
  color: #A5ABB6;
  shaft-width: 2px;
  font-size: 10px;
  padding: 3px;
  text-color-external: #000000;
  text-color-internal: #FFFFFF;
  caption: "<type>";
}
node.BimObject {
  color: #68BDF6;
  border-color: #5CA8DB;
  text-color-internal: #FFFFFF;
  caption: "{ifc_class}";
}
node.NormativaArticulo {
  color: #6DCE9E;
  border-color: #60B58B;
  text-color-internal: #FFFFFF;
  caption: "{id_articulo}";
}
node.Sensor {
  color: #FF756E;
  border-color: #E06760;
  text-color-internal: #FFFFFF;
  caption: "{sensor_id}";
}
relationship.MONITOREA {
  caption: "<type>";
}
relationship.PERTENECE_A {
  caption: "<type>";
}
relationship.CUMPLE_CON {
  caption: "<type>";
}
```

Para ver los nombres de los objetos ("Nivel 1", "Muro básico…") en lugar de la clase IFC, cambiar
`{ifc_class}` por `{nombre}` en `node.BimObject`.

---

## 2. Grafo del caso ideal

**Resultado esperado:** 4 nodos y 3 aristas (CUMPLE_CON, PERTENECE_A, MONITOREA).

```cypher
MATCH p = (w:BimObject {global_id: "0vfI4X7QDAQ8Z4IPIseDNO"})-[r]-(x)
WHERE r.caso_ideal = true
OPTIONAL MATCH q = (x)<-[m:MONITOREA {caso_ideal: true}]-(s:Sensor)
RETURN p, q
```

---

## 3. Consulta A.R.C.O. por BimID (tabla)

Es la consulta que haría A.R.C.O. al apuntar el muro en VR.
**Resultado esperado:** 1 fila, `CUMPLE_CON`, score 0.8585, sensor `electricity_3`.

```cypher
MATCH (w:BimObject {global_id: "0vfI4X7QDAQ8Z4IPIseDNO"})-[c:CUMPLE_CON {caso_ideal: true}]->(n:NormativaArticulo)
MATCH (w)-[:PERTENECE_A]->(p)<-[m:MONITOREA {caso_ideal: true}]-(s:Sensor)
RETURN w.nombre AS muro, w.`Material estructural` AS material, w.grosor * 100 AS espesor_cm,
       n.id_articulo AS articulo, type(c) AS relacion, c.score AS score, c.verificacion AS verificacion,
       p.nombre AS nivel, s.sensor_id AS sensor, s.ultimo_valor AS valor_kWh, m.metodo_match AS match
```

> Sin el filtro `{caso_ideal: true}` en CUMPLE_CON aparecen 3 filas: las otras dos (OGUC 5.7.3 y
> 5.7.11) son vínculos que generó el pipeline para el mismo muro y tienen `verificacion = null`.

---

## 4. Multi-salto: del sensor a la normativa

*"¿Qué normativa aplica a los elementos del nivel que monitorea este sensor?"*
Recorre IoT → BIM → Normativa en 3 saltos, algo que un RAG vectorial no puede hacer.

**Resultado esperado:** 3 artículos (5.7.3, 5.6.2 y 5.7.11).

```cypher
MATCH (s:Sensor {sensor_id: 'electricity_3'})-[:MONITOREA {caso_ideal: true}]->(nivel:BimObject)
      <-[:PERTENECE_A]-(e:BimObject)-[c:CUMPLE_CON]->(n:NormativaArticulo)
RETURN s.sensor_id AS sensor, nivel.nombre AS nivel, e.ifc_class AS elemento,
       n.id_articulo AS articulo, c.score AS score
ORDER BY score DESC
```

---

## 5. Auditoría normativa de los muros de albañilería

Aplica la regla del Art. 5.6.2 a los 11 muros de albañilería del modelo.

> Nota: las medidas vienen de `data/processed/bim_clean.json` (en metros). Si algún muro aparece
> con espesores de ~1,5 cm, el grafo se pobló con datos antiguos: vuelve a correr el pipeline.

**Resultado esperado:** 11 muros, todos `CUMPLE` (15,4 cm ≥ 14 cm).

```cypher
MATCH (w:BimObject {ifc_class: 'IfcWall'})
WHERE w.nombre CONTAINS 'albañiler'
WITH w, CASE WHEN w.es_exterior THEN 0.20 ELSE 0.14 END AS minimo
RETURN w.global_id AS muro, w.piso AS piso, round(w.grosor * 100, 1) AS espesor_cm,
       round(minimo * 100) AS minimo_cm,
       CASE WHEN w.grosor >= minimo THEN 'CUMPLE' ELSE 'NO CUMPLE' END AS estado
ORDER BY estado DESC, piso
```

---

## 6. Contexto JSON para el LLM de A.R.C.O.

Devuelve un único objeto compacto con lo que entraría al prompt (ver en pestaña **RAW**).
Sirve para argumentar la reducción de tokens frente a enviar documentos completos.

```cypher
MATCH (w:BimObject {global_id: '0vfI4X7QDAQ8Z4IPIseDNO'})
OPTIONAL MATCH (w)-[c:CUMPLE_CON {caso_ideal: true}]->(n:NormativaArticulo)
OPTIONAL MATCH (w)-[:PERTENECE_A]->(p)<-[:MONITOREA {caso_ideal: true}]-(s:Sensor)
WITH w, p,
     collect(DISTINCT {articulo: n.id_articulo, relacion: type(c),
                       score: c.score, verificacion: c.verificacion}) AS normativa,
     collect(DISTINCT {sensor: s.sensor_id, tipo: s.tipo,
                       valor: s.ultimo_valor, unidad: s.unidad}) AS iot
RETURN {
  bim: {id: w.global_id, clase: w.ifc_class, material: w.`Material estructural`,
        espesor_m: w.grosor, nivel: p.nombre},
  normativa: normativa,
  iot: iot
} AS contexto_arco
```

---

## 7. Esquema del grafo (ontología)

Dibuja los tipos de nodo y de relación presentes en la base.
**Resultado esperado:** BimObject, NormativaArticulo, Sensor; CUMPLE_CON, REQUIERE_VERIFICACION,
MONITOREA, PERTENECE_A.

```cypher
CALL db.schema.visualization()
```

---

## 8. Limpieza (opcional)

Elimina solo lo creado por el caso ideal (no toca el grafo del pipeline):

```cypher
MATCH ()-[r {caso_ideal: true}]->() DELETE r;
```

```cypher
MATCH (n {caso_ideal: true}) REMOVE n.caso_ideal;
```

---

## Capturas

Las capturas del caso ideal están en `capturas_caso_ideal/`:

| Archivo | Contenido |
|---|---|
| `01_terminal_caso_ideal.png` | Ejecución de `scripts\caso_ideal.py` (score 0.8585, latencia ~10 ms) |
| `02_grafo_caso_ideal.png` | Grafo del caso ideal (sección 2) |
| `03_tabla_consulta_arco.png` | Tabla de la consulta A.R.C.O. (sección 3) |
