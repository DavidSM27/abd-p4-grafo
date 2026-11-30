"""EnVivo · fase 4 · construcción del grafo.

Hay que implementar la carga del grafo a partir de los ficheros NDJSON de
`datos/`, con el modelo que hayáis diseñado. Las firmas **no deben cambiarse**:
son el contrato de corrección.

**Requisito central: la carga debe ser idempotente.** Ejecutarla dos veces tiene
que dejar el grafo igual que ejecutarla una, de modo que un script que falle a
mitad se pueda relanzar sin duplicar nada.
"""

import json
from pathlib import Path

from neo4j import Driver

COLECCIONES = ["recinto", "artista", "evento", "asistente", "asistencia"]

CLAVES = [
    ("Recinto", "nombre"),
    ("Artista", "nombre"),
    ("Evento", "id_evento"),
    ("Asistente", "email"),
    ("Genero", "nombre"),
]


def lee_ndjson(directorio: Path, nombre: str) -> list[dict]:
    """Lee un fichero NDJSON: un documento JSON por línea."""
    ruta = Path(directorio) / f"{nombre}.json"
    return [
        json.loads(linea)
        for linea in ruta.read_text(encoding="utf-8").splitlines()
        if linea.strip()
    ]


def crea_restricciones(driver: Driver) -> None:
    """Crea las restricciones de unicidad del modelo.

    Todo nodo del grafo tiene que tener una etiqueta con restricción de
    unicidad sobre su clave.
    """
    with driver.session() as sesion:
        for etiqueta, clave in CLAVES:
            sesion.run(
                f"CREATE CONSTRAINT {etiqueta.lower()}_{clave} IF NOT EXISTS "
                f"FOR (n:{etiqueta}) REQUIRE n.{clave} IS UNIQUE"
            ).consume()


def carga_grafo(driver: Driver, directorio: str | Path = "datos") -> dict[str, int]:
    """Construye el grafo completo y devuelve cuántas filas ha procesado.

    El valor de retorno es un diccionario `{"recinto": 6, "artista": 12, ...}`
    con una entrada por colección.

    Las fechas vienen en Extended JSON (`{"$date": "..."}`) y se almacenan
    como tipo temporal, no como texto.
    """
    crea_restricciones(driver)
    datos = {c: lee_ndjson(directorio, c) for c in COLECCIONES}

    eventos = [{**e, "fecha": e["fecha"]["$date"]} for e in datos["evento"]]
    asistentes = [{**a, "fecha_alta": a["fecha_alta"]["$date"]} for a in datos["asistente"]]

    pasos = [
        ("""
        UNWIND $filas AS f
        MERGE (r:Recinto {nombre: f.nombre})
        SET r.direccion = f.direccion, r.ciudad = f.ciudad,
            r.aforo = f.aforo, r.servicios = f.servicios
        """, datos["recinto"]),
        ("""
        UNWIND $filas AS f
        MERGE (a:Artista {nombre: f.nombre})
        SET a.pais = f.pais, a.anio_inicio = f.anio_inicio
        WITH a, f
        UNWIND f.generos AS g
        MERGE (gen:Genero {nombre: g})
        MERGE (a)-[:INTERPRETA]->(gen)
        """, datos["artista"]),
        ("""
        UNWIND $filas AS f
        MERGE (e:Evento {id_evento: f.id_evento})
        SET e.titulo = f.titulo, e.fecha = datetime(f.fecha),
            e.estado = f.estado, e.entradas_vendidas = f.entradas_vendidas
        WITH e, f
        MATCH (r:Recinto {nombre: f.recinto})
        MERGE (e)-[:SE_CELEBRA_EN]->(r)
        WITH e, f
        UNWIND f.artistas AS nombre
        MATCH (a:Artista {nombre: nombre})
        MERGE (a)-[:ACTUA]->(e)
        """, eventos),
        ("""
        UNWIND $filas AS f
        MERGE (a:Asistente {email: f.email})
        SET a.nombre = f.nombre, a.fecha_alta = datetime(f.fecha_alta),
            a.direccion = f.direccion
        WITH a, f
        UNWIND f.preferencias AS g
        MERGE (gen:Genero {nombre: g})
        MERGE (a)-[:PREFIERE]->(gen)
        """, asistentes),
        ("""
        UNWIND $filas AS f
        MATCH (a:Asistente {email: f.email}), (e:Evento {id_evento: f.id_evento})
        MERGE (a)-[r:ASISTE]->(e)
        SET r.valoracion = f.valoracion
        """, datos["asistencia"]),
    ]

    with driver.session() as sesion:
        for cypher, filas in pasos:
            sesion.run(cypher, filas=filas).consume()

    return {c: len(datos[c]) for c in COLECCIONES}


def vacia_grafo(driver: Driver) -> None:
    """Borra todos los nodos y relaciones del grafo."""
    with driver.session() as sesion:
        sesion.run("MATCH (n) DETACH DELETE n").consume()