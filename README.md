# Smart Auto-Linker — Manual de instalación y uso

Pipeline ETL semántico que integra **modelos BIM (IFC)**, **normativa chilena de construcción
(OGUC y Decreto 49)** y **datos de sensores IoT** en un **grafo de conocimiento Neo4j**, consultable
por identificador BIM. Está pensado como capa de contexto para el co-piloto de realidad virtual
**A.R.C.O.** (Augmented Reasoning for Construction Operations).

> Proyecto de Título — Ingeniería Civil Informática, PUCV, 2026
> Autor: Bastian Carrasco Varas · Profesora referente: Pamela Hermosilla · Correferente: Felipe Muñoz
> Tema propuesto por Mathias Proboste (UPC Barcelona / CIMNE), desarrollador de A.R.C.O.

El informe completo está en [`informe/Informe_Smart_Auto_Linker.pdf`](informe/Informe_Smart_Auto_Linker.pdf).

---

## Índice

1. [Contenido del paquete](#1-contenido-del-paquete)
2. [Cómo funciona](#2-cómo-funciona)
3. [Requisitos](#3-requisitos)
4. [Instalación](#4-instalación)
5. [Configuración (.env)](#5-configuración-env)
6. [Uso](#6-uso)
7. [Ver el grafo en Neo4j](#7-ver-el-grafo-en-neo4j)
8. [Caso ideal integrado](#8-caso-ideal-integrado)
9. [Resultados de la validación](#9-resultados-de-la-validación)
10. [Limitaciones conocidas](#10-limitaciones-conocidas)
11. [Problemas comunes](#11-problemas-comunes)

---

## 1. Contenido del paquete

```
Smart-Auto-Linker/
├── README.md                     ← este manual
├── CONSULTAS_CASO_IDEAL.md       ← consultas Cypher listas para probar
├── instalar.ps1                  ← instalador (entorno virtual + dependencias + .env)
├── requirements.txt              ← dependencias Python
├── .env.example                  ← plantilla de configuración
├── config.py                     ← configuración central (rutas, umbrales, conexiones)
├── informe/
│   └── Informe_Smart_Auto_Linker.pdf
├── src/                          ← código del pipeline
│   ├── pipeline.py               ← orquestador (punto de entrada)
│   ├── module1_extractor.py      ← Módulo 1: extracción y limpieza IFC/CSV
│   ├── module2_hybrid_search.py  ← Módulo 2: búsqueda híbrida (embeddings + BM25)
│   ├── module3_knowledge_graph.py← Módulo 3: construcción del grafo en Neo4j
│   ├── module4_rag_engine.py     ← Módulo 4: motor GraphRAG (LLM opcional)
│   ├── module5_iot_extractor.py  ← Módulo 5: sensores IoT (Supabase o snapshot)
│   ├── normativa_processor.py    ← PDFs de normativa → artículos
│   ├── neo4j_store.py            ← acceso a Neo4j
│   └── chroma_store.py           ← acceso a ChromaDB (vector store)
├── scripts/
│   ├── caso_ideal.py             ← demo integrada BIM + Normativa + IoT
│   ├── build_gold_standard.py    ← construcción del gold standard
│   └── run_experiments.py        ← benchmark vectorial vs híbrido vs GraphRAG
├── db/schema.cypher              ← constraints e índices de Neo4j
├── tests/test_queries.py         ← tests unitarios (no requieren Neo4j)
├── data/
│   ├── raw/                      ← datos de entrada
│   │   ├── modelo_casa_cantidades.ifc   (modelo BIM, 67 MB)
│   │   ├── IFC_DATA_DUMP.csv            (export de Revit)
│   │   ├── modelo_demo_sintetico.ifc
│   │   └── normativa/ OGUC.pdf, Decreto_49.pdf
│   └── processed/                ← datos ya procesados (permiten probar sin re-extraer)
│       ├── bim_clean.json               (95 objetos BIM)
│       ├── normativa_articulos.json     (721 artículos)
│       ├── sensores_iot_snapshot.json   (20 sensores)
│       ├── gold_standard.json           (111 pares verdaderos)
│       └── resultados_experimentos.json
└── capturas_caso_ideal/          ← capturas de referencia de la demo
```

---

## 2. Cómo funciona

```
 IFC / CSV (Revit) ──► Módulo 1: ETL ─────────────┐
 PDFs OGUC / D.49  ──► normativa_processor ───────┤
 Sensores IoT      ──► Módulo 5 ──────────────────┤
                                                  ▼
                          Módulo 2: búsqueda híbrida
                          score = 0,6·vectorial + 0,4·BM25
                                                  ▼
                          Módulo 3: grafo Neo4j
                                                  ▼
                          Módulo 4: GraphRAG → contexto para A.R.C.O.
```

**Esquema del grafo**

| Elemento | Descripción |
|---|---|
| `(:BimObject)` | Elemento constructivo del IFC: muro, losa, ventana, nivel, etc. Clave: `global_id` |
| `(:NormativaArticulo)` | Artículo de la OGUC o del Decreto 49. Clave: `id_articulo` |
| `(:Sensor)` | Sensor IoT de electricidad, combustible o telemetría. Clave: `sensor_id` |
| `-[:CUMPLE_CON]->` | BIM → Normativa, score ≥ 0,75 |
| `-[:REQUIERE_VERIFICACION]->` | BIM → Normativa, 0,45 ≤ score < 0,75 |
| `-[:MONITOREA]->` | Sensor → BIM |
| `-[:PERTENECE_A]->` | BIM → Nivel (usado en el caso ideal) |

Los umbrales, el peso `alpha` de la búsqueda híbrida y las rutas de datos se ajustan en `config.py`.

---

## 3. Requisitos

| Requisito | Versión | Notas |
|---|---|---|
| Windows 10/11 | — | Probado en Windows 11. En Linux/macOS los comandos son equivalentes |
| Python | 3.11 o superior | https://www.python.org (marcar "Add Python to PATH") |
| Neo4j Desktop | 2.x (DBMS 5.x o 2026.x) | https://neo4j.com/download/ |
| Espacio en disco | ~3 GB | Dependencias + modelo de embeddings (~1 GB, se descarga la primera vez) |
| Internet | Solo la primera vez | Para instalar dependencias y descargar el modelo de embeddings |

---

## 4. Instalación

### 4.1 Neo4j

1. Instalar y abrir **Neo4j Desktop**.
2. **Create instance**: crear una instancia local y anotar la contraseña del usuario `neo4j`.
3. Iniciarla y esperar a que quede en estado **RUNNING**.
4. (Opcional) Crear una base dedicada: en *Databases → Create database*, por ejemplo `smartlink`.
   Si no, se usa la base por defecto `neo4j`.

### 4.2 Python y dependencias

Abrir **PowerShell** en esta carpeta y ejecutar:

```powershell
powershell -ExecutionPolicy Bypass -File .\instalar.ps1
```

El instalador crea el entorno virtual `.venv`, instala `requirements.txt` y genera `.env` a partir
de `.env.example`.

<details>
<summary>Instalación manual (alternativa)</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```
</details>

---

## 5. Configuración (`.env`)

Editar `.env` y completar como mínimo la contraseña de Neo4j:

```env
NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=la_contraseña_de_tu_instancia
NEO4J_DATABASE=neo4j          # o smartlink, si creaste esa base
```

| Variable | Obligatoria | Uso |
|---|---|---|
| `NEO4J_*` | Sí | Conexión a Neo4j |
| `EMBEDDING_MODEL` | No | Modelo de embeddings (por defecto `paraphrase-multilingual-mpnet-base-v2`) |
| `IOT_SUPABASE_*` | No | BD de sensores en vivo. **Sin estas variables se usa `sensores_iot_snapshot.json`** |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | No | Activan respuestas generadas por LLM en el Módulo 4. Sin ellas, el sistema entrega solo el contexto recuperado |

> Las credenciales de la base IoT (Supabase) **no se incluyen** en este paquete porque pertenecen a
> un tercero. Para usarlas en vivo, solicítalas al autor del proyecto. El snapshot incluido permite
> ejecutar todo sin conexión.

---

## 6. Uso

Todos los comandos se ejecutan desde la carpeta del paquete, con el entorno activado:

```powershell
.\.venv\Scripts\Activate.ps1
```

### Paso 1 — Aplicar el esquema y verificar la conexión (una vez)

```powershell
python src\pipeline.py --migrate
```

Si el log dice `Neo4j operativo`, la conexión funciona.

### Paso 2 — Ejecutar el pipeline completo

```powershell
python src\pipeline.py
```

Ejecuta, en orden: ETL BIM → IoT → normativa → indexación (ChromaDB + BM25) → grafo Neo4j →
4 consultas de demostración. La primera ejecución tarda más porque descarga el modelo de
embeddings y procesa el IFC y los PDFs. El log queda en `pipeline.log`.

> El ETL vuelve a generar `data/processed/bim_clean.json` y `normativa_articulos.json` a partir de
> `data/raw/`. Los archivos incluidos son la versión usada en el informe.

### Paso 3 — Caso ideal integrado (demostración)

```powershell
python scripts\caso_ideal.py
```

Crea en el grafo un caso BIM + Normativa + IoT y ejecuta la consulta que haría A.R.C.O.
Detalle en la [sección 8](#8-caso-ideal-integrado).

### Otros comandos

| Comando | Qué hace |
|---|---|
| `python src\pipeline.py --only-etl` | Solo extracción y limpieza BIM |
| `python src\pipeline.py --query "espesor mínimo muro albañilería"` | Búsqueda híbrida directa sobre la normativa |
| `python src\pipeline.py --only-search` | Demo de búsqueda sin reconstruir el grafo |
| `python src\module5_iot_extractor.py` | Prueba aislada del extractor IoT |
| `python scripts\run_experiments.py` | Benchmark: vectorial vs híbrido vs GraphRAG (gold standard de 111 pares) |
| `pytest tests\test_queries.py -v` | Tests unitarios (no requieren Neo4j) |

---

## 7. Ver el grafo en Neo4j

1. En Neo4j Desktop, abrir **Query** sobre la instancia.
2. Seleccionar la base (`:use neo4j` o `:use smartlink`).
3. Consultas útiles:

```cypher
// Vista general
MATCH (n) RETURN n LIMIT 100;

// Objetos BIM y la normativa que cumplen
MATCH (b:BimObject)-[r:CUMPLE_CON]->(n:NormativaArticulo)
RETURN b, r, n LIMIT 50;

// Sensores y lo que monitorean
MATCH (s:Sensor)-[r:MONITOREA]->(b:BimObject)
RETURN s.sensor_id, s.tipo, b.nombre, b.ifc_class;

// Esquema (ontología) del grafo
CALL db.schema.visualization();
```

Para que las aristas muestren el tipo de relación y los nodos un identificador legible, ejecutar el
bloque `:style` de `CONSULTAS_CASO_IDEAL.md` (sección 1).

Para reiniciar el grafo: `MATCH (n) DETACH DELETE n;` y volver a correr el pipeline. Las escrituras
usan `MERGE`, así que reejecutar sin borrar no duplica datos.

---

## 8. Caso ideal integrado

Como en la práctica no existe un edificio con las tres fuentes (BIM, normativa e IoT) del mismo
proyecto, la validación integrada usa un **caso ideal** construido con **datos reales** del paquete,
asumiendo que corresponden al mismo edificio:

| Fuente | Dato real | Supuesto |
|---|---|---|
| BIM | Muro `0vfI4X7QDAQ8Z4IPIseDNO`: albañilería de ladrillo cerámico macizo, 15,4 cm, Nivel 1 | — |
| Normativa | OGUC Art. 5.6.2: espesor mínimo de muros de albañilería, 14 cm interiores | — |
| IoT | Sensor `electricity_3` (kWh) | Instalado en el Nivel 1 |

Resultado esperado de `python scripts\caso_ideal.py`:

- Score híbrido muro ↔ Art. 5.6.2 ≈ **0,86**, sobre el umbral de 0,75.
- Verificación de la regla: 15,4 cm ≥ 14 cm → **CUMPLE_CON**.
- Consulta por BimID con contexto BIM + Normativa + IoT en **~10 ms** (requisito < 200 ms).

Grafo resultante:

```
(Sensor electricity_3)-[:MONITOREA]->(Nivel 1)<-[:PERTENECE_A]-(Muro)-[:CUMPLE_CON]->(OGUC Art. 5.6.2)
```

Todo lo que crea el script queda marcado con `caso_ideal = true` y no altera el resto del grafo.
`CONSULTAS_CASO_IDEAL.md` trae las consultas para verlo (grafo, tabla, multi-salto, auditoría,
contexto JSON) con su resultado esperado. Las capturas de referencia están en `capturas_caso_ideal/`.

---

## 9. Resultados de la validación

Resumen del informe (capítulos 9 y 10):

| Indicador | Valor |
|---|---|
| Objetos BIM procesados | 95 |
| Artículos normativos extraídos | 721 (OGUC + Decreto 49) |
| Sensores IoT | 20 (electricidad, combustible, telemetría) |
| Gold standard | 111 pares BIM–artículo verdaderos |
| Latencia media de consulta | 73,6 ms (requisito < 200 ms) |
| Recall@10 | 0,34 |

El aporte principal es el **artefacto tecnológico**: pipeline ETL, ontología del grafo y metodología
de benchmark GraphRAG vs RAG vectorial. El análisis de la brecha de recall está en el capítulo 10
del informe.

---

## 10. Limitaciones conocidas

- **Match IoT ↔ BIM forzado.** Los sensores provienen de otra fuente y no del mismo edificio que el
  modelo BIM. El pipeline los asigna de forma heurística (`metodo_match = 'forzado'`) y el caso ideal
  los asigna por supuesto (`metodo_match = 'ideal'`).
- **Lecturas IoT sintéticas.** Desde el 01-11-2025, cerca del 30 % de los registros de la fuente IoT
  son sintéticos. Cada sensor lo indica en la propiedad `es_sintetico`, y las últimas lecturas del
  snapshot lo son.
- **Recall@10 bajo el objetivo inicial (80 %).** Ver el análisis en el informe.
- **LLM opcional.** Sin API key, el Módulo 4 entrega el contexto recuperado, no una respuesta redactada.

---

## 11. Problemas comunes

| Síntoma | Causa probable | Solución |
|---|---|---|
| `No se pudo conectar a Neo4j` | Instancia detenida, o puerto o contraseña incorrectos | Iniciar la instancia en Desktop y revisar `.env` |
| El grafo aparece vacío en Query | Se está mirando otra base | `:use <NEO4J_DATABASE>` |
| La primera ejecución tarda mucho en "Cargando modelo de embeddings" | Descarga del modelo (~1 GB) | Esperar. Queda en caché para las siguientes ejecuciones |
| `Sin credenciales Supabase: usando snapshot IoT` | Comportamiento esperado sin credenciales | Ninguna. Es el modo sin conexión |
| Error con `ifcopenshell` | Paquete no instalado | `pip install ifcopenshell` |
| `langchain no disponible` | Dependencia opcional | `pip install langchain langchain-community` |
| PowerShell muestra "NativeCommandError" en rojo | Avisos de librerías por stderr | No es un error. Revisar el resultado en la salida |
| `instalar.ps1` no se ejecuta | Política de ejecución de scripts | Usar `powershell -ExecutionPolicy Bypass -File .\instalar.ps1` |
| Neo4j por consola pide "LICENSE AGREEMENT" | Se intentó iniciar el DBMS fuera de Desktop | Iniciar la instancia desde Neo4j Desktop |
