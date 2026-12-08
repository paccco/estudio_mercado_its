"""Tests del hook agent_guard.py: lo lanzan como lo haría Claude Code (JSON por stdin)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
GUARD = RAIZ / ".claude" / "hooks" / "agent_guard.py"


def correr(perfil, tool, **entrada):
    evento = {"tool_name": tool, "tool_input": entrada, "cwd": str(RAIZ)}
    r = subprocess.run([sys.executable, str(GUARD), perfil], input=json.dumps(evento),
                       capture_output=True, text=True, env={"CLAUDE_PROJECT_DIR": str(RAIZ)})
    return r.returncode, r.stderr


def bash(perfil, comando):
    return correr(perfil, "Bash", command=comando)[0]


DOCKER = ('docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD":/repo -w /repo python:3.11-slim sh -c "pip install -q -r '
          'scrapper/requirements.txt -r scripts/requirements.txt pytest && pytest -q --tb=short -p no:cacheprovider" 2>&1 | tail -n 40')


@pytest.mark.parametrize("perfil,comando", [
    ("explorer", "git log --oneline -15"),
    ("explorer", "git log -p -- scrapper/src/main.py"),
    ("explorer", "git show 454b790 --stat"),
    ("explorer", "git branch --show-current"),
    ("pr-reviewer", "git diff dev...HEAD"),
    ("pr-reviewer", "gh pr diff 7"),
    ("pr-reviewer", "pytest -q --tb=short 2>&1 | tail -n 40"),
    ("pr-reviewer", "python -m pytest -q"),
    ("tester", "pytest -q --tb=long tests/test_main.py::test_app_env"),
    ("tester", 'pytest -q -k "dedup and not s3"'),
    ("tester", "venv/bin/pip install -q -r scrapper/requirements.txt -r scripts/requirements.txt pytest"),
    ("tester", DOCKER),
])
def test_permitidos(perfil, comando):
    assert bash(perfil, comando) == 0


@pytest.mark.parametrize("perfil,comando", [
    # explorer: nada fuera de git de lectura
    ("explorer", "ls -la"),
    ("explorer", "cat .env"),
    ("explorer", "python scrapper/src/main.py"),
    ("explorer", "git checkout dev"),
    ("explorer", "git push origin dev"),
    ("explorer", "git -c core.pager=sh log"),
    ("explorer", "git branch -D dev"),
    ("explorer", "git diff --output=/tmp/x"),
    ("explorer", "git diff --no-index /dev/null /home/pacc/.aws/credentials"),
    ("explorer", "git log; rm -rf scrapper"),
    ("explorer", "git log && touch x"),
    ("explorer", "git log $(rm -rf .)"),
    ("explorer", "git log `id`"),
    ("explorer", "git log > salida.txt"),
    ("explorer", "git log | sh"),
    ("explorer", "git log\nrm -rf ."),
    # pr-reviewer: sin ejecutar el scraper ni código arbitrario
    ("pr-reviewer", "APP_ENV=dev TEST_MODE=1 python src/main.py"),
    ("pr-reviewer", "python -c 'import os'"),
    ("pr-reviewer", "pytest -p evil"),
    ("pr-reviewer", "pytest /etc"),
    ("pr-reviewer", "gh pr merge 7"),
    ("pr-reviewer", "gh api repos/x/y"),
    ("pr-reviewer", "pip install -r scrapper/requirements.txt"),
    # tester: sin AWS, sin scraper, sin otros docker
    ("tester", "python scripts/sync_bronze.py"),
    ("tester", "aws s3 ls"),
    ("tester", "pip install requests"),
    ("tester", "pip install -r /tmp/otro.txt"),
    ("tester", "docker run --rm -e APP_ENV=prod scraper"),
    ("tester", DOCKER.replace("pytest -q --tb=short", "rm -rf /repo")),
    ("tester", "gh pr diff 7"),
])
def test_bloqueados(perfil, comando):
    assert bash(perfil, comando) == 2


def test_motivo_llega_al_agente():
    codigo, err = correr("explorer", "Bash", command="ls")
    assert codigo == 2 and "Bloqueado por agent_guard (explorer)" in err and "git" in err


@pytest.mark.parametrize("perfil", ["explorer", "pr-reviewer", "tester"])
def test_lectura_dentro_del_repo(perfil):
    assert correr(perfil, "Read", file_path=str(RAIZ / "scrapper/src/main.py"))[0] == 0
    assert correr(perfil, "Read", file_path="CLAUDE.md")[0] == 0
    assert correr(perfil, "Grep", pattern="scrape_jobs")[0] == 0
    assert correr(perfil, "Glob", pattern="**/*.py")[0] == 0


@pytest.mark.parametrize("perfil", ["explorer", "pr-reviewer", "tester"])
@pytest.mark.parametrize("tool,entrada", [
    ("Read", {"file_path": str(RAIZ / ".env")}),
    ("Read", {"file_path": ".env.prod"}),
    ("Read", {"file_path": "/home/pacc/.aws/credentials"}),
    ("Read", {"file_path": "~/.ssh/id_ed25519"}),
    ("Read", {"file_path": "scrapper/../../fuera.txt"}),
    ("Read", {"file_path": ".git/config"}),
    ("Grep", {"pattern": "KEY", "path": "/home/pacc"}),
    ("Grep", {"pattern": "KEY", "glob": ".env*"}),
    ("Glob", {"pattern": "/home/pacc/**/*.pem"}),
    ("Glob", {"pattern": "*", "path": ".."}),
])
def test_lectura_fuera_o_secretos(perfil, tool, entrada):
    assert correr(perfil, tool, **entrada)[0] == 2


def test_escritura_solo_tester_en_tests():
    assert correr("tester", "Write", file_path=str(RAIZ / "tests/test_main.py"), content="")[0] == 0
    assert correr("tester", "Edit", file_path="tests/conftest.py", old_string="a", new_string="b")[0] == 0
    for ruta in ("scrapper/src/main.py", "tests/../scrapper/src/main.py", ".claude/hooks/agent_guard.py",
                 ".claude/agents/tester.md", "/tmp/x.py"):
        assert correr("tester", "Write", file_path=ruta, content="")[0] == 2, ruta
    for perfil in ("explorer", "pr-reviewer"):
        assert correr(perfil, "Write", file_path="tests/x.py", content="")[0] == 2


def test_herramienta_desconocida_y_fallo_interno():
    assert correr("explorer", "WebFetch", url="https://example.com")[0] == 2
    r = subprocess.run([sys.executable, str(GUARD), "explorer"], input="no es json", capture_output=True, text=True)
    assert r.returncode == 2 and "error interno" in r.stderr
    r = subprocess.run([sys.executable, str(GUARD), "otro"], input="{}", capture_output=True, text=True)
    assert r.returncode == 2


# --- pi-operator: solo 'ssh pi' con comandos de lectura ----------------------

@pytest.mark.parametrize("comando", [
    "ssh pi docker ps",
    "ssh pi docker ps -a",
    'ssh pi "docker ps -a"',
    "ssh pi docker images",
    "ssh pi docker logs --tail 200 scraper",
    "ssh pi docker logs --since 24h -t scraper 2>&1 | tail -n 50",
    "ssh pi crontab -l",
    "ssh pi free -h",
    "ssh pi df -h",
    "ssh pi uptime",
    "ssh pi vcgencmd measure_temp",
    "ssh pi ls -lah /home/pacc/scraps",
    "ssh pi ls /home/pacc/scraps/2026-12-03",
])
def test_pi_operator_permitidos(comando):
    assert bash("pi-operator", comando) == 0


@pytest.mark.parametrize("comando", [
    "ssh otro-host docker ps",
    "ssh -o ProxyCommand=sh pi docker ps",
    "ssh pi",
    "ssh pi sudo reboot",
    "ssh pi docker rm -f scraper",
    "ssh pi docker restart scraper",
    "ssh pi docker pull ghcr.io/x/y",
    "ssh pi docker run scraper",
    "ssh pi docker inspect scraper",
    "ssh pi docker exec scraper env",
    "ssh pi docker logs -f scraper",
    "ssh pi docker logs --tail",
    "ssh pi crontab -r",
    "ssh pi crontab -e",
    "ssh pi rm -rf /home/pacc/scraps",
    "ssh pi cat /home/pacc/.aws/credentials",
    "ssh pi env",
    "ssh pi ls /home/pacc/scraps/../.ssh",
    "ssh pi ls /home/pacc",
    "ssh pi ls '/home/pacc/scraps/*'",
    'ssh pi "docker ps; rm -rf /"',
    "ssh pi docker ps && rm -rf x",
    "ssh pi docker ps $(id)",
    "scp pi:/home/pacc/.env .",
    "git log",
    "ls",
])
def test_pi_operator_bloqueados(comando):
    assert bash("pi-operator", comando) == 2


@pytest.mark.parametrize("tool,entrada", [
    ("Read", {"file_path": "CLAUDE.md"}),
    ("Grep", {"pattern": "x"}),
    ("Write", {"file_path": "tests/x.py", "content": ""}),
    ("WebFetch", {"url": "https://example.com"}),
])
def test_pi_operator_solo_bash(tool, entrada):
    assert correr("pi-operator", tool, **entrada)[0] == 2


@pytest.mark.parametrize("perfil", ["explorer", "pr-reviewer", "tester", "pi-operator"])
def test_todos_pueden_entregar_su_informe(perfil):
    assert correr(perfil, "SubagentHandback", report="informe")[0] == 0


@pytest.mark.parametrize("perfil", ["explorer", "pr-reviewer", "tester"])
def test_otros_perfiles_sin_ssh(perfil):
    assert bash(perfil, "ssh pi docker ps") == 2


def test_allow_de_settings_coherente_con_el_guard():
    """Cada regla allow de 'ssh pi' es un comando exacto (sin comodín) que el guard de pi-operator acepta."""
    ajustes = json.loads((RAIZ / ".claude" / "settings.json").read_text())
    reglas = [r[len("Bash("):-1] for r in ajustes["permissions"]["allow"] if r.startswith("Bash(ssh")]
    assert reglas
    for comando in reglas:
        assert not comando.endswith(":*") and "*" not in comando, comando
        assert bash("pi-operator", comando) == 0, comando
