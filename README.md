# Estudio de Mercado IT

Pipeline de datos que recoge a diario ofertas de empleo IT en España y las carga en un almacén analítico para estudiar la demanda del mercado.

Con estos datos se puede averiguar qué tecnologías se mencionan más, qué salarios se publican, qué empresas contratan y cuánto se republican las ofertas.

**3 fuentes** (LinkedIn, Indeed, Glassdoor) · **más de 65.000 ofertas** distintas en bronze, del 1 de febrero al 29 de diciembre de 2026 · **unas 390 ofertas nuevas al día** (mediana desde octubre de 2026)

No todas son de España, aunque las búsquedas lo sean: las de Indeed son todas de Estados Unidos, y también la mitad de las de Glassdoor que traen ubicación.

## Arquitectura

```mermaid
flowchart LR
    F["LinkedIn, Indeed, Glassdoor"] --> SCR
    subgraph PI["Raspberry Pi Zero 2 W"]
        CRON["crontab"] --> SCR["Scraper<br/>contenedor ARM64"]
    end
    SCR -->|"CSV diario"| S3[("S3<br/>raw/year=YYYY/month=MM/")]
    GHA["GitHub Actions<br/>schedule diario"] --> SYNC["sync_bronze.py"]
    S3 --> SYNC
    SYNC --> MD[("MotherDuck<br/>bronze.t_scrap_offers_b")]
    GHB["GitHub Actions<br/>domingos 02:00 UTC"] --> BKP["backup_motherduck.py"]
    MD -->|"db_prod"| BKP
    BKP --> MDB[("MotherDuck<br/>db_prod_backup")]
    MD -.->|"repo aparte"| DBT["Modelado dbt<br/>silver / gold"]
```

- **Extracción:** un crontab en la Pi lanza el contenedor. Busca 6 perfiles en 6 ubicaciones (5 ciudades y remoto), limitado a ofertas de las últimas 24 horas.
- **Limpieza:** cada CSV se deduplica por `job_url` y por `title` + `company` + `location`.
- **Respaldo:** comprueba el acceso a S3 antes de empezar a scrapear y, al terminar, sube el CSV a una ruta particionada por año y mes.
- **Carga:** un workflow programado a las 04:00 UTC detecta en `raw/` los ficheros no cargados y los inserta en la capa bronze. Además de los CSV diarios, admite ficheros mensuales `raw/year=YYYY/month_N.csv`: es el formato de los datos históricos que se subieron al migrar el proyecto desde la Pi.
- **Trazabilidad:** cada fila incluye `extraction_date`, `source_file` e `ingested_at`.
- **Backup:** cada domingo, un workflow clona `db_prod` en `db_prod_backup` sin copiar datos (zero-copy clone) con `COPY FROM DATABASE ... (OVERWRITE)`. Después compara el número de filas tabla a tabla y falla si alguna no coincide.

