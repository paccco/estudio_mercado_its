#!/usr/bin/env python3
"""Hook PostToolUse (Bash): tras abrir un PR con `gh pr create`, pide a Claude que lo revise.

Un hook no puede lanzar un subagente por sí mismo: lo que hace es devolver
`additionalContext`, que Claude Code inyecta en el contexto del modelo justo
después del comando, con la instrucción de delegar en el subagente pr-reviewer.

Solo actúa si el comando contiene `gh pr create` y la salida trae la URL del PR
creado (si gh falla, no hay URL y no se pide nada). Nunca bloquea: sale con 0
también ante entradas inesperadas. `gh pr create --web` no se detecta (imprime una
URL /compare/, no /pull/N).
"""
import json
import re
import sys

CREAR_PR = re.compile(r"\bgh\s+pr\s+create\b")
URL_PR = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")


def _texto_salida(respuesta):
    """Texto de la salida del comando, sea cual sea la forma de tool_response."""
    if isinstance(respuesta, str):
        return respuesta
    if isinstance(respuesta, dict):
        # stderr queda fuera: "a pull request already exists: <url>" no es un PR nuevo.
        partes = [respuesta.get(k) for k in ("stdout", "output", "result")]
        return "\n".join(p for p in partes if isinstance(p, str))
    return ""


def main():
    try:
        evento = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(evento, dict) or evento.get("tool_name") != "Bash":
        return 0
    entrada = evento.get("tool_input")
    comando = entrada.get("command") if isinstance(entrada, dict) else None
    if not isinstance(comando, str) or not CREAR_PR.search(comando):
        return 0
    urls = URL_PR.findall(_texto_salida(evento.get("tool_response")))
    if not urls:
        return 0
    owner, repo, numero = urls[-1]
    url = f"https://github.com/{owner}/{repo}/pull/{numero}"
    contexto = (
        f"Se acaba de abrir el PR #{numero} ({url}). Antes de seguir, lanza el subagente "
        f"pr-reviewer para que revise ese PR contra las reglas de CLAUDE.md (gh pr view {numero}, "
        f"gh pr diff {numero}) y comunica al usuario su veredicto. No fusiones el PR."
    )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": contexto}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
