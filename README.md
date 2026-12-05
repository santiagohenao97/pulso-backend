# Pulso · backend

API de votación en vivo del taller **«¿Y si la nueva versión rompe la app?»**. Cada equipo tiene su propio conteo sobre la misma pregunta activa, y el tablero del salón los muestra todos.

Este repositorio ya trae su cadena completa: imagen, pruebas contra Postgres en cada PR y publicación en GHCR por etiqueta. Sirve como **referencia**: los equipos no lo modifican; trabajan en [pulso-frontend](https://github.com/santiagohenao97/pulso-frontend).

```
 página del equipo (GitHub Pages) ──HTTPS──► API (FastAPI) ──► Postgres
 tablero del salón ──────────────────────────┘
```

## Correrlo en tu equipo

Requiere Docker con Compose.

```bash
docker compose up -d --build
curl http://localhost:8000/salud          # {"estado":"ok","version":"local"}
```

Abre http://localhost:8000/tablero para ver el tablero y http://localhost:8000/docs para probar la API.
Para apagarlo y borrar los votos: `docker compose down -v`.

## Pruebas

Corren contra un Postgres de verdad, en una base aparte para no borrar tus votos locales:

```bash
docker compose up -d db
docker compose exec db psql -U pulso -d pulso -c "CREATE DATABASE pruebas"
docker run --rm --network pulso-backend_default -v "$PWD":/srv -w /srv -e DATABASE_URL=postgresql://pulso:pulso@db:5432/pruebas python:3.12-slim sh -c "pip install -q -r requirements-dev.txt && pytest -v"
```

En GitHub corren solas en cada Pull Request (`.github/workflows/pruebas.yml`).

## Configuración

| Variable | Obligatoria | Qué hace |
|---|---|---|
| `DATABASE_URL` | Sí | Conexión a Postgres, por ejemplo `postgresql://pulso:pulso@db:5432/pulso` |
| `ORIGENES_PERMITIDOS` | No | Expresión regular de los orígenes aceptados por CORS. Por defecto: `https://*.github.io` y `localhost` |
| `CLAVE_ADMIN` | No | Activa cambiar la pregunta y reiniciar equipos. Sin ella, la administración queda apagada |
| `LIMITE_POR_MINUTO` | No | Votos por IP por minuto (por defecto 120; `0` lo desactiva) |

## API

| Método y ruta | Qué hace |
|---|---|
| `GET /salud` | `{"estado":"ok","version":...}` si la API **y la base de datos** responden; si no, `503` |
| `GET /pregunta` | La pregunta activa con sus opciones |
| `PUT /pregunta` | Cambia la pregunta (cabecera `X-Clave-Admin`). Cuerpo: `{"texto": "...", "opciones": ["A", "B"]}` |
| `POST /equipos/<equipo>/votos` | Cuerpo `{"opcion_id": 3}` → `201` con el total del equipo |
| `GET /equipos/<equipo>/resultados` | Conteo por opción del equipo |
| `DELETE /equipos/<equipo>/votos` | Reinicia un equipo (cabecera `X-Clave-Admin`) |
| `GET /tablero` · `GET /tablero/datos` | Tablero del salón y sus datos |

El nombre del equipo va en minúsculas, con números y guiones (2 a 40 caracteres).

Ejemplo de cambio de pregunta durante el taller:

```bash
curl -X PUT https://<backend>/pregunta -H "X-Clave-Admin: <clave>" -H "Content-Type: application/json" -d '{"texto":"¿Qué nube usas más?","opciones":["AWS","Azure","GCP","Ninguna aún"]}'
```

## Publicar una versión

Al empujar una etiqueta `v*`, el workflow `publicar` corre las pruebas y publica `ghcr.io/<usuario>/pulso-backend:<etiqueta>` para `amd64` y `arm64`.

```bash
git tag v1.0.0
git push origin v1.0.0
```

La primera vez, haz pública la imagen para que los equipos la descarguen sin iniciar sesión: en GitHub, **tu perfil → Packages → pulso-backend → Package settings → Change visibility → Public**.
