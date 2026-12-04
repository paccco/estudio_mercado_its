"""Tests de pi_gate.py: solo el subagente pi-operator puede acceder a la Pi."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).with_name("pi_gate.py")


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
])
def test_comandos_normales_no_se_bloquean(comando):
    assert correr("Bash", None, command=comando)[0] == 0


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
