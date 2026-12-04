#!/usr/bin/env python3
"""Hook PreToolUse global (settings.json): solo el subagente pi-operator accede a la Pi.

Se dispara en la sesión principal y en todos los subagentes. Claude Code añade
`agent_type` a la entrada cuando la llamada viene de un subagente; si es
"pi-operator", deja pasar (sus límites los aplica agent_guard.py). Para cualquier
otro, bloquea los programas de acceso remoto y la lectura de ~/.ssh.

Cómo decide (en un comando de Bash):
- Fuera de comillas, cualquier palabra suelta que sea un programa remoto bloquea, esté
  donde esté: cubre `sudo -u root ssh`, `timeout 5s ssh`, `xargs -I{} ssh`, saltos de
  línea, `s""sh`...
- El texto entre comillas, los heredocs y `$(...)`/`...` se analizan como comandos:
  bloquean si un tramo (tras ; && | o salto de línea) empieza por un programa remoto,
  o por un envoltorio o shell (sudo, env, eval, bash...) seguido de uno. Así
  `bash -lc "ssh pi"`, `eval "ssh pi"` o `bash <<< "ssh pi"` se bloquean, y un mensaje
  de commit que menciona ssh a mitad de frase no.
- Si el comando no se puede analizar (comillas sin cerrar...), se busca la palabra en el texto.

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
# Programas tras los que cualquier palabra puede ser el comando que se ejecuta.
LANZADORES = {
    "sudo", "doas", "env", "command", "exec", "nohup", "time", "nice", "timeout", "xargs",
    "watch", "stdbuf", "setsid", "eval", "sh", "bash", "zsh", "dash", "ksh", "parallel",
}
OPERADORES = ";&|()<>\n"
ASIGNACION = re.compile(r"^\w+=")
SUSTITUCION = re.compile(r"\$\((.*)\)|`([^`]*)`", re.S)
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([\w.-]+)\1[^\n]*\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
REGLA_AMPLIA = re.compile(r"(?<![\w.-])(" + "|".join(map(re.escape, sorted(PROGRAMAS_REMOTOS))) + r")(?![\w-])")
# Texto entre comillas que no se puede tokenizar (un apóstrofo...): solo inicios de tramo.
INICIO_AMPLIO = re.compile(r"(^|[;&|(\n])\s*((" + "|".join(sorted(LANZADORES)) + r")\b.*)?(?<![\w.-])("
                           + "|".join(map(re.escape, sorted(PROGRAMAS_REMOTOS))) + r")(?![\w-])")
PARAMIKO = re.compile(r"\bparamiko\b")
DIRECTORIO_SSH = re.compile(r"~/\.ssh\b|/\.ssh\b|(^|[\s'\"=:])\.ssh(/|\s|$|['\"])")


def _es_remoto(palabra):
    return os.path.basename(palabra) in PROGRAMAS_REMOTOS


def _tokens(texto):
    lex = shlex.shlex(texto, posix=False, punctuation_chars=OPERADORES)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    return list(lex)


def _remoto(texto, solo_al_inicio, profundidad=0, sustituciones=True):
    """True si `texto` ejecutaría un programa remoto.

    solo_al_inicio=False: comando real (fuera de comillas); cuenta cualquier palabra suelta.
    solo_al_inicio=True: texto entre comillas o heredoc; cuenta solo si un tramo empieza
    por un programa remoto o por un lanzador (y entonces cualquier palabra de ese tramo).
    """
    if profundidad > 6:
        raise ValueError("anidamiento excesivo")

    def sub(t, sustituciones=True):
        return _remoto(t, True, profundidad + 1, sustituciones)

    # Heredocs: el cuerpo se analiza aparte y se quita del texto. Con el delimitador entre
    # comillas (<<'EOF') el cuerpo es literal y sus $(...)/`...` no se expanden, salvo que
    # lo lea un lanzador (bash <<'EOF' ...), que sí los ejecuta.
    for m in HEREDOC.finditer(texto):
        linea = texto[:m.start()].rsplit("\n", 1)[-1]
        lo_ejecuta = any(os.path.basename(x) in LANZADORES for x in re.split(r"[\s;&|()]+", linea))
        if sub(m.group(3), sustituciones=not m.group(1) or lo_ejecuta):
            return True
    texto = HEREDOC.sub("<< _", texto)

    # $(...) y `...`: se ejecutan aunque estén entre comillas dobles.
    for m in SUSTITUCION.finditer(texto) if sustituciones else ():
        if sub(m.group(1) or m.group(2)):
            return True

    try:
        tokens = _tokens(texto)
    except ValueError:
        if solo_al_inicio:
            return bool(INICIO_AMPLIO.search(texto))
        raise
    inicio, activo = True, not solo_al_inicio
    for tok in tokens:
        if set(tok) <= set(OPERADORES):
            inicio = True
            activo = activo and not solo_al_inicio
            continue
        entrecomillado = len(tok) > 1 and tok[0] in "'\"" and tok[-1] == tok[0]
        palabra = tok[1:-1] if entrecomillado else tok.replace('"', "").replace("'", "")
        # Unas comillas dentro de texto entre comillas solo se ejecutan si las lee un lanzador
        # (bash -c "eval 'ssh pi'"); en prosa ("usa 'ssh pi uptime'") son literales.
        if entrecomillado and activo and palabra.split() != [palabra] and sub(palabra):
            return True
        if inicio:
            if ASIGNACION.match(palabra):
                continue
            inicio = False
            if _es_remoto(palabra):
                return True
            if os.path.basename(palabra) in LANZADORES:
                activo = True
        elif activo and _es_remoto(palabra):
            return True
    return False


def _acceso_remoto(cmd):
    try:
        return _remoto(cmd, False)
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