Este repo llega hasta la capa bronze. El modelado (capas silver y gold con dbt-duckdb sobre MotherDuck) se desarrolla en un repo aparte, [modelos_mercado_it](https://github.com/paccco/modelos_mercado_it): la versión 0.4.0 está en producción, con 9 tablas en gold, y falta programar su actualización diaria. Un tercer repo, [slm_mercado_it](https://github.com/paccco/slm_mercado_it), prepara la extracción de datos del texto de las ofertas con un modelo de lenguaje pequeño. Por ahora solo tiene el evaluador para elegir modelo.

## Decisiones técnicas

**S3 como respaldo intermedio.** Separa el scraping, que depende de portales externos y de una Pi, de la carga analítica. Si falla la carga, los CSV siguen en S3 y no hay que volver a scrapear. Además, la sincronización recorre todo `raw/`, así que también recoge ficheros que llegan tarde.

**Carga idempotente.** `source_file` registra el origen de cada fila, y los ficheros ya cargados se omiten. Repetir la sincronización no duplica datos.

**MotherDuck como almacén.** DuckDB lee los CSV directamente desde S3, de modo que la carga cabe en un script que corre en un runner de GitHub Actions, sin servidores propios.

**Bronze sin tipar.** Los datos se leen con `all_varchar` y `union_by_name`, para que un cambio de tipos o de orden de columnas en los CSV no rompa la ingesta. Las columnas nuevas no se añaden a una tabla ya creada: solo se cargan las que ya existen.

**Backup semanal antes del sync.** El backup corre a las 02:00 UTC, 2 horas antes del sync de las 04:00 UTC, para no copiar una carga a medias. Su `concurrency` no cancela el backup en curso: el nuevo espera. Como `OVERWRITE` borra el destino, el script exige que `BACKUP_DB` termine en `_backup` y sea distinta de `SOURCE_DB`.

**Imagen ARM64 compilada en CI.** La Pi Zero 2 W es ARM, así que la imagen se compila con QEMU y Buildx en un runner de GitHub y la Pi solo la descarga. Por sus recursos limitados, cada búsqueda se escribe en disco de forma incremental y se llama a `gc.collect()` entre búsquedas.

**Migración desde el despliegue on-premise.** El proyecto empezó como Docker y un crontab diario en una Raspberry Pi. El crontab sigue lanzando el scraper, pero el resto ha salido de la Pi:

- Los datos se guardan en S3 y MotherDuck.
- GitHub Actions valida, compila y despliega la imagen, y programa la carga.
- Si falta el CSV del día anterior, la sincronización de prod falla y el fallo queda visible en Actions.

## CI/CD y entornos

El workflow `ci-cd-scrapper.yml` se ejecuta al hacer push a `dev` o `main` con cambios en `scrapper/` o en el propio workflow, o a mano:

1. **`build-and-smoke-test`:** compila la imagen y la ejecuta con `TEST_MODE=1`. Valida `APP_ENV`, el acceso a S3 y una búsqueda real en Indeed, y falla si no se genera el CSV. No sube nada a S3.
2. **`build-arm-and-push`:** compila la imagen `linux/arm64` y la publica en GHCR con el tag del entorno y `:sha-<short>`.
3. **`deploy-raspberry`:** en un runner self-hosted, descarga la imagen y elimina las versiones huérfanas. Un push a `dev` no lanza ningún scraping. El scraping real en dev escribe en el bucket dev y tarda unos 30 minutos en la Pi, así que se lanza a mano con `gh workflow run ci-cd-scrapper.yml --ref dev`. En `main` la imagen queda lista para la siguiente ejecución del crontab.

Limitación conocida: el smoke test corre sobre la imagen compilada para el runner, no sobre la ARM64, que no se ejecuta hasta llegar a la Pi.

| | dev | prod |
|---|---|---|
| Rama | `dev` | `main` |
| Imagen | `:dev` | `:prod` |
| Lanzamiento del scraper | Manual (`gh workflow run ci-cd-scrapper.yml --ref dev`) | Crontab en la Pi |
| Bucket S3 | Bucket propio con sufijo `-dev` | Bucket propio |
| Base de datos MotherDuck | `db_dev` | `db_prod` |
| Sincronización | Manual | Diaria o manual |
| Fallo si falta el CSV de ayer | No | Sí |
| Credenciales | Secrets `*_DEV` | Secrets `*_PROD` |

`APP_ENV` es obligatoria: el scraper termina con error si no vale `dev` o `prod`, lo que evita escribir en un entorno por defecto. La sincronización aplica lo mismo a `ENV`, y además comprueba que `MOTHERDUCK_DB` y `S3_BUCKET` sean del mismo entorno. Así, `ENV=dev` no puede escribir en `db_prod`.

Los nombres de los buckets de AWS aparecen en `scrapper/src/main.py` y `.github/workflows/motherduck_sync.yml`, porque son configuración y no secretos. Las credenciales de cada entorno se guardan como secrets de GitHub, fuera del repositorio.

## Estructura del repositorio

```text
.
├── .claude/
│   ├── agents/               # Subagentes de Claude Code
│   ├── hooks/                # Hooks de seguridad y revisión de PRs
│   └── settings.json         # Permisos y registro de hooks
├── .github/workflows/
│   ├── backup_motherduck.yml # Backup semanal db_prod → db_prod_backup
│   ├── ci-cd-scrapper.yml    # Smoke test, build ARM64, push a GHCR y despliegue
│   └── motherduck_sync.yml   # Sincronización S3 → MotherDuck, programada o manual
├── CLAUDE.md                 # Reglas del proyecto para Claude Code
├── scrapper/
│   ├── Dockerfile            # Imagen del scraper (Python 3.11)
│   ├── requirements.txt      # Dependencias del scraper
│   └── src/
│       ├── main.py           # Búsquedas, deduplicación y subida
│       └── s3_uploader.py    # Comprobación de acceso y subida a S3
├── scripts/
│   ├── backup_motherduck.py  # Clonado de la base y verificación de filas
│   ├── requirements.txt      # Dependencias de la sincronización y del backup
│   └── sync_bronze.py        # Carga incremental en la capa bronze
└── tests/
    ├── hooks/                # Tests de los hooks de .claude/
    ├── scrapper/             # Tests del scraper
    └── scripts/              # Tests del backup y de la validación del sync
```

## Cómo ejecutarlo

Requiere Python 3.11 o Docker, y credenciales propias de AWS y MotherDuck. El scraper obtiene el bucket de la constante `BUCKET_BASE` de `main.py` y de `APP_ENV`, así que para usar otro bucket hay que cambiar esa constante.

### Variables de entorno

| Variable | Scraper | Sincronización | Backup | Notas |
|---|---|---|---|---|
| `APP_ENV` | Obligatoria | | | `dev` o `prod` |
| `TEST_MODE` | Opcional | | | `1` activa el modo smoke test |
| `AWS_ACCESS_KEY_ID` | Obligatoria | Obligatoria | | |
| `AWS_SECRET_ACCESS_KEY` | Obligatoria | Obligatoria | | |
| `AWS_DEFAULT_REGION` | Obligatoria | | | Región para boto3 |
| `AWS_REGION` | | Obligatoria | | Región del bucket |
| `ENV` | | Obligatoria | | `dev` o `prod` |
| `S3_BUCKET` | | Obligatoria | | Bucket de origen. Termina en `-dev` si y solo si `ENV=dev` |
| `MOTHERDUCK_TOKEN` | | Obligatoria | Obligatoria | En el backup, secret `MOTHERDUCK_TOKEN_PROD` |
| `MOTHERDUCK_DB` | | Obligatoria | | Base de destino. Debe ser `db_<ENV>` |
| `SOURCE_DB` | | | Obligatoria | Base de origen. En el workflow, `db_prod` |
| `BACKUP_DB` | | | Obligatoria | Base de destino. Termina en `_backup`. En el workflow, `db_prod_backup` |

Guárdalas en un fichero `.env` en la raíz del repositorio (está en `.gitignore`).

### En local

```bash
python3.11 -m venv venv && source venv/bin/activate
set -a; source .env; set +a

# Scraper: TEST_MODE=1 hace una búsqueda mínima y no sube nada a S3
pip install -r scrapper/requirements.txt
TEST_MODE=1 python scrapper/src/main.py

# Sincronización con MotherDuck
pip install -r scripts/requirements.txt
python scripts/sync_bronze.py
```

### Con Docker

```bash
docker build -t scrapper ./scrapper

# Smoke test
docker run --rm --env-file .env -e TEST_MODE=1 scrapper

# Ejecución completa: conserva el CSV en ./scraps
docker run --rm --env-file .env -v "$PWD/scraps:/app/scraps" scrapper
```

## Tests

Los tests no usan red ni credenciales: `jobspy`, la subida a S3 y la conexión a MotherDuck se sustituyen por mocks.

- **`tests/scrapper/`:** deduplicación del CSV en `main.py` y ausencia de avisos de deprecación de pandas.
- **`tests/scripts/`:** `backup_motherduck.py`. La verificación de filas se prueba contra DuckDB local; la copia y `main()`, con la conexión mockeada, porque `COPY FROM DATABASE (OVERWRITE)` solo existe en MotherDuck. También cubre la guarda de nombres. De `sync_bronze.py` solo se prueba la validación de variables de entorno.
- **`tests/hooks/`:** los hooks de `.claude/hooks/`, lanzados como lo haría Claude Code (JSON por stdin).

```bash
python3 -m venv venv
venv/bin/pip install -q -r scrapper/requirements.txt -r scripts/requirements.txt pytest
venv/bin/pytest -q tests
```

La carga de `sync_bronze.py` y su idempotencia no tienen tests todavía.

## Desarrollo con Claude Code

El repo está preparado para trabajar con Claude Code. `CLAUDE.md` recoge las reglas del proyecto.

- **Subagentes** (`.claude/agents/`): `explorer` (lectura de código), `tester` (escribe y ejecuta tests), `pr-reviewer` (revisa diffs y PRs) y `pi-operator` (consulta la Pi en solo lectura).
- **Hooks** (`.claude/hooks/`):
  - `pi_gate.py` restringe el acceso SSH a la Pi al agente `pi-operator`.
  - `agent_guard.py` limita lo que puede hacer cada agente.
  - `pr_review_trigger.py` pide la revisión con `pr-reviewer` tras abrir un PR.
