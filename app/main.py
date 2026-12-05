"""Pulso · backend de votación en vivo.

Cada equipo del taller tiene su propio conteo (/equipos/<equipo>/...) sobre la misma pregunta activa.
La configuración llega por variables de entorno; ver README.
"""
import os
import re
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

VERSION = os.environ.get("APP_VERSION", "desarrollo")
ESTATICO = Path(__file__).parent / "estatico"
PATRON_EQUIPO = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
ORIGENES_POR_DEFECTO = r"^https://[a-z0-9-]+\.github\.io$|^http://(localhost|127\.0\.0\.1)(:\d+)?$"

PREGUNTA_INICIAL = (
    "Cuando publican una nueva versión, ¿cómo comprueban que funciona?",
    [
        "Pruebas manuales antes de publicar",
        "Revisión de la aplicación ya publicada",
        "Pruebas automáticas en cada cambio",
        "Reportes de los usuarios",
    ],
)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS preguntas (
    id      SERIAL PRIMARY KEY,
    texto   TEXT NOT NULL,
    activa  BOOLEAN NOT NULL DEFAULT TRUE,
    creada  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS opciones (
    id          SERIAL PRIMARY KEY,
    pregunta_id INT NOT NULL REFERENCES preguntas(id),
    texto       TEXT NOT NULL,
    orden       INT NOT NULL
);
CREATE TABLE IF NOT EXISTS votos (
    id         BIGSERIAL PRIMARY KEY,
    equipo     TEXT NOT NULL,
    opcion_id  INT NOT NULL REFERENCES opciones(id),
    origen     TEXT,
    creado     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS votos_equipo ON votos (equipo);
"""


class Voto(BaseModel):
    opcion_id: int


class NuevaPregunta(BaseModel):
    texto: str = Field(min_length=3, max_length=200)
    opciones: list[str] = Field(min_length=2, max_length=6)


class LimitePorIP:
    """Ventana deslizante de un minuto por IP. Suficiente para un salón; no es un WAF."""

    def __init__(self, por_minuto: int):
        self.por_minuto = por_minuto
        self.historial: dict[str, deque] = defaultdict(deque)
        self.candado = threading.Lock()

    def permitir(self, ip: str) -> bool:
        if self.por_minuto <= 0:
            return True
        ahora = time.monotonic()
        with self.candado:
            marcas = self.historial[ip]
            while marcas and ahora - marcas[0] > 60:
                marcas.popleft()
            if len(marcas) >= self.por_minuto:
                return False
            marcas.append(ahora)
            return True


def ip_cliente(peticion: Request) -> str:
    # Detrás de CloudFront o de un proxy, la IP real es la primera de X-Forwarded-For.
    reenviada = peticion.headers.get("x-forwarded-for", "")
    if reenviada:
        return reenviada.split(",")[0].strip()
    return peticion.client.host if peticion.client else "desconocida"


def validar_equipo(equipo: str) -> str:
    if not PATRON_EQUIPO.match(equipo):
        raise HTTPException(
            422, "Nombre de equipo inválido: usa minúsculas, números y guiones (2 a 40 caracteres)."
        )
    return equipo


def preparar_base(pool: ConnectionPool) -> None:
    with pool.connection() as con:
        with con.transaction():
            con.execute("SELECT pg_advisory_xact_lock(4242)")  # por si arrancan dos réplicas a la vez
            con.execute(ESQUEMA)
            hay = con.execute("SELECT count(*) AS n FROM preguntas").fetchone()["n"]
            if hay == 0:
                crear_pregunta(con, *PREGUNTA_INICIAL)


def crear_pregunta(con, texto: str, opciones: list[str]) -> int:
    con.execute("UPDATE preguntas SET activa = FALSE WHERE activa")
    pid = con.execute("INSERT INTO preguntas (texto) VALUES (%s) RETURNING id", (texto,)).fetchone()["id"]
    for orden, opcion in enumerate(opciones):
        con.execute(
            "INSERT INTO opciones (pregunta_id, texto, orden) VALUES (%s, %s, %s)", (pid, opcion, orden)
        )
    return pid


def pregunta_activa(con) -> dict:
    fila = con.execute(
        "SELECT id, texto FROM preguntas WHERE activa ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not fila:
        raise HTTPException(503, "No hay una pregunta activa.")
    opciones = con.execute(
        "SELECT id, texto FROM opciones WHERE pregunta_id = %s ORDER BY orden", (fila["id"],)
    ).fetchall()
    return {"id": fila["id"], "texto": fila["texto"], "opciones": opciones}


def crear_app() -> FastAPI:
    url_base = os.environ.get("DATABASE_URL")
    if not url_base:
        raise RuntimeError("Falta la variable DATABASE_URL (ej. postgresql://pulso:pulso@db:5432/pulso).")
    origenes = os.environ.get("ORIGENES_PERMITIDOS", ORIGENES_POR_DEFECTO)
    clave_admin = os.environ.get("CLAVE_ADMIN", "")
    limite = LimitePorIP(int(os.environ.get("LIMITE_POR_MINUTO", "120")))

    pool = ConnectionPool(
        url_base, min_size=1, max_size=10, open=False, kwargs={"row_factory": dict_row, "autocommit": True}
    )

    @asynccontextmanager
    async def ciclo(app: FastAPI):
        pool.open(wait=True, timeout=30)
        preparar_base(pool)
        yield
        pool.close()

    app = FastAPI(title="Pulso", version=VERSION, lifespan=ciclo)
    @app.middleware("http")
    async def limitar(peticion: Request, siguiente):
        if peticion.method == "POST" and not limite.permitir(ip_cliente(peticion)):
            return JSONResponse({"detail": "Demasiados votos desde esta IP. Espera un minuto."}, 429)
        return await siguiente(peticion)

    # CORS va por fuera del límite: así hasta un 429 llega al navegador con sus cabeceras.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=origenes,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-Clave-Admin"],
    )

    def exigir_admin(clave: str | None) -> None:
        if not clave_admin:
            raise HTTPException(403, "La administración está desactivada (falta CLAVE_ADMIN).")
        if clave != clave_admin:
            raise HTTPException(401, "Clave de administración incorrecta.")

    @app.get("/")
    def inicio():
        return {"servicio": "pulso", "version": VERSION, "tablero": "/tablero", "documentacion": "/docs"}

    @app.get("/salud")
    def salud():
        # Salud real: además de responder, comprueba que la base de datos contesta.
        try:
            with pool.connection(timeout=3) as con:
                con.execute("SELECT 1")
        except Exception:
            return JSONResponse({"estado": "sin-base-de-datos", "version": VERSION}, 503)
        return {"estado": "ok", "version": VERSION}

    @app.get("/pregunta")
    def ver_pregunta():
        with pool.connection() as con:
            return pregunta_activa(con)

    @app.put("/pregunta", status_code=201)
    def cambiar_pregunta(nueva: NuevaPregunta, x_clave_admin: str | None = Header(default=None)):
        exigir_admin(x_clave_admin)
        with pool.connection() as con:
            with con.transaction():
                crear_pregunta(con, nueva.texto, nueva.opciones)
            return pregunta_activa(con)

    @app.post("/equipos/{equipo}/votos", status_code=201)
    def votar(equipo: str, voto: Voto, peticion: Request):
        validar_equipo(equipo)
        with pool.connection() as con:
            pregunta = pregunta_activa(con)
            if voto.opcion_id not in {o["id"] for o in pregunta["opciones"]}:
                raise HTTPException(422, f"La opción {voto.opcion_id} no pertenece a la pregunta activa.")
            con.execute(
                "INSERT INTO votos (equipo, opcion_id, origen) VALUES (%s, %s, %s)",
                (equipo, voto.opcion_id, peticion.headers.get("origin")),
            )
            total = con.execute(
                """SELECT count(*) AS total FROM votos v JOIN opciones o ON o.id = v.opcion_id
                   WHERE v.equipo = %s AND o.pregunta_id = %s""",
                (equipo, pregunta["id"]),
            ).fetchone()["total"]
        return {"equipo": equipo, "opcion_id": voto.opcion_id, "total": total}

    @app.get("/equipos/{equipo}/resultados")
    def resultados(equipo: str):
        validar_equipo(equipo)
        with pool.connection() as con:
            pregunta = pregunta_activa(con)
            filas = con.execute(
                """SELECT o.id, o.texto, count(v.id) AS votos
                   FROM opciones o LEFT JOIN votos v ON v.opcion_id = o.id AND v.equipo = %s
                   WHERE o.pregunta_id = %s GROUP BY o.id, o.texto, o.orden ORDER BY o.orden""",
                (equipo, pregunta["id"]),
            ).fetchall()
        return {
            "equipo": equipo,
            "pregunta": {"id": pregunta["id"], "texto": pregunta["texto"]},
            "opciones": filas,
            "total": sum(f["votos"] for f in filas),
        }

    @app.delete("/equipos/{equipo}/votos")
    def reiniciar_equipo(equipo: str, x_clave_admin: str | None = Header(default=None)):
        exigir_admin(x_clave_admin)
        validar_equipo(equipo)
        with pool.connection() as con:
            borrados = con.execute("DELETE FROM votos WHERE equipo = %s", (equipo,)).rowcount
        return {"equipo": equipo, "borrados": borrados}

    @app.get("/tablero/datos")
    def tablero_datos():
        with pool.connection() as con:
            pregunta = pregunta_activa(con)
            equipos = con.execute(
                """SELECT v.equipo,
                          count(*) AS votos,
                          max(v.creado) AS ultimo_voto,
                          (array_agg(v.origen ORDER BY v.creado DESC))[1] AS origen
                   FROM votos v JOIN opciones o ON o.id = v.opcion_id
                   WHERE o.pregunta_id = %s
                   GROUP BY v.equipo ORDER BY votos DESC, v.equipo""",
                (pregunta["id"],),
            ).fetchall()
            ahora = con.execute("SELECT now() AS ahora").fetchone()["ahora"]
        return {
            "pregunta": {"id": pregunta["id"], "texto": pregunta["texto"]},
            "ahora": ahora,
            "equipos": equipos,
        }

    @app.get("/tablero", include_in_schema=False)
    def tablero():
        return FileResponse(ESTATICO / "tablero.html")

    return app

