<div align="center">

# MigrationGuard

**Detecta las migraciones de PostgreSQL que bloquean tablas, las reescriben o rompen la versión de la app que sigue corriendo, antes de que lleguen a producción.**

Lee el SQL con el parser real de PostgreSQL, explica qué lock toma cada sentencia y qué consultas bloquea, y propone la
alternativa segura. Funciona con SQL plano, Alembic y Flyway, en CI, en pre-commit y contra una base de datos real.

[![CI](https://github.com/IrvinSegura/migrationguard/actions/workflows/ci.yml/badge.svg)](https://github.com/IrvinSegura/migrationguard/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%20%7C%203.13%20%7C%203.14-3776AB?logo=python&logoColor=white)
![PostgreSQL 13-18](https://img.shields.io/badge/PostgreSQL-13%20a%2018-4169E1?logo=postgresql&logoColor=white)
![pglast](https://img.shields.io/badge/parser-pglast%20(libpg__query)-336791)
![mypy strict](https://img.shields.io/badge/mypy-strict-2A6DB2)
![Ruff](https://img.shields.io/badge/lint-Ruff-D7FF64?logo=ruff&logoColor=black)
[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green)](LICENSE)

[Funcionalidades](#funcionalidades) ·
[Reglas](#reglas) ·
[Resultados](#resultados) ·
[Inicio rápido](#inicio-rápido) ·
[Arquitectura](#arquitectura) ·
[Pruebas](#pruebas)

<br>

<img src="docs/images/check-demo.gif" alt="migrationguard check en un proyecto Alembic: índices sin CONCURRENTLY, UNIQUE que bloquea lecturas, migraciones sin lock_timeout, una supresión que sobra y una revisión que lee datos" width="100%">

<sub><code>migrationguard check</code> en un proyecto Alembic sin configuración: 7 hallazgos en 6 migraciones, cada uno con su lock, lo que bloquea y la corrección.</sub>

</div>

---

## Tabla de contenido

- [Resumen](#resumen)
- [La herramienta en acción](#la-herramienta-en-acción)
- [Funcionalidades](#funcionalidades)
  - [Análisis estático](#análisis-estático)
  - [Alembic, Flyway y SQL plano](#alembic-flyway-y-sql-plano)
  - [Modo online](#modo-online)
  - [probe: correr la migración y medir](#probe-correr-la-migración-y-medir)
  - [Supresiones con motivo](#supresiones-con-motivo)
  - [CI, GitHub Action y pre-commit](#ci-github-action-y-pre-commit)
- [Reglas](#reglas)
- [Resultados](#resultados)
- [Stack tecnológico](#stack-tecnológico)
- [Inicio rápido](#inicio-rápido)
- [Configuración](#configuración)
- [Arquitectura](#arquitectura)
- [Decisiones técnicas](#decisiones-técnicas)
- [Seguridad](#seguridad)
- [Pruebas](#pruebas)
- [Desarrollo](#desarrollo)
- [Publicar una versión](#publicar-una-versión)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Documentación](#documentación)

## Resumen

| | |
|---|---|
| **Problema** | Una migración que en local tarda un milisegundo puede detener la app en producción: `CREATE INDEX` sin `CONCURRENTLY` frena las escrituras, un `DEFAULT gen_random_uuid()` reescribe la tabla completa bajo `ACCESS EXCLUSIVE` y un `ALTER` detrás de una consulta lenta deja en cola todas las demás. Nada de eso se ve en el code review. |
| **Solución** | Un analizador que lee la migración con el parser de PostgreSQL, sabe qué lock toma cada sentencia y qué operaciones bloquea, sigue el estado de la migración (transacción abierta, `lock_timeout`, tablas recién creadas) y explica la alternativa segura. Cuando una predicción no basta, `probe` corre la migración bajo carga y mide los segundos bloqueados. |
| **Para quién** | Equipos con PostgreSQL en producción que despliegan migraciones con Alembic, Flyway (incluido Spring Boot) o archivos `.sql`. |
| **Cómo se usa** | `migrationguard check` en local, en pre-commit o en cada pull request con la GitHub Action: anotaciones en las líneas del diff, resumen en Markdown y SARIF para la pestaña Security. |

> [!TIP]
> Sin instalar nada: `uvx migrationguard check` dentro del proyecto. Detecta solo si es Alembic (`alembic.ini`),
> Flyway (scripts `V__`) o SQL plano, y no necesita base de datos ni configuración.

## La herramienta en acción

Sobre archivos SQL:

```text
$ migrationguard check examples/demo
examples/demo/0007-prices.sql
  7:1    error   MG001 create-index-without-concurrently
        CREATE INDEX idx_prices_product ON prices (product_id);
        CREATE INDEX on 'prices' holds a SHARE lock for the whole build, so writes wait until it finishes.
        Lock: SHARE on "prices" - blocks INSERT, UPDATE, DELETE
        Fix: Use CREATE INDEX CONCURRENTLY and run it outside a transaction block (autocommit_block() in Alembic).
  ...

5 findings (3 errors, 2 warnings) in 2 migrations, 1 suppressed
```

Y cuando una predicción no basta, `probe` corre la migración en un PostgreSQL desechable bajo carga y mide cuántos
segundos de tráfico bloquea, antes y después de la corrección:

<img src="docs/images/probe-create-index.svg" alt="Salida de probe para CREATE INDEX y CREATE INDEX CONCURRENTLY sobre 5 millones de filas" width="100%">

<p align="center"><sub><b>Antes y después.</b> <code>CREATE INDEX</code> bloquea las escrituras 1.52 s sobre 5 millones de filas; con <code>CONCURRENTLY</code>, nada.</sub></p>

Con `--report html:probe.html`, cada corrida deja un reporte autocontenido para el pull request o como artefacto de
CI: el veredicto, la latencia de cada consulta durante la migración, la carga, el lock de cada sentencia y lo que dice
el análisis estático de la misma migración. El reporte es **bilingüe**: abre en español y el botón **ES / EN** de la
esquina lo cambia a inglés al instante, incluidos los mensajes y correcciones de las reglas, sin una sola línea de
JavaScript.

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/probe-index-blocking.png" alt="Reporte HTML de probe para CREATE INDEX: INSEGURA, escrituras bloqueadas 1.39 s y la latencia de INSERT subiendo a 1.4 segundos mientras corre la migración">
      <p><b>Antes: <code>CREATE INDEX</code>.</b> INSEGURA. Cada <code>INSERT</code> espera a que termine el índice: el p99 pasa de 3.8 ms a 1.4 s, mientras las lecturas siguen pasando. El análisis estático ya lo había marcado como MG001.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/probe-index-concurrently.png" alt="Reporte HTML de probe para CREATE INDEX CONCURRENTLY: SEGURA, cero segundos bloqueados en lecturas y escrituras">
      <p><b>Después: <code>CONCURRENTLY</code>.</b> SEGURA. El mismo índice sobre los mismos 5 millones de filas, con un lock que deja pasar lecturas y escrituras: 0.00 s bloqueados.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/probe-toggle-es.png" alt="Encabezado del reporte HTML de probe en español: INSEGURA, escrituras bloqueadas 9.98 s, con el botón ES activo">
      <p><b>ES</b>, el idioma con el que abre el reporte.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/probe-toggle-en.png" alt="El mismo encabezado en inglés: UNSAFE, writes blocked 9.98 s, con el botón EN activo">
      <p><b>EN</b>, un clic después: el veredicto, las tarjetas, las gráficas y los hallazgos cambian juntos.</p>
    </td>
  </tr>
</table>

## Funcionalidades

### Análisis estático

- **17 reglas** sobre índices, columnas, restricciones, locks y operaciones destructivas, cada una con su página, su
  ejemplo malo y su ejemplo bueno ([lista completa](#reglas)).
- **Modelo de locks por sentencia**: qué lock toma (`SHARE`, `SHARE UPDATE EXCLUSIVE`, `ACCESS EXCLUSIVE`…), sobre
  qué tablas y qué operaciones bloquea, incluidos los locks más débiles de `VALIDATE CONSTRAINT`, llaves foráneas,
  triggers y operaciones `CONCURRENTLY`.
- **Contexto de la migración**: transacciones abiertas, `lock_timeout` (`SET LOCAL`, `RESET`, `ROLLBACK`), locks que
  ya tiene la transacción y columnas que un `CHECK` validado ya demuestra `NOT NULL`. Las tablas creadas en la misma
  migración están vacías, así que las reglas no las marcan: el falso positivo más común de estas herramientas.
- **Versión de PostgreSQL** (13 a 18): cambia lo que se reporta y se sugiere. En 18, `SET NOT NULL` sugiere
  `ADD CONSTRAINT ... NOT NULL col NOT VALID` más `VALIDATE`, y MG016 sugiere una columna generada `VIRTUAL`. Todas las
  diferencias viven en [`analysis/pg_versions.py`](src/migrationguard/analysis/pg_versions.py).
- **Formatos**: `text`, `json` (con `schema_version`), `sarif` (SARIF 2.1.0), `github` (anotaciones del workflow) y
  `markdown`; `--report FORMAT:PATH` escribe reportes extra en la misma corrida.

### Alembic, Flyway y SQL plano

- **SQL plano:** cada `.sql` es una migración y corre sin transacción implícita, como en `psql`.
- **Alembic:** ejecuta `alembic upgrade --sql` (modo offline, sin conexión) en el intérprete del propio proyecto y
  analiza el SQL que Alembic **realmente** genera, revisión por revisión. Cada hallazgo apunta a la línea de la llamada
  `op.*` o `batch.*` del archivo de la revisión que lo generó, incluso dentro de `batch_alter_table()`. Una revisión
  que lee datos y no se puede generar offline se reporta como MG997 sin detener el resto.
- **Flyway:** scripts `V<versión>__*.sql` en orden numérico y luego `R__*.sql`; ubicaciones desde `flyway.conf` o las
  rutas por defecto (`db/migration`, `src/main/resources/db/migration`, `sql`). Respeta `executeInTransaction` de los
  `.sql.conf`, la opción `mixed` y, como Flyway, no mete en transacción un script que solo tiene sentencias que no
  pueden ir en una (`CREATE INDEX CONCURRENTLY`, `VACUUM`…).
- **Una sola migración** (`check .../V49__add_index.sql` o `check versions/0042_x.py`, la nueva de un pull request) se
  lee como parte de su proyecto, con las mismas reglas de transacción y locks.

### Modo online

Offline no se puede distinguir una tabla de 50 filas de una de 80 millones. Con `--database-url` (o
`MIGRATIONGUARD_DATABASE_URL`) contra una base con el mismo esquema, MigrationGuard lee los tamaños reales:

```text
  12:5   error   MG005 set-not-null
        ALTER TABLE prices ALTER COLUMN currency SET NOT NULL;
        SET NOT NULL on 'prices.currency' scans every row while holding ACCESS EXCLUSIVE.
        Lock: ACCESS EXCLUSIVE on "prices" - blocks SELECT, SELECT FOR UPDATE, INSERT, UPDATE, DELETE
        Size: public.prices: 80.0M rows / 11.0 GB (online), about 2 min of blocked reads and writes; severity raised from warning by size.
```

- **Tamaño:** filas y bytes por tabla desde `pg_class` y `pg_stat_all_tables`, sumando particiones. Los hallazgos
  cuyo costo crece con el tamaño (índices, escaneos, reescrituras) bajan a `info` por debajo de `small_table_rows` y
  suben a `error` desde `large_table_rows`. Los de cola de locks, borrados y renombrados no dependen del tamaño y no
  cambian.
- **Riesgo:** `riesgo = peso del lock × peso de la duración × factor de tamaño` y un tiempo estimado de lock, ambos en
  la salida JSON y SARIF.
- **Volatilidad real** de las funciones desde `pg_proc`, para que `DEFAULT mi_funcion()` se revise contra la función
  verdadera y no contra una lista fija.
- **Versión** del servidor, salvo que `pg_version` esté fijado (entonces una diferencia es un aviso).

### probe: correr la migración y medir

`check` predice; `probe` mide. Levanta PostgreSQL en Docker, aplica las migraciones anteriores, llena las tablas que la
migración bloquea, mantiene clientes `SELECT` e `INSERT` corriendo y muestrea `pg_stat_activity` y `pg_locks` cada
50 ms mientras corre la migración:

```bash
pip install 'migrationguard[probe]'    # necesita Docker
migrationguard probe --setup schema.sql migrations/0042_add_index.sql --rows 5000000
migrationguard probe --long-transaction 10 ...   # con una consulta lenta abierta: la cola de locks
migrationguard probe ... --format markdown --report html:probe.html   # resumen de CI + artefacto
```

Reporta los segundos de lecturas y escrituras bloqueadas, el p99 antes, durante y después, la espera de la propia
migración por sus locks y un veredicto: `SAFE`, `UNSAFE` (más de `--max-blocked`) o `FAILED`, con código de salida 1
si no es `SAFE`. Nunca toca una base existente: solo corre en el contenedor que levanta y borra.

<details>
<summary><b>Qué mide exactamente</b></summary>

- **Escrituras / lecturas bloqueadas:** tiempo en que al menos un `INSERT` (o `SELECT`) esperó a la migración. El
  muestreo dice *que* una consulta esperó y el cronómetro del propio cliente dice cuánto, así que el número no depende
  del intervalo de 50 ms. Cuenta también la cola de locks: una consulta atorada detrás de la migración, que a su vez
  espera su lock.
- **p99 antes, durante y después:** latencia de las consultas de carga que terminaron antes de la migración, se
  traslaparon con ella o empezaron después.
- **Espera de locks:** lo que la migración esperó por sus locks. Mientras espera, toda consulta que choque con el lock
  que pidió se forma detrás.
- **Veredicto:** `UNSAFE` si las lecturas o escrituras estuvieron bloqueadas más de `--max-blocked` (1 s), `FAILED` si
  una sentencia falló (por ejemplo por `lock_timeout`), `SAFE` en otro caso.

Los clientes de carga trabajan en ciclo cerrado (cada uno espera su consulta antes de mandar la siguiente), así que
«consultas que esperaron» cuenta como mucho una por cliente. Una app real sigue recibiendo peticiones mientras la tabla
está bloqueada, y su cola crece con el tiempo del lock.

</details>

<details>
<summary><b>Opciones de <code>probe</code></b></summary>

| Opción | Por defecto | Descripción |
|---|---|---|
| `--migration` | la última | Migración a probar: nombre de archivo, revisión de Alembic o script de Flyway |
| `--setup` | ninguno | SQL que corre antes de las migraciones anteriores (un dump del esquema, extensiones). Repetible |
| `--seed` | ninguno | SQL que carga los datos en lugar de las filas generadas. Repetible |
| `--rows` | 1,000,000 | Filas generadas en cada tabla que la migración bloquea |
| `--table-rows` | ninguno | `TABLA=FILAS` para una tabla, también las referenciadas. Repetible |
| `--clients` | 2 | Conexiones por operación (`SELECT`, `INSERT`) y tabla |
| `--warmup` / `--cooldown` | 3 s / 2 s | Carga antes y después de la migración |
| `--long-transaction` | 0 | Mantiene una transacción de lectura sobre las tablas bloqueadas estos segundos mientras empieza la migración, como un reporte lento: muestra la cola de locks |
| `--max-blocked` | 1 s | Tiempo bloqueado a partir del cual el veredicto es `UNSAFE` |
| `--timeout` | 600 s | Cancela la migración después de este tiempo |
| `--image` | `postgres:<pg-version>-alpine` | Imagen de Docker |
| `--format` | `text` | `text`, `json` (`schema_version` 1, `"kind": "probe"`), `markdown` o `html` |
| `--report` | ninguno | `FORMATO:RUTA`: escribe además un reporte a un archivo, p. ej. `html:probe.html`. Repetible |
| `--timeline` | ninguno | CSV con cada consulta de carga (inicio relativo a la migración y latencia), para graficar |

`--pg-version`, `--source` y `--config` funcionan igual que en `check`. El progreso va a stderr y el reporte a stdout.
`markdown` cabe en un comentario de pull request o en el resumen del job; `html` es un solo archivo autocontenido
(estilos y SVG en línea, sin scripts ni red) con la gráfica de latencia, pensado como artefacto de CI. El HTML trae
todo en español y en inglés, con español por defecto y un selector ES / EN hecho solo con CSS; la terminal, JSON y
Markdown salen en inglés.

```yaml
- run: pip install 'migrationguard[probe]'
- name: Probar la nueva migración
  run: >
    migrationguard probe --setup schema.sql migrations/ --rows 5000000
    --format markdown --report html:probe.html >> "$GITHUB_STEP_SUMMARY"
- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: migrationguard-probe
    path: probe.html
```

</details>

<details>
<summary><b>Cómo genera los datos</b></summary>

Las filas salen de las columnas reales de cada tabla, leídas del catálogo después del setup:

- Cada valor es función de un índice de fila `g`: los enteros son `g`, el texto es `md5(g)` convertido al tipo de la
  columna (así `varchar(n)` se recorta y las llaves únicas se cumplen), las fechas avanzan un segundo por fila, los
  enums rotan entre sus etiquetas, los dominios usan su tipo base y los arreglos van vacíos.
- Una llave foránea apunta a la fila padre generada con el mismo índice, módulo el número de filas del padre, así los
  datos son consistentes sin leer nada de vuelta. Los padres que la migración no bloquea reciben
  `min(--rows, 100,000)` filas.
- Las llaves foráneas **que agrega la migración** se tratan como ya declaradas, para que las filas (y las que inserta la
  carga) las cumplan y se mida la validación, no un fallo sobre datos que ninguna app real tendría.
- Las columnas identity reciben valores explícitos (`OVERRIDING SYSTEM VALUE`) y las secuencias se mueven después; las
  columnas generadas se calculan solas.
- La carga corre con `session_replication_role = replica` (sin revisar FK ni triggers, así el orden de las tablas no
  importa) y después hace `VACUUM ANALYZE` y un `CHECKPOINT`, para medir desde una tabla estable.

Si una columna tiene un tipo sin generador (geometry, un tipo base propio) y no tiene default, o un `CHECK` rechaza los
valores generados, `probe` se detiene y pide `--seed`: tu propio SQL de carga.

**Límites:** mide *esta* máquina y *estos* datos; compara antes contra después en la misma máquina en lugar de leer
los números absolutos. Las revisiones de Alembic que no se pueden generar offline (MG997) no se pueden probar (pasa su
esquema con `--setup`), y `COPY ... FROM STDIN` y los meta-comandos de `psql` no se soportan.

</details>

### Supresiones con motivo

Un hallazgo se silencia con un comentario que nombra la regla y **por qué** la sentencia es segura:

```sql
-- migrationguard:ignore MG001 reason="table has < 1k rows, approved in #42"
CREATE INDEX idx_small ON tiny_table (code);

ALTER TABLE prices DROP COLUMN legacy; -- migrationguard:ignore MG011 reason="unused since v2.3"
```

- Un comentario en su propia línea cubre la siguiente sentencia; después de código, cubre esa sentencia. Nunca cubre
  un archivo completo.
- Varias reglas separadas por comas: `migrationguard:ignore MG003, MG010 reason="..."`.
- El motivo es obligatorio: sin él la supresión no se aplica y se reporta como MG999. Una supresión que no tapó nada se
  reporta como MG998, para que no se acumulen comentarios viejos.

En las revisiones de Alembic es un comentario de Python y cubre todo el SQL que genera la sentencia de Python a la que
pertenece:

```python
def upgrade() -> None:
    # migrationguard:ignore MG001 reason="tiny table, approved in #42"
    op.create_index("idx_small", "tiny_table", ["code"])

    with op.batch_alter_table("prices") as batch:
        batch.drop_column("legacy")  # migrationguard:ignore MG011 reason="unused since v2.3"
```

### CI, GitHub Action y pre-commit

**GitHub Action.** Los hallazgos aparecen como anotaciones en las líneas cambiadas del pull request, el resumen del job
muestra la tabla en Markdown y, con `upload-sarif`, también llegan a la pestaña Security:

```yaml
# .github/workflows/migrations.yml
on: pull_request
permissions:
  contents: read
  security-events: write   # solo para upload-sarif
jobs:
  migrationguard:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: IrvinSegura/migrationguard@v0.1.0
        with:
          paths: db/migrations
          fail-on: error
          upload-sarif: true
```

Entradas: `paths`, `fail-on`, `args` (opciones extra como `--pg-version 16`), `version` (instala esa versión desde PyPI
en lugar del código de la acción), `python-version`, `upload-sarif` y `sarif-file`; la salida `exit-code` trae el
código de salida. Para el modo online, define `MIGRATIONGUARD_DATABASE_URL` desde un secreto en el `env` del paso. Para
Alembic, instala antes las dependencias del proyecto en un `.venv` (o configura `[tool.migrationguard.alembic] python`),
porque `env.py` importa la app.

**pre-commit.** El hook analiza el proyecto completo (el orden de las migraciones importa) cuando se agrega un `.sql`
o un archivo dentro de un directorio `migrations`, `versions`, `alembic` o `db`:

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/IrvinSegura/migrationguard
    rev: v0.1.0
    hooks:
      - id: migrationguard
```

## Reglas

Cada regla tiene su página en [`docs/rules/`](docs/rules) con qué detecta, por qué es peligroso, un ejemplo malo, uno
bueno y referencias. Las pruebas ejecutan los ejemplos de cada página, así que la documentación no puede quedar
desactualizada.

| ID | Nombre | Severidad | Detecta |
|---|---|---|---|
| [MG001](docs/rules/MG001.md) | `create-index-without-concurrently` | error | `CREATE INDEX` sin `CONCURRENTLY` en una tabla existente |
| [MG002](docs/rules/MG002.md) | `concurrently-in-transaction` | error | Operaciones `CONCURRENTLY` dentro de `BEGIN ... COMMIT` (PostgreSQL las rechaza) |
| [MG003](docs/rules/MG003.md) | `add-column-volatile-default` | error | `ADD COLUMN` con default volátil (`gen_random_uuid()`, `random()`, `serial`, `IDENTITY`…) |
| [MG004](docs/rules/MG004.md) | `alter-column-type` | error / warning | `ALTER COLUMN ... TYPE`; warning si el tipo nuevo puede ser una ampliación binariamente compatible |
| [MG005](docs/rules/MG005.md) | `set-not-null` | warning | `SET NOT NULL` (o `ADD CONSTRAINT ... NOT NULL` en PG 18) sin una restricción validada |
| [MG006](docs/rules/MG006.md) | `add-foreign-key-without-not-valid` | error | `ADD FOREIGN KEY` (o `ADD COLUMN ... REFERENCES`) sin `NOT VALID` |
| [MG007](docs/rules/MG007.md) | `add-check-without-not-valid` | warning | `ADD CHECK` sin `NOT VALID` |
| [MG008](docs/rules/MG008.md) | `add-unique-constraint` | error | `ADD UNIQUE` sin `USING INDEX` |
| [MG009](docs/rules/MG009.md) | `add-primary-key` | error | `ADD PRIMARY KEY` sin `USING INDEX` |
| [MG010](docs/rules/MG010.md) | `missing-lock-timeout` | warning | `ACCESS EXCLUSIVE` sin `lock_timeout` (el problema de la cola de locks) |
| [MG011](docs/rules/MG011.md) | `drop-column` | warning | `DROP COLUMN` que la app en ejecución todavía puede usar |
| [MG012](docs/rules/MG012.md) | `drop-table` | warning | `DROP TABLE` |
| [MG013](docs/rules/MG013.md) | `rename-column-or-table` | warning | `RENAME COLUMN` / `RENAME TO` sobre una tabla |
| [MG014](docs/rules/MG014.md) | `vacuum-full-or-cluster` | error | `VACUUM FULL` y `CLUSTER` |
| [MG015](docs/rules/MG015.md) | `reindex-without-concurrently` | error | `REINDEX` sin `CONCURRENTLY` (PostgreSQL 12+) |
| [MG016](docs/rules/MG016.md) | `add-column-stored-generated` | error | `ADD COLUMN ... GENERATED ALWAYS AS (...) STORED` (reescribe la tabla) |
| [MG017](docs/rules/MG017.md) | `concurrently-behind-open-transaction` | error | Flyway: `CREATE INDEX` / `REINDEX CONCURRENTLY` con el lock transaccional de Flyway activo (la migración nunca termina) |

Hallazgos sobre el propio análisis:

| ID | Nombre | Severidad | Significado |
|---|---|---|---|
| MG000 | `parse-error` | error | PostgreSQL no puede parsear la migración; no corrió ninguna regla sobre ella |
| MG997 | `unanalyzable-migration` | warning | No se pudo generar offline el SQL de una revisión de Alembic |
| MG998 | `unused-suppression` | info | Una supresión no coincidió con ningún hallazgo de su sentencia |
| MG999 | `invalid-suppression` | warning | Una supresión sin motivo, con un id desconocido o sin sentencia después |

## Resultados

Medido en noviembre de 2026 con [`scripts/benchmarks.py`](scripts/benchmarks.py) en una laptop con Windows 11 (Docker
Desktop sobre WSL 2, 12 CPU, 7.4 GB), PostgreSQL 17.11 y Python 3.14.

**Análisis estático:** `check` sobre 500 migraciones generadas (8 sentencias cada una, riesgosas y seguras, con una
supresión) tarda **0.40 s** en parsear, analizar y producir 1 500 hallazgos.

**probe, antes y después:** cada migración corrió en un contenedor nuevo con `prices` lleno de 5 000 000 de filas,
2 clientes `SELECT` y 2 `INSERT` por tabla bloqueada, 3 s de calentamiento y 2 s de enfriamiento. Los archivos están en
[`examples/probe`](examples/probe).

| Cambio (5 000 000 filas) | Migración | Escrituras bloqueadas | Lecturas bloqueadas | p99 de INSERT durante | Veredicto |
|---|---|---|---|---|---|
| CREATE INDEX | `index-blocking.sql` | 1.52 s | 0.00 s | 1,515 ms | UNSAFE |
| CREATE INDEX CONCURRENTLY | `index-concurrently.sql` | 0.00 s | 0.00 s | 7 ms | SAFE |
| SET NOT NULL | `not-null-blocking.sql` | 0.34 s | 0.34 s | 340 ms | SAFE |
| CHECK NOT VALID + VALIDATE + SET NOT NULL | `not-null-check.sql` | 0.00 s | 0.00 s | 4 ms | SAFE |
| ADD FOREIGN KEY | `fk-blocking.sql` | 4.31 s | 0.00 s | 4,311 ms | UNSAFE |
| ADD FOREIGN KEY NOT VALID + VALIDATE | `fk-not-valid.sql` | 0.00 s | 0.00 s | 12 ms | SAFE |
| ADD COLUMN ... DEFAULT gen_random_uuid() | `volatile-default-blocking.sql` | 13.6 s | 13.6 s | 13,588 ms | UNSAFE |
| ADD COLUMN y después SET DEFAULT | `volatile-default-nullable.sql` | 0.00 s | 0.00 s | - | SAFE |
| ADD COLUMN detrás de una lectura de 10 s | `add-column.sql` | 9.99 s | 9.99 s | 9,990 ms | UNSAFE |
| Lo mismo, con `lock_timeout = '1s'` | `add-column-lock-timeout.sql` | 1.00 s | 1.00 s | 1,004 ms | FAILED |

- Todas las variantes seguras bloquearon cero: `CONCURRENTLY`, `NOT VALID` + `VALIDATE` y el `CHECK` validado toman
  locks que dejan pasar lecturas y escrituras.
- `SET NOT NULL` bloqueó 0.34 s, por debajo del límite de 1 s, así que a este tamaño es `SAFE`; el escaneo crece con la
  tabla.
- `volatile-default-nullable.sql` deja el llenado de las filas existentes para un paso posterior por lotes: lo que
  muestra es que el cambio de esquema ya no reescribe 5 millones de filas bajo `ACCESS EXCLUSIVE`.

<img src="docs/images/probe-insert-latency.svg" alt="Latencia de INSERT durante CREATE INDEX y CREATE INDEX CONCURRENTLY" width="100%">

<details>
<summary><b>El último par: una migración de 1 ms que bloqueó todas las consultas</b></summary>

```sql
ALTER TABLE prices ADD COLUMN discount_cents integer;
```

Una columna nullable sin default: desde PostgreSQL 11 solo escribe en el catálogo, cerca de un milisegundo en una
tabla de cualquier tamaño. Cualquier linter la da por segura, y lo es, salvo que alguien esté leyendo la tabla en ese
momento.

`ADD COLUMN` necesita `ACCESS EXCLUSIVE` durante ese milisegundo, y cualquier transacción abierta que tocó `prices`
tiene al menos `ACCESS SHARE` (un `SELECT` normal lo toma), así que el `ALTER` espera. Lo que nadie espera es lo que
pasa después: PostgreSQL concede los locks en orden, y una petición nueva que choca con una petición **que ya está
esperando** se forma detrás de ella, aunque sea compatible con el lock que realmente está tomado. Un `SELECT` no choca
con el reporte lento, pero sí con el `ACCESS EXCLUSIVE` que la migración está esperando:

```text
consulta del reporte (tiene ACCESS SHARE, corre varios minutos)
    ALTER TABLE ... ADD COLUMN (espera ACCESS EXCLUSIVE)
        SELECT ... (espera detrás del ALTER)
        INSERT ... (espera detrás del ALTER)
        SELECT ... (espera detrás del ALTER)
```

Con `probe --long-transaction 10`, el `ALTER` «de un milisegundo» duró diez segundos, todos esperando su lock, y en
esos diez segundos no terminó ninguna lectura ni escritura sobre `prices`:

<img src="docs/images/probe-add-column.png" alt="Reporte HTML de probe para ADD COLUMN detrás de una lectura de 10 s: UNSAFE, lecturas y escrituras bloqueadas 9.98 s y la migración esperando su lock 9.95 s" width="100%">

En producción es peor: la app no espera, las peticiones siguen llegando, el pool de conexiones se agota, fallan
los health checks y un reporte de tres minutos convierte un `ALTER` de un milisegundo en tres minutos de caída de toda la aplicación.

**La corrección** es rendirse pronto y reintentar:

```sql
SET lock_timeout = '1s';
ALTER TABLE prices ADD COLUMN discount_cents integer;
```

El `ALTER` espera como mucho un segundo, falla con `canceling statement due to lock timeout` y libera su lugar en la
cola. El veredicto es `FAILED` porque la columna no se agregó, y ese es el punto: un segundo de tráfico bloqueado en
lugar de diez y una migración que se vuelve a correr un momento después. Ayudan también `statement_timeout` para los
roles de la app e `idle_in_transaction_session_timeout` para las transacciones olvidadas.

`check` reporta toda sentencia que necesita `ACCESS EXCLUSIVE` sin `lock_timeout` como
[MG010](docs/rules/MG010.md), sin importar el tamaño de la tabla, porque la cola de locks no depende de él.

</details>

## Stack tecnológico

| Capa | Tecnologías |
|---|---|
| Lenguaje | Python 3.12+ con tipos estrictos (`py.typed`) |
| Parser | [pglast](https://github.com/lelit/pglast) (libpg_query, el parser extraído del código de PostgreSQL) |
| CLI y salida | Typer, Rich |
| Configuración | Pydantic, `tomllib` (`pyproject.toml` o `migrationguard.toml`) |
| Fuentes | Alembic (modo offline en el intérprete del proyecto), Flyway (`flyway.conf`, `.sql.conf`, Spring Boot) |
| Modo online | psycopg 3 (extra `migrationguard[online]`) |
| probe | psycopg 3, testcontainers, Docker (extra `migrationguard[probe]`) |
| Reportes | Texto, JSON, SARIF 2.1.0, anotaciones de GitHub, Markdown, HTML con gráficas SVG |
| Calidad | pytest, pytest-cov, testcontainers con PostgreSQL 13 a 18, Ruff, mypy `--strict` |
| Distribución | uv, GitHub Actions, PyPI con trusted publishing, GitHub Action compuesta, hook de pre-commit |

## Inicio rápido

**Requisitos:** Python 3.12 o superior. Docker solo para `probe`.

```bash
pip install migrationguard        # o sin instalar: uvx migrationguard check
```

```bash
# Dentro de un proyecto: detecta Alembic (alembic.ini), Flyway (scripts V__) o archivos .sql.
migrationguard check

# O apuntando a proyectos, directorios o archivos.
migrationguard check path/to/project path/to/migration.sql --format json
```

| Opción | Por defecto | Descripción |
|---|---|---|
| `--source` | `auto` | `auto`, `sql`, `alembic` o `flyway` |
| `--format` | `text` | A stdout: `text`, `json`, `sarif`, `github` (anotaciones) o `markdown` |
| `--report` | ninguno | `FORMATO:RUTA`: escribe además un reporte a un archivo; repetible (`--report sarif:mg.sarif`) |
| `--pg-version` | `17` | Versión mayor de PostgreSQL destino, 13 a 18 (se detecta en modo online) |
| `--database-url` | ninguno | Modo online (también `MIGRATIONGUARD_DATABASE_URL`) |
| `--fail-on` | `error` | Severidad mínima (`info`, `warning`, `error`) que hace salir con 1 |
| `--config` | se busca | Archivo de configuración; si no, se busca `migrationguard.toml` o `pyproject.toml` hacia arriba |
| `--no-color` | apagado | Salida sin color, útil en los logs de CI |

Las opciones de la línea de comandos ganan sobre el archivo de configuración.

| Código de salida | Significado |
|---|---|
| 0 | Ningún hallazgo en o por encima de `--fail-on` |
| 1 | Al menos un hallazgo en o por encima de `--fail-on` |
| 2 | Error de uso o de configuración (por ejemplo, una ruta que no existe) |
| 3 | Una migración no se pudo parsear |

<details>
<summary><b>Modo online y probe</b></summary>

```bash
pip install 'migrationguard[online]'
export MIGRATIONGUARD_DATABASE_URL='postgresql://readonly@db.internal/app'
migrationguard check
```

```bash
pip install 'migrationguard[probe]'    # necesita Docker corriendo
migrationguard probe --setup examples/probe/schema.sql examples/probe/add-column.sql --long-transaction 10
```

</details>

## Configuración

En `pyproject.toml` (o las mismas llaves en el nivel superior de `migrationguard.toml`):

```toml
[tool.migrationguard]
pg_version = 17
source = "auto"               # auto | sql | alembic | flyway
fail_on = "error"             # info | warning | error
exclude = ["src/app/migrations/versions/0001_*"]   # globs relativos al archivo de configuración

[tool.migrationguard.rules]
MG011 = "off"                 # los borrados los manejamos a mano
MG010 = "error"               # on | off | info | warning | error

[tool.migrationguard.alembic]
python = ".venv/bin/python"   # intérprete donde están instalados Alembic y la app

[tool.migrationguard.flyway]
locations = ["db/migration"]
mixed = true                  # spring.flyway.mixed; se lee de flyway.conf si no está
transactional_lock = false    # spring.flyway.postgresql.transactional-lock (MG017)

[tool.migrationguard.online]
small_table_rows = 10_000       # por debajo: los hallazgos que dependen del tamaño bajan a info
large_table_rows = 1_000_000    # desde aquí: suben a error
rewrite_throughput_mb_s = 100   # para estimar cuánto dura el lock
```

Las llaves y los ids de regla desconocidos se rechazan (código de salida 2), así un error de dedo no pasa inadvertido.

## Arquitectura

Un pipeline de una sola dirección: cada fuente convierte el proyecto en unidades de migración con su SQL, el parser
las parte en sentencias, el motor corre las reglas sobre cada sentencia con el contexto de la migración y los
reporteros dan formato al resultado.

```mermaid
flowchart LR
    SQL[".sql"] --> SRC
    ALE["Alembic<br/>upgrade --sql"] --> SRC
    FLY["Flyway<br/>V__ / R__"] --> SRC
    SRC[sources<br/>detección y orden] --> PARSE[parsing<br/>pglast]
    PARSE --> ENGINE
    subgraph ENGINE[analysis.engine]
        CTX[AnalysisContext] --> RULES[rules<br/>MG001-MG017]
        RULES --> SUP[suppression]
    end
    DB[(PostgreSQL<br/>solo lectura)] -.->|modo online| CAT[catalog]
    CAT -.-> RISK[risk]
    ENGINE --> RISK
    RISK --> REP[reporting<br/>text, json, sarif, github, markdown]
    ENGINE --> PROBE[probe<br/>Docker + carga + monitor]
```

### Flujo de una sentencia

```mermaid
sequenceDiagram
    autonumber
    participant S as Fuente
    participant P as Parser
    participant E as Motor
    participant C as Contexto
    participant R as Reglas
    S->>P: Unidad de migración (SQL, archivo, ¿transaccional?)
    P->>E: Sentencias con texto, línea y columna
    loop Cada sentencia
        E->>R: check(stmt, ctx)
        R-->>E: Hallazgos (lock, operaciones bloqueadas, corrección)
        E->>C: ctx.apply(stmt)
    end
    E->>E: Aplica supresiones, severidades y riesgo
```

### Módulos

| Módulo | Responsabilidad |
|---|---|
| `parsing` | Parte el SQL en sentencias con pglast, con texto original, línea y columna; los errores de sintaxis son MG000 |
| `sources` | SQL plano, Alembic (ejecuta el runner en el intérprete del proyecto), Flyway y la detección automática |
| `analysis` | Motor, contexto de la migración, modelo de locks, versiones de PostgreSQL y volatilidad de funciones |
| `rules` | Las 17 reglas, sin estado, con su registro y severidades; cada mensaje en inglés y español |
| `i18n.py` | Textos en inglés y español (`Text`) para el reporte HTML bilingüe |
| `suppression.py` | Lee los comentarios `migrationguard:ignore` de SQL y de Python y los asigna a sentencias |
| `config` | Modelos de Pydantic y carga de `pyproject.toml` / `migrationguard.toml` |
| `catalog` | Introspección de solo lectura del servidor en modo online |
| `risk` | Severidad ajustada al tamaño real y tiempo estimado de lock |
| `reporting` | Reporteros text, JSON, SARIF, GitHub y Markdown |
| `probe` | Contenedor, generación de datos, carga, monitor de locks, estadísticas y reportes de `probe` |
| `cli` | Comandos `check` y `probe` con Typer y códigos de salida |

## Decisiones técnicas

<details open>
<summary><b>Parsear con pglast, el parser real de PostgreSQL</b></summary>

Cada regla depende de saber exactamente qué hace una sentencia: `CREATE INDEX` y `CREATE INDEX CONCURRENTLY` se
diferencian por una palabra y por minutos de escrituras bloqueadas. Un parseo equivocado es peor que ninguno, porque
produce un falso negativo que parece un reporte limpio. pglast incluye libpg_query, el parser extraído del código de
PostgreSQL: si PostgreSQL lo parsea, MigrationGuard lo ve, y el SQL inválido se reporta (MG000) en lugar de analizarse
a medias. Los comentarios de supresión también se leen con su scanner, así un `--` dentro de un string nunca se toma
por comentario.

Se descartaron las expresiones regulares (no distinguen una palabra clave de la misma palabra en un string, y sus
falsos negativos son silenciosos), sqlglot (buen soporte de consultas, pero gran parte del DDL de PostgreSQL falta o
pierde el detalle que las reglas necesitan) y pedirle a un servidor vivo que parsee (exacto, pero exige un servidor
para un chequeo estático). A cambio, pglast es una extensión compilada: la CI prueba 3.12 a 3.14 en Linux y 3.14 en
Windows para detectar a tiempo una rueda faltante.
</details>

<details>
<summary><b>Analizar el SQL que Alembic genera, no el Python de la revisión</b></summary>

El SQL que llega a PostgreSQL depende del dialecto de Alembic, de los tipos de SQLAlchemy, de argumentos como
`postgresql_concurrently=True` y de lo que configure `env.py`. Reimplementar todo eso analizando el AST de Python se
desviaría de lo que Alembic emite de verdad y no podría seguir helpers, ciclos ni valores calculados. Por eso se corre
`alembic upgrade --sql` en el intérprete del propio proyecto (configurado, si no el `.venv`, si no el actual), con una
URL de PostgreSQL que elige el dialecto sin abrir conexión, y cada revisión por separado.

El runner registra, para cada fragmento de SQL, las líneas del archivo de la revisión que estaban en la pila de
llamadas: así cada hallazgo apunta a la llamada `op.*` o `batch.*` y no a un SQL generado que el usuario nunca ve. El
costo es que el proyecto analizado debe tener sus dependencias instaladas, y que `alembic_runner.py` solo puede usar la
biblioteca estándar y Alembic (por eso lo cubre una prueba de integración y no la cobertura).
</details>

<details>
<summary><b>Reglas sin estado y un contexto separado</b></summary>

Que una sentencia sea peligrosa depende muchas veces de lo anterior: un `ALTER` sobre una tabla creada en la misma
migración es instantáneo, MG010 necesita saber si `lock_timeout` sigue vigente después de un `COMMIT`, MG002 si hay
una transacción abierta. Si cada regla llevara su propia cuenta, la contabilidad se repetiría y las copias no
coincidirían.

Las reglas son clases con metadatos y un solo método, `check(stmt, ctx)`, que nunca asigna a `self`.
`AnalysisContext` guarda el estado de una unidad de migración y el motor controla el orden: corre todas las reglas y
luego `ctx.apply(stmt)`, así cada regla ve el estado *antes* de la sentencia. Corregir el contexto corrige todas las
reglas a la vez; a cambio, una regla no puede mirar hacia adelante.
</details>

<details>
<summary><b>Las supresiones exigen un motivo</b></summary>

Un «ignore» sin explicación pierde lo único que un revisor necesita después: por qué se consideró seguro y si sigue
siéndolo. Con motivo opcional, en la práctica casi nunca se escribe. Por eso una supresión sin motivo, con un id
desconocido o sin sentencia después no se aplica y se reporta (MG999), y una que no tapó nada también (MG998). Cada
excepción queda auditable en el code review junto a la sentencia que cubre; las reglas que un equipo no quiere en
absoluto se apagan en la configuración, y las migraciones viejas se saltan con `exclude`.
</details>

<details>
<summary><b>Modo online opcional y de solo lectura</b></summary>

Conectar un linter a la base de producción exige que no cambie nada, no tome locks que bloqueen la app, no necesite
credenciales poderosas y no filtre la cadena de conexión. El modo online solo se activa con `--database-url` o la
variable de entorno, el driver es un extra opcional y la conexión es de solo lectura por construcción. Lee únicamente
catálogos del sistema (`reltuples` y `n_live_tup` son estimaciones, suficientes para umbrales de 10 000 y 1 000 000
filas, sin el costo de un `count(*)`), y solo cambia severidades y agrega el riesgo: nunca agrega ni quita hallazgos
que no dependen del tamaño.
</details>

<details>
<summary><b><code>probe</code> solo corre en una base desechable que levanta él mismo</b></summary>

Correr una migración con carga sintética contra una base que indica el usuario es peligroso: una URL mal escrita
aplicaría la migración a producción, insertaría millones de filas falsas y tomaría justo los locks contra los que la
herramienta advierte. `probe` no acepta ninguna URL: siempre levanta su propio contenedor `postgres:<versión>-alpine`
con testcontainers y lo borra al terminar. Los resultados dependen de los datos generados y de la máquina, así que
muestran la *diferencia* entre una migración que bloquea y una segura, no tiempos de producción.
</details>

## Seguridad

| Riesgo | Defensa |
|---|---|
| Modificar la base en modo online | `default_transaction_read_only = on`, timeout de conexión de 10 s y de sentencia de 15 s; solo lee catálogos del sistema, así basta un usuario con `CONNECT` |
| Filtrar la contraseña de la base | La URL nunca se lee de un archivo de configuración, solo de la línea de comandos o del entorno (en CI, desde un secreto) |
| Aplicar una migración de prueba a producción | `probe` no acepta una URL: solo corre en el contenedor que levanta y borra |
| Silenciar un problema sin dejar rastro | Supresiones por sentencia, con motivo obligatorio; las inválidas y las que sobran aparecen en el reporte |
| Una directiva escondida en un string | Los comentarios se leen con el scanner de pglast y el tokenizer de Python, nunca con una búsqueda de texto |
| Un error de dedo en la configuración | Las llaves y los ids de regla desconocidos se rechazan con código 2 |
| Reporte HTML que carga recursos externos | Un solo archivo autocontenido, sin scripts ni peticiones de red; hasta el cambio de idioma es solo CSS |

> [!WARNING]
> En un proyecto Alembic, `check` ejecuta `env.py` y las revisiones (en modo offline) con el intérprete del proyecto,
> porque es la única forma de obtener el SQL real. Analiza solo repositorios en los que confíes, igual que si corrieras
> `alembic upgrade --sql` tú mismo.

## Pruebas

| Suite | Comando | Qué cubre |
|---|---|---|
| Unitarias | `uv run pytest tests/unit` | **372 pruebas**: parser, modelo de locks, contexto, configuración, Flyway, detección, supresiones en SQL y Python, reporteros, modo online simulado y la lógica de `probe` (datos, plan, estadísticas, reportes) |
| Reglas | incluidas en las unitarias | Cada regla corre contra sus fixtures en `tests/fixtures/rules/<id>/` (80 archivos): los `bad-*.sql` deben dispararla y los `good-*.sql` no. Además se ejecutan los ejemplos de cada página de `docs/rules/` |
| Integración | `uv run pytest tests/integration` | **15 pruebas**: Alembic real en modo offline, modo online y `probe` contra PostgreSQL real con testcontainers |
| De punta a punta | `uv run pytest tests/e2e` | **30 pruebas**: los comandos `check` y `probe` de la CLI, formatos, `--report` y códigos de salida |

La suite falla si una regla no tiene fixtures de ambos tipos. Las pruebas de modo online y `probe` levantan
PostgreSQL en Docker, o se saltan si no hay Docker.

La CI corre en GitHub Actions:

| Workflow | Cuándo | Qué hace |
|---|---|---|
| `ci.yml` | Push a `main` y cada pull request | Ruff, formato y mypy; pruebas en Python 3.12, 3.13 y 3.14 en Linux y 3.14 en Windows; modo online contra PostgreSQL 13 a 18; `probe` en 13 y 18; y la propia GitHub Action sobre `examples/demo` |
| `release.yml` | Con cada tag `v*` | Revisa que el tag coincida con la versión, construye con `uv build`, publica en TestPyPI, instala desde ahí con una prueba de humo y solo entonces publica en PyPI |

## Desarrollo

**Requisitos:** [uv](https://docs.astral.sh/uv/) y, para las pruebas de integración, Docker.

```bash
uv sync --extra probe
uv run pytest --cov
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

`uv run --extra probe python scripts/benchmarks.py --rows 5000000 --images docs/images` reproduce los
[resultados](#resultados) y las gráficas, y `uv run --with pillow python scripts/demo_gif.py path/to/project`
genera el GIF del inicio.

## Publicar una versión

1. Cambia la versión en `pyproject.toml` y mueve las notas de `Unreleased` en [`CHANGELOG.md`](CHANGELOG.md).
2. Sube un tag `v<versión>`. El workflow `release` hace el resto.

La publicación usa [trusted publishing](https://docs.pypi.org/trusted-publishers/): antes del primer tag, registra un
publicador pendiente para este repositorio, workflow `release.yml` y entornos `testpypi` / `pypi` en TestPyPI y PyPI.

## Estructura del repositorio

```
src/migrationguard/   el paquete: parsing, sources, analysis, rules, config, catalog, risk, reporting, probe, cli
tests/unit/           pruebas unitarias y de reglas
tests/integration/    Alembic real y PostgreSQL 13-18 con testcontainers
tests/e2e/            la CLI de punta a punta
tests/fixtures/       fixtures por regla (bad-*.sql / good-*.sql) y proyectos Alembic y Flyway de ejemplo
docs/rules/           una página por regla, con ejemplos que ejecutan las pruebas
docs/images/          GIF de la demo, gráficas y capturas de los reportes de probe
examples/demo/        migraciones con hallazgos conocidos (las usa la CI de la GitHub Action)
examples/probe/       pares de migraciones antes/después de los resultados
scripts/              benchmarks y generación del GIF
action.yml            GitHub Action compuesta
.pre-commit-hooks.yaml  hook de pre-commit
```

## Documentación

| Documento | Contenido |
|---|---|
| [Reglas](docs/rules) | Una página por regla: qué detecta, por qué es peligroso, ejemplo malo y bueno, notas y referencias |
| [CHANGELOG](CHANGELOG.md) | Los cambios de cada versión |

---

<div align="center">
<sub>Hecho por <a href="https://github.com/IrvinSegura">Irvin Segura</a> · <a href="LICENSE">MIT</a></sub>
</div>
#   M i g r a t i o n G u a r d  
 