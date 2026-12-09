"""Tests de la validación de entorno de scripts/sync_bronze.py (run_sync).

Sin red ni credenciales: duckdb.connect y boto3.client están mockeados.
"""
import importlib.util
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("boto3")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sync_bronze.py"
spec = importlib.util.spec_from_file_location("sync_bronze", SCRIPT)
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)

VALID = {
    "ENV": "dev",
    "S3_BUCKET": "pipeline-scrapping-linkedin-dev",
    "MOTHERDUCK_TOKEN": "tok",
    "MOTHERDUCK_DB": "db_dev",
    "AWS_ACCESS_KEY_ID": "AKIAFAKE",
    "AWS_SECRET_ACCESS_KEY": "secret",
    "AWS_REGION": "eu-north-1",
}


class Sentinel(Exception):
    pass


@pytest.fixture
def mocks(monkeypatch):
    for k in VALID:
        monkeypatch.delenv(k, raising=False)
    connect = mock.Mock(side_effect=Sentinel("cortado en connect"))
    client = mock.Mock(side_effect=AssertionError("boto3.client no debe llamarse"))
    monkeypatch.setattr(sb.duckdb, "connect", connect)
    monkeypatch.setattr(sb.boto3, "client", client)
    return connect, client


def set_env(monkeypatch, **over):
    env = {**VALID, **over}
    for k, v in env.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)


@pytest.mark.parametrize("value", [None, "", "   "])
@pytest.mark.parametrize("name", list(VALID))
def test_variable_obligatoria_ausente_o_vacia(name, value, mocks, monkeypatch, capsys):
    connect, client = mocks
    set_env(monkeypatch, **{name: value})
    with pytest.raises(SystemExit) as e:
        sb.run_sync()
    assert e.value.code == 1
    assert name in capsys.readouterr().out
    connect.assert_not_called()
    client.assert_not_called()


def test_sin_env_no_asume_prod(mocks, monkeypatch, capsys):
    connect, client = mocks
    set_env(monkeypatch, ENV=None, MOTHERDUCK_DB="db_prod")
    with pytest.raises(SystemExit) as e:
        sb.run_sync()
    assert e.value.code == 1
    assert "ENV" in capsys.readouterr().out
    connect.assert_not_called()
    client.assert_not_called()


@pytest.mark.parametrize("bad", ["staging", "production", "dev prod"])
def test_env_invalido(bad, mocks, monkeypatch):
    connect, client = mocks
    set_env(monkeypatch, ENV=bad)
    with pytest.raises(SystemExit) as e:
        sb.run_sync()
    assert e.value.code == 1
    connect.assert_not_called()
    client.assert_not_called()


@pytest.mark.parametrize("env,bucket,db", [
    ("dev", "pipeline-scrapping-linkedin-dev", "db_dev"),
    (" DEV ", "pipeline-scrapping-linkedin-dev", "db_dev"),
    ("prod", "pipeline-scrapping-linkedin", "db_prod"),
    (" Prod ", "pipeline-scrapping-linkedin", "db_prod"),
])
def test_validos_llegan_a_conectar(env, bucket, db, mocks, monkeypatch):
    connect, _ = mocks
    set_env(monkeypatch, ENV=env, S3_BUCKET=bucket, MOTHERDUCK_DB=db)
    with pytest.raises(Sentinel):
        sb.run_sync()
    connect.assert_called_once()
    assert connect.call_args.args[0].startswith(f"md:{db}")


@pytest.mark.parametrize("env,bucket,db,culpable", [
    # ENV=dev apuntando a recursos de prod: el caso que más importa evitar
    ("dev", "pipeline-scrapping-linkedin-dev", "db_prod", "MOTHERDUCK_DB"),
    ("dev", "pipeline-scrapping-linkedin", "db_dev", "S3_BUCKET"),
    # ENV=prod apuntando a recursos de dev
    ("prod", "pipeline-scrapping-linkedin", "db_dev", "MOTHERDUCK_DB"),
    ("prod", "pipeline-scrapping-linkedin-dev", "db_prod", "S3_BUCKET"),
    # Nombres que no son db_<ENV>
    ("dev", "pipeline-scrapping-linkedin-dev", "db_prod_backup", "MOTHERDUCK_DB"),
    ("prod", "pipeline-scrapping-linkedin", "db_x", "MOTHERDUCK_DB"),
])
def test_entornos_mezclados_no_conectan(env, bucket, db, culpable, mocks, monkeypatch, capsys):
    connect, client = mocks
    set_env(monkeypatch, ENV=env, S3_BUCKET=bucket, MOTHERDUCK_DB=db)
    with pytest.raises(SystemExit) as e:
        sb.run_sync()
    assert e.value.code == 1
    assert culpable in capsys.readouterr().out
    connect.assert_not_called()
    client.assert_not_called()


def test_todo_mezclado_informa_de_ambos(mocks, monkeypatch, capsys):
    connect, _ = mocks
    set_env(monkeypatch, ENV="dev", S3_BUCKET="pipeline-scrapping-linkedin", MOTHERDUCK_DB="db_prod")
    with pytest.raises(SystemExit):
        sb.run_sync()
    out = capsys.readouterr().out
    assert "MOTHERDUCK_DB" in out and "S3_BUCKET" in out
    connect.assert_not_called()


def test_combinaciones_del_workflow_son_coherentes():
    # Las mismas que deriva motherduck_sync.yml de TARGET_ENV
    assert sb.check_env_consistency("prod", "pipeline-scrapping-linkedin", "db_prod") == []
    assert sb.check_env_consistency("dev", "pipeline-scrapping-linkedin-dev", "db_dev") == []
