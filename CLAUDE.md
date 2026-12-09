# Estudio de Mercado IT — guía para Claude

Pipeline diario de ofertas de empleo IT en España: scraping → CSV en S3 → capa bronze en MotherDuck.
El README tiene la arquitectura completa; esto es lo que hace falta para tocar el código sin romperlo.

## Mapa del código

| Fichero | Qué hace | Dónde corre |
|---|---|---|
| `scrapper/src/main.py` | Orquestador: valida `APP_ENV`, comprueba S3, lanza 6 términos × 6 ubicaciones con `jobspy.scrape_jobs`, escribe CSV incremental, deduplica y sube a `raw/year=YYYY/month=MM/` | Contenedor ARM64 en Raspberry Pi Zero 2 W (crontab) |
| `scrapper/src/s3_uploader.py` | `verificar_conexion_s3` y `subir_a_s3` (boto3, credenciales del entorno) | Igual |
| `scripts/sync_bronze.py` | Lista todo `raw/`, salta los `source_file` ya cargados y los inserta en `<db>.bronze.t_scrap_offers_b` con `all_varchar` + `union_by_name`. En prod falla si no hay CSV de ayer | GitHub Actions, 04:00 UTC |
| `.github/workflows/ci-cd-scrapper.yml` | Smoke test (`TEST_MODE=1`) → build ARM64 → push a GHCR → pull en la Pi (self-hosted). El scraping real en `dev` solo se lanza a mano: `gh workflow run ci-cd-scrapper.yml --ref dev` | Push a `dev`/`main` con cambios en `scrapper/`, o a mano (`workflow_dispatch`) |
| `.github/workflows/motherduck_sync.yml` | Ejecuta `sync_bronze.py` (schedule = prod, manual = dev o prod) | GitHub Actions |

Flujo de ramas: `feature/*` o `fix/*` → `dev` → `main`. `main` = prod.

## Entornos

- `APP_ENV` (scraper) y `ENV` (sync) solo admiten `dev` o `prod`. No añadas valores por defecto que apunten a prod.
- Buckets: `pipeline-scrapping-linkedin` (prod) y `pipeline-scrapping-linkedin-dev`. Bases: `db_prod`, `db_dev`. Región `eu-north-1`.
- Las credenciales son secrets de GitHub (`*_DEV`, `*_PROD`). Nunca las escribas en el código ni en logs.

## Reglas al cambiar código

1. **Nunca ejecutes nada contra prod** (bucket sin `-dev`, `db_prod`). Contra dev, solo si el usuario lo pide.
2. **Verifica antes de dar algo por hecho.** Las mejoras de octubre se fusionaron sin tests y no funcionaron. Todo cambio necesita una de estas dos cosas:
   - tests en `tests/` que pasen (`pytest -q`), con `scrape_jobs` y boto3 mockeados, o
   - una ejecución real en dev cuyo resultado puedas enseñar (log o fila en MotherDuck).
   Si no puedes verificarlo, dilo explícitamente.
3. **No te fíes de tu memoria sobre la API de `python-jobspy`**: cambia entre versiones. Comprueba la firma de `scrape_jobs` en la versión de `scrapper/requirements.txt` (PyPI o `inspect.signature`).
4. **Pi Zero 2 W = 512 MB de RAM.** No cargues todos los resultados en memoria, no añadas navegadores headless ni dependencias pesadas. Mantén la escritura incremental y el `gc.collect()`.
5. **Bronze es de solo-añadir y sin tipar.** No cambies `all_varchar`, `union_by_name` ni el nombre de la tabla. Las columnas nuevas del CSV no llegan a una tabla ya creada: si hacen falta, es una migración explícita y hay que avisar.
6. **Idempotencia del sync:** repetir `sync_bronze.py` no debe duplicar filas (se apoya en `source_file`). Cualquier cambio aquí necesita un test que lo demuestre.
7. El smoke test hace una búsqueda real en Indeed: puede fallar por bloqueo del portal y no por tu código. Antes de "arreglarlo", distingue los dos casos.

## Comandos

```bash
# Scraper (modo test, sin subir a S3 pero sí comprueba acceso al bucket dev)
cd scrapper && pip install -r requirements.txt
APP_ENV=dev TEST_MODE=1 python src/main.py

# Sync (necesita credenciales de dev en el entorno)
pip install -r scripts/requirements.txt
ENV=dev S3_BUCKET=pipeline-scrapping-linkedin-dev MOTHERDUCK_DB=db_dev AWS_REGION=eu-north-1 python scripts/sync_bronze.py

# Tests (incluye tests/hooks/, que cubren los hooks de .claude/)
python3 -m venv venv && venv/bin/pip install -q -r scrapper/requirements.txt -r scripts/requirements.txt pytest
venv/bin/pytest -q tests
```

## Subagentes

- `explorer`: localizar y explicar código. Solo lectura.
- `tester`: escribir y ejecutar tests; es quien verifica que un cambio funciona.
- `pr-reviewer`: revisar un diff o PR contra estas reglas antes de fusionar.
- `pi-operator`: el **único** que accede a la Raspberry Pi (`ssh pi`), solo con comandos de lectura (contenedores, logs, crontab, recursos, `/home/pacc/scraps`). El hook global `.claude/hooks/pi_gate.py` bloquea ssh/scp/rsync y `~/.ssh` para la sesión principal y el resto de agentes: para consultar la Pi, delega en él. Las acciones (reiniciar, pull, editar crontab) las ejecuta el usuario.
