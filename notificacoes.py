"""
notificacoes.py — Notificações no celular (Web Push) para quem instalou o Portal do Cliente.

Como funciona
* O portal instalado (página do GitHub Pages) pede permissão ao cliente e cria uma "inscrição" do aparelho.
  O portal (Streamlit) guarda a inscrição ligada ao e-mail logado — tabela push_inscricoes.
* Quando acontece algo (documento novo, visita marcada, resposta a pedido, laudo perto de vencer),
  o sistema coloca a notificação na fila (push_fila) e tenta enviar na hora. O que não puder sair na hora
  (ex.: o portal não tem a chave privada) é enviado pelo sistema interno ou pelo robô diário.
* Chaves VAPID: geradas uma vez no sistema (🌐 Portal do cliente → 🔔 Notificações) e coladas nos Secrets:
    VAPID_PUBLICA  → Secrets do portal, do sistema e do GitHub
    VAPID_PRIVADA  → Secrets do sistema e do GitHub (nunca no portal, nunca em arquivos do GitHub)
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta

import banco

SCHEMA = """
CREATE TABLE IF NOT EXISTS push_inscricoes (
    endpoint      TEXT PRIMARY KEY,
    email         TEXT NOT NULL,
    dados         TEXT NOT NULL,
    aparelho      TEXT,
    criado_em     TEXT,
    ultimo_envio  TEXT,
    ativo         INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS push_fila (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente     TEXT NOT NULL,
    titulo      TEXT NOT NULL,
    texto       TEXT,
    criado_em   TEXT,
    enviado_em  TEXT,
    resultado   TEXT
);
"""

VALIDADE_FILA_DIAS = 3   # notificação mais velha que isso não sai mais (perdeu o sentido)


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def chave_publica() -> str | None:
    return banco._segredo("VAPID_PUBLICA")


def _chave_privada() -> str | None:
    return banco._segredo("VAPID_PRIVADA")


def pode_enviar() -> bool:
    return bool(chave_publica() and _chave_privada())


def gerar_chaves() -> tuple[str, str]:
    """Novo par VAPID (P-256): (pública em base64url, privada DER em base64url)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    der = priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return b64(pub), b64(der)


# -----------------------------------------------------------------------------
# Inscrições (aparelhos)
# -----------------------------------------------------------------------------
def salvar_inscricao(email: str, dados: dict, aparelho: str = "") -> bool:
    """Guarda/atualiza o aparelho do cliente. Devolve True se a inscrição é válida."""
    endpoint = (dados or {}).get("endpoint")
    chaves = (dados or {}).get("keys") or {}
    if not (isinstance(endpoint, str) and endpoint.startswith("https://") and chaves.get("p256dh") and chaves.get("auth")):
        return False
    preparar()
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO push_inscricoes (endpoint, email, dados, aparelho, criado_em, ativo) "
                    "VALUES (?, ?, ?, ?, COALESCE((SELECT criado_em FROM push_inscricoes WHERE endpoint = ?), ?), 1)",
                    (endpoint, email, json.dumps({"endpoint": endpoint, "keys": {"p256dh": chaves["p256dh"],
                                                                                "auth": chaves["auth"]}}),
                     (aparelho or "")[:200], endpoint, _agora()))
    return True


def aparelhos_do_email(email: str) -> int:
    try:
        preparar()
        with banco.conectar() as con:
            return con.execute("SELECT COUNT(*) FROM push_inscricoes WHERE email = ? AND ativo = 1",
                               (email,)).fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0


def desativar_email(email: str) -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("UPDATE push_inscricoes SET ativo = 0 WHERE email = ?", (email,))


def resumo() -> dict:
    preparar()
    with banco.conectar() as con:
        aparelhos = con.execute("SELECT COUNT(*) FROM push_inscricoes WHERE ativo = 1").fetchone()[0]
        pessoas = con.execute("SELECT COUNT(DISTINCT email) FROM push_inscricoes WHERE ativo = 1").fetchone()[0]
        fila = con.execute("SELECT COUNT(*) FROM push_fila WHERE enviado_em IS NULL").fetchone()[0]
        ultimas = con.execute("SELECT cliente, titulo, criado_em, enviado_em, resultado FROM push_fila "
                              "ORDER BY id DESC LIMIT 15").fetchall()
    return {"aparelhos": aparelhos, "pessoas": pessoas, "fila": fila, "ultimas": ultimas}


