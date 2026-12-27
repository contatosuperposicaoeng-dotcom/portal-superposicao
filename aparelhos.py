"""
aparelhos.py — "Lembrar este aparelho por 30 dias" no login do Portal do Cliente.

No login com código, o cliente pode marcar para lembrar o aparelho. O portal gera um identificador
aleatório, guarda no navegador (localStorage) e no banco guarda só o resumo (hash SHA-256) dele.
Nas próximas visitas o navegador devolve o identificador e o portal entra direto, se:
  * não passou de 30 dias desde o login com código;
  * o e-mail continua com acesso liberado (bloquear/remover o acesso derruba o aparelho na hora).
"Sair" no portal apaga o identificador do aparelho e do banco.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

import banco

DIAS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_lembrar (
    token_hash  TEXT PRIMARY KEY,
    email       TEXT NOT NULL,
    criado_em   TEXT,
    expira_em   TEXT,
    ultimo_uso  TEXT,
    navegador   TEXT
);
"""


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _agora() -> datetime:
    return datetime.now()


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def criar(email: str, navegador: str = "") -> str:
    preparar()
    token = secrets.token_urlsafe(32)
    agora = _agora()
    with banco.conectar() as con:
        con.execute("DELETE FROM portal_lembrar WHERE expira_em < ?", (agora.isoformat(timespec="seconds"),))
        con.execute("INSERT INTO portal_lembrar (token_hash, email, criado_em, expira_em, ultimo_uso, navegador) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (_h(token), email, agora.isoformat(timespec="seconds"),
                     (agora + timedelta(days=DIAS)).isoformat(timespec="seconds"),
                     agora.isoformat(timespec="seconds"), (navegador or "")[:200]))
    return token


def validar(token: str) -> str | None:
    """E-mail dono do identificador, se ainda vale. None se venceu, foi revogado ou não existe."""
    if not token or len(token) > 200:
        return None
    preparar()
    with banco.conectar() as con:
        r = con.execute("SELECT email, expira_em FROM portal_lembrar WHERE token_hash = ?", (_h(token),)).fetchone()
        if not r:
            return None
        if (r[1] or "") < _agora().isoformat(timespec="seconds"):
            con.execute("DELETE FROM portal_lembrar WHERE token_hash = ?", (_h(token),))
            return None
        con.execute("UPDATE portal_lembrar SET ultimo_uso = ? WHERE token_hash = ?",
                    (_agora().isoformat(timespec="seconds"), _h(token)))
    return r[0]


def revogar(token: str | None) -> None:
    if not token:
        return
    try:
        preparar()
        with banco.conectar() as con:
            con.execute("DELETE FROM portal_lembrar WHERE token_hash = ?", (_h(token),))
    except Exception:  # noqa: BLE001
        pass


def revogar_email(email: str) -> None:
    try:
        preparar()
        with banco.conectar() as con:
            con.execute("DELETE FROM portal_lembrar WHERE email = ?", (email,))
    except Exception:  # noqa: BLE001
        pass


def quantos(email: str) -> int:
    try:
        preparar()
        with banco.conectar() as con:
            return con.execute("SELECT COUNT(*) FROM portal_lembrar WHERE email = ? AND expira_em >= ?",
                               (email, _agora().isoformat(timespec="seconds"))).fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0
