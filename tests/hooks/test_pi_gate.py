"""Tests de pi_gate.py: solo el subagente pi-operator puede acceder a la Pi."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "pi_gate.py"


def correr(tool, agent_type=None, **entrada):
    evento = {"tool_name": tool, "tool_input": entrada, "hook_event_name": "PreToolUse"}
    if agent_type is not None:
        evento["agent_id"] = "agent-123"
        evento["agent_type"] = agent_type
    r = subprocess.run([sys.executable, str(GATE)], input=json.dumps(evento), capture_output=True, text=True)
    return r.returncode, r.stderr


REMOTOS = [
    "ssh pi docker ps",
    "ssh -i ~/.ssh/id_ed25519 pacc@192.168.1.50 uptime",
    "scp pi:/home/pacc/scraps/x.csv .",
    "rsync -av pi:/home/pacc/scraps ./scraps",
    "sftp pi",
    "sshpass -p x ssh pi",
    "cd /tmp && ssh pi crontab -l",
    "echo hola | ssh pi",
    "/usr/bin/ssh pi docker ps",
    "python3 -c 'import paramiko'",
    "python3 -c 'from fabric import Connection'",
    "fab -H pi uptime",
    "ansible pi -a uptime",
    "ssh-keygen -y -f id",
    "cat ~/.ssh/config",
    "ls /home/pacc/.ssh",
    # comillas, barras invertidas y sustituciones
    's""sh pi uptime',
    "'ssh' pi uptime",
    "s'sh' pi uptime",
    "\\ssh pi uptime",
    "ssh pi 'uptime",
    'bash -c "ssh pi uptime"',
    "sh -c 'ls && ssh pi uptime'",
    "echo $(ssh pi uptime)",
    'echo "$(ssh pi uptime)"',
    "echo `ssh pi uptime`",
    # envoltorios
    "timeout 10 ssh pi uptime",
    "timeout 5s ssh pi uptime",
    "timeout -k 5 10 ssh pi uptime",
    "nice -n +5 ssh pi uptime",
    "sudo ssh pi uptime",
    "sudo -u root ssh pi uptime",
    "env GIT_X=1 ssh pi uptime",
    "FOO=1 ssh pi uptime",
    "echo pi | xargs ssh",
    "xargs -I {} ssh {} uptime",
    "find . -exec ssh pi {} ;",
    "(ssh pi uptime)",
    "true || ssh pi uptime",
    # eval, shells y estructuras de control
    'eval "ssh pi uptime"',
    'bash -lc "ssh pi uptime"',
    "bash -e -x -c 'ssh pi uptime'",
    'bash <<< "ssh pi uptime"',
    "bash -c \"eval 'ssh pi uptime'\"",
    'bash -c "for h in a b; do ssh $h uptime; done"',
    'bash -c "if ssh pi true; then :; fi"',
    'bash -c "{ ssh pi; }"',
    'bash -c "flock x ssh pi"',
    'sh -c "ionice -c3 ssh pi"',
    "bash -c \"su -c 'ssh pi'\"",
    # varias líneas y heredocs
    "echo a\nssh pi uptime",
    "bash <<EOF\nssh pi uptime\nEOF",
    "bash <<'EOF'\necho `ssh pi uptime`\nEOF",
    "source /dev/stdin <<'EOF'\necho $(ssh pi uptime)\nEOF",
    "cat <<EOF | ssh pi 'cat > f'\nhola\nEOF",
    "cat <<EOF && ssh pi uptime\nhola\nEOF",
    # cuarta revisión: comillas ANSI-C, comodines y ssh a través de git
    "$'\\x73sh' pi uptime",
    "$'\\163sh' pi uptime",
    "/usr/bin/ss? pi uptime",
    "/usr/bin/s[s]h pi uptime",
    "/usr/bin/ss[h] pi uptime",
    "/usr/bin/s*h pi uptime",
    "cat ~/.s?h/id_ed25519",
    "cat /home/pacc/.s[s]h/config",
    "GIT_SSH_COMMAND='nc pi 22' git fetch",
    "git -c core.sshCommand=x fetch",
    "GIT_SSH=/tmp/x git fetch",
]


def _programas():
    sys.path.insert(0, str(GATE.parent))
    try:
        import pi_gate
        return pi_gate.PROGRAMAS_REMOTOS
    finally:
        sys.path.pop(0)


@pytest.mark.parametrize("programa", _programas())
def test_cada_programa_remoto_se_bloquea(programa):
    assert correr("Bash", None, command=f"{programa} pi uptime")[0] == 2
    assert correr("Bash", "general-purpose", command=f"/usr/bin/{programa} --version")[0] == 2


@pytest.mark.parametrize("tool", ["Monitor", "PowerShell", "mcp__otro__run"])
def test_otras_herramientas_con_command(tool):
    assert correr(tool, None, command="ssh pi uptime")[0] == 2
    assert correr(tool, None, command="git status")[0] == 0


def test_glob_de_claves():
    assert correr("Glob", None, pattern="/home/pacc/.s?h/*")[0] == 2
    assert correr("Glob", None, pattern="**/*.py")[0] == 0
    assert correr("Grep", None, pattern="ss?h", path="scripts")[0] == 0  # regex de Grep, no comodín


@pytest.mark.parametrize("agente", [None, "general-purpose", "Explore", "explorer", "tester", "pr-reviewer"])
@pytest.mark.parametrize("comando", REMOTOS)
def test_otros_no_acceden_a_la_pi(agente, comando):
    codigo, err = correr("Bash", agente, command=comando)
    assert codigo == 2 and "pi_gate" in err


@pytest.mark.parametrize("comando", ["ssh pi docker ps", "ssh pi docker logs --tail 50 scraper"])
def test_pi_operator_pasa_el_gate(comando):
    assert correr("Bash", "pi-operator", command=comando)[0] == 0


@pytest.mark.parametrize("comando", [
    "git status",
    "git log --oneline -5",
    "pytest -q tests",
    "git push origin feature/x",
    "gh pr create --title 'Subagente pi-operator' --body-file pr.md",
    "git commit -F /tmp/mensaje.txt",
    "grep -r sshd_config docs",  # sshd_config no es el programa
    "python scripts/sync_bronze.py",
    "docker ps",
    "cat <<'EOF' > notas.md\nEl acceso a la Pi lo gestiona pi-operator.\nEOF",
    # comodines que no apuntan a un programa remoto
    "git add tests/*",
    "ls *.py scrapper/src/*",
    "rm -rf build/*",
    "ls scraps/2026-??-*.csv",
    "pytest -q tests -k 'dedup and not s3'",
])
def test_comandos_normales_no_se_bloquean(comando):
    assert correr("Bash", None, command=comando)[0] == 0


@pytest.mark.parametrize("comando", [
    'git commit -m "pi-operator: solo ssh pi con comandos de lectura"',
    "git log --grep ssh",
    "grep -c 'ssh pi uptime' fichero.log",
    "echo ssh pi uptime",
    'gh pr create --title "acceso ssh a la Pi" --body-file pr.md',
    "git commit -q -F - <<'EOF'\nclaude: bloquea ssh al resto de agentes\nEOF",
])
def test_falsos_positivos_aceptados(comando):
    """Mencionar un programa remoto en un texto se bloquea: hay que pasarlo desde un fichero."""
    codigo, err = correr("Bash", None, command=comando)
    assert codigo == 2 and "desde un fichero" in err


@pytest.mark.parametrize("tool,entrada", [
    ("Read", {"file_path": "/home/pacc/.ssh/id_ed25519"}),
    ("Read", {"file_path": "~/.ssh/config"}),
    ("Grep", {"pattern": "Host", "path": "/home/pacc/.ssh"}),
    ("Glob", {"pattern": "/home/pacc/.ssh/*"}),
    ("Write", {"file_path": "/home/pacc/.ssh/authorized_keys", "content": ""}),
])
def test_claves_ssh_inaccesibles(tool, entrada):
    assert correr(tool, None, **entrada)[0] == 2


def test_lectura_normal_permitida():
    assert correr("Read", None, file_path="CLAUDE.md")[0] == 0
    assert correr("Grep", "explorer", pattern="ssh", path=".")[0] == 0
    assert correr("Write", None, file_path="/tmp/mensaje.txt", content="usa ssh pi uptime")[0] == 0


def test_fallo_interno_bloquea():
    r = subprocess.run([sys.executable, str(GATE)], input="no es json", capture_output=True, text=True)
    assert r.returncode == 2 and "error interno" in r.stderr
