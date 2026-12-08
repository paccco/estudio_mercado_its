#!/usr/bin/env python3
"""Hook PreToolUse de los subagentes: aplica el mínimo privilegio por perfil.

Uso (desde la cabecera del agente):  agent_guard.py <explorer|pr-reviewer|tester|pi-operator>

Funciona como lista blanca: lo que no se permite explícitamente se bloquea.
Si el propio guard falla, también bloquea (fail-closed).
Salida: exit 0 = permitido; exit 2 = bloqueado (el motivo va por stderr al agente).
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

# --- Bash -------------------------------------------------------------------

# Única tubería admitida: recortar la salida al final del comando.
SUFIJO_RECORTE = re.compile(r"\s*(2>&1\s*)?\|\s*(tail|head)\s+-n\s*\d+\s*$")
# Cualquier metacarácter de shell fuera del recorte: encadenar, redirigir o sustituir.
METACARACTERES = re.compile(r"[;&|<>`$\n\r\\]")

GIT_LECTURA = {"log", "show", "diff", "blame", "status", "rev-parse", "ls-files"}
# Opciones de git que escriben ficheros, leen fuera del repo o ejecutan programas externos.
GIT_OPCIONES_PROHIBIDAS = ("--output", "--no-index", "--ext-diff", "--textconv", "--contents", "--exec")

PYTEST_EJECUTABLES = {"pytest", "venv/bin/pytest", "./venv/bin/pytest"}
PYTEST_ARG = re.compile(r"^(-q|-qq|-v|-x|-rA|--tb=(short|long|line|no)|--co|--collect-only|tests(/[\w./-]*)?(::[\w\[\]-]+)*)$")
PYTEST_K = re.compile(r"^[\w\s()-]+$")

PIP_EJECUTABLES = {"pip", "pip3", "venv/bin/pip", "./venv/bin/pip"}
PIP_ARGS = {"install", "-q", "-r", "scrapper/requirements.txt", "scripts/requirements.txt", "pytest"}

# Pasada con Python 3.11 (la versión de la imagen de la Pi); solo esta línea exacta.
DOCKER_PY311 = (
    'docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD":/repo -w /repo python:3.11-slim sh -c '
    '"pip install -q -r scrapper/requirements.txt -r scripts/requirements.txt pytest && pytest -q --tb=short -p no:cacheprovider"'
)


def _git(args):
    if not args or args[0] not in GIT_LECTURA | {"branch"}:
        return f"solo git de lectura: {', '.join(sorted(GIT_LECTURA))} y 'git branch --show-current'"
    if args[0] == "branch" and args[1:] != ["--show-current"]:
        return "de 'git branch' solo se permite '--show-current'"
    for a in args[1:]:
        if a.startswith(GIT_OPCIONES_PROHIBIDAS):
            return f"opción de git no permitida: {a}"
    return None


def _pytest(args):
    it = iter(args)
    for a in it:
        if a == "-k":
            expr = next(it, "")
            if not PYTEST_K.match(expr):
                return f"expresión -k no permitida: {expr!r}"
        elif not PYTEST_ARG.match(a):
            return f"argumento de pytest no permitido: {a!r} (rutas solo bajo tests/)"
    return None


def _pip(args):
    if not args or args[0] != "install" or not set(args) <= PIP_ARGS:
        return "pip solo puede instalar los requirements del repo y pytest: pip install -q -r scrapper/requirements.txt -r scripts/requirements.txt pytest"
    return None


def _gh(args):
    if len(args) >= 3 and args[0] == "pr" and args[1] in {"diff", "view"} and args[2].isdigit() \
            and set(args[3:]) <= {"--name-only", "--patch", "--comments"}:
        return None
    return "de gh solo se permite 'gh pr diff <n>' y 'gh pr view <n>'"


# --- Raspberry Pi (solo pi-operator) ----------------------------------------
# El comando remoto lo vuelve a interpretar el shell de la Pi: cada palabra debe ser
# inofensiva (sin comillas, comodines, ~, $, etc.). Solo lectura de estado.
PALABRA_REMOTA = re.compile(r"^[\w./:=@,-]+$")
RUTA_SCRAPS = re.compile(r"^/home/pacc/scraps(/[\w.-]+)*/?$")
LS_OPCIONES = {"-l", "-a", "-h", "-t", "-r", "-la", "-lh", "-lt", "-lah", "-lth", "-ltr", "-lhtr"}
DOCKER_LOGS_OPCIONES_CON_VALOR = {"--tail", "-n", "--since", "--until"}
DOCKER_LOGS_OPCIONES = {"-t", "--timestamps"}


def _remoto_permitido(r):
    if r in (["docker", "ps"], ["docker", "ps", "-a"], ["docker", "images"], ["crontab", "-l"],
             ["free", "-h"], ["df", "-h"], ["df", "-h", "/"], ["uptime"], ["vcgencmd", "measure_temp"]):
        return True
    if r[:2] == ["docker", "logs"] and len(r) >= 3:
        it = iter(r[2:-1])
        for a in it:
            if a in DOCKER_LOGS_OPCIONES_CON_VALOR:
                if next(it, None) is None:
                    return False
            elif a not in DOCKER_LOGS_OPCIONES:
                return False
        return not r[-1].startswith("-")
    if r[:1] == ["ls"] and len(r) >= 2:
        return set(r[1:-1]) <= LS_OPCIONES and bool(RUTA_SCRAPS.match(r[-1])) and ".." not in r[-1].split("/")
    return False


def _ssh(args):
    if not args or args[0] != "pi":
        return "solo 'ssh pi <comando>': sin opciones de ssh ni otros hosts"
    remoto = args[1:]
    if len(remoto) == 1:  # forma entrecomillada: ssh pi "docker ps"
        remoto = remoto[0].split()
    if not remoto or not all(PALABRA_REMOTA.match(p) for p in remoto) or not _remoto_permitido(remoto):
        return ("comando remoto no permitido. Solo: docker ps [-a], docker images, docker logs [--tail N] "
                "[--since X] [-t] <contenedor>, crontab -l, free -h, df -h [/], uptime, vcgencmd measure_temp, "
                "ls [-lah...] /home/pacc/scraps[/...]")
    return None


PERFILES_BASH = {
    "pi-operator": {"ssh": _ssh},
    "explorer": {"git": _git},
    "pr-reviewer": {"git": _git, "gh": _gh, **{e: _pytest for e in PYTEST_EJECUTABLES}},
    "tester": {"git": _git, **{e: _pytest for e in PYTEST_EJECUTABLES}, **{e: _pip for e in PIP_EJECUTABLES}},
}


def revisar_bash(perfil, comando):
    cmd = SUFIJO_RECORTE.sub("", comando.strip())
    if perfil == "tester" and " ".join(cmd.split()) == " ".join(DOCKER_PY311.split()):
        return None
    if METACARACTERES.search(cmd):
        return "no se permite encadenar, redirigir ni sustituir comandos (; & | < > $ ` \\); solo un recorte final '2>&1 | tail -n N'"
    try:
        partes = shlex.split(cmd)
    except ValueError as e:
        return f"comando mal formado: {e}"
    if not partes:
        return "comando vacío"
    if perfil == "pr-reviewer" and partes[:3] == ["python", "-m", "pytest"]:
        partes = ["pytest", *partes[3:]]
    validador = PERFILES_BASH[perfil].get(partes[0])
    if validador is None:
        permitidos = sorted(PERFILES_BASH[perfil])
        if perfil == "tester":
            permitidos.append("la línea exacta de docker con python:3.11-slim de tester.md")
        return f"'{partes[0]}' no está permitido para {perfil}. Permitidos: {', '.join(permitidos)}"
    return validador(partes[1:])


# --- Ficheros ---------------------------------------------------------------

def _resolver(raiz, ruta):
    p = Path(os.path.expanduser(ruta))
    return (p if p.is_absolute() else raiz / p).resolve()


def _ruta_prohibida(raiz, p):
    try:
        rel = p.relative_to(raiz)
    except ValueError:
        return f"{p} está fuera del repositorio"
    partes = rel.parts
    if partes and partes[0] == ".git":
        return "no se lee .git/ directamente; usa los comandos git de lectura"
    if any(x == ".env" or x.startswith(".env.") for x in partes):
        return "los ficheros .env contienen credenciales y no se leen"
    return None


def revisar_ficheros(perfil, herramienta, entrada, raiz):
    if herramienta in ("Edit", "Write", "NotebookEdit"):
        if perfil != "tester":
            return f"{perfil} no puede modificar ficheros"
        p = _resolver(raiz, entrada.get("file_path") or entrada.get("notebook_path") or "")
        try:
            p.relative_to(raiz / "tests")
        except ValueError:
            return "tester solo puede crear o modificar ficheros dentro de tests/; los cambios de código de producción los hace el agente principal"
        return _ruta_prohibida(raiz, p)
    rutas = []
    if herramienta == "Read":
        rutas.append(entrada.get("file_path", ""))
    else:  # Grep, Glob
        rutas.append(entrada.get("path") or ".")
        if herramienta == "Glob" and str(entrada.get("pattern", "")).startswith(("/", "~", "..")):
            rutas.append(entrada["pattern"])
    for r in rutas:
        motivo = _ruta_prohibida(raiz, _resolver(raiz, r))
        if motivo:
            return motivo
    if herramienta == "Grep" and ".env" in str(entrada.get("glob", "")):
        return "los ficheros .env contienen credenciales y no se leen"
    return None


# Herramientas de Claude Code que no tocan ficheros ni red: el subagente las necesita
# para devolver su informe. Sin esto, el informe nunca llega al agente principal.
HERRAMIENTAS_INTERNAS = {"SubagentHandback"}


def main():
    perfil = sys.argv[1] if len(sys.argv) > 1 else ""
    if perfil not in PERFILES_BASH:
        raise ValueError(f"perfil desconocido: {perfil!r}")
    evento = json.load(sys.stdin)
    herramienta = evento.get("tool_name", "")
    entrada = evento.get("tool_input") or {}
    raiz = Path(os.environ.get("CLAUDE_PROJECT_DIR") or evento.get("cwd") or os.getcwd()).resolve()

    if herramienta in HERRAMIENTAS_INTERNAS:
        motivo = None
    elif herramienta == "Bash":
        motivo = revisar_bash(perfil, entrada.get("command", ""))
    elif perfil == "pi-operator":
        motivo = "pi-operator solo usa Bash con 'ssh pi <comando>'"
    elif herramienta in ("Read", "Grep", "Glob", "Edit", "Write", "NotebookEdit"):
        motivo = revisar_ficheros(perfil, herramienta, entrada, raiz)
    else:
        motivo = f"la herramienta {herramienta} no está permitida para {perfil}"

    if motivo:
        print(f"Bloqueado por agent_guard ({perfil}): {motivo}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # fail-closed
        print(f"Bloqueado por agent_guard: error interno ({e}); se deniega por seguridad", file=sys.stderr)
        sys.exit(2)
