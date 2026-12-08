"""Backup de una base de MotherDuck en otra (zero-copy clone) y verificación por filas.

Variables de entorno (las inyecta GitHub Actions):
  MOTHERDUCK_TOKEN  token de la cuenta de servicio (duckdb lo lee del entorno al conectar a "md:")
  SOURCE_DB         base a copiar (p. ej. db_prod)
  BACKUP_DB         base destino; debe terminar en "_backup" y ser distinta de SOURCE_DB

Sale con código 1 si falta algo, si la copia falla o si algún recuento de filas no coincide.
"""
import os
import sys

import duckdb


def quote_ident(name):
    """Entrecomilla un identificador SQL (escapa comillas dobles)."""
    return '"' + name.replace('"', '""') + '"'


def validate_names(source_db, backup_db):
    """Guarda contra OVERWRITE sobre una base que no es de backup."""
    if not source_db or not backup_db:
        raise ValueError("SOURCE_DB y BACKUP_DB son obligatorias")
    if source_db == backup_db:
        raise ValueError("SOURCE_DB y BACKUP_DB no pueden ser la misma base")
    if not backup_db.endswith("_backup"):
        raise ValueError(f"BACKUP_DB debe terminar en '_backup' (recibido: {backup_db})")


def run_backup(con, source_db, backup_db):
    """Crea la base destino si no existe y la sobrescribe con el contenido de la origen."""
    con.execute(f"CREATE DATABASE IF NOT EXISTS {quote_ident(backup_db)};")
    # Sintaxis MotherDuck: COPY FROM DATABASE <src> (OVERWRITE) TO <dst>
    con.execute(
        f"COPY FROM DATABASE {quote_ident(source_db)} (OVERWRITE) TO {quote_ident(backup_db)};"
    )


def list_tables(con, database):
    """Tablas base (sin vistas ni temporales) de una base, como (schema, tabla)."""
    rows = con.execute(
        """
        SELECT schema_name, table_name
        FROM duckdb_tables()
        WHERE database_name = ? AND NOT temporary
        ORDER BY schema_name, table_name;
        """,
        [database],
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def count_rows(con, database, schema, table):
    fqn = ".".join(quote_ident(p) for p in (database, schema, table))
    return con.execute(f"SELECT COUNT(*) FROM {fqn};").fetchone()[0]


def verify_backup(con, source_db, backup_db):
    """Compara filas tabla a tabla. Devuelve la lista de discrepancias (vacía = OK)."""
    source_tables = list_tables(con, source_db)
    backup_tables = set(list_tables(con, backup_db))
    problems = []

    if not source_tables:
        problems.append(f"{source_db} no tiene tablas: no hay nada que verificar")

    for schema, table in source_tables:
        name = f"{schema}.{table}"
        src_count = count_rows(con, source_db, schema, table)
        if (schema, table) not in backup_tables:
            problems.append(f"{name}: no existe en {backup_db} (origen tiene {src_count} filas)")
            print(f"[KO] {name}: origen={src_count} backup=<no existe>")
            continue
        bkp_count = count_rows(con, backup_db, schema, table)
        status = "OK" if src_count == bkp_count else "KO"
        print(f"[{status}] {name}: origen={src_count} backup={bkp_count}")
        if src_count != bkp_count:
            problems.append(f"{name}: origen={src_count} backup={bkp_count}")

    return problems


def main():
    source_db = os.environ.get("SOURCE_DB", "").strip()
    backup_db = os.environ.get("BACKUP_DB", "").strip()

    if not os.environ.get("MOTHERDUCK_TOKEN"):
        print("[ERROR] Falta la variable MOTHERDUCK_TOKEN")
        sys.exit(1)
    try:
        validate_names(source_db, backup_db)
    except ValueError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    print(f"[*] Backup {source_db} -> {backup_db}")
    con = duckdb.connect("md:")
    try:
        run_backup(con, source_db, backup_db)
        print("[*] Copia terminada. Verificando recuentos de filas...")
        problems = verify_backup(con, source_db, backup_db)
    finally:
        con.close()

    if problems:
        print("[ERROR] La verificación del backup ha fallado:")
        for p in problems:
            print(f"  - {p}")
        sys.exit(1)
    print("[OK] Backup verificado: todas las tablas coinciden.")


if __name__ == "__main__":
    main()
