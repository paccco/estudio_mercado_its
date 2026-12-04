#!/usr/bin/env python3
"""Hook PreToolUse global (settings.json): solo el subagente pi-operator accede a la Pi.

Se dispara en la sesión principal y en todos los subagentes. Claude Code añade
`agent_type` a la entrada cuando la llamada viene de un subagente; si es
"pi-operator", deja pasar (sus límites los aplica agent_guard.py). Para cualquier
otro, bloquea los programas de acceso remoto y la lectura de ~/.ssh.

Mira el programa que se ejecuta en cada tramo del comando (tras ;, &&, |, $(...),
sh -c, sudo, env...), no el texto: un mensaje de commit que diga "ssh" no se bloquea.

Es una barrera contra usos accidentales, no un sandbox: quien pueda ejecutar código
arbitrario (python, pytest, find -exec, ${x}h...) puede abrir una conexión por su cuenta.
Salida: exit 0 = permitido; exit 2 = bloqueado (motivo por stderr).
"""
import json
import os
import re
import shlex
import sys

AGENTE_PI = "pi-operator"

PROGRAMAS_REMOTOS = {
    "ssh", "scp", "sftp", "sshfs", "rsync", "sshpass", "mosh", "autossh", "ssh-copy-id",
    "ssh-add", "ssh-agent", "ssh-keygen", "ssh-keyscan", "ansible", "ansible-playbook", "fab",
}
# Programas que ejecutan el siguiente: se saltan junto con sus opciones y argumentos numéricos.
ENVOLTORIOS = {
    "sudo", "doas", "env", "command", "exec", "nohup", "time", "nice", "timeout", "xargs",
    "watch", "stdbuf", "setsid", "then", "do", "else", "if", "while", "until", "!", "{",
}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
ASIGNACION = re.compile(r"^\w+=")
SUSTITUCION = re.compile(r"\$\((.*)\)|`([^`]*)`", re.S)
# Si el comando no se puede analizar (comillas sin cerrar...), se usa la regla amplia.
REGLA_AMPLIA = re.compile(r"(?<![\w.-])(" + "|".join(map(re.escape, sorted(PROGRAMAS_REMOTOS))) + r")(?![\w-])")
PARAMIKO = re.compile(r"\bparamiko\b")
DIRECTORIO_SSH = re.compile(r"~/\.ssh\b|/\.ssh\b|(^|[\s'\"=:])\.ssh(/|\s|$|['\"])")


def _programas(cmd, profundidad=0):
    """Devuelve los nombres de programa que el shell ejecutaría en `cmd`."""
    if profundidad > 5:
        raise ValueError("anidamiento excesivo")
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    tokens = list(lex)
    programas = []
    # $(...) y `...` se buscan en el texto entero: sin comillas, shlex parte su contenido.
    for m in SUSTITUCION.finditer(cmd):
        programas += _programas(m.group(1) or m.group(2), profundidad + 1)
    inicio, i = True, 0
    while i < len(tokens):
        tok = tokens[i]
        if tok and set(tok) <= set("();<>|&"):
            inicio = True
        elif inicio:
            if ASIGNACION.match(tok) or tok in ENVOLTORIOS or (programas and programas[-1] in ENVOLTORIOS
                                                                and (tok.startswith("-") or tok.isdigit())):
                if tok in ENVOLTORIOS:
                    programas.append(tok)
            else:
                nombre = os.path.basename(tok.lstrip("`"))
                programas.append(nombre)
                inicio = False
                if nombre in SHELLS and "-c" in tokens[i + 1:i + 3]:
                    j = tokens.index("-c", i + 1)
                    if j + 1 < len(tokens):
                        programas += _programas(tokens[j + 1], profundidad + 1)
        i += 1
    return programas


def _acceso_remoto(cmd):
    try:
        return bool(PROGRAMAS_REMOTOS & set(_programas(cmd)))
    except ValueError:
        return bool(REGLA_AMPLIA.search(cmd))


def motivo_bloqueo(evento):
    if evento.get("agent_type") == AGENTE_PI:
        return None
    herramienta = evento.get("tool_name", "")
    entrada = evento.get("tool_input") or {}
    if herramienta == "Bash":
        cmd = entrada.get("command", "")
        if _acceso_remoto(cmd) or PARAMIKO.search(cmd):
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
