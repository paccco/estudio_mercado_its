"""Tests de limpiar_duplicados (scrapper/src/main.py) sin red: jobspy y s3_uploader mockeados."""
import importlib
import logging
import sys
import types
import warnings
from pathlib import Path
from unittest import mock

import pandas as pd
import pytest

SRC = Path(__file__).resolve().parents[2] / "scrapper" / "src"


@pytest.fixture
def main_mod(monkeypatch):
    monkeypatch.syspath_prepend(str(SRC))
    monkeypatch.setitem(sys.modules, "jobspy", types.SimpleNamespace(scrape_jobs=mock.Mock()))
    monkeypatch.setitem(
        sys.modules,
        "s3_uploader",
        types.SimpleNamespace(subir_a_s3=mock.Mock(), verificar_conexion_s3=mock.Mock()),
    )
    sys.modules.pop("main", None)
    mod = importlib.import_module("main")
    yield mod
    sys.modules.pop("main", None)


def _csv(tmp_path, filas):
    ruta = tmp_path / "ofertas.csv"
    pd.DataFrame(filas, columns=["job_url", "title", "company", "location"]).to_csv(ruta, index=False)
    return ruta


def test_deduplica_por_url_y_por_titulo_empresa_ubicacion(main_mod, tmp_path, caplog):
    ruta = _csv(tmp_path, [
        ["u1", "Data Engineer", "Acme", "Madrid"],
        ["u1", "Data Engineer", "Acme", "Madrid"],       # misma URL
        ["u2", "Data Engineer", "Acme", "Madrid"],       # misma oferta, otra URL
        ["u3", "Data Engineer", "Acme", "Barcelona"],
        ["u4", "Python Developer", "Beta", "Madrid"],
    ])
    with caplog.at_level(logging.INFO):
        main_mod.limpiar_duplicados(ruta)

    df = pd.read_csv(ruta)
    assert list(df["job_url"]) == ["u1", "u3", "u4"]
    assert "5 -> 3" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_no_emite_avisos_de_deprecacion_de_pandas(main_mod, tmp_path):
    """Con el antiguo inplace=True, pandas 3.1 emite Pandas4Warning y en pandas 4 fallará
    (el except lo ocultaría y el CSV se subiría sin deduplicar)."""
    ruta = _csv(tmp_path, [["u1", "t", "c", "l"], ["u1", "t", "c", "l"]])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        main_mod.limpiar_duplicados(ruta)  # el except captura: comprobamos el resultado
    assert len(pd.read_csv(ruta)) == 1
