"""Tests de scripts/backup_motherduck.py.

verify_backup se prueba contra DuckDB local real (dos bases en memoria con los mismos
nombres que en MotherDuck). COPY FROM DATABASE (OVERWRITE) solo existe en MotherDuck,
así que la copia y main() se prueban con la conexión mockeada.
"""
import importlib.util
from pathlib import Path
from unittest import mock

import pytest

duckdb = pytest.importorskip("duckdb")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backup_motherduck.py"
spec = importlib.util.spec_from_file_location("backup_motherduck", SCRIPT)
bm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bm)


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("ATTACH ':memory:' AS db_prod")
    c.execute("ATTACH ':memory:' AS db_prod_backup")
    for db in ("db_prod", "db_prod_backup"):
        c.execute(f"CREATE SCHEMA {db}.bronze")
        c.execute(f"CREATE TABLE {db}.bronze.t_scrap_offers_b (id VARCHAR)")
        c.execute(f"CREATE TABLE {db}.main.otra (x INT)")
        c.execute(f"INSERT INTO {db}.bronze.t_scrap_offers_b VALUES ('a'), ('b'), ('c')")
        c.execute(f"INSERT INTO {db}.main.otra VALUES (1)")
    yield c
    c.close()


def test_verify_ok_cuando_coinciden(con):
    assert bm.verify_backup(con, "db_prod", "db_prod_backup") == []


def test_verify_detecta_recuento_distinto(con):
    con.execute("DELETE FROM db_prod_backup.bronze.t_scrap_offers_b WHERE id = 'a'")
    problems = bm.verify_backup(con, "db_prod", "db_prod_backup")
    assert problems == ["bronze.t_scrap_offers_b: origen=3 backup=2"]


def test_verify_detecta_tabla_ausente_en_backup(con):
    con.execute("DROP TABLE db_prod_backup.main.otra")
    problems = bm.verify_backup(con, "db_prod", "db_prod_backup")
    assert len(problems) == 1 and "main.otra: no existe en db_prod_backup" in problems[0]


def test_verify_ignora_vistas(con):
    con.execute("CREATE VIEW db_prod.main.v AS SELECT 1")
    assert bm.verify_backup(con, "db_prod", "db_prod_backup") == []


def test_verify_falla_si_origen_vacio():
    c = duckdb.connect()
    c.execute("ATTACH ':memory:' AS db_prod")
    c.execute("ATTACH ':memory:' AS db_prod_backup")
    assert bm.verify_backup(c, "db_prod", "db_prod_backup") != []


def test_verify_no_mira_otras_bases(con):
    con.execute("ATTACH ':memory:' AS db_dev")
    con.execute("CREATE TABLE db_dev.main.solo_dev (x INT)")
    assert bm.verify_backup(con, "db_prod", "db_prod_backup") == []


def test_run_backup_sql_y_orden():
    fake = mock.MagicMock()
    bm.run_backup(fake, "db_prod", "db_prod_backup")
    sql = [c.args[0] for c in fake.execute.call_args_list]
    assert sql == [
        'CREATE DATABASE IF NOT EXISTS "db_prod_backup";',
        'COPY FROM DATABASE "db_prod" (OVERWRITE) TO "db_prod_backup";',
    ]


@pytest.mark.parametrize("src,dst", [
    ("db_prod", "db_prod"),        # sobrescribir la propia origen
    ("db_prod_backup", "db_prod_backup"),
    ("db_dev", "db_prod"),         # destino que no es de backup
    ("", "db_prod_backup"),
    ("db_prod", ""),
])
def test_validate_names_rechaza(src, dst):
    with pytest.raises(ValueError):
        bm.validate_names(src, dst)


def _run_main(monkeypatch, env, problems=None):
    for k in ("MOTHERDUCK_TOKEN", "SOURCE_DB", "BACKUP_DB"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    fake_con = mock.MagicMock()
    with mock.patch.object(bm.duckdb, "connect", return_value=fake_con) as connect, \
         mock.patch.object(bm, "verify_backup", return_value=problems or []):
        try:
            bm.main()
            code = 0
        except SystemExit as e:
            code = e.code
    return code, connect, fake_con


ENV_OK = {"MOTHERDUCK_TOKEN": "x", "SOURCE_DB": "db_prod", "BACKUP_DB": "db_prod_backup"}


def test_main_ok(monkeypatch):
    code, connect, fake_con = _run_main(monkeypatch, ENV_OK)
    assert code == 0
    connect.assert_called_once_with("md:")  # el token no va en la cadena de conexión
    fake_con.close.assert_called_once()


def test_main_sale_con_1_si_verificacion_falla(monkeypatch):
    code, _, fake_con = _run_main(monkeypatch, ENV_OK, problems=["bronze.t: origen=3 backup=2"])
    assert code == 1
    fake_con.close.assert_called_once()


@pytest.mark.parametrize("quitar", ["MOTHERDUCK_TOKEN", "SOURCE_DB", "BACKUP_DB"])
def test_main_sin_variables_no_conecta(monkeypatch, quitar):
    env = {k: v for k, v in ENV_OK.items() if k != quitar}
    code, connect, _ = _run_main(monkeypatch, env)
    assert code == 1
    connect.assert_not_called()


def test_main_propaga_error_de_copia(monkeypatch):
    for k, v in ENV_OK.items():
        monkeypatch.setenv(k, v)
    fake_con = mock.MagicMock()
    fake_con.execute.side_effect = RuntimeError("COPY falló")
    with mock.patch.object(bm.duckdb, "connect", return_value=fake_con):
        with pytest.raises(RuntimeError):
            bm.main()
    fake_con.close.assert_called_once()
