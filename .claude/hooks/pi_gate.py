#!/usr/bin/env python3
"""Hook PreToolUse global (settings.json): solo el subagente pi-operator accede a la Pi.

Se dispara en la sesión principal y en todos los subagentes. Claude Code añade
`agent_type` a la entrada cuando la llamada viene de un subagente; si es
"pi-operator", deja pasar (sus límites los aplica agent_guard.py). Para cualquier
otro, bloquea los programas de acceso remoto y la lectura de ~/.ssh.

Regla simple a propósito: un comando de Bash se bloquea si un programa remoto
(ssh, scp, rsync...) aparece como palabra en cualquier parte del texto, dentro o
fuera de comillas, tras quitar comillas y barras invertidas (s""sh, 's'sh, \\ssh).
Analizar la sintaxis de Bash con expresiones regulares dejaba huecos en cada
revisión del PR #9. El precio es que un mensaje de commit o un grep que mencione
ssh también se bloquea: pasa ese texto desde un fichero (git commit -F, --body-file).

Es una barrera contra usos accidentales, no un sandbox: quien pueda ejecutar código
arbitrario (python con socket, pytest, ${x}h, $PROG...) puede abrir una conexión por su cuenta.
Salida: exit 0 = permitido; exit 2 = bloqueado (motivo por stderr).
"""
import json
import re
import sys

AGENTE_PI = "pi-operator"

PROGRAMAS_REMOTOS = (
    "ssh", "scp", "sftp", "sshfs", "rsync", "sshpass", "mosh", "autossh", "ssh-copy-id",
    "ssh-add", "ssh-agent", "ssh-keygen", "ssh-keyscan", "ansible", "ansible-playbook",
    "fab", "fabric", "paramiko",
)
# Palabra completa: ni precedida ni seguida de letra, número, punto o guion (sshd_config no cuenta).
ACCESO_REMOTO = re.compile(
    r"(?<![\w.-])(" + "|".join(map(re.escape, sorted(PROGRAMAS_REMOTOS, key=len, reverse=True))) + r")(?![\w.-])"
)
DIRECTORIO_SSH = re.compile(r"(^|[^\w])\.ssh(?![\w-])")


def _normalizar(cmd):
    return cmd.replace('"', "").replace("'", "").replace("\\", "")


def motivo_bloqueo(evento):
    if evento.get("agent_type") == AGENTE_PI:
        return None
    herramienta = evento.get("tool_name", "")
    entrada = evento.get("tool_input") or {}
    if herramienta == "Bash":
        cmd = _normalizar(entrada.get("command", ""))
        if ACCESO_REMOTO.search(cmd):
            return ("el acceso a la Raspberry Pi (ssh/scp/rsync...) está reservado al subagente "
                    "pi-operator; delega en él la consulta. Si solo mencionas ssh en un texto "
                    "(mensaje de commit, descripción de PR), pásalo desde un fichero")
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