def _inscricoes_do_cliente(con, cliente: str) -> list[tuple[str, str, str]]:
    sql = ("SELECT i.endpoint, i.dados, i.email FROM push_inscricoes i "
           "JOIN portal_acessos a ON a.email = i.email WHERE a.cliente = ? AND a.ativo = 1 AND i.ativo = 1")
    try:
        return con.execute(sql, (cliente,)).fetchall()
    except Exception:  # noqa: BLE001  (portal_acessos ainda não existe)
        return []


# -----------------------------------------------------------------------------
# Envio
# -----------------------------------------------------------------------------
def avisar(cliente: str | None, titulo: str, texto: str = "") -> None:
    """Coloca na fila e tenta enviar. Nunca levanta erro (notificação é só um extra)."""
    if not cliente:
        return
    try:
        preparar()
        with banco.conectar() as con:
            if not _inscricoes_do_cliente(con, cliente):
                return   # ninguém desse cliente com o app → nem entra na fila
            con.execute("INSERT INTO push_fila (cliente, titulo, texto, criado_em) VALUES (?, ?, ?, ?)",
                        (cliente, titulo[:120], (texto or "")[:300], _agora()))
        if pode_enviar():
            enviar_fila()
    except Exception:  # noqa: BLE001
        pass


def _enviar_um(dados: str, titulo: str, texto: str) -> str:
    from pywebpush import WebPushException, webpush

    url = banco._segredo("PORTAL_URL") or "./"
    remetente = banco._segredo("SMTP_USUARIO") or "contato@superposicaoengenharia.com.br"
    try:
        webpush(subscription_info=json.loads(dados),
                data=json.dumps({"titulo": titulo, "texto": texto, "url": url}, ensure_ascii=False),
                vapid_private_key=_chave_privada(), vapid_claims={"sub": f"mailto:{remetente}"},
                ttl=86400, timeout=10)
        return "ok"
    except WebPushException as e:
        codigo = getattr(getattr(e, "response", None), "status_code", None)
        return "expirada" if codigo in (404, 410) else f"erro {codigo or ''}".strip()
    except Exception as e:  # noqa: BLE001
        return f"erro {type(e).__name__}"


def enviar_fila() -> list[str]:
    """Envia o que está na fila. Devolve um resumo por notificação (para o robô)."""
    if not pode_enviar():
        return []
    preparar()
    limite = (datetime.now() - timedelta(days=VALIDADE_FILA_DIAS)).isoformat(timespec="seconds")
    saida = []
    with banco.conectar() as con:
        con.execute("UPDATE push_fila SET enviado_em = ?, resultado = 'vencida' WHERE enviado_em IS NULL "
                    "AND criado_em < ?", (_agora(), limite))
        fila = con.execute("SELECT id, cliente, titulo, texto FROM push_fila WHERE enviado_em IS NULL "
                           "ORDER BY id LIMIT 50").fetchall()
    for fid, cliente, titulo, texto in fila:
        with banco.conectar() as con:
            inscricoes = _inscricoes_do_cliente(con, cliente)
        ok = 0
        for endpoint, dados, _email in inscricoes:
            r = _enviar_um(dados, titulo, texto)
            with banco.conectar() as con:
                if r == "ok":
                    ok += 1
                    con.execute("UPDATE push_inscricoes SET ultimo_envio = ? WHERE endpoint = ?", (_agora(), endpoint))
                elif r == "expirada":   # aparelho desinstalou ou tirou a permissão
                    con.execute("UPDATE push_inscricoes SET ativo = 0 WHERE endpoint = ?", (endpoint,))
        resultado = f"{ok} de {len(inscricoes)} aparelho(s)"
        with banco.conectar() as con:
            con.execute("UPDATE push_fila SET enviado_em = ?, resultado = ? WHERE id = ?", (_agora(), resultado, fid))
        saida.append(f"{cliente}: {titulo} → {resultado}")
    return saida


def cliente_do_projeto(projeto_id) -> str | None:
    try:
        with banco.conectar() as con:
            r = con.execute("SELECT cliente FROM projetos WHERE id = ?", (int(projeto_id),)).fetchone()
        return r[0] if r else None
    except Exception:  # noqa: BLE001
        return None
