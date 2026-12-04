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
    "ansible pi -a uptime",
    "cat ~/.ssh/config",
    "ls /home/pacc/.ssh",
    # formas indirectas de lanzar el programa
    's""sh pi uptime',
    "'ssh' pi uptime",
    'bash -c "ssh pi uptime"',
    "sh -c 'ls && ssh pi uptime'",
    "echo $(ssh pi uptime)",
    'echo "$(ssh pi uptime)"',
    "echo `ssh pi uptime`",
    "timeout 10 ssh pi uptime",
    "sudo ssh pi uptime",
    "env GIT_X=1 ssh pi uptime",
    "FOO=1 ssh pi uptime",
    "echo pi | xargs ssh",
    "(ssh pi uptime)",
    "true || ssh pi uptime",
    "ssh-keygen -y -f id",
    "ssh pi 'uptime",  # comillas sin cerrar: regla amplia
    # huecos de la segunda revisión del PR #9
    "sudo -u root ssh pi uptime",
    "timeout 5s ssh pi uptime",
    "timeout -k 5 10 ssh pi uptime",
    "nice -n +5 ssh pi uptime",
    "xargs -I {} ssh {} uptime",
    'eval "ssh pi uptime"',
    "eval ssh pi uptime",
    'bash -lc "ssh pi uptime"',
    "bash -e -x -c 'ssh pi uptime'",
    'bash <<< "ssh pi uptime"',
    "bash -c 'sudo -u root ssh pi uptime'",
    "bash -c \"eval 'ssh pi uptime'\"",
    "sudo bash -c \"sh -c 'ssh pi uptime'\"",
    "echo a\nssh pi uptime",
    "bash <<EOF\nssh pi uptime\nEOF",
    "bash <<'EOF'\necho hola\nsudo -u root ssh pi uptime\nEOF",
    "bash <<'EOF'\necho `ssh pi uptime`\nEOF",
    "cat <<EOF\n$(ssh pi uptime)\nEOF",
    # palabra suelta fuera de comillas, aunque no sea el primer programa
    "echo ssh pi uptime",
    "git log --grep ssh",
]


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
    "pytest -q tests",
    "git push origin feature/x",
    "grep -r sshd_config docs",  # contiene 'ssh' pero no es el programa
    "python scripts/sync_bronze.py",
    "docker ps",
    # el texto menciona ssh, pero el programa que se ejecuta es otro
    'git commit -m "pi-operator: solo ssh pi con comandos de lectura"',
    'git commit -m "no uses ssh; delega en pi-operator"',
    'git commit -m "it\'s about ssh"',
    'gh pr create --title "acceso ssh a la Pi" --body-file pr.md',
    "grep -rn 'PROGRAMAS_REMOTOS = ' .claude/hooks",
    # heredoc de un mensaje de commit que menciona ssh a mitad de línea, con ; | y comillas invertidas
    "git commit -q -F - <<'EOF'\nclaude: pi-operator único con `ssh pi`; el resto | bloqueado\n\n"
    "- Hook global: bloquea ssh/scp/rsync y ~ssh a los demás.\n- Don't panic: it's fine.\nEOF",
    "cat > notas.md <<EOF\nEl acceso por ssh está reservado a pi-operator.\nEOF",
    # comillas anidadas en prosa: literales
    "python3 - x <<'EOF'\ns = s.replace('a', \"usa 'ssh pi uptime' o (`bash -lc \\\"ssh …\\\"`)\")\nEOF",
    'git commit -m "evita \'ssh pi uptime\' desde la sesión principal"',
])
def test_comandos_normales_no_se_bloquean(comando):
    assert correr("Bash", None, command=comando)[0] == 0


@pytest.mark.parametrize("comando", [
    "grep -c 'ssh pi uptime' fichero.log",
    'git commit -m "ssh pi: arreglo"',
])
def test_falsos_positivos_aceptados(comando):
    """Texto entre comillas que empieza como un comando remoto: se bloquea (limitación documentada)."""
    assert correr("Bash", None, command=comando)[0] == 2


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


def test_fallo_interno_bloquea():
    r = subprocess.run([sys.executable, str(GATE)], input="no es json", capture_output=True, text=True)
    assert r.returncode == 2 and "error interno" in r.stderr
