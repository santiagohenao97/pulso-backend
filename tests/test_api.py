"""Pruebas contra un Postgres real (DATABASE_URL). En el CI lo levanta el workflow; en local, compose."""
import os

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import crear_app

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Falta DATABASE_URL: levanta Postgres (ver README).")

PAGES = "https://equipo-uno.github.io"


def limpiar():
    with psycopg.connect(URL, autocommit=True) as con:
        con.execute("DROP TABLE IF EXISTS votos, opciones, preguntas")


@pytest.fixture
def cliente(monkeypatch):
    limpiar()
    monkeypatch.setenv("CLAVE_ADMIN", "clave-de-prueba")
    monkeypatch.setenv("LIMITE_POR_MINUTO", "1000")
    with TestClient(crear_app()) as c:
        yield c


def primera_opcion(cliente) -> int:
    return cliente.get("/pregunta").json()["opciones"][0]["id"]


def test_salud_comprueba_la_base(cliente):
    r = cliente.get("/salud")
    assert r.status_code == 200
    assert r.json()["estado"] == "ok"


def test_hay_una_pregunta_inicial_con_opciones(cliente):
    pregunta = cliente.get("/pregunta").json()
    assert pregunta["texto"]
    assert len(pregunta["opciones"]) >= 2


def test_votar_suma_al_conteo_del_equipo(cliente):
    opcion = primera_opcion(cliente)
    r = cliente.post("/equipos/equipo-uno/votos", json={"opcion_id": opcion})
    assert r.status_code == 201
    assert r.json()["total"] == 1
    resultados = cliente.get("/equipos/equipo-uno/resultados").json()
    assert resultados["total"] == 1
    assert next(o for o in resultados["opciones"] if o["id"] == opcion)["votos"] == 1


def test_los_equipos_no_se_mezclan(cliente):
    opcion = primera_opcion(cliente)
    cliente.post("/equipos/equipo-uno/votos", json={"opcion_id": opcion})
    assert cliente.get("/equipos/equipo-dos/resultados").json()["total"] == 0


def test_opcion_ajena_se_rechaza(cliente):
    r = cliente.post("/equipos/equipo-uno/votos", json={"opcion_id": 99999})
    assert r.status_code == 422


def test_campo_equivocado_se_rechaza(cliente):
    r = cliente.post("/equipos/equipo-uno/votos", json={"opcion": primera_opcion(cliente)})
    assert r.status_code == 422


@pytest.mark.parametrize("equipo", ["A", "con espacio", "Mayusculas", "x" * 41])
def test_nombre_de_equipo_invalido(cliente, equipo):
    r = cliente.get(f"/equipos/{equipo}/resultados")
    assert r.status_code in (404, 422)


def test_cors_permite_github_pages(cliente):
    r = cliente.options(
        "/equipos/equipo-uno/votos",
        headers={"Origin": PAGES, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "content-type"},
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == PAGES


def test_cors_permite_localhost(cliente):
    r = cliente.get("/pregunta", headers={"Origin": "http://localhost:5500"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5500"


def test_cors_rechaza_otros_origenes(cliente):
    r = cliente.get("/pregunta", headers={"Origin": "https://sitio-ajeno.com"})
    assert "access-control-allow-origin" not in r.headers


def test_el_tablero_muestra_equipo_y_origen(cliente):
    cliente.post("/equipos/equipo-uno/votos", json={"opcion_id": primera_opcion(cliente)},
                 headers={"Origin": PAGES})
    equipos = cliente.get("/tablero/datos").json()["equipos"]
    assert equipos[0]["equipo"] == "equipo-uno"
    assert equipos[0]["votos"] == 1
    assert equipos[0]["origen"] == PAGES


def test_cambiar_pregunta_exige_clave(cliente):
    nueva = {"texto": "¿Nube favorita?", "opciones": ["AWS", "Azure", "GCP"]}
    assert cliente.put("/pregunta", json=nueva).status_code == 401
    r = cliente.put("/pregunta", json=nueva, headers={"X-Clave-Admin": "clave-de-prueba"})
    assert r.status_code == 201
    assert cliente.get("/pregunta").json()["texto"] == "¿Nube favorita?"


def test_reiniciar_equipo_exige_clave(cliente):
    cliente.post("/equipos/equipo-uno/votos", json={"opcion_id": primera_opcion(cliente)})
    assert cliente.delete("/equipos/equipo-uno/votos").status_code == 401
    r = cliente.delete("/equipos/equipo-uno/votos", headers={"X-Clave-Admin": "clave-de-prueba"})
    assert r.json()["borrados"] == 1


def test_limite_por_ip(monkeypatch):
    limpiar()
    monkeypatch.setenv("LIMITE_POR_MINUTO", "3")
    with TestClient(crear_app()) as c:
        opcion = primera_opcion(c)
        codigos = [c.post("/equipos/equipo-uno/votos", json={"opcion_id": opcion}).status_code
                   for _ in range(4)]
    assert codigos == [201, 201, 201, 429]
