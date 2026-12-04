"""Tests de pr_review_trigger.py: tras `gh pr create` se pide revisar el PR con pr-reviewer."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "pr_review_trigger.py"
URL = "https://github.com/paccco/estudio_mercado_its/pull/10"


def correr(evento):
    entrada = evento if isinstance(evento, str) else json.dumps(evento)
    r = subprocess.run([sys.executable, str(HOOK)], input=entrada, capture_output=True, text=True)
    return r.returncode, r.stdout


def evento(command, respuesta, tool="Bash"):
    return {"hook_event_name": "PostToolUse", "tool_name": tool,
            "tool_input": {"command": command}, "tool_response": respuesta}


@pytest.mark.parametrize("command", [
    "gh pr create --base dev --title x --body-file -",
    "cd /repo && gh pr create --fill",
    "gh  pr   create -B dev",
])
@pytest.mark.parametrize("respuesta", [
    {"stdout": URL + "\n", "stderr": "", "interrupted": False},
    {"output": "Creating pull request...\n" + URL},
    URL,
])
def test_pide_revision_tras_crear_pr(command, respuesta):
    code, out = correr(evento(command, respuesta))
    assert code == 0
    salida = json.loads(out)["hookSpecificOutput"]
    assert salida["hookEventName"] == "PostToolUse"
    assert "pr-reviewer" in salida["additionalContext"]
    assert "#10" in salida["additionalContext"] and URL in salida["additionalContext"]


@pytest.mark.parametrize("ev", [
    evento("gh pr view 10", {"stdout": URL}),                       # no crea PR
    evento("gh pr list", {"stdout": URL}),
    evento("git push", {"stdout": "remote: " + URL}),
    evento("gh pr create --fill", {"stdout": "", "stderr": "error: no commits"}),  # falló
    evento("gh pr create --fill", {"stdout": URL}, tool="Write"),   # otra herramienta
])
def test_no_hace_nada_en_otros_casos(ev):
    assert correr(ev) == (0, "")


@pytest.mark.parametrize("entrada", [
    "no es json", "[]", "null", "5", '"texto"',
    json.dumps({"tool_name": "Bash", "tool_input": "gh pr create"}),
    json.dumps({"tool_name": "Bash", "tool_input": {"command": 5}}),
    json.dumps({"tool_name": "Bash", "tool_input": {"command": ""}, "tool_response": {"stdout": URL}}),
    json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr create"}}),
    json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr create"}, "tool_response": None}),
    json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr create"}, "tool_response": [URL]}),
])
def test_entrada_inesperada_no_rompe(entrada):
    assert correr(entrada) == (0, "")


def test_ignora_url_en_stderr():
    """gh pr create con PR ya existente: la URL vieja va en stderr y no es un PR nuevo."""
    ev = evento("gh pr create --fill", {"stdout": "", "stderr": "a pull request already exists: " + URL})
    assert correr(ev) == (0, "")


def test_varias_urls_toma_la_ultima():
    otra = "https://github.com/paccco/estudio_mercado_its/pull/12"
    code, out = correr(evento("gh pr create --fill", {"stdout": URL + "\n" + otra}))
    assert "#12" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
