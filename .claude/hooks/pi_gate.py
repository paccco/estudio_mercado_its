#!/usr/bin/env python3
"""Hook PreToolUse global (settings.json): solo el subagente pi-operator accede a la Pi.

Se dispara en la sesión principal y en todos los subagentes. Claude Code añade
`agent_type` a la entrada cuando la llamada viene de un subagente; si es
"pi-operator", deja pasar (sus límites los aplica agent_guard.py). Para cualquier
otro, bloquea las herramientas de acceso remoto y la lectura de ~/.ssh.

Es una barrera contra usos accidentales, no un sandbox: quien pueda ejecutar
código arbitrario (python, pytest...) puede abrir un socket por su cuenta.
Salida: exit 0 = permitido; exit 2 = bloqueado (motivo por stderr).
"""
import json
import re
import sys

AGENTE_PI = "pi-operator"

# Programas que abren sesión remota o copian a/desde otra máquina.
ACCESO_REMOTO = re.compile(
    r"(?<![\w.-])(ssh|scp|sftp|sshfs|rsync|sshpass|mosh|autossh|ssh-copy-id|ssh-add|ssh-agent"
    r"|paramiko|fabric|ansible|ansible-playbook)(?![\w-])"
)
DIRECTORIO_SSH = re.compile(r"(^|[\s'\"=:/~])\.ssh(/|\s|$|['\"])|~/\.ssh|/\.ssh\b")


def motivo_bloqueo(evento):
    if evento.get("agent_type") == AGENTE_PI:
        return None
    herramienta = evento.get("tool_name", "")
    entrada = evento.get("tool_input") or {}
    if herramienta == "Bash":
        cmd = entrada.get("command", "")
        if ACCESO_REMOTO.search(cmd):
            return ("el acceso a la Raspberry Pi (ssh/scp/rsync...) está reservado al subagente "
                    "pi-operator; delega en él la consulta")
        if DIRECTORIO_SSH.search(cmd):
            return "~/.ssh contiene las claves de la Pi y no se toca"
        return None
    rutas = [str(entrada.get(k, "")) for k in ("file_path", "path", "pattern", "notebook_path")]
    if any(DIRECTORIO_SSH.search(r) for r in rutas):
        return "~/.ssh contiene las claves de la Pi y no se toca"
    return None


def main():
    motivo = motivo_bloqueo(json.load(sys.stdin))
    if motivo:
        print(f"Bloqueado por pi_gate: {motivo}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # fail-closed
        print(f"Bloqueado por pi_gate: error interno ({e}); se deniega por seguridad", file=sys.stderr)
        sys.exit(2)
